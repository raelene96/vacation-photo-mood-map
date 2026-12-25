"""Craft shops: products, orders, shipping, refunds and the public shop pages."""

from __future__ import annotations

import json
import logging
import re
import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

import httpx
import psycopg
from fastapi import APIRouter, File, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from .common import Text, admin_email, note, read_image, save_image, send_mail
from .payments import PROVIDERS, PaymentError, refund_key
from .security import CraftUser, MaybeUser, User, limit, save_user_secret, site_setting, user_secret

log = logging.getLogger("moodmap")
router = APIRouter(prefix="/api")

SHIP_DAYS, TICKET_DAYS, HOLD_MINUTES = 7, 5, 35
MAX_PRODUCTS = 100
CARRIERS = {"usps": "USPS", "ups": "UPS", "fedex": "FedEx", "dhl_express": "DHL Express"}
TRACKING_LINKS = {
    "usps": "https://tools.usps.com/go/TrackConfirmAction?tLabels=",
    "ups": "https://www.ups.com/track?tracknum=",
    "fedex": "https://www.fedex.com/fedextrack/?trknbr=",
    "dhl_express": "https://www.dhl.com/us-en/home/tracking.html?tracking-id=",
}
SOLD = ("paid", "shipped", "delivered", "received")

Price = Annotated[int, Field(ge=100, le=5_000_000)]
Shipping = Annotated[int, Field(ge=0, le=500_000)]
Stock = Annotated[int, Field(ge=0, le=9999)]


class ProductEdit(BaseModel):
    title: Text(120, 2)
    description: Text(1500, 0) = ""
    price_cents: Price
    shipping_cents: Shipping
    stock: Stock
    listed: bool = True


class PaymentKeys(BaseModel):
    provider: Literal["stripe", "square"]
    key: Text(300, 10)
    location_id: Text(60, 0) = ""
    webhook_secret: Text(300, 0) = ""
    test: bool = False  # Square only; Stripe keys say which they are


class NewTicket(BaseModel):
    reason: Text(1500, 5)


class Decision(BaseModel):
    approve: bool
    reply: Text(1000, 0) = ""


# --- accounts --------------------------------------------------------------------


