"""Sign-up, sign-in and account settings for every type of user."""

from __future__ import annotations

import secrets
from datetime import timedelta
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, File, Header, HTTPException, Request, Response, UploadFile
from pydantic import BaseModel, Field

from . import life, pets, shop, solana
from .common import Text, WebLink, mail_ready, read_image, save_image, send_mail
from .security import (
    COOKIE, MaybeUser, User, bearer_workspace, check_password, client_key, hash_token, limit, passwords, site_setting,
    start_session,
)

router = APIRouter(prefix="/api")

TERMS_VERSION = "2026-12-24"
# The browser shows these; the wallet's own name can't be proven, so NFT checks are stronger.
ACCEPTED_WALLETS = ("metamask", "jupiter")

Password = Annotated[str, Field(min_length=10, max_length=200)]


class ShopDetails(BaseModel):
    business_name: Text(120)
    address: Text(300, 5)
    social_url: WebLink
    owner_name: Text(120)
    email: Text(254, 3)
    phone: Annotated[str, Field(pattern=r"^[0-9+().\-\s]{7,30}$")]


class Register(BaseModel):
    role: Literal["craft", "influencer", "regular"]
    email: Text(254, 3)
    password: Password
    accept_terms: Literal[True]
    shop: ShopDetails | None = None


