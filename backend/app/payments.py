"""Card payments through a shop's own Stripe or Square account.

Buyers type card details on Stripe's or Square's page, never here. Money goes straight
to the shop. A webhook is only a hint to look: the payment is always read back from the
provider, and its amount and currency are checked, before an order counts as paid.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import time
from dataclasses import dataclass
from uuid import UUID

import httpx

STRIPE = "https://api.stripe.com/v1"
SQUARE_VERSION = "2026-12-16"
CHECKOUT_MINUTES = 31  # Stripe's shortest allowed time is 30


class PaymentError(RuntimeError):
    """The message is safe to show to the shop owner."""


@dataclass
class Checkout:
    ref: str
    url: str


@dataclass
class Payment:
    state: str  # open, paid or closed
    cents: int = 0
    currency: str = ""
    payment_ref: str = ""
    ship_to: str = ""


def _call(client: httpx.Client, method: str, url: str, **kwargs) -> dict:
    try:
        response = client.request(method, url, timeout=25, **kwargs)
        body = response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise PaymentError("The payment company isn't answering right now. Please try again soon.") from error
    if response.status_code in (401, 403):
        raise PaymentError("The payment company refused that key. Check it and its permissions.")
    if response.is_error:
        error = body.get("error") or next(iter(body.get("errors") or []), {})
        code = str(error.get("code") or error.get("type") or response.status_code)
        raise PaymentError(f"The payment company reported a problem: {code}.")
    return body


def _address(*lines) -> str:
    return "\n".join(line.strip() for line in lines if line and line.strip(" ,"))


class Stripe:
    def __init__(self, client: httpx.Client, keys: dict):
        self._client, self._keys = client, keys

    def _request(self, method: str, path: str, data=None, key: str | None = None) -> dict:
        headers = {"Authorization": f"Bearer {self._keys['key']}"} | ({"Idempotency-Key": key} if key else {})
        return _call(self._client, method, STRIPE + path, headers=headers, data=data)

    def verify_keys(self) -> None:
        self._request("GET", "/checkout/sessions?limit=1")

    def checkout(self, order: dict, back: str) -> Checkout:
        def line(index: int, name: str, cents: int) -> dict:
            prefix = f"line_items[{index}]"
            return {
                f"{prefix}[quantity]": "1", f"{prefix}[price_data][currency]": "usd",
                f"{prefix}[price_data][unit_amount]": str(cents), f"{prefix}[price_data][product_data][name]": name,
            }

        data = {
            "mode": "payment", "success_url": f"{back}&order={order['id']}", "cancel_url": back,
            "client_reference_id": str(order["id"]), "expires_at": str(int(time.time()) + CHECKOUT_MINUTES * 60),
            "shipping_address_collection[allowed_countries][0]": "US", "payment_method_types[0]": "card",
        } | line(0, order["title"], order["price_cents"])
        if order["shipping_cents"]:
            data |= line(1, "Shipping", order["shipping_cents"])
        session = self._request("POST", "/checkout/sessions", data, key=str(order["id"]))
        return Checkout(session["id"], session["url"])

    def look_up(self, ref: str) -> Payment:
        session = self._request("GET", f"/checkout/sessions/{ref}")
        if session.get("payment_status") != "paid":
            return Payment("closed" if session.get("status") == "expired" else "open")
        ship = (session.get("collected_information") or {}).get("shipping_details") or session.get("shipping_details") or {}
        a = ship.get("address") or {}
        return Payment(
            "paid", session["amount_total"], session["currency"].upper(), session["payment_intent"],
            _address(ship.get("name"), a.get("line1"), a.get("line2"),
                     f"{a.get('city') or ''}, {a.get('state') or ''} {a.get('postal_code') or ''}"),
        )

    def close(self, ref: str) -> None:
        self._request("POST", f"/checkout/sessions/{ref}/expire")

    def refund(self, payment_ref: str, key: str) -> str:
        intent = self._request("GET", f"/payment_intents/{payment_ref}?expand[]=latest_charge")
        if (intent.get("latest_charge") or {}).get("refunded"):
            return "already refunded"
        refund = self._request("POST", "/refunds", {"payment_intent": payment_ref}, key=key)
        if refund.get("status") in ("failed", "canceled"):
            raise PaymentError("Stripe couldn't complete the refund. Check your Stripe balance.")
        return refund["id"]

    @staticmethod
    def signature_ok(secret: str, body: bytes, headers, url: str) -> bool:
        parts = [part.split("=", 1) for part in headers.get("stripe-signature", "").split(",") if "=" in part]
        sent_at = next((v for k, v in parts if k.strip() == "t"), "")
        if not sent_at.isdigit() or abs(time.time() - int(sent_at)) > 300:
            return False
        expected = hmac.new(secret.encode(), sent_at.encode() + b"." + body, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected.encode(), v.encode()) for k, v in parts if k.strip() == "v1")

    @staticmethod
    def event_ref(event: dict) -> str:
        item = (event.get("data") or {}).get("object") or {}
        return item.get("id") or "" if item.get("object") == "checkout.session" else ""


class Square:
    def __init__(self, client: httpx.Client, keys: dict):
        self._client, self._keys = client, keys
        self._base = "https://connect.squareupsandbox.com" if keys["test"] else "https://connect.squareup.com"

    def _request(self, method: str, path: str, body=None) -> dict:
        headers = {"Authorization": f"Bearer {self._keys['key']}", "Square-Version": SQUARE_VERSION}
        return _call(self._client, method, self._base + path, headers=headers, json=body)

    def verify_keys(self) -> None:
        location = self._request("GET", f"/v2/locations/{self._keys['location_id']}")["location"]
        if location.get("currency") != "USD":
            raise PaymentError("That Square location doesn't use U.S. dollars.")

    def checkout(self, order: dict, back: str) -> Checkout:
        body = {
            "idempotency_key": str(order["id"]),
            "quick_pay": {
                "name": order["title"], "location_id": self._keys["location_id"],
                "price_money": {"amount": order["price_cents"], "currency": "USD"},
            },
            "checkout_options": {"redirect_url": f"{back}&order={order['id']}", "ask_for_shipping_address": True},
        }
        if order["shipping_cents"]:
            body["checkout_options"]["shipping_fee"] = {
                "name": "Shipping", "charge": {"amount": order["shipping_cents"], "currency": "USD"}
            }
        link = self._request("POST", "/v2/online-checkout/payment-links", body)["payment_link"]
        return Checkout(f"{link['id']}:{link['order_id']}", link["url"])

    def look_up(self, ref: str) -> Payment:
        order = self._request("GET", f"/v2/orders/{ref.split(':')[1]}")["order"]
        payment_id = next((t.get("payment_id") or t["id"] for t in order.get("tenders") or []), "")
        if not payment_id:
            return Payment("closed" if order.get("state") == "CANCELED" else "open")
        payment = self._request("GET", f"/v2/payments/{payment_id}")["payment"]
        if payment.get("status") != "COMPLETED":
            return Payment("open")
        ship = next(((f.get("shipment_details") or {}).get("recipient") or {} for f in order.get("fulfillments") or []), {})
        a = ship.get("address") or payment.get("shipping_address") or {}
        name = ship.get("display_name") or f"{a.get('first_name') or ''} {a.get('last_name') or ''}"
        paid = payment["total_money"]
        tip = (payment.get("tip_money") or {}).get("amount", 0)
        return Payment(
            "paid", paid["amount"] - tip, paid["currency"], payment["id"],
            _address(name, a.get("address_line_1"), a.get("address_line_2"),
                     f"{a.get('locality') or ''}, {a.get('administrative_district_level_1') or ''} {a.get('postal_code') or ''}"),
        )

    def close(self, ref: str) -> None:
        self._request("DELETE", f"/v2/online-checkout/payment-links/{ref.split(':')[0]}")

    def refund(self, payment_ref: str, key: str) -> str:
        payment = self._request("GET", f"/v2/payments/{payment_ref}")["payment"]
        left = payment["total_money"]["amount"] - (payment.get("refunded_money") or {}).get("amount", 0)
        if left <= 0:
            return "already refunded"
        money = {"amount": left, "currency": payment["total_money"]["currency"]}
        refund = self._request("POST", "/v2/refunds", {"idempotency_key": key, "payment_id": payment_ref, "amount_money": money})["refund"]
        if refund.get("status") in ("REJECTED", "FAILED"):
            raise PaymentError("Square couldn't complete the refund. Check your Square balance.")
        return refund["id"]

    @staticmethod
    def signature_ok(secret: str, body: bytes, headers, url: str) -> bool:
        expected = base64.b64encode(hmac.new(secret.encode(), url.encode() + body, hashlib.sha256).digest())
        return hmac.compare_digest(expected, headers.get("x-square-hmacsha256-signature", "").encode())

    @staticmethod
    def event_ref(event: dict) -> str:
        item = (event.get("data") or {}).get("object") or {}
        return (item.get("payment") or {}).get("order_id") or ""


PROVIDERS = {"stripe": Stripe, "square": Square}


def refund_key(order_id: UUID) -> str:
    """Repeats within an hour are the same refund. Later retries are safe too, because
    each provider refuses to refund more than was paid."""
    return f"{order_id.hex}-{int(time.time()) // 3600}"