def create(conn, user_id: UUID, details) -> None:
    name = re.sub(r"[^a-z0-9]+", "-", details.business_name.lower()).strip("-")[:40] or "shop"
    conn.execute(
        """INSERT INTO shops (user_id, slug, business_name, address, social_url, owner_name, email, phone)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
        (user_id, f"{name}-{secrets.token_hex(3)}", details.business_name, details.address, details.social_url,
         details.owner_name, details.email, details.phone),
    )


def close(conn, user_id: UUID) -> None:
    conn.execute("DELETE FROM products WHERE shop_id = %s", (user_id,))
    conn.execute("DELETE FROM user_secrets WHERE user_id = %s", (user_id,))
    conn.execute("UPDATE shops SET provider = NULL WHERE user_id = %s", (user_id,))


def _provider(app, shop_id: UUID, name: str):
    keys = json.loads(user_secret(app, shop_id, "payments") or "{}")
    if keys.get("provider") != name:
        raise PaymentError("This shop's payment keys are missing.")
    return PROVIDERS[name](app.state.http, keys)


# --- shop owner ---------------------------------------------------------------------


def _product(row: dict) -> dict:
    return {
        "id": str(row["id"]), "title": row["title"], "description": row["description"], "price_cents": row["price_cents"],
        "shipping_cents": row["shipping_cents"], "stock": row["stock"], "listed": row["listed"],
        "image": f"/api/images/{row['image_id']}",
    }


def _contact(shop: dict) -> dict:
    return {k: shop[k] for k in ("slug", "business_name", "address", "social_url", "owner_name", "email", "phone")}


@router.get("/shop")
def my_shop(request: Request, user: CraftUser):
    app = request.app
    with app.state.pool.connection() as conn:
        shop = conn.execute("SELECT * FROM shops WHERE user_id = %s", (user["id"],)).fetchone()
        products = conn.execute("SELECT * FROM products WHERE shop_id = %s ORDER BY created_at DESC", (user["id"],)).fetchall()
    keys = json.loads(user_secret(app, user["id"], "payments") or "{}")
    provider = shop["provider"] if keys else None
    return _contact(shop) | {
        "products": [_product(p) for p in products],
        "payments": {
            "provider": provider, "test_mode": shop["test_mode"],
            "key_ending": keys.get("key", "")[-4:], "webhook_secret_saved": bool(keys.get("webhook_secret")),
            "webhook_urls": {p: _webhook_url(app, p, user["id"]) for p in PROVIDERS},
        },
        "carriers": CARRIERS,
        "tracking_ready": bool(site_setting(app, "shippo_key")),
    }


@router.put("/shop")
def edit_shop(body: dict, request: Request, user: CraftUser):
    from .accounts import ShopDetails, clean_email  # accounts imports this module

    try:
        details = ShopDetails(**body)
    except ValueError as error:
        raise HTTPException(422, "Fill in every business detail with a valid email, phone and web address.") from error
    details.email = clean_email(details.email, request.app.state.settings.check_email_dns)
    with request.app.state.pool.connection() as conn:
        conn.execute(
            """UPDATE shops SET business_name = %s, address = %s, social_url = %s, owner_name = %s, email = %s, phone = %s
               WHERE user_id = %s""",
            (details.business_name, details.address, details.social_url, details.owner_name, details.email, details.phone, user["id"]),
        )
    return my_shop(request, user)


@router.put("/shop/payments")
def save_keys(body: PaymentKeys, request: Request, user: CraftUser):
    """Check the keys with the provider, then store them encrypted."""
    app = request.app
    limit(app, "keys", str(user["id"]), 10, timedelta(hours=1), "Wait {minutes} minutes before trying more keys.")
    keys = body.model_dump()
    if body.provider == "stripe":
        if not re.match(r"^(sk|rk)_(test|live)_", body.key):
            raise HTTPException(422, "Use a Stripe secret or restricted key. It starts with sk_ or rk_.")
        keys["test"] = "_test_" in body.key[:8]
    elif not re.fullmatch(r"[A-Za-z0-9]{5,60}", body.location_id):
        raise HTTPException(422, "Square also needs a location ID.")
    with app.state.pool.connection() as conn:
        current = conn.execute("SELECT provider, test_mode FROM shops WHERE user_id = %s", (user["id"],)).fetchone()
    changing = current["provider"] and (current["provider"], current["test_mode"]) != (body.provider, keys["test"])
    if changing:
        _no_open_orders(app, user["id"])
    try:
        PROVIDERS[body.provider](app.state.http, keys).verify_keys()
    except PaymentError as error:
        raise HTTPException(422, str(error)) from error
    with app.state.pool.connection() as conn:
        save_user_secret(app, conn, user["id"], "payments", json.dumps(keys))
        conn.execute("UPDATE shops SET provider = %s, test_mode = %s WHERE user_id = %s", (body.provider, keys["test"], user["id"]))
    return my_shop(request, user)


@router.delete("/shop/payments")
def remove_keys(request: Request, user: CraftUser):
    _no_open_orders(request.app, user["id"])
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM user_secrets WHERE user_id = %s AND key = 'payments'", (user["id"],))
        conn.execute("UPDATE shops SET provider = NULL WHERE user_id = %s", (user["id"],))
    return my_shop(request, user)


def _no_open_orders(app, shop_id: UUID) -> None:
    """The keys are what a refund needs, so they stay until every order is settled."""
    with app.state.pool.connection() as conn:
        if conn.execute(
            """SELECT 1 FROM orders WHERE shop_id = %s AND (status IN ('paid', 'shipped', 'refunding')
                   OR (status = 'pending' AND created_at > now() - interval '2 hours')
                   OR (status IN ('delivered', 'received') AND dispute_deadline > now())
                   OR EXISTS (SELECT 1 FROM tickets WHERE order_id = orders.id AND status = 'open')) LIMIT 1""",
            (shop_id,),
        ).fetchone():
            raise HTTPException(409, "An order could still need a refund, so these keys have to stay for now.")


@router.post("/shop/products", status_code=201)
def add_product(
    request: Request, user: CraftUser, image: Annotated[UploadFile, File()], title: Annotated[Text(120, 2), Form()],
    price_cents: Annotated[int, Form(ge=100, le=5_000_000)], shipping_cents: Annotated[int, Form(ge=0, le=500_000)],
    stock: Annotated[int, Form(ge=0, le=9999)], description: Annotated[Text(1500, 0), Form()] = "",
):
    picture = read_image(image)
    with request.app.state.pool.connection() as conn:
        if conn.execute("SELECT count(*) AS n FROM products WHERE shop_id = %s", (user["id"],)).fetchone()["n"] >= MAX_PRODUCTS:
            raise HTTPException(409, f"A shop can have up to {MAX_PRODUCTS} products.")
        return _product(conn.execute(
            """INSERT INTO products (shop_id, title, description, price_cents, shipping_cents, stock, image_id)
               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (user["id"], title, description, price_cents, shipping_cents, stock, save_image(conn, picture, 1200)),
        ).fetchone())