class Login(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class WalletStart(BaseModel):
    wallet: str = Field(max_length=60)


class WalletFinish(BaseModel):
    nonce: str = Field(max_length=100)
    signature: str = Field(max_length=200)  # base64
    wallet_name: Text(60)
    accept_terms: bool = False


class PasswordChange(BaseModel):
    current: str = Field(max_length=200)
    new: Password


class ResetRequest(BaseModel):
    email: str = Field(max_length=254)


class TokenBody(BaseModel):
    token: str = Field(max_length=100)


class ResetFinish(TokenBody):
    password: Password


class CloseAccount(BaseModel):
    password: str = Field(default="", max_length=200)


class NftIcon(BaseModel):
    asset_id: str = Field(max_length=60)


def clean_email(value: str, check_dns: bool) -> str:
    try:
        return validate_email(value, check_deliverability=check_dns).normalized
    except EmailNotValidError as error:
        raise HTTPException(422, f"That email address doesn't work. {error}") from error


def make_user(conn, role: str, workspace: UUID | None = None, **fields) -> dict:
    """Create an account, keeping the photos already added in this browser."""
    if not workspace:
        workspace = conn.execute(
            "INSERT INTO workspaces (token_hash) VALUES (%s) RETURNING id", (hash_token(secrets.token_urlsafe(32)),)
        ).fetchone()["id"]
    row = {"role": role, "workspace_id": workspace, "terms_version": TERMS_VERSION, **fields}
    columns = ", ".join(row)  # fixed names from this file, never user input
    return conn.execute(
        f"INSERT INTO users ({columns}) VALUES ({', '.join(['%s'] * len(row))}) RETURNING *", tuple(row.values())
    ).fetchone()


def claim_album(conn, user: dict, workspace: UUID | None) -> None:
    """Move photos added before signing in into the account."""
    if workspace and workspace != user["workspace_id"]:
        for table in ("photos", "shares"):
            conn.execute(
                f"UPDATE {table} SET workspace_id = %s WHERE workspace_id = %s", (user["workspace_id"], workspace)
            )
        conn.execute("DELETE FROM workspaces WHERE id = %s", (workspace,))


def describe(app, user: dict) -> dict:
    with app.state.pool.connection() as conn:
        pets.refresh(app, conn, user)
        pet = conn.execute("SELECT body, version, hidden, toured_at FROM pets WHERE user_id = %s", (user["id"],)).fetchone()
        slug = conn.execute("SELECT slug FROM shops WHERE user_id = %s", (user["id"],)).fetchone()
    return {
        "id": str(user["id"]),
        "role": user["role"],
        "email": user["email"],
        "email_verified": user["email_verified_at"] is not None,
        "wallet": user["wallet"],
        "wallet_name": user["wallet_name"],
        "icon": f"/api/images/{user['icon_id']}" if user["icon_id"] else None,
        "icon_source": user["icon_source"],
        "shop_slug": slug["slug"] if slug else None,
        "pet": pet and {"body": pet["body"], "version": pet["version"], "hidden": pet["hidden"], "toured": pet["toured_at"] is not None},
    }


@router.get("/session")
def session(request: Request, user: MaybeUser):
    """What the browser needs to know on load. Contains no secrets."""
    app = request.app
    return {
        "user": describe(app, user) if user else None,
        "network": site_setting(app, "solana_network"),
        "email_ready": mail_ready(app),
        "confirm_email": confirms_email(app),
        "terms_version": TERMS_VERSION,
    }


@router.post("/register", status_code=201)
def register(body: Register, request: Request, response: Response, authorization: Annotated[str, Header()] = ""):
    app = request.app
    limit(app, "register", client_key(request), 5, timedelta(hours=1), "Too many new accounts from here. Try again in {minutes} minutes.")
    if (body.role == "craft") != (body.shop is not None):
        raise HTTPException(422, "Shop accounts need the business details, and other accounts don't use them.")
    dns = app.state.settings.check_email_dns
    email = clean_email(body.email, dns)
    if body.shop:
        body.shop.email = clean_email(body.shop.email, dns)
    if body.password.lower() in (email.lower(), email.split("@")[0].lower()):
        raise HTTPException(422, "Choose a password that isn't your email address.")
    hashed = passwords.hash(body.password)
    workspace = bearer_workspace(app, authorization)
    try:
        with app.state.pool.connection() as conn:
            user = make_user(conn, body.role, workspace, email=email, password_hash=hashed)
            if body.shop:
                shop.create(conn, user["id"], body.shop)
            if body.role == "regular":
                life.seed_todos(conn, user["id"])
            pets.build(app, conn, user)
            start_session(app, conn, response, user["id"])
    except psycopg.errors.UniqueViolation as error:
        raise HTTPException(409, "An account already uses that email. Sign in instead.") from error
    send_verification(app, user)
    return describe(app, user)


@router.post("/login")
def login(body: Login, request: Request, response: Response, authorization: Annotated[str, Header()] = ""):
    app, message = request.app, "Too many tries. Wait {minutes} minutes, then try again."
    email = body.email.strip().lower()
    limit(app, "login", f"{client_key(request)}:{hash_token(email)}", 8, timedelta(minutes=15), message)
    limit(app, "login-ip", client_key(request), 40, timedelta(minutes=15), message)
    with app.state.pool.connection() as conn:
        user = conn.execute("SELECT * FROM users WHERE lower(email) = %s", (email,)).fetchone()
        if not check_password(user and user["password_hash"], body.password):
            raise HTTPException(401, "That email and password don't match.")
        if user["disabled_at"]:
            raise HTTPException(403, "This account is turned off.")
        # The only moment the plain password is known, so the only moment a rehash is possible.
        if passwords.check_needs_rehash(user["password_hash"]):
            conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (passwords.hash(body.password), user["id"]))
        claim_album(conn, user, bearer_workspace(app, authorization))
        start_session(app, conn, response, user["id"])
    return describe(app, user)


@router.post("/logout")
def logout(request: Request, response: Response):
    if token := request.cookies.get(COOKIE):
        with request.app.state.pool.connection() as conn:
            conn.execute("DELETE FROM sessions WHERE token_hash = %s", (hash_token(token),))
    response.delete_cookie(COOKIE, path="/", samesite="strict", httponly=True, secure=request.app.state.settings.secure)
    return {"ok": True}


# --- wallet accounts -----------------------------------------------------------


