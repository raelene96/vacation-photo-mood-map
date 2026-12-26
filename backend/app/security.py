"""Sessions, passwords, encrypted settings, and rate limits."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import Depends, Header, HTTPException, Request, Response

COOKIE = "moodmap_session"
SESSION_DAYS = 30
IDLE_DAYS = 14
ROLES = ("nft", "craft", "influencer", "regular", "admin")

# argon2id. Raising these numbers later rehashes each password at its owner's next login.
passwords = PasswordHasher(time_cost=3, memory_cost=65536, parallelism=4)
_DUMMY_HASH = passwords.hash(secrets.token_hex(16))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def check_password(stored: str | None, password: str) -> bool:
    """Takes the same time whether or not the account exists."""
    try:
        return passwords.verify(stored or _DUMMY_HASH, password) and stored is not None
    except (VerificationError, InvalidHashError):
        return False


# --- encrypted settings ------------------------------------------------------


class Vault:
    """Encrypts API keys and shipping addresses before they reach PostgreSQL."""

    def __init__(self, secret_key: str, fixed: bool):
        key = HKDF(SHA256(), 32, salt=None, info=b"moodmap-vault-v1").derive(secret_key.encode())
        self._fernet = Fernet(base64.urlsafe_b64encode(key))
        self._fixed = fixed

    def lock(self, value: str) -> str:
        if not self._fixed:
            raise HTTPException(
                503, "Set SECRET_KEY to at least 32 characters in backend/.env and restart before saving keys."
            )
        return self._fernet.encrypt(value.encode()).decode()

    def unlock(self, value: str | None) -> str:
        """Empty when the value is missing or was saved under a different SECRET_KEY."""
        try:
            return self._fernet.decrypt(value.encode()).decode() if value else ""
        except InvalidToken:
            return ""


# Everything the admin can fill in. Secret values are never sent back to the browser.
SITE_SETTINGS = {
    "solana_network": {"label": "Solana network", "help": "devnet uses test SOL. mainnet moves real money.", "choices": ["devnet", "mainnet"], "default": "devnet"},
    "solana_rpc_url": {"label": "Solana RPC address", "help": "From Helius, QuickNode or Triton. Blank uses Solana’s free public server, which is rate limited.", "secret": True},
    "nft_api_url": {"label": "NFT lookup address (DAS API)", "help": "For example https://mainnet.helius-rpc.com/?api-key=… Needed to check NFTs and show them as icons.", "secret": True},
    "nft_collection": {"label": "NFT collection address", "help": "Optional. When set, only NFTs from this collection count."},
    "shippo_key": {"label": "Shippo API key", "help": "Confirms deliveries automatically.", "secret": True},
    "smtp_host": {"label": "Email server", "help": "smtp.mx.cloudflare.net for Cloudflare Email Sending, or smtp.resend.com for Resend."},
    "smtp_port": {"label": "Email server port", "help": "465 for Cloudflare. Usually 587 elsewhere.", "default": "587"},
    "smtp_user": {"label": "Email username", "help": "api_token for Cloudflare, resend for Resend."},
    "smtp_password": {"label": "Email password", "help": "The API token or key from your email service.", "secret": True},
    "mail_from": {"label": "Send email from", "help": "For example hello@travelmoodmap.com."},
    "confirm_email": {"label": "Ask new accounts to confirm their email", "help": "Turn on once the test email arrives.", "choices": ["off", "on"], "default": "off"},
}


def site_setting(app, key: str) -> str:
    with app.state.pool.connection() as conn:
        row = conn.execute("SELECT value FROM site_settings WHERE key = %s", (key,)).fetchone()
    return app.state.vault.unlock(row["value"] if row else None) or SITE_SETTINGS[key].get("default", "")


def user_secret(app, user_id: UUID, key: str) -> str:
    with app.state.pool.connection() as conn:
        row = conn.execute(
            "SELECT value FROM user_secrets WHERE user_id = %s AND key = %s", (user_id, key)
        ).fetchone()
    return app.state.vault.unlock(row["value"] if row else None)


def save_user_secret(app, conn, user_id: UUID, key: str, value: str) -> None:
    conn.execute(
        """INSERT INTO user_secrets (user_id, key, value) VALUES (%s, %s, %s)
           ON CONFLICT (user_id, key) DO UPDATE SET value = EXCLUDED.value, updated_at = now()""",
        (user_id, key, app.state.vault.lock(value)),
    )


# --- rate limits -------------------------------------------------------------


def client_key(request: Request) -> str:
    """A keyed hash of the visitor's IP address, so the address itself is never stored."""
    settings = request.app.state.settings
    ip = request.client.host if request.client else ""
    if settings.behind_cloudflare:
        ip = request.headers.get("cf-connecting-ip", ip)
    return "ip:" + hmac.new(settings.secret_key.encode(), ip.encode(), hashlib.sha256).hexdigest()[:32]