@router.put("/shop/products/{product_id}")
def edit_product(product_id: UUID, body: ProductEdit, request: Request, user: CraftUser):
    with request.app.state.pool.connection() as conn:
        row = conn.execute(
            """UPDATE products SET title = %s, description = %s, price_cents = %s, shipping_cents = %s, stock = %s, listed = %s
               WHERE id = %s AND shop_id = %s RETURNING *""",
            (body.title, body.description, body.price_cents, body.shipping_cents, body.stock, body.listed, product_id, user["id"]),
        ).fetchone()
    if not row:
        raise HTTPException(404, "That product no longer exists.")
    return _product(row)


@router.delete("/shop/products/{product_id}")
def delete_product(product_id: UUID, request: Request, user: CraftUser):
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM products WHERE id = %s AND shop_id = %s", (product_id, user["id"]))
    return {"ok": True}


def _order(app, row: dict, tickets: list[dict]) -> dict:
    keys = ("title", "price_cents", "shipping_cents", "number", "status", "tracking_number", "tracking_status", "created_at",
            "paid_at", "ship_by", "shipped_at", "delivered_at", "dispute_deadline", "received_at", "refunded_at", "refund_reason")
    return {k: row[k] for k in keys} | {
        "id": str(row["id"]), "image": f"/api/images/{row['image_id']}", "carrier": CARRIERS.get(row["carrier"], row["carrier"]),
        "tracking_url": row["tracking_number"] and TRACKING_LINKS[row["carrier"]] + row["tracking_number"],
        "ship_to": app.state.vault.unlock(row["ship_to"]),
        "tickets": [t for t in tickets if t["order_id"] == row["id"]],
    }


def _orders(app, where: str, value) -> list[dict]:
    """`where` is one of the fixed strings in this file."""
    with app.state.pool.connection() as conn:
        rows = conn.execute(
            f"""SELECT o.*, s.slug, s.business_name FROM orders o JOIN shops s ON s.user_id = o.shop_id
                WHERE {where} AND o.status NOT IN ('pending', 'cancelled') ORDER BY o.created_at DESC LIMIT 300""",
            (value,),
        ).fetchall()
        tickets = conn.execute(
            "SELECT * FROM tickets WHERE order_id = ANY(%s) ORDER BY created_at", ([r["id"] for r in rows],)
        ).fetchall()
    return [_order(app, r, tickets) | {"shop_slug": r["slug"], "shop_name": r["business_name"], "refund_error": r["refund_error"]} for r in rows]


@router.get("/shop/orders")
def shop_orders(request: Request, user: CraftUser):
    return _orders(request.app, "o.shop_id = %s", user["id"])


