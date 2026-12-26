"""The single admin account: search, delete, settings and refund requests."""

from __future__ import annotations

import smtplib
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from pydantic import BaseModel, Field

from . import pets, shop, solana
from .accounts import remove_user
from .common import Text, WebLink, deliver_mail, mail_ready, read_image
from .security import SITE_SETTINGS, AdminUser, limit, site_setting

router = APIRouter(prefix="/api/admin")

GENESIS = {
    "mainnet": "5eykt4UsFv8P8NJdTREpY1vzqKqZKvdpKuc147dw2N9d", "devnet": "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG",
}

# Each list returns id, title, detail and created_at, filtered by the words in %(q)s.
LISTS = {
    "users": """SELECT u.id::text, coalesce(u.email, u.wallet) AS title, u.role || CASE WHEN u.disabled_at IS NULL THEN '' ELSE ', closed' END
                    AS detail, u.created_at FROM users u WHERE u.role <> 'admin'""",
    "albums": """SELECT s.slug AS id, 'Shared album: ' || s.mood AS title, (SELECT count(*) FROM shared_copies c WHERE c.share_id = s.id)
                     || ' photos, ' || CASE WHEN s.revoked_at IS NULL AND s.expires_at > now() THEN 'on' ELSE 'off' END AS detail,
                     s.created_at FROM shares s""",
    "photos": "SELECT p.id::text, p.title, p.photo_type || ', ' || array_to_string(p.moods, ', ') AS detail, p.created_at FROM photos p",
    "recommendations": """SELECT pp.photo_id || ':' || pp.place_id AS id, pl.name AS title, pl.kind AS detail, p.created_at
                          FROM photo_places pp JOIN places pl ON pl.id = pp.place_id JOIN photos p ON p.id = pp.photo_id WHERE pp.recommended""",
    "products": """SELECT p.id::text, p.title, s.business_name AS detail, p.created_at FROM products p JOIN shops s ON s.user_id = p.shop_id""",
    "orders": """SELECT o.id::text, 'Order ' || o.number || ': ' || o.title AS title,
                     o.status || ', ' || s.business_name || coalesce(', ' || o.refund_error, '') AS detail, o.created_at
                 FROM orders o JOIN shops s ON s.user_id = o.shop_id WHERE o.status <> 'cancelled'""",
    "tasks": "SELECT c.id::text, c.title, c.kind || ', ' || c.status || ', ' || c.area AS detail, c.created_at FROM chores c",
    "reels": "SELECT r.id::text, r.title, r.platform || ', ' || r.url AS detail, r.created_at FROM reels r",
    "cars": """SELECT i.id::text, v.make || ' ' || v.model AS title, array_to_string(i.keywords, ', ') AS detail, i.created_at
               FROM vehicle_issues i JOIN vehicles v ON v.id = i.vehicle_id WHERE i.shared""",
    "eco": """SELECT e.id::text, e.name AS title, e.kind || ', ' || coalesce(nullif(array_to_string(e.states, ' '), ''), 'everywhere') AS detail,
                  NULL::timestamptz AS created_at FROM eco_resources e""",
}
Kind = Literal[tuple(LISTS)]


class Setting(BaseModel):
    value: str = Field(max_length=500)


class EcoEntry(BaseModel):
    kind: Literal["material", "service", "transit"]
    states: list[Annotated[str, Field(pattern="^[A-Z]{2}$")]] = Field(default=[], max_length=51)
    name: Text(120)
    detail: Text(300)
    url: WebLink


def _log(app, action: str, target: str) -> None:
    with app.state.pool.connection() as conn:
        conn.execute("INSERT INTO admin_log (action, target) VALUES (%s, %s)", (action, target[:300]))


@router.get("/list/{kind}")
def search(kind: Kind, request: Request, user: AdminUser, q: str = ""):
    words = "%" + q.strip()[:100].replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
    with request.app.state.pool.connection() as conn:
        rows = conn.execute(
            f"""SELECT *, count(*) OVER () AS total FROM ({LISTS[kind]}) found WHERE title ILIKE %(q)s OR detail ILIKE %(q)s
                ORDER BY created_at DESC NULLS LAST, title LIMIT 100""",
            {"q": words},
        ).fetchall()
    return {"total": rows[0]["total"] if rows else 0, "rows": [{k: v for k, v in r.items() if k != "total"} for r in rows]}