@router.post("/wallet/start")
def wallet_start(body: WalletStart, request: Request):
    """Give the wallet a one-time message to sign. Signing it costs nothing and moves nothing."""
    app = request.app
    limit(app, "wallet", client_key(request), 20, timedelta(minutes=15), "Too many tries. Wait {minutes} minutes.")
    wallet = solana.read_address(body.wallet)
    nonce, site = secrets.token_urlsafe(18), app.state.settings.app_url
    message = (
        f"Sign in to Travel Mood Map\n\nWallet: {wallet}\nSite: {site}\nCode: {nonce}\n\n"
        "This only proves the wallet is yours. It can't move your funds."
    )
    with app.state.pool.connection() as conn:
        conn.execute(
            "INSERT INTO wallet_nonces VALUES (%s, %s, %s, now() + interval '5 minutes')", (nonce, wallet, message)
        )
    return {"nonce": nonce, "message": message}


@router.post("/wallet/finish")
def wallet_finish(body: WalletFinish, request: Request, response: Response, authorization: Annotated[str, Header()] = ""):
    app = request.app
    with app.state.pool.connection() as conn:
        started = conn.execute(
            "DELETE FROM wallet_nonces WHERE nonce = %s AND expires_at > now() RETURNING wallet, message", (body.nonce,)
        ).fetchone()
    if not started:
        raise HTTPException(401, "That sign-in request expired. Please try again.")
    wallet = started["wallet"]
    if not solana.signed_by(wallet, started["message"], body.signature):
        raise HTTPException(401, "The wallet's signature didn't match. Please try again.")

    with app.state.pool.connection() as conn:
        user = conn.execute("SELECT * FROM users WHERE wallet = %s", (wallet,)).fetchone()
    if user and user["disabled_at"]:
        raise HTTPException(403, "This account is turned off.")
    if not user:
        known = any(name in body.wallet_name.lower() for name in ACCEPTED_WALLETS)
        if not known and not solana.owned_nfts(app, wallet, required=True):
            raise HTTPException(403, "Use a MetaMask or Jupiter wallet, or a wallet that holds an accepted NFT.")
        if not body.accept_terms:
            raise HTTPException(409, "This wallet is new here. Accept the terms, then connect it again.")
    workspace = bearer_workspace(app, authorization)
    with app.state.pool.connection() as conn:
        if user:
            claim_album(conn, user, workspace)
        else:
            source = "jupiter" if "jupiter" in body.wallet_name.lower() else "default"
            try:
                user = make_user(
                    conn, "nft", workspace, wallet=wallet, wallet_name=body.wallet_name, icon_source=source
                )
            except psycopg.errors.UniqueViolation as error:
                raise HTTPException(409, "That wallet was just added. Please sign in again.") from error
            if source == "jupiter":
                user["icon_id"] = pets.use_builtin_icon(app, conn, user["id"], "jupiter")
            pets.build(app, conn, user)
        start_session(app, conn, response, user["id"])
    return describe(app, user)


# --- email links -----------------------------------------------------------------


def _email_link(app, user_id: UUID, purpose: str, hours: int) -> str:
    token = secrets.token_urlsafe(32)
    with app.state.pool.connection() as conn:
        conn.execute("DELETE FROM email_tokens WHERE user_id = %s AND purpose = %s", (user_id, purpose))
        conn.execute(
            "INSERT INTO email_tokens VALUES (%s, %s, %s, now() + %s)",
            (hash_token(token), user_id, purpose, timedelta(hours=hours)),
        )
    return f"{app.state.settings.app_url}/#{purpose}={token}"


def confirms_email(app) -> bool:
    return site_setting(app, "confirm_email") == "on" and mail_ready(app)


def send_verification(app, user: dict) -> None:
    if user["email"] and confirms_email(app):
        link = _email_link(app, user["id"], "verify", 48)
        send_mail(app, user["email"], "Confirm your email", f"Open this link within two days to confirm your email:\n\n{link}")


@router.post("/email/resend")
def resend(request: Request, user: User):
    if not confirms_email(request.app):
        raise HTTPException(409, "Emails don't need confirming right now.")
    limit(request.app, "email", str(user["id"]), 3, timedelta(hours=1), "Wait {minutes} minutes before asking again.")
    send_verification(request.app, user)
    return {"ok": True}