@router.post("/shop/orders/{order_id}/ship")
def ship(
    order_id: UUID, request: Request, user: CraftUser, carrier: Annotated[Literal["usps", "ups", "fedex", "dhl_express"], Form()],
    tracking_number: Annotated[str, Form(max_length=60)], proof: Annotated[UploadFile | None, File()] = None,
):
    """Mark an invoice complete. A tracking number is the proof of shipping."""
    app, tracking = request.app, re.sub(r"[\s-]", "", tracking_number).upper()
    if not re.fullmatch(r"[A-Z0-9_]{8,40}", tracking):
        raise HTTPException(422, "Enter the tracking number from the shipping label.")
    picture = read_image(proof) if proof else None
    if tracking.startswith("SHIPPO_") and not my_shop(request, user)["payments"]["test_mode"]:
        raise HTTPException(422, "That is a test tracking number.")
    with app.state.pool.connection() as conn:
        if conn.execute(
            "SELECT 1 FROM orders WHERE tracking_number = %s AND id <> %s", (tracking, order_id)
        ).fetchone():
            raise HTTPException(409, "That tracking number is already on another order.")
        row = conn.execute(
            """UPDATE orders SET status = 'shipped', carrier = %s, tracking_number = %s, shipped_at = now(), proof_image_id = %s
               WHERE id = %s AND shop_id = %s AND status = 'paid' RETURNING *""",
            (carrier, tracking, picture and save_image(conn, picture, 1200), order_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(409, "This order isn't waiting to be shipped.")
        note(conn, "order", order_id, "shipped", CARRIERS[carrier])
        buyer = _email_of(conn, row["buyer_id"])
    send_mail(app, buyer, f"Order {row['number']} is on its way", f"{row['title']} was shipped with {CARRIERS[carrier]}.\nTracking number: {tracking}")
    return shop_orders(request, user)


@router.post("/shop/orders/{order_id}/refund")
def shop_refund(order_id: UUID, request: Request, user: CraftUser):
    with request.app.state.pool.connection() as conn:
        if not conn.execute("SELECT 1 FROM orders WHERE id = %s AND shop_id = %s", (order_id, user["id"])).fetchone():
            raise HTTPException(404, "That order wasn't found.")
    start_refund(request.app, order_id, "Refunded by the shop")
    return shop_orders(request, user)


@router.post("/shop/tickets/{ticket_id}")
def shop_decides(ticket_id: UUID, body: Decision, request: Request, user: CraftUser):
    decide(request.app, ticket_id, body, "shop", user["id"])
    return shop_orders(request, user)


def decide(app, ticket_id: UUID, body: Decision, by: str, shop_id: UUID | None = None) -> None:
    """Answer a refund request. The admin can also overturn a shop's "no"."""
    with app.state.pool.connection() as conn:
        ticket = conn.execute(
            """SELECT t.*, o.shop_id, o.buyer_id, o.number, o.status AS order_status FROM tickets t JOIN orders o ON o.id = t.order_id
               WHERE t.id = %s FOR UPDATE OF t""",
            (ticket_id,),
        ).fetchone()
        if not ticket or (shop_id and ticket["shop_id"] != shop_id):
            raise HTTPException(404, "That request wasn't found.")
        if ticket["status"] == "approved" or (ticket["status"] == "declined" and by == "shop"):
            raise HTTPException(409, "This request was already answered.")
        conn.execute(
            "UPDATE tickets SET status = %s, reply = %s, decided_by = %s, decided_at = now() WHERE id = %s",
            ("approved" if body.approve else "declined", body.reply, by, ticket_id),
        )
        buyer = _email_of(conn, ticket["buyer_id"])
    if body.approve:
        start_refund(app, ticket["order_id"], f"Refund request approved by the {by}")
    answer = "approved. Your refund is on its way" if body.approve else "declined"
    send_mail(app, buyer, f"Refund request for order {ticket['number']}", f"Your request was {answer}.\n\n{body.reply}")


# --- public pages ---------------------------------------------------------------------


def _public_shop(conn, slug: str) -> dict:
    shop = conn.execute(
        "SELECT s.*, u.icon_id FROM shops s JOIN users u ON u.id = s.user_id WHERE slug = %s AND u.disabled_at IS NULL", (slug,)
    ).fetchone()
    if not shop:
        raise HTTPException(404, "This shop isn't open any more.")
    return shop


def card(conn, user_id: UUID) -> dict | None:
    """The shop summary shown on a craft owner's shared album."""
    shop = conn.execute("SELECT * FROM shops WHERE user_id = %s", (user_id,)).fetchone()
    if not shop:
        return None
    products = conn.execute(
        "SELECT * FROM products WHERE shop_id = %s AND listed ORDER BY (stock > 0) DESC, created_at DESC LIMIT 6", (user_id,)
    ).fetchall()
    return _contact(shop) | {"products": [_product(p) for p in products], "can_buy": bool(shop["provider"]), "test_mode": shop["test_mode"]}


@router.get("/shops/{slug}")
def public_shop(slug: str, request: Request, user: MaybeUser):
    with request.app.state.pool.connection() as conn:
        shop = _public_shop(conn, slug)
        products = conn.execute(
            "SELECT * FROM products WHERE shop_id = %s AND listed ORDER BY (stock > 0) DESC, created_at DESC", (shop["user_id"],)
        ).fetchall()
        remember(conn, user, shop["user_id"], "shop", slug, "craft", shop["business_name"])
    return _contact(shop) | {
        "icon": shop["icon_id"] and f"/api/images/{shop['icon_id']}", "products": [_product(p) for p in products],
        "can_buy": bool(shop["provider"]), "test_mode": shop["test_mode"], "mine": bool(user and user["id"] == shop["user_id"]),
    }


@router.get("/shops/{slug}/sold")
def sold_items(slug: str, request: Request, user: MaybeUser):
    """Anyone can see what sold. Price and shipping only reach the buyer and the shop."""
    app, viewer = request.app, user["id"] if user else None
    with app.state.pool.connection() as conn:
        shop = _public_shop(conn, slug)
        rows = conn.execute(
            "SELECT * FROM orders WHERE shop_id = %s AND status = ANY(%s) ORDER BY paid_at DESC LIMIT 200", (shop["user_id"], list(SOLD))
        ).fetchall()
    items = []
    for row in rows:
        full = viewer is not None and viewer in (row["shop_id"], row["buyer_id"])
        items.append({"title": row["title"], "image": f"/api/images/{row['image_id']}", "details": _order(app, row, []) if full else None})
    return {"business_name": shop["business_name"], "slug": slug, "items": items}


def remember(conn, user: dict | None, owner_id: UUID | None, kind: str, slug: str, category: str, title: str) -> None:
    """Add a link to a signed-in visitor's own history."""
    if user and user["id"] != owner_id:
        conn.execute(
            """INSERT INTO link_history (user_id, slug, category, kind, title) VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (user_id, kind, slug) DO UPDATE SET visited_at = now(), title = EXCLUDED.title""",
            (user["id"], slug, category, kind, title),
        )


# --- buying ----------------------------------------------------------------------------


@router.post("/products/{product_id}/buy", status_code=201)
def buy(product_id: UUID, request: Request, user: User):
    app = request.app
    limit(app, "buy", str(user["id"]), 10, timedelta(minutes=30), "Wait {minutes} minutes before starting another checkout.")
    with app.state.pool.connection() as conn:
        product = conn.execute("SELECT * FROM products WHERE id = %s AND listed FOR UPDATE", (product_id,)).fetchone()
        if not product:
            raise HTTPException(404, "That product isn't for sale any more.")
        shop = conn.execute("SELECT * FROM shops WHERE user_id = %s", (product["shop_id"],)).fetchone()
        if product["shop_id"] == user["id"]:
            raise HTTPException(422, "This is your own product.")
        if not shop["provider"]:
            raise HTTPException(409, "This shop isn't taking payments yet.")
        held = conn.execute(
            """SELECT count(*) AS n FROM orders WHERE product_id = %s AND status = 'pending' AND created_at > now() - %s
               AND buyer_id IS DISTINCT FROM %s""",
            (product_id, timedelta(minutes=HOLD_MINUTES), user["id"]),
        ).fetchone()["n"]
        if product["stock"] <= held:
            raise HTTPException(409, "Someone else is buying the last one. Try again in half an hour." if product["stock"] else "This is sold out.")
        order = conn.execute(
            """INSERT INTO orders (shop_id, buyer_id, product_id, title, image_id, price_cents, shipping_cents, provider)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
            (shop["user_id"], user["id"], product_id, product["title"], product["image_id"], product["price_cents"],
             product["shipping_cents"], shop["provider"]),
        ).fetchone()
        note(conn, "order", order["id"], "created", shop["provider"])
    try:
        checkout = _provider(app, shop["user_id"], shop["provider"]).checkout(order, f"{app.state.settings.app_url}/#shop={shop['slug']}")
    except PaymentError as error:
        with app.state.pool.connection() as conn:
            conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = %s", (order["id"],))
            note(conn, "order", order["id"], "checkout failed", str(error))
        raise HTTPException(502, "Checkout couldn't open. Nothing was charged. Please try again soon.") from error
    with app.state.pool.connection() as conn:
        conn.execute("UPDATE orders SET checkout_ref = %s WHERE id = %s", (checkout.ref, order["id"]))
    return {"order_id": str(order["id"]), "checkout_url": checkout.url}


def settle(app, order_id: UUID, give_up: bool = False) -> str:
    """Ask the provider whether an order was paid, and move it on. Safe to repeat."""
    with app.state.pool.connection() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id = %s", (order_id,)).fetchone()
    if not order or order["status"] not in ("pending", "cancelled"):
        return order["status"] if order else "missing"
    if not order["checkout_ref"]:
        payment = None
    else:
        provider = _provider(app, order["shop_id"], order["provider"])
        payment = provider.look_up(order["checkout_ref"])
        if payment.state == "open" and give_up:
            try:
                provider.close(order["checkout_ref"])
            except PaymentError:
                pass  # it may have been paid in this very moment, so look once more
            payment = provider.look_up(order["checkout_ref"])
    if not payment or payment.state != "paid":
        if order["status"] == "pending" and (give_up or (payment and payment.state == "closed")):
            with app.state.pool.connection() as conn:
                conn.execute("UPDATE orders SET status = 'cancelled' WHERE id = %s AND status = 'pending'", (order_id,))
                note(conn, "order", order_id, "cancelled", "checkout was not completed")
            return "cancelled"
        return order["status"]

    problem = ""
    with app.state.pool.connection() as conn:
        locked = conn.execute("SELECT status FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        if locked["status"] not in ("pending", "cancelled"):
            return locked["status"]  # a webhook and a page visit arrived together
        if (payment.cents, payment.currency) != (order["price_cents"] + order["shipping_cents"], "USD"):
            problem = "The amount paid didn't match the price"
        elif not conn.execute(
            "UPDATE products SET stock = stock - 1 WHERE id = %s AND stock > 0 RETURNING id", (order["product_id"],)
        ).fetchone():
            problem = "The item sold out first"
        conn.execute(
            """UPDATE orders SET status = %s, payment_ref = %s, ship_to = %s, paid_at = now(), ship_by = now() + %s, refund_reason = %s
               WHERE id = %s""",
            ("refunding" if problem else "paid", payment.payment_ref, app.state.vault.lock(payment.ship_to),
             timedelta(days=SHIP_DAYS), problem or None, order_id),
        )
        note(conn, "order", order_id, "paid", f"{payment.cents} cents")
        if problem:
            note(conn, "order", order_id, "refund started", problem)
        shop = conn.execute("SELECT email FROM shops WHERE user_id = %s", (order["shop_id"],)).fetchone()
        buyer = _email_of(conn, order["buyer_id"])
    if problem:
        try_refund(app, order_id)
        return "refunding"
    send_mail(app, shop["email"], f"New order {order['number']}", f"{order['title']} was just bought. Ship it within {SHIP_DAYS} days and add the tracking number, or the buyer is refunded automatically.")
    send_mail(app, buyer, f"Order {order['number']} confirmed", f"Thank you for buying {order['title']}. The shop has {SHIP_DAYS} days to ship it, or you are refunded.")
    return "paid"


def _email_of(conn, user_id: UUID | None) -> str:
    row = conn.execute("SELECT email FROM users WHERE id = %s", (user_id,)).fetchone()
    return (row and row["email"]) or ""


def start_refund(app, order_id: UUID, reason: str, only: tuple = SOLD) -> None:
    with app.state.pool.connection() as conn:
        before = conn.execute("SELECT * FROM orders WHERE id = %s FOR UPDATE", (order_id,)).fetchone()
        if before["status"] not in only:
            raise HTTPException(409, "This order was already refunded or was never paid.")
        conn.execute("UPDATE orders SET status = 'refunding', refund_reason = %s WHERE id = %s", (reason, order_id))
        conn.execute(
            "UPDATE tickets SET status = 'approved', decided_by = 'shop', decided_at = now(), reply = %s WHERE order_id = %s AND status = 'open'",
            (reason, order_id),
        )
        if before["status"] == "paid":  # it never left the shop
            conn.execute("UPDATE products SET stock = stock + 1 WHERE id = %s", (before["product_id"],))
        note(conn, "order", order_id, "refund started", reason)
    try_refund(app, order_id)


def try_refund(app, order_id: UUID) -> bool:
    """Send the money back. A failure is kept with its reason and retried by the scheduler."""
    with app.state.pool.connection() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id = %s", (order_id,)).fetchone()
    if order["status"] != "refunding":
        return True
    try:
        ref = _provider(app, order["shop_id"], order["provider"]).refund(order["payment_ref"], refund_key(order_id))
    except PaymentError as error:
        with app.state.pool.connection() as conn:
            conn.execute("UPDATE orders SET refund_error = %s WHERE id = %s", (str(error), order_id))
            if order["refund_error"] != str(error):
                note(conn, "order", order_id, "refund failed", str(error))
        if not order["refund_error"]:
            send_mail(app, admin_email(app), f"Refund for order {order['number']} needs attention", str(error))
        return False
    with app.state.pool.connection() as conn:
        done = conn.execute(
            """UPDATE orders SET status = 'refunded', refund_ref = %s, refund_error = NULL, refunded_at = now()
               WHERE id = %s AND status = 'refunding' RETURNING 1""",
            (ref, order_id),
        ).fetchone()
        if done:
            note(conn, "order", order_id, "refunded", ref)
        buyer = _email_of(conn, order["buyer_id"])
    if done:
        send_mail(app, buyer, f"Order {order['number']} was refunded", f"{order['refund_reason']}. Your bank may take a few days to show it.")
    return True


@router.get("/purchases")
def purchases(request: Request, user: User):
    return _orders(request.app, "o.buyer_id = %s", user["id"])


def _purchase(app, order_id: UUID, user: dict) -> dict:
    with app.state.pool.connection() as conn:
        order = conn.execute("SELECT * FROM orders WHERE id = %s AND buyer_id = %s", (order_id, user["id"])).fetchone()
    if not order:
        raise HTTPException(404, "That order wasn't found.")
    return order


@router.post("/purchases/{order_id}/check")
def check_purchase(order_id: UUID, request: Request, user: User):
    """Called when the buyer returns from checkout."""
    _purchase(request.app, order_id, user)
    try:
        return {"status": settle(request.app, order_id)}
    except PaymentError:
        return {"status": "pending"}


@router.post("/purchases/{order_id}/received")
def received(order_id: UUID, request: Request, user: User):
    with request.app.state.pool.connection() as conn:
        if not conn.execute(
            """UPDATE orders SET status = 'received', received_at = now(), delivered_at = coalesce(delivered_at, now()),
                   dispute_deadline = coalesce(dispute_deadline, now() + %s)
               WHERE id = %s AND buyer_id = %s AND status IN ('shipped', 'delivered') RETURNING 1""",
            (timedelta(days=TICKET_DAYS), order_id, user["id"]),
        ).fetchone():
            raise HTTPException(409, "This order can't be marked as received.")
        note(conn, "order", order_id, "received", "confirmed by the buyer")
    return purchases(request, user)


@router.post("/purchases/{order_id}/ticket", status_code=201)
def open_ticket(order_id: UUID, body: NewTicket, request: Request, user: User):
    app, order = request.app, _purchase(request.app, order_id, user)
    limit(app, "ticket", str(order_id), 3, timedelta(days=30), "This order already had several requests. Please contact the shop.")
    try:
        with app.state.pool.connection() as conn:
            row = conn.execute(
                """INSERT INTO tickets (order_id, reason) SELECT id, %s FROM orders WHERE id = %s AND status = ANY(%s)
                   AND (dispute_deadline IS NULL OR dispute_deadline > now()) RETURNING id""",
                (body.reason, order_id, list(SOLD)),
            ).fetchone()
            if not row:
                raise HTTPException(409, f"Refund requests close {TICKET_DAYS} days after delivery.")
            note(conn, "order", order_id, "refund requested")
            shop = conn.execute("SELECT email FROM shops WHERE user_id = %s", (order["shop_id"],)).fetchone()
    except psycopg.errors.UniqueViolation as error:
        raise HTTPException(409, "You already asked about this order. The shop will reply here.") from error
    for to in (shop["email"], admin_email(app)):
        send_mail(app, to, f"Refund request for order {order['number']}", f"{order['title']}\n\n{body.reason}")
    return purchases(request, user)


# --- webhooks ------------------------------------------------------------------------------


def _webhook_url(app, provider: str, shop_id: UUID) -> str:
    settings = app.state.settings
    base = settings.app_url if settings.secure else "http://localhost:8000"
    return f"{base}/api/webhooks/{provider}/{shop_id}"


@router.post("/webhooks/{provider}/{shop_id}")
async def webhook(provider: Literal["stripe", "square"], shop_id: UUID, request: Request):
    from starlette.concurrency import run_in_threadpool

    body = await request.body()
    return await run_in_threadpool(_webhook, request.app, provider, shop_id, body, request.headers)


def _webhook(app, provider: str, shop_id: UUID, body: bytes, headers) -> dict:
    keys = json.loads(user_secret(app, shop_id, "payments") or "{}")
    secret = keys.get("webhook_secret")
    kind = PROVIDERS[provider]
    if keys.get("provider") != provider or not secret or not kind.signature_ok(secret, body, headers, _webhook_url(app, provider, shop_id)):
        raise HTTPException(400, "Signature check failed.")
    try:
        ref = kind.event_ref(json.loads(body))
    except (ValueError, AttributeError) as error:
        raise HTTPException(400, "Unreadable event.") from error
    with app.state.pool.connection() as conn:
        order = ref and conn.execute(
            "SELECT id FROM orders WHERE shop_id = %s AND (checkout_ref = %s OR split_part(checkout_ref, ':', 2) = %s)", (shop_id, ref, ref)
        ).fetchone()
    if order:
        try:
            settle(app, order["id"])
        except PaymentError as error:
            raise HTTPException(503, "Try again later.") from error  # the provider resends it
    return {"ok": True}


# --- scheduled work ---------------------------------------------------------------------------


def settle_pending(app) -> str:
    with app.state.pool.connection() as conn:
        rows = conn.execute(
            """SELECT id, created_at < now() - %s AS late FROM orders
               WHERE status = 'pending' AND created_at < now() - interval '1 minute' ORDER BY created_at LIMIT 50""",
            (timedelta(minutes=HOLD_MINUTES),),
        ).fetchall()
    failures = 0
    for row in rows:
        try:
            settle(app, row["id"], give_up=row["late"])
        except PaymentError:
            failures += 1
    return f"{len(rows)} checked, {failures} unreachable"


def refund_overdue(app) -> str:
    """Refund paid orders that weren't shipped in time, and retry refunds that failed."""
    with app.state.pool.connection() as conn:
        late = conn.execute("SELECT id FROM orders WHERE status = 'paid' AND ship_by < now() LIMIT 50").fetchall()
        stuck = conn.execute("SELECT id FROM orders WHERE status = 'refunding' LIMIT 50").fetchall()
    for row in late:
        try:
            start_refund(app, row["id"], f"Not shipped within {SHIP_DAYS} days", only=("paid",))
        except HTTPException:
            pass  # shipped or refunded a moment ago
    failed = sum(not try_refund(app, row["id"]) for row in stuck)
    return f"{len(late)} overdue, {len(stuck)} retried, {failed} still failing"


def track_parcels(app) -> str:
    key = site_setting(app, "shippo_key")
    if not key:
        return "no carrier tracking key yet"
    with app.state.pool.connection() as conn:
        rows = conn.execute("SELECT * FROM orders WHERE status = 'shipped' ORDER BY shipped_at LIMIT 100").fetchall()
    delivered = 0
    for row in rows:
        carrier = "shippo" if row["tracking_number"].startswith("SHIPPO_") else row["carrier"]  # Shippo's test numbers
        try:
            response = app.state.http.get(
                f"https://api.goshippo.com/tracks/{carrier}/{row['tracking_number']}", headers={"Authorization": f"ShippoToken {key}"}, timeout=20
            )
            response.raise_for_status()
            status = (response.json().get("tracking_status") or {}).get("status") or "UNKNOWN"
        except (httpx.HTTPError, ValueError):
            continue
        with app.state.pool.connection() as conn:
            conn.execute("UPDATE orders SET tracking_status = %s WHERE id = %s", (status, row["id"]))
            if status == "DELIVERED" and conn.execute(
                """UPDATE orders SET status = 'delivered', delivered_at = now(), dispute_deadline = now() + %s
                   WHERE id = %s AND status = 'shipped' RETURNING 1""",
                (timedelta(days=TICKET_DAYS), row["id"]),
            ).fetchone():
                delivered += 1
                note(conn, "order", row["id"], "delivered", "confirmed by the carrier")
                buyer = _email_of(conn, row["buyer_id"])
                send_mail(app, buyer, f"Order {row['number']} was delivered", f"Confirm that you received it. If something is wrong, ask for a refund within {TICKET_DAYS} days.")
    return f"{len(rows)} checked, {delivered} delivered"