@router.delete("/list/{kind}/{item_id}")
def delete(kind: Kind, item_id: str, request: Request, user: AdminUser):
    app = request.app
    if kind == "albums":
        workspace = _one(app, "SELECT workspace_id FROM shares WHERE slug = %s", item_id)["workspace_id"]
        app.state.stop_share(item_id, workspace)
    elif kind == "recommendations":
        photo, _, place = item_id.partition(":")
        _run(app, "UPDATE photo_places SET recommended = false, background = NULL WHERE photo_id = %s AND place_id = %s", _uuid(photo), place)
    else:
        key = _uuid(item_id)
        if kind == "users":
            _one(app, "SELECT id FROM users WHERE id = %s AND role <> 'admin'", key)
            remove_user(app, key)
        elif kind == "photos":
            app.state.delete_photo(key, _one(app, "SELECT workspace_id FROM photos WHERE id = %s", key)["workspace_id"])
        elif kind == "orders":
            _delete_order(app, key)
        elif kind == "tasks":
            live = "SELECT 1 FROM sol_payments WHERE chore_id = %s AND status IN ('pending', 'submitted')"
            with app.state.pool.connection() as conn:
                if conn.execute(live, (key,)).fetchone():
                    raise HTTPException(409, "A payment for this task is on its way. Wait a few minutes, then try again.")
            _run(app, "DELETE FROM chores WHERE id = %s", key)
        else:
            table = {"products": "products", "reels": "reels", "cars": "vehicle_issues", "eco": "eco_resources"}[kind]
            _run(app, f"DELETE FROM {table} WHERE id = %s", key)
    _log(app, f"deleted from {kind}", item_id)
    return {"ok": True}


@router.delete("/recommendations")
def delete_recommendations(request: Request, user: AdminUser):
    count = _run(request.app, "UPDATE photo_places SET recommended = false, background = NULL WHERE recommended")
    _log(request.app, "deleted all recommendations", f"{count} removed")
    return {"removed": count}


def _uuid(value: str) -> UUID:
    try:
        return UUID(value)
    except ValueError as error:
        raise HTTPException(404, "That entry wasn't found.") from error


def _one(app, query: str, *values) -> dict:
    with app.state.pool.connection() as conn:
        row = conn.execute(query, values).fetchone()
    if not row:
        raise HTTPException(404, "That entry no longer exists.")
    return row


def _run(app, query: str, *values) -> int:
    with app.state.pool.connection() as conn:
        return conn.execute(query, values).rowcount


def _delete_order(app, order_id: UUID) -> None:
    """Only settled orders, so a buyer never loses the record of money they're owed."""
    done = _run(
        app,
        """DELETE FROM orders WHERE id = %s AND (status IN ('refunded', 'cancelled')
           OR (status IN ('delivered', 'received') AND dispute_deadline < now()
               AND NOT EXISTS (SELECT 1 FROM tickets WHERE order_id = orders.id AND status = 'open')))""",
        order_id,
    )
    if not done:
        raise HTTPException(409, "This order is still open. Refund it first, or wait until its refund window closes.")


# --- refund requests and refunds -------------------------------------------------------------


@router.get("/tickets")
def tickets(request: Request, user: AdminUser):
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            """SELECT t.id, t.reason, t.status, t.reply, t.decided_by, t.created_at, o.number, o.title, o.status AS order_status,
                   o.price_cents + o.shipping_cents AS cents, s.business_name AS shop, s.email AS shop_email
               FROM tickets t JOIN orders o ON o.id = t.order_id JOIN shops s ON s.user_id = o.shop_id
               ORDER BY t.status = 'open' DESC, t.created_at DESC LIMIT 100"""
        ).fetchall()


@router.post("/tickets/{ticket_id}")
def decide(ticket_id: UUID, body: shop.Decision, request: Request, user: AdminUser):
    shop.decide(request.app, ticket_id, body, "admin")
    _log(request.app, "approved refund" if body.approve else "declined refund", str(ticket_id))
    return tickets(request, user)


@router.post("/orders/{order_id}/refund")
def refund(order_id: UUID, request: Request, user: AdminUser):
    _one(request.app, "SELECT id FROM orders WHERE id = %s", order_id)
    shop.start_refund(request.app, order_id, "Refunded by the admin")
    _log(request.app, "refunded order", str(order_id))
    return {"ok": True}