@router.post("/email/verify")
def verify_email(body: TokenBody, request: Request):
    with request.app.state.pool.connection() as conn:
        row = conn.execute(
            "DELETE FROM email_tokens WHERE token_hash = %s AND purpose = 'verify' AND expires_at > now() RETURNING user_id",
            (hash_token(body.token),),
        ).fetchone()
        if not row:
            raise HTTPException(410, "That link has expired. Ask for a new one from your account.")
        conn.execute("UPDATE users SET email_verified_at = now() WHERE id = %s", (row["user_id"],))
    return {"ok": True}


@router.post("/password/forgot")
def forgot(body: ResetRequest, request: Request):
    """Always answers the same way, so it can't be used to look up who has an account."""
    app = request.app
    limit(app, "email", client_key(request), 5, timedelta(hours=1), "Wait {minutes} minutes before asking again.")
    if not mail_ready(app):
        raise HTTPException(503, "Password emails aren't switched on yet. Please contact the site owner.")
    with app.state.pool.connection() as conn:
        user = conn.execute("SELECT id, email FROM users WHERE lower(email) = %s", (body.email.strip().lower(),)).fetchone()
    if user:
        link = _email_link(app, user["id"], "reset", 1)
        send_mail(app, user["email"], "Reset your password", f"Open this link within an hour to choose a new password:\n\n{link}\n\nIf you didn't ask for this, ignore it.")
    return {"ok": True}


@router.post("/password/reset")
def reset(body: ResetFinish, request: Request):
    with request.app.state.pool.connection() as conn:
        row = conn.execute(
            "DELETE FROM email_tokens WHERE token_hash = %s AND purpose = 'reset' AND expires_at > now() RETURNING user_id",
            (hash_token(body.token),),
        ).fetchone()
        if not row:
            raise HTTPException(410, "That link has expired. Ask for a new one.")
        set_password(conn, row["user_id"], body.password)
    return {"ok": True}


def set_password(conn, user_id: UUID, password: str) -> None:
    """Also signs every device out."""
    conn.execute("UPDATE users SET password_hash = %s WHERE id = %s", (passwords.hash(password), user_id))
    conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))


# --- settings ------------------------------------------------------------------


@router.put("/me/password")
def change_password(body: PasswordChange, request: Request, response: Response, user: User):
    app = request.app
    limit(app, "password", str(user["id"]), 8, timedelta(minutes=15), "Too many tries. Wait {minutes} minutes.")
    if not check_password(user["password_hash"], body.current):
        raise HTTPException(403, "Your current password isn't right.")
    with app.state.pool.connection() as conn:
        set_password(conn, user["id"], body.new)
        start_session(app, conn, response, user["id"])
    return {"ok": True}


@router.post("/me/icon")
def upload_icon(request: Request, user: User, image: Annotated[UploadFile, File()]):
    return _change_icon(request.app, user, read_image(image), "upload")


@router.delete("/me/icon")
def reset_icon(request: Request, user: User):
    app = request.app
    with app.state.pool.connection() as conn:
        if user["role"] == "nft" and "jupiter" in (user["wallet_name"] or "").lower():
            user["icon_id"], user["icon_source"] = pets.use_builtin_icon(app, conn, user["id"], "jupiter"), "jupiter"
        else:
            user["icon_id"], user["icon_source"] = None, "default"
            conn.execute("UPDATE users SET icon_id = NULL, icon_source = 'default' WHERE id = %s", (user["id"],))
        pets.build(app, conn, user)
    return describe(app, user)


@router.get("/me/nfts")
def my_nfts(request: Request, user: User):
    if user["role"] != "nft":
        raise HTTPException(403, "Only wallet accounts have NFTs.")
    limit(request.app, "nfts", str(user["id"]), 20, timedelta(minutes=10), "Wait {minutes} minutes, then refresh.")
    return solana.owned_nfts(request.app, user["wallet"], required=True)


@router.put("/me/icon/nft")
def nft_icon(body: NftIcon, request: Request, user: User):
    chosen = next((nft for nft in my_nfts(request, user) if nft["id"] == body.asset_id), None)
    if not chosen:
        raise HTTPException(404, "That NFT isn't in your wallet.")
    return _change_icon(request.app, user, solana.nft_image(request.app, chosen["image"]), "nft")


