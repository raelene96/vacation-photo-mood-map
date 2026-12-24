"""Mood map API: private uploads, pgvector mood matching, and privacy-checked sharing."""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pgvector.psycopg import register_vector
from PIL import Image
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from .basepic import BasePic, BasePicError
from .config import Settings
from .images import SHARED_EDGE, BadImage, clean, to_jpeg
from .vision import MOOD_BASELINES, Vision

log = logging.getLogger("moodmap")

SCHEMA = Path(__file__).parent.parent / "schema.sql"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PHOTOS = 200
MAX_SHARED = 40
IMAGE_LINK_SECONDS = 6 * 3600

Mood = Literal["all", "calm", "awe", "playful", "reflective", "textured", "surreal"]


class ShareRequest(BaseModel):
    photo_ids: list[UUID] = Field(min_length=1, max_length=MAX_SHARED)
    mood: Mood = "all"
    expires_in_days: Literal[1, 7, 30, 365] = 30


def create_app(settings: Settings | None = None, vision=None, basepic: BasePic | None = None) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.photo_dir.mkdir(parents=True, exist_ok=True)
        with psycopg.connect(settings.database_url) as conn:
            conn.execute(SCHEMA.read_text())
        app.state.pool = ConnectionPool(
            settings.database_url, configure=register_vector, kwargs={"row_factory": dict_row}, open=True
        )
        app.state.vision = vision or Vision()
        app.state.basepic = basepic or BasePic(settings.basepic_url, settings.basepic_key)
        with app.state.pool.connection() as conn:
            for mood, vector in app.state.vision.mood_vectors.items():
                conn.execute(
                    """INSERT INTO mood_anchors VALUES (%s, %s, %s) ON CONFLICT (mood)
                       DO UPDATE SET embedding = EXCLUDED.embedding, baseline = EXCLUDED.baseline""",
                    (mood, vector, MOOD_BASELINES[mood]),
                )
        remove_marked_copies(app)
        yield
        app.state.pool.close()
        app.state.basepic.close()

    app = FastAPI(title="Travel Mood Map API", lifespan=lifespan)
    app.state.settings = settings
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    register_routes(app)
    return app


# --- helpers ---------------------------------------------------------------


def workspace_id(request: Request, authorization: Annotated[str, Header()] = "") -> UUID:
    token = authorization.removeprefix("Bearer ").strip()
    with request.app.state.pool.connection() as conn:
        row = conn.execute("SELECT id FROM workspaces WHERE token_hash = %s", (_hash(token),)).fetchone()
    if not row:
        raise HTTPException(401, "This album isn't available in this browser.")
    return row["id"]


Workspace = Annotated[UUID, Depends(workspace_id)]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _signature(settings: Settings, photo_id: UUID, expires: int) -> str:
    return hmac.new(settings.secret_key.encode(), f"{photo_id}:{expires}".encode(), hashlib.sha256).hexdigest()


def _photo_path(settings: Settings, photo_id: UUID) -> Path:
    return settings.photo_dir / f"{photo_id}.jpg"


def _caption(colors: list[str]) -> str:
    return f"A mix of {', '.join(colors[:-1])} and {colors[-1]}."


def _public_photo(row: dict) -> dict:
    """Fields that describe a photo without revealing when, where or by whom it was taken."""
    return {
        "title": row["title"],
        "type": row["photo_type"],
        "moods": row["moods"],
        "colors": row["colors"],
        "caption": _caption(row["colors"]),
    }


def _private_photo(request: Request, row: dict) -> dict:
    # Rounding keeps the link stable for an hour, so the browser can cache the image.
    expires = int(time.time()) // 3600 * 3600 + IMAGE_LINK_SECONDS
    signature = _signature(request.app.state.settings, row["id"], expires)
    base = str(request.base_url).rstrip("/")
    return _public_photo(row) | {
        "id": str(row["id"]),
        "src": f"{base}/api/photos/{row['id']}/image?expires={expires}&signature={signature}",
        "created_at": row["created_at"].isoformat(),
        "reasons": row["reasons"],
    }