def limit(app, bucket: str, key: str, most: int, window: timedelta, message: str) -> int:
    """Count one action, or raise 429. Returns an ID so a failed action can be uncounted."""
    with app.state.pool.connection() as conn:
        conn.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (f"{bucket}:{key}",))
        used = conn.execute(
            """SELECT count(*) AS n, extract(epoch FROM min(created_at) + %(window)s - now()) AS wait
               FROM rate_events WHERE bucket = %(bucket)s AND key = %(key)s AND created_at > now() - %(window)s""",
            {"bucket": bucket, "key": key, "window": window},
        ).fetchone()
        if used["n"] >= most:
            wait = max(1, int(used["wait"]))
            raise HTTPException(
                429, message.format(minutes=max(1, round(wait / 60))), headers={"Retry-After": str(wait)}
            )
        return conn.execute(
            "INSERT INTO rate_events (bucket, key) VALUES (%s, %s) RETURNING id", (bucket, key)
        ).fetchone()["id"]


def uncount(app, event_id: int) -> None:
    with app.state.pool.connection() as conn:
        conn.execute("DELETE FROM rate_events WHERE id = %s", (event_id,))


# --- sessions ----------------------------------------------------------------


def start_session(app, conn, response: Response, user_id: UUID) -> None:
    token = secrets.token_urlsafe(32)
    conn.execute(
        "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (%s, %s, now() + %s)",
        (hash_token(token), user_id, timedelta(days=SESSION_DAYS)),
    )
    response.set_cookie(
        COOKIE, token, max_age=SESSION_DAYS * 86400, httponly=True, samesite="strict",
        secure=app.state.settings.secure, path="/",
    )


def optional_user(request: Request) -> dict | None:
    """The signed-in user, checked against the database on every request."""
    token = request.cookies.get(COOKIE)
    if not token:
        return None
    with request.app.state.pool.connection() as conn:
        user = conn.execute(
            """SELECT u.* FROM sessions s JOIN users u ON u.id = s.user_id
               WHERE s.token_hash = %s AND s.expires_at > now() AND s.last_seen_at > now() - %s
                 AND u.disabled_at IS NULL""",
            (hash_token(token), timedelta(days=IDLE_DAYS)),
        ).fetchone()
        if user:
            conn.execute(
                """UPDATE sessions SET last_seen_at = now()
                   WHERE token_hash = %s AND last_seen_at < now() - interval '5 minutes'""",
                (hash_token(token),),
            )
    return user


def signed_in(user: Annotated[dict | None, Depends(optional_user)]) -> dict:
    if not user:
        raise HTTPException(401, "Please sign in first.")
    return user


def needs_role(*roles: str):
    def check(user: Annotated[dict, Depends(signed_in)]) -> dict:
        if user["role"] not in roles:
            raise HTTPException(403, "Your account type can't do that.")
        return user

    return check


MaybeUser = Annotated[dict | None, Depends(optional_user)]
User = Annotated[dict, Depends(signed_in)]
NftUser = Annotated[dict, Depends(needs_role("nft"))]
CraftUser = Annotated[dict, Depends(needs_role("craft"))]
InfluencerUser = Annotated[dict, Depends(needs_role("influencer"))]
RegularUser = Annotated[dict, Depends(needs_role("regular"))]
AdminUser = Annotated[dict, Depends(needs_role("admin"))]


def bearer_workspace(app, authorization: str) -> UUID | None:
    token = authorization.removeprefix("Bearer ").strip()
    if not token:
        return None
    with app.state.pool.connection() as conn:
        row = conn.execute(
            """SELECT id FROM workspaces w WHERE token_hash = %s
               AND NOT EXISTS (SELECT 1 FROM users WHERE workspace_id = w.id)""",
            (hash_token(token),),
        ).fetchone()
    return row["id"] if row else None


def workspace_id(
    request: Request, user: MaybeUser, authorization: Annotated[str, Header()] = ""
) -> UUID:
    """A signed-in person's own album, or the anonymous album this browser holds a key for."""
    if user:
        return user["workspace_id"]
    workspace = bearer_workspace(request.app, authorization)
    if not workspace:
        raise HTTPException(401, "This album isn't available in this browser.")
    return workspace


Workspace = Annotated[UUID, Depends(workspace_id)]