def _change_icon(app, user: dict, image, source: str) -> dict:
    limit(app, "icon", str(user["id"]), 20, timedelta(hours=1), "Wait {minutes} minutes before changing it again.")
    embedding = app.state.vision.embed(image)
    with app.state.pool.connection() as conn:
        user["icon_id"] = save_image(conn, image, 512, embedding, square=True)
        user["icon_source"] = source
        conn.execute(
            "UPDATE users SET icon_id = %s, icon_source = %s WHERE id = %s", (user["icon_id"], source, user["id"])
        )
        pets.build(app, conn, user)
    return describe(app, user)


@router.post("/me/close")
def close_account(body: CloseAccount, request: Request, response: Response, user: User):
    app = request.app
    if user["role"] == "admin":
        raise HTTPException(403, "The admin account can't be closed here.")
    if user["password_hash"]:
        limit(app, "password", str(user["id"]), 8, timedelta(minutes=15), "Too many tries. Wait {minutes} minutes.")
        if not check_password(user["password_hash"], body.password):
            raise HTTPException(403, "Your password isn't right.")
    remove_user(app, user["id"])
    return logout(request, response)


def remove_user(app, user_id: UUID) -> None:
    """Delete an account with its photos, links, shop and lists.

    Refused while money is still moving, so nobody loses an order or a refund.
    """
    from .main import remove_marked_copies  # the album code lives there

    with app.state.pool.connection() as conn:
        if conn.execute(
            """SELECT 1 FROM orders WHERE (shop_id = %(id)s OR buyer_id = %(id)s) AND (
                   status IN ('paid', 'shipped', 'refunding')
                   OR (status IN ('delivered', 'received') AND dispute_deadline > now())
                   OR (status = 'pending' AND created_at > now() - interval '2 hours')
                   OR EXISTS (SELECT 1 FROM tickets WHERE order_id = orders.id AND status = 'open'))
               UNION ALL
               SELECT 1 FROM chores c LEFT JOIN bids b ON b.id = c.accepted_bid_id
               WHERE c.status IN ('assigned', 'done') AND (c.poster_id = %(id)s OR b.bidder_id = %(id)s) LIMIT 1""",
            {"id": user_id},
        ).fetchone():
            raise HTTPException(409, "This account still has an open order or task. Finish or cancel it first.")
        user = conn.execute("SELECT * FROM users WHERE id = %s FOR UPDATE", (user_id,)).fetchone()
        if not user:
            raise HTTPException(404, "That account no longer exists.")
        photos = [r["id"] for r in conn.execute("SELECT id FROM photos WHERE workspace_id = %s", (user["workspace_id"],))]
        conn.execute(
            "UPDATE shared_copies SET remove = true WHERE share_id IN (SELECT id FROM shares WHERE workspace_id = %s)",
            (user["workspace_id"],),
        )
        # Buyers keep their receipts, so a shop with past sales is closed rather than deleted.
        if conn.execute("SELECT 1 FROM orders WHERE shop_id = %s LIMIT 1", (user_id,)).fetchone():
            shop.close(conn, user_id)
            conn.execute("DELETE FROM photos WHERE workspace_id = %s", (user["workspace_id"],))
            conn.execute("DELETE FROM shares WHERE workspace_id = %s", (user["workspace_id"],))
            conn.execute("DELETE FROM sessions WHERE user_id = %s", (user_id,))
            conn.execute(
                """UPDATE users SET disabled_at = now(), email = 'closed-' || id || '@invalid', password_hash = 'closed',
                       icon_id = NULL WHERE id = %s""",
                (user_id,),
            )
        else:
            conn.execute("DELETE FROM users WHERE id = %s", (user_id,))
            conn.execute("DELETE FROM workspaces WHERE id = %s", (user["workspace_id"],))
    for photo in photos:
        (app.state.settings.photo_dir / f"{photo}.jpg").unlink(missing_ok=True)
    remove_marked_copies(app)
