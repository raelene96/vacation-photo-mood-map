"""Tests for accounts, tasks, shops, reels, lists, pets and the admin.

PostgreSQL is real. Stripe, Square, Solana, Shippo and the social platforms are small
fakes that answer in the shape their documentation describes.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import json
import re
import time
from urllib.parse import parse_qs

import httpx
import numpy as np
import psycopg
import pytest
import trimesh
from argon2 import PasswordHasher
from fastapi.testclient import TestClient
from PIL import Image
from solders.keypair import Keypair
from solders.transaction import Transaction
from test_api import DATABASE, RED, FakeBasePic, FakeVision, FakeWikidata, jpeg, make_app, new_album, share, upload

from app import jobs, pets, security, shop, social, solana, web

PASSWORD = "correct horse battery"
SHOP = {
    "business_name": "Clay & Co", "address": "1 Main St, Tehachapi, CA", "social_url": "instagram.com/clay",
    "owner_name": "Sam Potter", "email": "shop@example.com", "phone": "+1 661 555 0100",
}


class Outside:
    """Every other service the API talks to."""

    def __init__(self):
        self.sessions, self.square, self.refunds, self.refuse_refund = {}, {}, [], False
        self.balance, self.height, self.chain, self.nfts, self.solana_down = 2 * 10**9, 100, {}, [], False
        self.tracking, self.pages, self.asked = "TRANSIT", {}, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        self.asked.append((request.method, str(request.url)))
        if host == "api.stripe.com":
            return self.stripe(request, path.removeprefix("/v1"))
        if host == "connect.squareupsandbox.com":
            return self.squareup(request, path)
        if "solana" in host or host == "das.test":
            return self.rpc(json.loads(request.read()))
        if host == "api.goshippo.com":
            return httpx.Response(200, json={"tracking_status": {"status": self.tracking}})
        if host in ("cdn.helius-rpc.com", "i.ytimg.com"):
            return httpx.Response(200, content=jpeg(RED))
        return self.pages.get(str(request.url), httpx.Response(404))

    def stripe(self, request, path):
        if request.headers["authorization"] != "Bearer sk_test_goodkey123":
            return httpx.Response(401, json={"error": {"type": "invalid_request_error"}})
        form = {k: v[0] for k, v in parse_qs(request.read().decode()).items()}
        if path == "/checkout/sessions" and request.method == "POST":
            ref = f"cs_{len(self.sessions)}"
            total = sum(int(v) for k, v in form.items() if k.endswith("[unit_amount]"))
            self.sessions[ref] = {
                "id": ref, "object": "checkout.session", "url": f"https://checkout.stripe.com/{ref}", "status": "open", "payment_status": "unpaid",
                "amount_total": total, "currency": "usd", "payment_intent": f"pi_{ref}", "form": form,
                "collected_information": {"shipping_details": {"name": "Ann Buyer", "address": {
                    "line1": "9 Elm St", "city": "Reno", "state": "NV", "postal_code": "89501"}}},
            }
            return httpx.Response(200, json=self.sessions[ref])
        if path == "/checkout/sessions":
            return httpx.Response(200, json={"data": []})
        if path.endswith("/expire"):
            self.sessions[path.split("/")[3]]["status"] = "expired"
            return httpx.Response(200, json={})
        if path.startswith("/checkout/sessions/"):
            return httpx.Response(200, json=self.sessions[path.split("/")[3]])
        if path.startswith("/payment_intents/"):
            return httpx.Response(200, json={"latest_charge": {"refunded": path.split("/")[2] in self.refunds}})
        if self.refuse_refund:
            return httpx.Response(400, json={"error": {"code": "balance_insufficient"}})
        self.refunds.append(form["payment_intent"])
        return httpx.Response(200, json={"id": "re_1", "status": "succeeded"})

    def squareup(self, request, path):
        body = json.loads(request.read() or b"{}")
        if path.startswith("/v2/locations/"):
            return httpx.Response(200, json={"location": {"currency": "USD"}})
        if path == "/v2/online-checkout/payment-links":
            fee = body["checkout_options"].get("shipping_fee", {"charge": {"amount": 0}})["charge"]["amount"]
            self.square = {"total": body["quick_pay"]["price_money"]["amount"] + fee, "paid": False, "refunded": 0}
            return httpx.Response(200, json={"payment_link": {"id": "LINK", "order_id": "ORDER", "url": "https://square.link/x"}})
        if path == "/v2/orders/ORDER":
            tenders = [{"id": "PAY", "payment_id": "PAY"}] if self.square["paid"] else []
            return httpx.Response(200, json={"order": {"state": "OPEN", "tenders": tenders, "fulfillments": [
                {"shipment_details": {"recipient": {"display_name": "Bo", "address": {"address_line_1": "2 Oak", "locality": "Reno"}}}}]}})
        if path == "/v2/payments/PAY":
            return httpx.Response(200, json={"payment": {"id": "PAY", "status": "COMPLETED", "total_money": {"amount": self.square["total"], "currency": "USD"},
                                                         "refunded_money": {"amount": self.square["refunded"]}}})
        assert path == "/v2/refunds" and len(body["idempotency_key"]) <= 45
        self.square["refunded"] = body["amount_money"]["amount"]
        return httpx.Response(200, json={"refund": {"id": "RF", "status": "PENDING"}})

    def rpc(self, body):
        if self.solana_down:
            return httpx.Response(503)
        method, params = body["method"], body["params"]
        result = {
            "getBalance": lambda: {"value": self.balance},
            "getLatestBlockhash": lambda: {"value": {"blockhash": "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG", "lastValidBlockHeight": self.height + 150}},
            "getBlockHeight": lambda: self.height,
            "getSignaturesForAddress": lambda: [{"signature": s} for s, t in self.chain.items() if params[0] in str(t)],
            "getTransaction": lambda: self.chain.get(params[0]),
            "getGenesisHash": lambda: "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG",
            "searchAssets": lambda: {"items": self.nfts},
        }[method]()
        return httpx.Response(200, json={"result": result})

    def land(self, wallet, payment, lamports=None, err=None, payee=None):
        """Sign the prepared transfer as the wallet would, and put it on the fake chain."""
        tx = Transaction.from_bytes(base64.b64decode(payment["transaction"]))
        signed = Transaction([wallet], tx.message, tx.message.recent_blockhash)
        keys = [str(k) for k in tx.message.account_keys]
        self.chain[str(signed.signatures[0])] = {
            "slot": 7, "meta": {"err": err, "fee": 5000},
            "transaction": {"message": {
                "accountKeys": [{"pubkey": k, "signer": i == 0} for i, k in enumerate(keys)],
                "instructions": [{"program": "system", "parsed": {"type": "transfer", "info": {
                    "source": payment["payer"], "destination": payee or payment["payee"], "lamports": lamports or payment["lamports"]}}}, {"parsed": "memo"}],
            }},
        }
        return str(signed.signatures[0])


@pytest.fixture
def outside():
    return Outside()


@pytest.fixture
def app(tmp_path, outside):
    return make_app(tmp_path, FakeBasePic(), FakeVision(), FakeWikidata(), outside)


@pytest.fixture
def visit(app):
    """visit() opens another browser, with its own cookies."""
    opened = []

    def open_browser():
        browser = TestClient(app, raise_server_exceptions=False)
        if opened:
            browser.portal = opened[0].portal
        else:
            browser.__enter__()
        opened.append(browser)
        return browser

    yield open_browser
    opened[0].__exit__(None, None, None)


def sql(query, *values):
    with psycopg.connect(DATABASE) as conn:
        cursor = conn.execute(query, values)  # so a literal % is written %%
        return cursor.fetchall() if cursor.description else None


def join(browser, role="regular", email=None, headers=None, **extra):
    body = {"role": role, "email": email or f"{role}@example.com", "password": PASSWORD, "accept_terms": True} | extra
    if role == "craft":
        body["shop"] = SHOP
    response = browser.post("/api/register", json=body, headers=headers or {})
    assert response.status_code == 201, response.text
    return response.json()


def join_wallet(browser, wallet=None, name="MetaMask", terms=True):
    wallet = wallet or Keypair()
    start = browser.post("/api/wallet/start", json={"wallet": str(wallet.pubkey())}).json()
    signature = base64.b64encode(bytes(wallet.sign_message(start["message"].encode()))).decode()
    body = {"nonce": start["nonce"], "signature": signature, "wallet_name": name, "accept_terms": terms}
    return wallet, browser.post("/api/wallet/finish", json=body)


def make_admin(browser):
    from app.accounts import make_user, set_password

    with browser.app.state.pool.connection() as conn:
        admin = make_user(conn, "admin", email="admin@example.com", password_hash="pending")
        set_password(conn, admin["id"], PASSWORD)
    assert browser.post("/api/login", json={"email": "admin@example.com", "password": PASSWORD}).status_code == 200


# --- accounts and security ---------------------------------------------------------------------


def test_sign_up_stores_only_hashes_and_the_session_is_checked_each_time(visit):
    browser = visit()
    me = join(browser, email="Person@Example.com")
    assert me["role"] == "regular" and "password" not in str(me)
    stored = sql("SELECT password_hash FROM users")[0][0]
    assert stored.startswith("$argon2id$") and PASSWORD not in stored
    cookie = browser.cookies["moodmap_session"]
    assert sql("SELECT token_hash FROM sessions")[0][0] == hashlib.sha256(cookie.encode()).hexdigest()
    assert browser.get("/api/life").status_code == 200
    sql("DELETE FROM sessions")
    assert browser.get("/api/life").status_code == 401  # a cookie alone is worth nothing
    assert browser.post("/api/login", json={"email": "person@example.com", "password": "wrong wrong wrong"}).status_code == 401
    assert browser.post("/api/login", json={"email": "person@example.com", "password": PASSWORD}).status_code == 200
    browser.post("/api/logout")
    assert browser.get("/api/life").status_code == 401 and sql("SELECT count(*) FROM sessions") == [(0,)]


def test_cookie_flags_and_browser_rules(tmp_path, outside):
    app = make_app(tmp_path, FakeBasePic(), FakeVision(), FakeWikidata(), outside, app_url="https://travelmoodmap.com", behind_cloudflare=True)
    with TestClient(app, base_url="https://travelmoodmap.com") as browser:
        made = browser.post("/api/register", json={"role": "regular", "email": "a@example.com", "password": PASSWORD, "accept_terms": True})
        flags = made.headers["set-cookie"].lower()
        assert all(flag in flags for flag in ("httponly", "secure", "samesite=strict"))
        assert "max-age=" in made.headers["strict-transport-security"] and made.headers["x-frame-options"] == "DENY"
        assert browser.get("/docs").status_code == 404
        assert browser.post("/api/logout", headers={"Origin": "https://evil.example"}).status_code == 403
        assert browser.post("/api/logout", headers={"Origin": "https://travelmoodmap.com"}).status_code == 200


def test_bad_sign_ups_are_refused(visit):
    browser = visit()
    good = {"role": "regular", "email": "a@example.com", "password": PASSWORD, "accept_terms": True}
    for change in ({"email": "not-an-email"}, {"password": "short"}, {"accept_terms": False}, {"role": "admin"}, {"role": "nft"}, {"role": "craft"}):
        assert browser.post("/api/register", json=good | change).status_code == 422, change
    join(browser, email="a@example.com")
    assert visit().post("/api/register", json=good | {"email": "A@EXAMPLE.com"}).status_code == 409


def test_missing_shop_details_are_refused(visit):
    browser = visit()
    for field in SHOP:
        body = {"role": "craft", "email": "c@example.com", "password": PASSWORD, "accept_terms": True, "shop": {k: v for k, v in SHOP.items() if k != field}}
        assert browser.post("/api/register", json=body).status_code == 422, field


def test_password_guessing_is_slowed(visit):
    browser = visit()
    join(browser)
    tries = [browser.post("/api/login", json={"email": "regular@example.com", "password": f"wrong {i}"}).status_code for i in range(9)]
    assert tries == [401] * 8 + [429]
    assert browser.post("/api/login", json={"email": "regular@example.com", "password": PASSWORD}).status_code == 429


def test_old_hashes_are_upgraded_at_sign_in_and_reported(visit):
    browser = visit()
    join(browser)
    sql("UPDATE users SET password_hash = %s", PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1).hash(PASSWORD))
    assert jobs.check_password_hashes(browser.app).startswith("1 of 1")
    assert browser.post("/api/login", json={"email": "regular@example.com", "password": PASSWORD}).status_code == 200
    assert jobs.check_password_hashes(browser.app).startswith("0 of 1")


def test_sql_in_every_text_field_is_just_text(visit):
    browser, attack = visit(), "x'); DROP TABLE users; --"
    join(browser)
    assert browser.post("/api/login", json={"email": attack, "password": attack}).status_code == 401
    assert browser.post("/api/life/todos", json={"title": attack}).json()["todos"][-1]["title"] == attack
    assert browser.post("/api/life/car-search", json={"make": attack, "model": attack, "words": attack}).json()["solved"] == []
    assert browser.get("/api/eco", params={"state": attack}).status_code == 200
    assert browser.get(f"/api/shared/{attack}").status_code == 404
    assert sql("SELECT count(*) FROM users") == [(1,)]


def test_photos_follow_someone_into_their_account(visit):
    browser = visit()
    auth = new_album(browser)
    upload(browser, auth, jpeg())
    join(browser, headers=auth)
    assert len(browser.get("/api/photos").json()) == 1
    assert visit().get("/api/photos", headers=auth).status_code == 401  # the old key stops working
    other = visit()
    later = new_album(other)
    upload(other, later, jpeg())
    other.post("/api/login", json={"email": "regular@example.com", "password": PASSWORD}, headers=later)
    assert len(other.get("/api/photos").json()) == 2


def test_changing_the_password_signs_other_devices_out(visit):
    one, two = visit(), visit()
    join(one)
    two.post("/api/login", json={"email": "regular@example.com", "password": PASSWORD})
    assert one.put("/api/me/password", json={"current": "nope", "new": "a brand new one"}).status_code == 403
    assert one.put("/api/me/password", json={"current": PASSWORD, "new": "a brand new one"}).status_code == 200
    assert one.get("/api/life").status_code == 200 and two.get("/api/life").status_code == 401


def test_password_reset_link_works_once(visit, monkeypatch):
    browser, sent = visit(), []
    join(browser)
    assert browser.post("/api/password/forgot", json={"email": "regular@example.com"}).status_code == 503
    vault = browser.app.state.vault
    for key, value in {"smtp_host": "mail.test", "mail_from": "hi@example.com"}.items():
        sql("INSERT INTO site_settings (key, value) VALUES (%s, %s)", key, vault.lock(value))
    monkeypatch.setattr("app.accounts.send_mail", lambda app, to, subject, body: sent.append(body))
    known = browser.post("/api/password/forgot", json={"email": "regular@example.com"})
    unknown = browser.post("/api/password/forgot", json={"email": "nobody@example.com"})
    assert known.json() == unknown.json() and len(sent) == 1
    token = re.search(r"#reset=(\S+)", sent[0])[1]
    assert token not in str(sql("SELECT * FROM email_tokens"))
    assert browser.post("/api/password/reset", json={"token": token, "password": "another long one"}).status_code == 200
    assert browser.post("/api/password/reset", json={"token": token, "password": "another long one"}).status_code == 410
    assert browser.post("/api/login", json={"email": "regular@example.com", "password": "another long one"}).status_code == 200


def test_email_confirmation_is_off_until_the_admin_turns_it_on(visit, monkeypatch):
    sent = []
    monkeypatch.setattr("app.accounts.send_mail", lambda app, to, subject, body: sent.append(body))
    browser = visit()
    vault = browser.app.state.vault
    for key, value in {"smtp_host": "mail.test", "mail_from": "hi@example.com"}.items():
        sql("INSERT INTO site_settings (key, value) VALUES (%s, %s)", key, vault.lock(value))
    join(browser)
    assert not sent and not browser.get("/api/session").json()["confirm_email"]
    assert browser.post("/api/email/resend").status_code == 409

    boss = visit()
    make_admin(boss)
    assert boss.put("/api/admin/settings/confirm_email", json={"value": "maybe"}).status_code == 422
    assert boss.put("/api/admin/settings/confirm_email", json={"value": "on"}).status_code == 200
    late = visit()
    join(late, email="late@example.com")
    token = re.search(r"#verify=(\S+)", sent[0])[1]
    assert late.get("/api/session").json()["confirm_email"] and browser.post("/api/email/resend").status_code == 200
    assert late.post("/api/email/verify", json={"token": token}).status_code == 200
    assert late.get("/api/session").json()["user"]["email_verified"]


def test_five_links_an_hour_for_each_person_even_after_deleting(visit):
    browser = visit()
    auth = new_album(browser)
    join(browser, headers=auth)
    photo = upload(browser, auth, jpeg()).json()["id"]
    slugs = [share(browser, auth, [photo]).json()["slug"] for _ in range(4)]
    assert browser.delete(f"/api/shares/{slugs[0]}", headers=auth).status_code == 200
    assert share(browser, {}, [photo]).status_code == 201
    refused = share(browser, {}, [photo])
    assert refused.status_code == 429 and "5 links an hour" in refused.json()["detail"]
    assert len(browser.get("/api/shares").json()) == 4

    other = visit()  # same network, different person
    other_auth = new_album(other)
    other_photo = upload(other, other_auth, jpeg()).json()["id"]
    assert [share(other, other_auth, [other_photo]).status_code for _ in range(6)] == [201] * 5 + [429]


def test_accounts_only_reach_their_own_role(visit):
    browser = visit()
    join(browser)
    for path in ("/api/chores", "/api/shop", "/api/socials", "/api/admin/settings", "/api/admin/list/users"):
        assert browser.get(path).status_code == 403, path
        assert visit().get(path).status_code == 401, path


# --- wallets, tasks and SOL ------------------------------------------------------------------------


def test_wallet_sign_in_needs_a_fresh_real_signature(visit):
    browser = visit()
    wallet, made = join_wallet(browser)
    assert made.status_code == 200 and made.json()["role"] == "nft"
    start = browser.post("/api/wallet/start", json={"wallet": str(wallet.pubkey())}).json()
    forged = base64.b64encode(bytes(Keypair().sign_message(start["message"].encode()))).decode()
    body = {"nonce": start["nonce"], "signature": forged, "wallet_name": "MetaMask", "accept_terms": True}
    assert visit().post("/api/wallet/finish", json=body).status_code == 401
    real = base64.b64encode(bytes(wallet.sign_message(start["message"].encode()))).decode()
    assert visit().post("/api/wallet/finish", json=body | {"signature": real}).status_code == 401  # the code is used up
    assert join_wallet(visit(), wallet)[1].json()["id"] == made.json()["id"]
    assert join_wallet(visit(), terms=False)[1].status_code == 409


def test_other_wallets_need_an_nft_and_can_use_it_as_an_icon(visit, outside):
    browser = visit()
    vault = browser.app.state.vault
    assert join_wallet(browser, name="Phantom")[1].status_code == 503
    sql("INSERT INTO site_settings (key, value) VALUES ('nft_api_url', %s)", vault.lock("https://das.test"))
    assert join_wallet(browser, name="Phantom")[1].status_code == 403
    outside.nfts = [
        {"id": "good", "content": {"metadata": {"name": "Ape"}, "files": [{"cdn_uri": "https://cdn.helius-rpc.com/cdn-cgi/image//x"}]}},
        {"id": "bad", "content": {"files": [{"cdn_uri": "http://169.254.169.254/secret"}]}},
    ]
    me = join_wallet(browser, name="Phantom")[1].json()
    assert me["icon"] is None and me["pet"]["body"] == "round"
    assert [n["image"] != "" for n in browser.get("/api/me/nfts").json()] == [True, False]
    assert browser.put("/api/me/icon/nft", json={"asset_id": "bad"}).status_code == 422
    changed = browser.put("/api/me/icon/nft", json={"asset_id": "good"}).json()
    assert changed["icon_source"] == "nft" and changed["pet"]["body"] == "limbed" and changed["pet"]["version"] != me["pet"]["version"]
    assert not any("169.254" in url for _, url in outside.asked)


def test_jupiter_accounts_start_with_the_jupiter_icon(visit):
    browser = visit()
    me = join_wallet(browser, name="Jupiter")[1].json()
    assert me["icon_source"] == "jupiter" and browser.get(me["icon"]).headers["content-type"] == "image/jpeg"
    changed = browser.post("/api/me/icon", files={"image": ("i.jpg", jpeg(RED), "image/jpeg")}).json()
    assert changed["icon_source"] == "upload" and changed["icon"] != me["icon"]
    assert sql("SELECT octet_length(i.data) > 0 FROM users u JOIN images i ON i.id = u.icon_id") == [(True,)]


@pytest.fixture
def task(visit):
    """A task with an accepted bid, ready to pay."""
    poster, helper = visit(), visit()
    payer, worker = join_wallet(poster)[0], join_wallet(helper)[0]
    chore = poster.post("/api/chores", json={"kind": "water", "title": "Water beds", "area": "Tehachapi", "private_notes": "Gate 4411"}).json()
    for lamports in (0, 2_400_000, 3_000_000, 1_002_500_000):
        assert helper.put(f"/api/chores/{chore['id']}/bid", json={"lamports": lamports}).status_code == 422
    assert poster.put(f"/api/chores/{chore['id']}/bid", json={"lamports": 2_500_000}).status_code == 422
    seen = helper.put(f"/api/chores/{chore['id']}/bid", json={"lamports": 5_000_000, "message": "Tomorrow"}).json()
    assert seen["private_notes"] is None and "4411" not in str(seen)
    assert poster.post(f"/api/chores/{chore['id']}/pay").status_code == 409
    assert helper.post(f"/api/chores/{chore['id']}/accept/{seen['bids'][0]['id']}").status_code == 403
    assert poster.post(f"/api/chores/{chore['id']}/accept/{seen['bids'][0]['id']}").json()["status"] == "assigned"
    assert helper.get("/api/chores").json()[0]["private_notes"] == "Gate 4411"
    assert helper.post(f"/api/chores/{chore['id']}/done").json()["status"] == "done"
    return poster, helper, payer, worker, chore["id"]


def test_paying_a_task_is_confirmed_from_the_chain(task, outside):
    poster, helper, payer, worker, chore = task
    assert helper.post(f"/api/chores/{chore}/pay").status_code == 403
    payment = poster.post(f"/api/chores/{chore}/pay").json()
    assert (payment["payer"], payment["payee"], payment["lamports"]) == (str(payer.pubkey()), str(worker.pubkey()), 5_000_000)
    assert poster.post(f"/api/chores/{chore}/pay").status_code == 409  # not while one is on its way
    signature = outside.land(payer, payment)
    done = poster.post(f"/api/sol-payments/{payment['id']}/sent", json={"signature": signature}).json()
    assert done["status"] == "confirmed" and "cluster=devnet" in done["explorer"]
    assert poster.get("/api/chores").json()[0]["status"] == "paid"
    assert poster.post(f"/api/chores/{chore}/pay").status_code == 409
    assert [r[0] for r in sql("SELECT event FROM payment_log ORDER BY id")] == ["created", "submitted", "confirmed"]
    assert helper.get("/api/sol-payments").json()[0]["sent"] is False


def test_a_closed_browser_still_ends_in_a_confirmed_payment(task, outside):
    poster, _, payer, _, chore = task
    outside.land(payer, poster.post(f"/api/chores/{chore}/pay").json())  # the browser never reports it
    solana.settle_open(poster.app)
    assert poster.get("/api/chores").json()[0]["payment"]["status"] == "confirmed"


@pytest.mark.parametrize("wrong", [{"lamports": 1}, {"payee": "11111111111111111111111111111111"}, {"err": {"x": 1}}])
def test_the_wrong_transfer_never_counts(task, outside, wrong):
    poster, _, payer, _, chore = task
    payment = poster.post(f"/api/chores/{chore}/pay").json()
    result = poster.post(f"/api/sol-payments/{payment['id']}/sent", json={"signature": outside.land(payer, payment, **wrong)}).json()
    assert result["status"] == "failed" and result["error"]
    assert poster.get("/api/chores").json()[0]["status"] == "done"


def test_payment_problems_have_clear_messages_and_can_be_retried(task, outside):
    poster, _, payer, _, chore = task
    outside.balance = 5_000_000
    refused = poster.post(f"/api/chores/{chore}/pay")
    assert refused.status_code == 402 and "enough SOL" in refused.json()["detail"]
    outside.balance, outside.solana_down = 10**9, True
    assert poster.post(f"/api/chores/{chore}/pay").status_code == 503
    outside.solana_down = False

    cancelled = poster.post(f"/api/chores/{chore}/pay").json()
    assert "cancelled" in poster.post(f"/api/sol-payments/{cancelled['id']}/failed", json={"code": "rejected"}).json()["error"]
    late = poster.post(f"/api/chores/{chore}/pay").json()
    outside.height += 200
    assert poster.get(f"/api/sol-payments/{late['id']}").json()["status"] == "expired"
    # The wallet says it failed, but the transfer did land: a second payment is refused.
    odd = poster.post(f"/api/chores/{chore}/pay").json()
    poster.post(f"/api/sol-payments/{odd['id']}/failed", json={"code": "wallet_error"})
    outside.land(payer, odd)
    assert "already paid" in poster.post(f"/api/chores/{chore}/pay").json()["detail"]


# --- shops -----------------------------------------------------------------------------------------------


@pytest.fixture
def store(visit):
    owner = visit()
    slug = join(owner, "craft", "owner@example.com")["shop_slug"]
    assert owner.put("/api/shop/payments", json={"provider": "stripe", "key": "sk_test_wrongkey999"}).status_code == 422
    saved = owner.put("/api/shop/payments", json={"provider": "stripe", "key": "sk_test_goodkey123", "webhook_secret": "whsec_x"})
    assert saved.json()["payments"]["key_ending"] == "y123" and "goodkey" not in saved.text and saved.json()["payments"]["test_mode"]
    assert "goodkey" not in str(sql("SELECT * FROM user_secrets"))
    product = owner.post("/api/shop/products", files={"image": ("p.jpg", jpeg(), "image/jpeg")},
                         data={"title": "Mug", "price_cents": 2500, "shipping_cents": 500, "stock": 1}).json()
    return owner, slug, product["id"]


def bought(outside, buyer, product):
    order = buyer.post(f"/api/products/{product}/buy")
    assert order.status_code == 201, order.text
    list(outside.sessions.values())[-1].update(payment_status="paid", status="complete")
    order = order.json()["order_id"]
    return order, buyer.post(f"/api/purchases/{order}/check").json()["status"]


def test_buying_shipping_and_the_sold_page(visit, store, outside):
    owner, slug, product = store
    buyer, stranger = visit(), visit()
    assert stranger.post(f"/api/products/{product}/buy").status_code == 401
    assert owner.post(f"/api/products/{product}/buy").status_code == 422
    join(buyer)
    page = buyer.get(f"/api/shops/{slug}").json()
    assert page["phone"] == SHOP["phone"] and page["can_buy"] and page["social_url"] == "https://instagram.com/clay"
    order = buyer.post(f"/api/products/{product}/buy").json()["order_id"]
    assert buyer.post(f"/api/purchases/{order}/check").json()["status"] == "pending"  # returning isn't proof of payment
    assert buyer.get("/api/purchases").json() == []
    outside.sessions["cs_0"].update(payment_status="paid", status="complete")
    assert outside.sessions["cs_0"]["amount_total"] == 3000
    assert buyer.post(f"/api/purchases/{order}/check").json()["status"] == "paid"
    assert buyer.post(f"/api/purchases/{order}/check").json()["status"] == "paid"
    assert buyer.get(f"/api/shops/{slug}").json()["products"][0]["stock"] == 0

    invoice = owner.get("/api/shop/orders").json()[0]
    assert "9 Elm St" in invoice["ship_to"] and invoice["status"] == "paid"
    assert "9 Elm" not in str(sql("SELECT ship_to FROM orders"))
    assert buyer.post(f"/api/shop/orders/{order}/ship", data={"carrier": "usps", "tracking_number": "940011"}).status_code == 403
    assert owner.post(f"/api/shop/orders/{order}/ship", data={"carrier": "usps", "tracking_number": "12"}).status_code == 422
    shipped = owner.post(f"/api/shop/orders/{order}/ship", data={"carrier": "usps", "tracking_number": "9400 1111 2222 3333"}).json()[0]
    assert shipped["status"] == "shipped" and shipped["tracking_url"].endswith("9400111122223333")

    seen = {name: b.get(f"/api/shops/{slug}/sold") for name, b in {"owner": owner, "buyer": buyer, "stranger": stranger}.items()}
    assert seen["owner"].json()["items"][0]["details"]["price_cents"] == seen["buyer"].json()["items"][0]["details"]["price_cents"] == 2500
    assert seen["stranger"].json()["items"] == [{"title": "Mug", "image": invoice["image"], "details": None}]
    assert "2500" not in seen["stranger"].text and "Elm" not in seen["stranger"].text


def test_refund_requests_close_five_days_after_delivery(visit, store, outside):
    owner, _, product = store
    buyer = visit()
    join(buyer)
    order, _ = bought(outside, buyer, product)
    owner.post(f"/api/shop/orders/{order}/ship", data={"carrier": "ups", "tracking_number": "1Z99999999"})
    sql("INSERT INTO site_settings (key, value) VALUES ('shippo_key', %s)", owner.app.state.vault.lock("k"))
    shop.track_parcels(owner.app)
    assert buyer.get("/api/purchases").json()[0]["tracking_status"] == "TRANSIT"
    outside.tracking = "DELIVERED"
    shop.track_parcels(owner.app)
    days = sql("SELECT status, extract(day FROM dispute_deadline - delivered_at) FROM orders")[0]
    assert days == ("delivered", 5)
    sql("UPDATE orders SET dispute_deadline = now() - interval '1 minute'")
    assert buyer.post(f"/api/purchases/{order}/ticket", json={"reason": "Broken mug"}).status_code == 409
    sql("UPDATE orders SET dispute_deadline = now() + interval '1 day'")
    asked = buyer.post(f"/api/purchases/{order}/ticket", json={"reason": "Broken mug"}).json()[0]
    ticket = asked["tickets"][0]["id"]
    assert buyer.post(f"/api/purchases/{order}/ticket", json={"reason": "Broken mug"}).status_code == 409
    admin = visit()
    make_admin(admin)
    assert admin.get("/api/admin/tickets").json()[0]["reason"] == "Broken mug"
    assert owner.delete("/api/shop/payments").status_code == 409  # the keys are needed for the refund
    assert owner.post(f"/api/shop/tickets/{ticket}", json={"approve": False, "reply": "It was fine"}).status_code == 200
    assert buyer.get("/api/purchases").json()[0]["tickets"][0]["reply"] == "It was fine"
    assert admin.post(f"/api/admin/tickets/{ticket}", json={"approve": True}).status_code == 200  # the admin has the last word
    assert buyer.get("/api/purchases").json()[0]["status"] == "refunded" and outside.refunds == ["pi_cs_0"]


def test_unshipped_orders_are_refunded_after_seven_days_and_retried(visit, store, outside):
    owner, _, product = store
    buyer = visit()
    join(buyer)
    order, _ = bought(outside, buyer, product)
    assert sql("SELECT extract(day FROM ship_by - paid_at) FROM orders") == [(7,)]
    shop.refund_overdue(owner.app)
    assert outside.refunds == []
    sql("UPDATE orders SET ship_by = now() - interval '1 minute'")
    outside.refuse_refund = True
    shop.refund_overdue(owner.app)
    stuck = owner.get("/api/shop/orders").json()[0]
    assert stuck["status"] == "refunding" and "balance_insufficient" in stuck["refund_error"]
    assert owner.post(f"/api/shop/orders/{order}/ship", data={"carrier": "ups", "tracking_number": "1Z99999999"}).status_code == 409
    outside.refuse_refund = False
    shop.refund_overdue(owner.app)
    shop.refund_overdue(owner.app)
    assert outside.refunds == ["pi_cs_0"] and buyer.get("/api/purchases").json()[0]["status"] == "refunded"
    assert sql("SELECT stock FROM products") == [(1,)]


def test_the_last_item_cannot_be_sold_twice(visit, store, outside):
    owner, _, product = store
    one, two = visit(), visit()
    join(one, email="one@example.com")
    join(two, email="two@example.com")
    first = one.post(f"/api/products/{product}/buy").json()["order_id"]
    assert two.post(f"/api/products/{product}/buy").status_code == 409
    sql("UPDATE orders SET created_at = now() - interval '40 minutes'")  # the hold ran out, but checkout is still open
    second, state = bought(outside, two, product)
    assert state == "paid"
    outside.sessions["cs_0"].update(payment_status="paid")
    assert one.post(f"/api/purchases/{first}/check").json()["status"] == "refunding"
    assert outside.refunds == ["pi_cs_0"] and one.get("/api/purchases").json()[0]["status"] == "refunded"


def test_abandoned_and_underpaid_checkouts(visit, store, outside):
    owner, _, product = store
    buyer = visit()
    join(buyer)
    buyer.post(f"/api/products/{product}/buy")
    sql("UPDATE orders SET created_at = now() - interval '40 minutes'")
    shop.settle_pending(owner.app)
    assert sql("SELECT status FROM orders") == [("cancelled",)] and outside.sessions["cs_0"]["status"] == "expired"
    order = buyer.post(f"/api/products/{product}/buy").json()["order_id"]
    outside.sessions["cs_1"].update(payment_status="paid", amount_total=1)
    assert buyer.post(f"/api/purchases/{order}/check").json()["status"] == "refunding"


def test_webhooks_must_be_signed(visit, store, outside):
    owner, _, product = store
    buyer = visit()
    join(buyer)
    buyer.post(f"/api/products/{product}/buy")
    outside.sessions["cs_0"].update(payment_status="paid")
    url = owner.get("/api/shop").json()["payments"]["webhook_urls"]["stripe"].split("localhost:8000")[1]
    body = json.dumps({"data": {"object": {"object": "checkout.session", "id": "cs_0"}}}).encode()
    sign = lambda at, key=b"whsec_x": f"t={at},v1=" + hmac.new(key, f"{at}.".encode() + body, hashlib.sha256).hexdigest()  # noqa: E731
    now = int(time.time())
    for bad in ("", sign(now, b"wrong"), sign(now - 4000)):
        assert visit().post(url, content=body, headers={"Stripe-Signature": bad}).status_code == 400
    assert sql("SELECT status FROM orders") == [("pending",)]
    for _ in range(2):  # providers repeat events
        assert visit().post(url, content=body, headers={"Stripe-Signature": sign(now)}).status_code == 200
    assert sql("SELECT status FROM orders") == [("paid",)] and sql("SELECT stock FROM products") == [(0,)]


def test_square_checkout_webhook_and_refund(visit, outside):
    owner, buyer = visit(), visit()
    join(owner, "craft", "owner@example.com")
    join(buyer)
    keys = {"provider": "square", "key": "EAAAtesttoken", "location_id": "L123456", "webhook_secret": "sig", "test": True}
    page = owner.put("/api/shop/payments", json=keys).json()
    product = owner.post("/api/shop/products", files={"image": ("p.jpg", jpeg(), "image/jpeg")},
                         data={"title": "Bowl", "price_cents": 4000, "shipping_cents": 0, "stock": 3}).json()["id"]
    order = buyer.post(f"/api/products/{product}/buy").json()["order_id"]
    outside.square["paid"] = True
    url = page["payments"]["webhook_urls"]["square"]
    body = json.dumps({"data": {"object": {"payment": {"order_id": "ORDER"}}}}).encode()
    good = base64.b64encode(hmac.new(b"sig", url.encode() + body, hashlib.sha256).digest()).decode()
    path = url.split("localhost:8000")[1]
    assert buyer.post(path, content=body, headers={"x-square-hmacsha256-signature": "bad"}).status_code == 400
    assert buyer.post(path, content=body, headers={"x-square-hmacsha256-signature": good}).status_code == 200
    invoice = owner.get("/api/shop/orders").json()[0]
    assert invoice["status"] == "paid" and invoice["ship_to"].startswith("Bo\n2 Oak")
    assert owner.post(f"/api/shop/orders/{order}/refund").json()[0]["status"] == "refunded"
    assert outside.square["refunded"] == 4000
    assert owner.post(f"/api/shop/orders/{order}/refund").status_code == 409


# --- reels --------------------------------------------------------------------------------------------------


def test_reels_come_from_linked_pages_at_random(visit, outside, monkeypatch):
    browser = visit()
    join(browser, "influencer")
    monkeypatch.setattr(social.background, "submit", lambda work, *args: work(*args))
    browser.app.state.list_videos = lambda url: {"channel": "Trips", "entries": [
        {"id": f"video{i}xx", "title": f"Trip {i}", "thumbnails": [{"url": f"https://i.ytimg.com/{i}.jpg"}]} for i in range(6)]}
    for bad in ("https://evil.example/@me", "http://localhost/x", "https://youtube.com.evil.example/@me", "https://user@youtube.com/@me", "file:///etc/passwd"):
        assert browser.post("/api/socials", json={"url": bad}).status_code == 422, bad
    page = browser.post("/api/socials", json={"url": "youtube.com/@trips?utm=1"}).json()["socials"][0]
    assert (page["url"], page["title"], page["reels"], page["status"]) == ("https://www.youtube.com/@trips", "Trips", 6, "ready")
    assert browser.post("/api/reels", json={"url": "https://www.instagram.com/reel/abc123/"}).status_code == 409
    outside.pages["https://www.instagram.com/trips"] = httpx.Response(302, headers={"location": "http://169.254.169.254/"})
    limited = browser.post("/api/socials", json={"url": "https://www.instagram.com/trips/"}).json()["socials"][1]
    assert limited["status"] == "limited" and "add links" in limited["note"]
    added = browser.post("/api/reels", json={"url": "https://www.instagram.com/reel/abc123/?x=1"}).json()
    assert added["manual_reels"][0]["url"] == "https://www.instagram.com/reel/abc123"

    photo = upload(browser, {}, jpeg()).json()["id"]
    slug = share(browser, {}, [photo]).json()["slug"]
    guest = visit()
    album = guest.get(f"/api/shared/{slug}").json()["owner"]
    assert album["role"] == "influencer" and album["reels"] and "example.com" not in str(album)
    seen = []
    for _ in range(7):
        seen.append(guest.post(f"/api/shared/{slug}/reel", json={"exclude": seen}).json()["id"])
    assert len(set(seen)) == 7
    assert guest.post(f"/api/shared/{slug}/reel", json={"exclude": seen}).json()["id"] not in seen[-5:]
    assert not any("169.254" in url for _, url in outside.asked)


# --- lists ---------------------------------------------------------------------------------------------------


def test_lists_are_private_and_car_search_only_shows_keywords(visit):
    one, two = visit(), visit()
    join(one, email="one@example.com")
    join(two, email="two@example.com")
    start = one.get("/api/life").json()
    assert len(start["todos"]) == 11 and start["sites"] == []
    todo = start["todos"][0]
    assert one.put(f"/api/life/todos/{todo['id']}", json=todo | {"done": True}).json()["todos"][-1]["done"]
    assert two.put(f"/api/life/todos/{todo['id']}", json=todo).status_code == 404
    two.delete(f"/api/life/todos/{todo['id']}")
    assert len(one.get("/api/life").json()["todos"]) == 11
    assert one.post("/api/life/sites", json={"name": "Bank", "url": "javascript:alert(1)"}).status_code == 422
    assert one.post("/api/life/sites", json={"name": "Bank", "url": "bank.com", "note": "Track"}).json()["sites"][0]["url"] == "https://bank.com"

    car = one.post("/api/life/vehicles", json={"make": "Honda", "model": "Civic", "year": 2015, "registration_due": "2027-03-01", "registration_cost_cents": 20000}).json()["vehicles"][0]["id"]
    problem = {"problem": "Grinding near 12 Elm St", "solution": "New pads at Joe's", "cost_cents": 18000, "keywords": ["Brake noise", "front pads"], "shared": True}
    assert one.post(f"/api/life/vehicles/{car}/issues", json=problem | {"keywords": ["661-555-0100"]}).status_code == 422
    assert one.post(f"/api/life/vehicles/{car}/issues", json=problem | {"keywords": []}).status_code == 422
    assert two.post(f"/api/life/vehicles/{car}/issues", json=problem).status_code == 404
    one.post(f"/api/life/vehicles/{car}/issues", json=problem)
    one.post(f"/api/life/vehicles/{car}/issues", json=problem | {"shared": False, "keywords": ["secret"]})
    found = two.post("/api/life/car-search", json={"make": "honda", "model": "CIVIC", "words": "brake"})
    assert found.json() == {"make": "honda", "model": "CIVIC", "solved": [["brake noise", "front pads"]]}
    assert two.post("/api/life/car-search", json={"make": "honda", "model": "Accord"}).json()["solved"] == []

    eco = two.get("/api/eco", params={"state": "CA"}).json()
    assert {e["kind"] for e in eco} == {"material", "service", "transit"} and not any(e["states"] and "CA" not in e["states"] for e in eco)
    assert two.put(f"/api/life/eco/{eco[0]['id']}").json()["saved"] == [eco[0]["id"]]


def test_route_suggestions_add_public_places(visit):
    guest = visit()
    here = {"lat": 34.1512, "lon": -118.1423}
    assert guest.post("/api/places/nearby", json=here).json() == []
    found = guest.post("/api/places/nearby", json=here | {"explore": True}).json()
    assert {(p["name"], p["recommended"]) for p in found} == {("Central Park", False), ("Far Library", False)}


# --- pets ------------------------------------------------------------------------------------------------------


def test_pet_model_has_the_right_parts(visit):
    browser = visit()
    me = join(browser, "influencer")
    assert me["pet"] == {"body": "round", "version": me["pet"]["version"], "hidden": False, "toured": False}
    load = lambda: trimesh.load(io.BytesIO(browser.get("/api/pet/model").content), file_type="glb")  # noqa: E731
    assert set(load().geometry) == {"body"}
    changed = browser.post("/api/me/icon", files={"image": ("i.jpg", jpeg(RED), "image/jpeg")}).json()
    pet = load()
    assert changed["pet"]["body"] == "limbed" and set(pet.geometry) == {"body", "arm_left", "arm_right", "leg_left", "leg_right"}
    assert pet.geometry["body"].visual.material.baseColorTexture.size == (512, 512)
    browser.put("/api/pet", json={"toured": True})
    assert browser.get("/api/session").json()["user"]["pet"]["toured"]


def test_pet_limbs_carry_the_icons_own_colours():
    """Left side red, right side blue: each arm belongs to its side and meets the body in the same colour."""
    icon = Image.new("RGB", (512, 512), (220, 40, 40))
    icon.paste((40, 60, 220), (256, 0, 512, 512))
    scene = trimesh.load(io.BytesIO(pets.render(icon, "limbed")), file_type="glb")
    left, right = (np.asarray(scene.geometry[name].visual.material.baseColorTexture)[..., :3].astype(int) for name in ("arm_left", "arm_right"))
    assert np.abs(left[0] - (220, 40, 40)).max() < 12 and np.abs(right[0] - (40, 60, 220)).max() < 12
    assert np.ptp(left, axis=0).max() > 40, "the colours blend along the arm"
    assert np.abs(np.diff(left, axis=0)).max() < 25, "without hard edges"


def test_old_pets_are_remade_at_the_next_visit(visit):
    browser = visit()
    me = join(browser)
    sql("UPDATE pets SET shapes = '1', version = 'old', model = 'x', hidden = true WHERE user_id = %s", me["id"])
    pet = browser.get("/api/session").json()["user"]["pet"]
    assert pet == me["pet"] | {"hidden": True} and len(browser.get("/api/pet/model").content) > 1000


def _place(photo_id, *direction):
    vector = np.zeros(512)
    vector[: len(direction)] = direction
    sql("UPDATE photos SET embedding = %s::vector WHERE id = %s", str(vector.tolist()), photo_id)


def test_photo_web_joins_what_feels_alike_and_stays_private(visit):
    browser, stranger = visit(), visit()
    join(browser, email="one@example.com")
    join(stranger, email="two@example.com")
    assert browser.get("/api/web").json() == {"threads": [], "albums": [], "album_threads": []}
    beach, sand, wood, moss = ids = [upload(browser, {}, jpeg()).json()["id"] for _ in range(4)]
    for photo, direction in zip(ids, [(1, 0), (1, 0.1), (0, 1), (0.1, 1)]):
        _place(photo, *direction)
    found = browser.get("/api/web").json()["threads"]
    assert {found[0]["a"], found[0]["b"]} == {beach, sand} or {found[0]["a"], found[0]["b"]} == {wood, moss}
    assert {end for thread in found for end in (thread["a"], thread["b"])} == set(ids)
    assert [t["alike"] for t in found] == sorted((t["alike"] for t in found), reverse=True)

    one, two, three = (share(browser, {}, photos).json()["slug"] for photos in ([beach], [sand, wood], [wood, moss]))
    seen = browser.get("/api/web").json()
    assert [album["slug"] for album in seen["albums"]] == [three, two, one] and seen["albums"][0]["cover"] == wood
    pair = next(t for t in seen["album_threads"] if {t["a"], t["b"]} == {one, two})
    assert {pair["photo_a"], pair["photo_b"]} == {beach, sand}, "the photos that tie the two together"
    pair = next(t for t in seen["album_threads"] if {t["a"], t["b"]} == {two, three})
    assert pair["in_both"] == 1

    browser.delete(f"/api/shares/{one}")
    assert one not in str(browser.get("/api/web").json())
    assert stranger.get("/api/web").json() == {"threads": [], "albums": [], "album_threads": []}
    assert visit().get("/api/web").status_code == 401


def test_influencers_choose_flagged_photos_and_nobody_else_can_match_them(visit):
    star, fan = visit(), visit()
    join(star, "influencer")
    join(fan)
    clear, flagged = upload(star, {}, jpeg()).json(), upload(star, {}, jpeg(RED)).json()
    assert flagged["reasons"] == ["face"], "the warning still shows"
    made = share(star, {}, [clear["id"], flagged["id"]])
    assert made.status_code == 201 and made.json()["photos"] == 2
    seen = fan.get(f"/api/shared/{made.json()['slug']}").json()["photos"]
    assert len(seen) == 2 and not {"id", "reasons", "places"} & set(seen[0]), "visitors get nothing that ties a photo to other links"

    # The photos stay out of everyone else's links, webs and place matches.
    assert share(fan, {}, [flagged["id"]]).status_code == 404
    own = upload(fan, {}, jpeg(RED)).json()
    assert share(fan, {}, [own["id"]]).status_code == 422
    assert fan.get("/api/web").json()["threads"] == []
    place = star.post("/api/places/search", json={"name": "central"}).json()[0]["id"]
    star.put(f"/api/photos/{clear['id']}/places/{place}")
    assert upload(fan, {}, jpeg(), find_places="true").json()["places"] == []
    assert upload(star, {}, jpeg(), find_places="true").json()["place_lookup"] == "found"


def test_a_web_never_has_loose_pieces():
    pairs = [{"a": a, "b": b} for a, b in ("ab", "cd", "ac", "bd", "ad", "bc")]
    assert web.threads(pairs, 1) == pairs[:3]


def test_pet_moves_like_the_album_and_remembers_links(visit):
    owner, guest = visit(), visit()
    join(owner, "craft", "owner@example.com")
    join(guest)
    photo = upload(owner, {}, jpeg()).json()["id"]
    slug = share(owner, {}, [photo]).json()["slug"]
    vector = np.zeros(512, dtype=np.float32)
    vector[list(FakeVision.mood_vectors).index("playful")] = 1
    sql("UPDATE photos SET embedding = %s::vector", str(vector.tolist()))
    assert guest.get("/api/pet/motion").json() == {"mood": "calm"}
    assert guest.get("/api/pet/motion", params={"share": slug}).json() == {"mood": "playful"}
    album = guest.get(f"/api/shared/{slug}").json()
    assert album["owner"]["shop"]["business_name"] == "Clay & Co"
    guest.get(f"/api/shops/{album['owner']['shop']['slug']}")
    owner.get(f"/api/shared/{slug}")
    assert owner.get("/api/history").json() == []  # your own link isn't a visit
    history = guest.get("/api/history").json()
    assert {(h["kind"], h["category"], h["open"]) for h in history} == {("album", "craft", True), ("shop", "craft", True)}
    owner.delete(f"/api/shares/{slug}")
    assert {h["kind"]: h["open"] for h in guest.get("/api/history").json()} == {"album": False, "shop": True}
    assert [h["kind"] for h in guest.delete(f"/api/history/album/{slug}").json()] == ["shop"]


# --- admin ------------------------------------------------------------------------------------------------------


def test_admin_can_search_and_delete_everything(visit, outside, store):
    owner, _, product = store
    admin, person = visit(), visit()
    make_admin(admin)
    with pytest.raises(psycopg.errors.UniqueViolation):
        sql("""INSERT INTO users (role, email, password_hash, workspace_id, terms_version)
               SELECT 'admin', 'two@example.com', 'x', workspace_id, '1' FROM users LIMIT 1""")
    join(person)
    photo = upload(person, {}, jpeg()).json()["id"]
    slug = share(person, {}, [photo]).json()["slug"]
    sql("INSERT INTO places VALUES ('Q1', 'Central Park', 'Park', 1, 1), ('Q2', '100%% Museum', 'Museum', 1, 1)")
    for place in ("Q1", "Q2"):
        assert person.put(f"/api/photos/{photo}/places/{place}").status_code == 200
    look = lambda kind, q="": admin.get(f"/api/admin/list/{kind}", params={"q": q}).json()  # noqa: E731
    assert look("recommendations", "park")["total"] == 1 and look("recommendations", "100%")["total"] == 1
    assert admin.delete(f"/api/admin/list/recommendations/{photo}:Q1").status_code == 200
    assert admin.delete("/api/admin/recommendations").json() == {"removed": 1} and look("recommendations")["total"] == 0
    for kind in ("users", "albums", "photos", "products", "orders", "tasks", "reels", "cars", "eco"):
        assert isinstance(look(kind)["total"], int), kind
    assert admin.delete(f"/api/admin/list/albums/{slug}").status_code == 200
    assert visit().get(f"/api/shared/{slug}").status_code == 404

    order, _ = bought(outside, person, product)
    assert admin.delete(f"/api/admin/list/orders/{order}").status_code == 409
    for account in look("users")["rows"]:
        assert admin.delete(f"/api/admin/list/users/{account['id']}").status_code == 409  # an open order protects both sides
    assert admin.post(f"/api/admin/orders/{order}/refund").status_code == 200
    for account in look("users")["rows"]:
        assert admin.delete(f"/api/admin/list/users/{account['id']}").status_code == 200
    assert person.get("/api/photos").status_code == 401 and sql("SELECT count(*) FROM photos") == [(0,)]
    assert owner.get("/api/shop").status_code == 401 and sql("SELECT count(*) FROM orders") == [(1,)]
    assert admin.post("/api/me/close", json={"password": PASSWORD}).status_code == 403


def test_admin_settings_are_encrypted_and_checked(visit, outside):
    admin = visit()
    make_admin(admin)
    secret = "https://rpc.solana.test/?api-key=topsecret"
    assert admin.put("/api/admin/settings/solana_rpc_url", json={"value": secret}).status_code == 200
    assert "topsecret" not in str(sql("SELECT * FROM site_settings")) and "topsecret" not in admin.get("/api/admin/settings").text
    assert admin.put("/api/admin/settings/solana_network", json={"value": "mainnet"}).status_code == 422  # it's a devnet address
    assert admin.put("/api/admin/settings/solana_rpc_url", json={"value": ""}).status_code == 200
    assert admin.put("/api/admin/settings/solana_network", json={"value": "mainnet"}).status_code == 200
    assert admin.get("/api/session").json()["network"] == "mainnet"
    assert admin.post("/api/admin/default-icon", files={"image": ("i.png", jpeg(RED), "image/png")}).json() == {"rebuilt": 1}


def test_every_job_runs_once_when_due(visit):
    browser = visit()
    jobs.run_due(browser.app)
    ran = sql("SELECT name, ok, result FROM job_runs WHERE name <> 'starter eco list'")
    assert len(ran) == len(jobs.JOBS) and all(ok for _, ok, _ in ran), ran
    before = sql("SELECT max(ran_at) FROM job_runs")
    jobs.run_due(browser.app)
    assert sql("SELECT max(ran_at) FROM job_runs") == before


def test_saving_keys_needs_a_fixed_secret(tmp_path, outside):
    app = make_app(tmp_path, FakeBasePic(), FakeVision(), FakeWikidata(), outside, secret_key="")
    with TestClient(app) as browser:
        join(browser, "craft")
        refused = browser.put("/api/shop/payments", json={"provider": "stripe", "key": "sk_test_goodkey123"})
        assert refused.status_code == 503 and "SECRET_KEY" in refused.json()["detail"]
    with pytest.raises(RuntimeError):
        make_app(tmp_path, FakeBasePic(), FakeVision(), FakeWikidata(), outside, secret_key="short", app_url="https://travelmoodmap.com")
    assert security.COOKIE


# --- what other people see on a shared album -----------------------------------------------------------------


def test_account_holders_keep_links_whose_photos_are_gone(visit):
    owner, admin, guest = visit(), visit(), visit()
    join(owner)
    make_admin(admin)
    photos = [upload(owner, {}, jpeg()).json()["id"] for _ in range(2)]
    slugs = [share(owner, {}, [photo]).json()["slug"] for photo in photos]
    assert owner.delete(f"/api/photos/{photos[0]}").json() == {"copies_removed": True}
    assert admin.delete(f"/api/admin/list/photos/{photos[1]}").status_code == 200
    assert {(s["slug"], s["photos"]) for s in owner.get("/api/shares").json()} == {(slug, 0) for slug in slugs}
    assert guest.get(f"/api/shared/{slugs[0]}").json()["photos"] == []
    assert sql("SELECT count(*) FROM shared_copies") == [(0,)]  # the public copies are still deleted
    owner.delete(f"/api/shares/{slugs[0]}")
    assert [s["slug"] for s in owner.get("/api/shares").json()] == [slugs[1]]
    assert guest.get(f"/api/shared/{slugs[0]}").status_code == 404


def test_visitors_see_the_sharers_current_pet(visit):
    owner, guest = visit(), visit()
    me = join(owner)
    slug = share(owner, {}, [upload(owner, {}, jpeg()).json()["id"]]).json()["slug"]
    pet = lambda browser: browser.get(f"/api/shared/{slug}").json()["owner"]["pet"]  # noqa: E731
    model = lambda: guest.get(f"/api/shared/{slug}/pet")  # noqa: E731
    assert pet(guest) == {"version": me["pet"]["version"], "mine": False} and pet(owner)["mine"]
    first = model().content
    changed = owner.post("/api/me/icon", files={"image": ("me.jpg", jpeg(RED), "image/jpeg")}).json()
    assert pet(guest)["version"] == changed["pet"]["version"] != me["pet"]["version"]
    assert model().content == owner.get("/api/pet/model").content != first
    owner.put("/api/pet", json={"hidden": True})
    assert pet(guest) is None and model().status_code == 404
    owner.put("/api/pet", json={"hidden": False})
    assert model().status_code == 200
    sql("UPDATE users SET disabled_at = now() WHERE id = %s", me["id"])
    assert pet(guest) is None and model().status_code == 404
    sql("UPDATE users SET disabled_at = NULL")
    owner.delete(f"/api/shares/{slug}")
    assert model().status_code == 404


def test_albums_shared_without_an_account_have_no_pet(visit):
    guest = visit()
    key = new_album(guest)
    slug = share(guest, key, [upload(guest, key, jpeg()).json()["id"]]).json()["slug"]
    assert guest.get(f"/api/shared/{slug}").json()["owner"]["pet"] is None
    assert guest.get(f"/api/shared/{slug}/pet").status_code == 404


@pytest.mark.parametrize("signed_in", [True, False])
def test_a_new_album_leaves_earlier_ones_open_everywhere(visit, signed_in):
    owner = visit()
    key = {} if signed_in else new_album(owner)
    if signed_in:
        join(owner)
    slugs = []
    for size in (1, 2, 3):  # new photos each time, as someone adding another trip would
        photos = [upload(owner, key, jpeg()).json()["id"] for _ in range(size)]
        slugs.append(share(owner, key, photos).json()["slug"])
    for computer in (visit(), visit()):
        assert [len(computer.get(f"/api/shared/{slug}").json()["photos"]) for slug in slugs] == [1, 2, 3]
    assert {s["slug"] for s in owner.get("/api/shares", headers=key).json()} == set(slugs)
    owner.delete(f"/api/shares/{slugs[1]}", headers=key)
    assert [visit().get(f"/api/shared/{slug}").status_code for slug in slugs] == [200, 404, 200]