def remove_marked_copies(app: FastAPI) -> bool:
    """Delete marked and expired copies from BasePic. Failures stay marked and are retried later."""
    with app.state.pool.connection() as conn:
        conn.execute(
            """UPDATE shared_copies SET remove = true
               WHERE share_id IN (SELECT id FROM shares WHERE expires_at <= now())"""
        )
        rows = conn.execute("SELECT basepic_id, delete_key FROM shared_copies WHERE remove").fetchall()
    done = True
    for row in rows:
        if app.state.basepic.delete(row["basepic_id"], row["delete_key"]):
            with app.state.pool.connection() as conn:
                conn.execute("DELETE FROM shared_copies WHERE basepic_id = %s", (row["basepic_id"],))
        else:
            done = False
    if not done:
        log.warning("Some BasePic copies could not be deleted yet; they will be retried.")
    return done


# --- routes ----------------------------------------------------------------


def register_routes(app: FastAPI) -> None:
    pool = lambda: app.state.pool.connection()  # noqa: E731

    @app.get("/api/health")
    def health():
        with pool() as conn:
            conn.execute("SELECT 1")
        return {"ok": True}

    @app.post("/api/workspaces", status_code=201)
    def create_workspace():
        token = secrets.token_urlsafe(32)
        with pool() as conn:
            conn.execute("INSERT INTO workspaces (token_hash) VALUES (%s)", (_hash(token),))
        return {"token": token}

    @app.get("/api/photos")
    def list_photos(request: Request, workspace: Workspace):
        with pool() as conn:
            rows = conn.execute(
                "SELECT * FROM photos WHERE workspace_id = %s ORDER BY created_at, id", (workspace,)
            ).fetchall()
        return [_private_photo(request, row) for row in rows]

    @app.post("/api/photos", status_code=201)
    def add_photo(request: Request, workspace: Workspace, image: Annotated[UploadFile, File()]):
        data = image.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "That photo is over the 25 MB limit.")
        with pool() as conn:
            count = conn.execute(
                "SELECT count(*) AS n FROM photos WHERE workspace_id = %s", (workspace,)
            ).fetchone()["n"]
        if count >= MAX_PHOTOS:
            raise HTTPException(409, f"This album is full. The limit is {MAX_PHOTOS} photos.")
        try:
            photo = clean(data)
        except BadImage as error:
            raise HTTPException(415, str(error)) from error

        # If any detector fails this raises, and the photo is never stored as shareable.
        result = app.state.vision.analyze(photo)
        path = None
        try:
            with pool() as conn:
                moods = conn.execute(
                    """SELECT mood FROM mood_anchors
                       ORDER BY (1 - (embedding <=> %s)) - baseline DESC LIMIT 2""",
                    (result.embedding,),
                ).fetchall()
                row = conn.execute(
                    """INSERT INTO photos (workspace_id, title, photo_type, moods, colors, reasons, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
                    (
                        workspace, result.title, result.photo_type, [m["mood"] for m in moods],
                        result.colors, result.reasons, result.embedding,
                    ),
                ).fetchone()
                path = _photo_path(app.state.settings, row["id"])
                path.write_bytes(to_jpeg(photo))
        except Exception:
            if path:
                path.unlink(missing_ok=True)
            raise
        return _private_photo(request, row)

    @app.get("/api/photos/{photo_id}/image")
    def photo_image(photo_id: UUID, expires: int, signature: str):
        expected = _signature(app.state.settings, photo_id, expires)
        if expires < time.time() or not hmac.compare_digest(expected.encode(), signature.encode()):
            raise HTTPException(403, "This image link has expired.")
        path = _photo_path(app.state.settings, photo_id)
        if not path.exists():
            raise HTTPException(404, "Photo not found.")
        return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})

    @app.delete("/api/photos/{photo_id}")
    def delete_photo(photo_id: UUID, workspace: Workspace):
        with pool() as conn:
            conn.execute(
                """UPDATE shared_copies SET remove = true WHERE photo_id IN
                   (SELECT id FROM photos WHERE id = %s AND workspace_id = %s)""",
                (photo_id, workspace),
            )
            deleted = conn.execute(
                "DELETE FROM photos WHERE id = %s AND workspace_id = %s RETURNING id", (photo_id, workspace)
            ).fetchone()
            if not deleted:
                raise HTTPException(404, "Photo not found.")
            # A link with nothing left to show is switched off.
            conn.execute(
                """UPDATE shares s SET revoked_at = now() WHERE workspace_id = %s AND revoked_at IS NULL
                   AND NOT EXISTS (SELECT 1 FROM shared_copies c WHERE c.share_id = s.id AND NOT c.remove)""",
                (workspace,),
            )
        _photo_path(app.state.settings, photo_id).unlink(missing_ok=True)
        return {"copies_removed": remove_marked_copies(app)}

    @app.get("/api/shares")
    def list_shares(workspace: Workspace):
        with pool() as conn:
            rows = conn.execute(
                """SELECT slug, mood, expires_at, count(c.basepic_id) AS photos
                   FROM shares s LEFT JOIN shared_copies c ON c.share_id = s.id AND NOT c.remove
                   WHERE workspace_id = %s AND revoked_at IS NULL AND expires_at > now()
                   GROUP BY s.id ORDER BY s.created_at DESC""",
                (workspace,),
            ).fetchall()
        return rows

    @app.post("/api/shares", status_code=201)
    def create_share(body: ShareRequest, workspace: Workspace):
        ids = list(dict.fromkeys(body.photo_ids))
        with pool() as conn:
            rows = conn.execute(
                "SELECT id, reasons FROM photos WHERE workspace_id = %s AND id = ANY(%s)", (workspace, ids)
            ).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(404, "One of those photos no longer exists.")
        if any(row["reasons"] for row in rows):
            raise HTTPException(422, "A photo that may show a person, place or readable text can't be shared.")

        slug = secrets.token_urlsafe(12)
        expires_at = datetime.now(timezone.utc) + timedelta(days=body.expires_in_days)
        hosted = []
        try:
            for position, photo_id in enumerate(ids):
                with Image.open(_photo_path(app.state.settings, photo_id)) as private:
                    jpeg = to_jpeg(private.convert("RGB"), SHARED_EDGE)
                copy = app.state.basepic.upload(jpeg, f"photo-{position + 1}.jpg", body.expires_in_days)
                hosted.append((copy, photo_id, position))
            with pool() as conn:
                share = conn.execute(
                    """INSERT INTO shares (slug, workspace_id, mood, expires_at)
                       VALUES (%s, %s, %s, %s) RETURNING id""",
                    (slug, workspace, body.mood, expires_at),
                ).fetchone()
                _save_copies(conn, hosted, share["id"])
        except Exception as error:
            # Don't leave half a share behind on BasePic.
            with pool() as conn:
                _save_copies(conn, hosted, None)
            remove_marked_copies(app)
            if isinstance(error, (BasePicError, FileNotFoundError, psycopg.errors.ForeignKeyViolation)):
                raise HTTPException(502, "The link couldn't be created, so nothing was shared. Try again.") from error
            raise
        return {"slug": slug, "mood": body.mood, "expires_at": expires_at, "photos": len(ids)}

    def _save_copies(conn, hosted, share_id):
        for copy, photo_id, position in hosted:
            conn.execute(
                "INSERT INTO shared_copies VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (
                    copy.id, share_id, photo_id if share_id else None, position,
                    copy.image_url, copy.delete_key, share_id is None,
                ),
            )

    @app.delete("/api/shares/{slug}")
    def stop_share(slug: str, workspace: Workspace):
        with pool() as conn:
            share = conn.execute(
                """UPDATE shares SET revoked_at = now() WHERE slug = %s AND workspace_id = %s
                   AND revoked_at IS NULL RETURNING id""",
                (slug, workspace),
            ).fetchone()
            if not share:
                raise HTTPException(404, "That link is already off.")
            conn.execute("UPDATE shared_copies SET remove = true WHERE share_id = %s", (share["id"],))
        return {"copies_removed": remove_marked_copies(app)}

    @app.get("/api/shared/{slug}")
    def shared_album(slug: str):
        with pool() as conn:
            share = conn.execute(
                "SELECT * FROM shares WHERE slug = %s AND revoked_at IS NULL AND expires_at > now()", (slug,)
            ).fetchone()
            if not share:
                raise HTTPException(404, "This link has expired or was turned off.")
            rows = conn.execute(
                """SELECT p.*, c.image_url FROM shared_copies c JOIN photos p ON p.id = c.photo_id
                   WHERE c.share_id = %s AND NOT c.remove ORDER BY c.position""",
                (share["id"],),
            ).fetchall()
        return {
            "mood": share["mood"],
            "expires_at": share["expires_at"],
            "photos": [_public_photo(row) | {"src": row["image_url"]} for row in rows],
        }