# --- settings ------------------------------------------------------------------------------------


@router.get("/settings")
def settings(request: Request, user: AdminUser):
    app = request.app
    with app.state.pool.connection() as conn:
        saved = {r["key"]: r["updated_at"] for r in conn.execute("SELECT key, updated_at FROM site_settings")}
        jobs = conn.execute("SELECT name, ran_at, ok, result FROM job_runs WHERE name <> 'starter eco list' ORDER BY name").fetchall()
        history = conn.execute("SELECT action, target, created_at FROM admin_log ORDER BY id DESC LIMIT 20").fetchall()
    return {
        "settings": [
            {
                "key": key, "label": s["label"], "help": s["help"], "secret": s.get("secret", False), "choices": s.get("choices", []),
                "saved": key in saved, "value": "" if s.get("secret") else site_setting(app, key),
            }
            for key, s in SITE_SETTINGS.items()
        ],
        "can_save": app.state.settings.secret_key_fixed, "email_ready": mail_ready(app), "jobs": jobs, "log": history,
    }


@router.put("/settings/{key}")
def save_setting(key: Literal[tuple(SITE_SETTINGS)], body: Setting, request: Request, user: AdminUser):
    app, value = request.app, body.value.strip()
    if value:
        _check_setting(app, key, value)
        with app.state.pool.connection() as conn:
            conn.execute(
                """INSERT INTO site_settings (key, value) VALUES (%s, %s)
                   ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""",
                (key, app.state.vault.lock(value)),
            )
    else:
        _run(app, "DELETE FROM site_settings WHERE key = %s", key)
    _log(app, "changed setting", key)
    return settings(request, user)


def _check_setting(app, key: str, value: str) -> None:
    if key == "solana_network" and value not in GENESIS:
        raise HTTPException(422, "Choose devnet or mainnet.")
    if key == "confirm_email" and value not in ("on", "off"):
        raise HTTPException(422, "Choose on or off.")
    if key in ("solana_rpc_url", "nft_api_url") and not value.startswith("https://"):
        raise HTTPException(422, "That address has to start with https://.")
    if key == "nft_collection":
        try:
            solana.Pubkey.from_string(value)
        except ValueError as error:
            raise HTTPException(422, "That isn't a Solana collection address.") from error
    if key == "smtp_port" and not value.isdigit():
        raise HTTPException(422, "The port is a number, usually 587.")
    if key in ("solana_network", "solana_rpc_url"):
        network = value if key == "solana_network" else site_setting(app, "solana_network")
        url = value if key == "solana_rpc_url" else site_setting(app, "solana_rpc_url")
        if url:  # a devnet address with mainnet selected would lose real payments
            try:
                genesis = app.state.rpc.call(url, "getGenesisHash", [])
            except solana.SolanaDown as error:
                raise HTTPException(422, "That RPC address didn't answer. Check it, including its key.") from error
            if genesis != GENESIS[network]:
                raise HTTPException(422, f"The RPC address isn't on {network}. Clear or change it first.")


@router.post("/test-email")
def test_email(request: Request, user: AdminUser):
    if not mail_ready(request.app):
        raise HTTPException(409, "Fill in the email server and the sending address first.")
    limit(request.app, "test-email", "admin", 5, timedelta(hours=1), "Wait {minutes} minutes before sending another test.")
    try:
        deliver_mail(request.app, user["email"], "Test from Travel Mood Map", "Email is working.")
    except (OSError, smtplib.SMTPException, ValueError) as error:
        raise HTTPException(502, f"The email server refused it ({type(error).__name__}). Check the server, username and password.") from error
    return {"ok": True}


@router.post("/default-icon")
def default_icon(request: Request, user: AdminUser, image: Annotated[UploadFile, File()]):
    count = pets.replace_default(request.app, read_image(image))
    _log(request.app, "changed the default icon", f"{count} pets rebuilt")
    return {"rebuilt": count}


@router.post("/eco", status_code=201)
def add_eco(body: EcoEntry, request: Request, user: AdminUser):
    _run(
        request.app,
        """INSERT INTO eco_resources (kind, states, name, detail, url) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (kind, name)
           DO UPDATE SET states = EXCLUDED.states, detail = EXCLUDED.detail, url = EXCLUDED.url""",
        body.kind, body.states, body.name, body.detail, body.url,
    )
    return {"ok": True}
