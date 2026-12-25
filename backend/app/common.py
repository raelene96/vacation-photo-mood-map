"""Small helpers shared by the account features: stored images, email and safe links."""

from __future__ import annotations

import io
import logging
import smtplib
import ssl
from concurrent.futures import ThreadPoolExecutor
from email.message import EmailMessage
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps
from pydantic import AfterValidator, StringConstraints

from .images import BadImage, clean, to_jpeg
from .security import site_setting

log = logging.getLogger("moodmap")
background = ThreadPoolExecutor(max_workers=4, thread_name_prefix="moodmap")

MAX_IMAGE_BYTES = 15 * 1024 * 1024


def Text(most: int, least: int = 1):  # noqa: N802
    """A trimmed string between the two lengths."""
    return Annotated[str, StringConstraints(strip_whitespace=True, min_length=least, max_length=most)]


def _web_link(value: str) -> str:
    value = value if "://" in value else "https://" + value
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or "." not in (parts.hostname or "") or parts.username:
        raise ValueError("Enter a web address such as https://example.com.")
    return value


WebLink = Annotated[Text(500), AfterValidator(_web_link)]


# --- images ------------------------------------------------------------------


def read_image(upload: UploadFile) -> Image.Image:
    data = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "That image is over the 15 MB limit.")
    try:
        return clean(data)
    except BadImage as error:
        raise HTTPException(415, str(error)) from error


def save_image(conn, image: Image.Image, edge: int, embedding=None, square: bool = False) -> UUID:
    if square:
        side = min(edge, min(image.size))
        image = ImageOps.fit(image, (side, side))
    return conn.execute(
        "INSERT INTO images (data, mime, embedding) VALUES (%s, 'image/jpeg', %s) RETURNING id",
        (to_jpeg(image, edge), embedding),
    ).fetchone()["id"]


def load_image(conn, image_id: UUID) -> Image.Image:
    row = conn.execute("SELECT data FROM images WHERE id = %s", (image_id,)).fetchone()
    return Image.open(io.BytesIO(row["data"])).convert("RGB")


def drop_unused_images(conn) -> int:
    """Images nothing points at any more, such as a replaced icon."""
    return conn.execute(
        """DELETE FROM images i WHERE created_at < now() - interval '1 hour'
           AND NOT EXISTS (SELECT 1 FROM users WHERE icon_id = i.id)
           AND NOT EXISTS (SELECT 1 FROM products WHERE image_id = i.id)
           AND NOT EXISTS (SELECT 1 FROM orders WHERE image_id = i.id OR proof_image_id = i.id)
           AND NOT EXISTS (SELECT 1 FROM socials WHERE image_id = i.id)
           AND NOT EXISTS (SELECT 1 FROM reels WHERE image_id = i.id)"""
    ).rowcount


# --- payments ----------------------------------------------------------------


def note(conn, kind: str, payment_id: UUID, event: str, detail: str = "") -> None:
    """Add a line to the permanent payment log."""
    conn.execute(
        "INSERT INTO payment_log (kind, payment_id, event, detail) VALUES (%s, %s, %s, %s)",
        (kind, payment_id, event, detail[:500]),
    )


# --- email -------------------------------------------------------------------


def mail_ready(app) -> bool:
    return bool(site_setting(app, "smtp_host") and site_setting(app, "mail_from"))


def send_mail(app, to: str, subject: str, body: str) -> None:
    """Send in the background. Problems are logged and never stop what the person was doing."""
    if to and mail_ready(app):
        background.submit(_deliver, app, to, subject, body)


def _deliver(app, to: str, subject: str, body: str) -> None:
    try:
        deliver_mail(app, to, subject, body)
    except (OSError, smtplib.SMTPException, ValueError) as error:
        log.warning("An email couldn't be sent: %s", type(error).__name__)


def deliver_mail(app, to: str, subject: str, body: str) -> None:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = site_setting(app, "mail_from"), to, subject
    message.set_content(f"{body}\n\nTravel Mood Map\n{app.state.settings.app_url}\n")
    host, port = site_setting(app, "smtp_host"), int(site_setting(app, "smtp_port") or 587)
    secure = ssl.create_default_context()
    connect = (
        smtplib.SMTP_SSL(host, port, timeout=20, context=secure) if port == 465 else smtplib.SMTP(host, port, timeout=20)
    )
    with connect as server:
        if port != 465:
            server.starttls(context=secure)
        if user := site_setting(app, "smtp_user"):
            server.login(user, site_setting(app, "smtp_password"))
        server.send_message(message)


def admin_email(app) -> str:
    with app.state.pool.connection() as conn:
        row = conn.execute("SELECT email FROM users WHERE role = 'admin'").fetchone()
    return row["email"] if row else ""
