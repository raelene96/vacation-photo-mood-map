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
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pgvector.psycopg import register_vector
from PIL import Image
import httpx
import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import BaseModel, Field

from . import accounts, admin, chores, jobs, life, pets, shop, social, web
from .basepic import BasePic, BasePicError
from .config import Settings
from .images import SHARED_EDGE, BadImage, clean, gps, to_jpeg
from .places import SEARCH_KM, Place, PlacesError, Wikidata
from .security import MaybeUser, Vault, Workspace, client_key, hash_token, limit, uncount
from .solana import Rpc
from .vision import MOOD_BASELINES, Vision

log = logging.getLogger("moodmap")

SCHEMA = Path(__file__).parent.parent / "schema.sql"
MAX_UPLOAD_BYTES = 25 * 1024 * 1024
MAX_PHOTOS = 200
MAX_SHARED = 40
IMAGE_LINK_SECONDS = 6 * 3600
NEARBY_KM = 30
# Two photos this alike are offered as the same place. The owner always confirms.
SAME_PLACE_SIMILARITY = 0.80
LINKS_PER_HOUR = 5

# Only this site's own scripts can run. Styles need 'unsafe-inline' for Angular's own style tags.
CONTENT_POLICY = "; ".join([
    "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline' https://api.fontshare.com",
    "font-src 'self' https://cdn.fontshare.com", "img-src 'self' data: blob: https:", "connect-src 'self' blob:",
    "object-src 'none'", "base-uri 'self'", "form-action 'self'", "frame-ancestors 'none'",
])

Mood = Literal["all", "calm", "awe", "playful", "reflective", "textured", "surreal"]


class ShareRequest(BaseModel):
    photo_ids: list[UUID] = Field(min_length=1, max_length=MAX_SHARED)
    mood: Mood = "all"
    expires_in_days: Literal[1, 7, 30, 365] = 30


class PlaceSearch(BaseModel):
    name: str = Field(min_length=2, max_length=100)


class Position(BaseModel):
    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    explore: bool = False  # also ask Wikidata for public places close by


def create_app(
    settings: Settings | None = None,
    vision=None,
    basepic: BasePic | None = None,
    places: Wikidata | None = None,
    transport: httpx.BaseTransport | None = None,  # tests replace every outside service here
) -> FastAPI:
    settings = settings or Settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        settings.photo_dir.mkdir(parents=True, exist_ok=True)
        with psycopg.connect(settings.database_url) as conn:
            conn.execute(SCHEMA.read_text())
        app.state.pool = ConnectionPool(
            settings.database_url,
            configure=register_vector,
            check=ConnectionPool.check_connection,  # replaces connections lost when PostgreSQL restarts
            timeout=10,
            kwargs={"row_factory": dict_row},
            open=True,
        )
        app.state.vision = vision or Vision()
        app.state.basepic = basepic or BasePic(settings.basepic_url, settings.basepic_key)
        app.state.places = places or Wikidata()
        app.state.http = httpx.Client(transport=transport)
        app.state.rpc = Rpc(transport)
        app.state.vault = Vault(settings.secret_key, settings.secret_key_fixed)
        app.state.list_videos = social.list_videos
        with app.state.pool.connection() as conn:
            for mood, vector in app.state.vision.mood_vectors.items():
                conn.execute(
                    """INSERT INTO mood_anchors VALUES (%s, %s, %s) ON CONFLICT (mood)
                       DO UPDATE SET embedding = EXCLUDED.embedding, baseline = EXCLUDED.baseline""",
                    (mood, vector, MOOD_BASELINES[mood]),
                )
            life.seed_eco(conn)
        remove_marked_copies(app)
        scheduler = jobs.start(app) if settings.run_jobs else None
        yield
        if scheduler:
            scheduler.set()
        app.state.http.close()
        app.state.rpc.close()
        app.state.pool.close()
        app.state.basepic.close()
        app.state.places.close()

    docs = {"docs_url": None, "redoc_url": None, "openapi_url": None} if settings.secure else {}
    app = FastAPI(title="Travel Mood Map API", lifespan=lifespan, **docs)
    app.state.settings = settings

    @app.middleware("http")
    async def protect(request: Request, call_next):
        """Refuse changes started by another website, and set the browser's security rules."""
        origin = request.headers.get("origin")
        changes = request.method not in ("GET", "HEAD", "OPTIONS")
        same_site = origin and urlsplit(origin).netloc == request.headers.get("host")
        if changes and origin and not same_site and origin not in settings.allowed_origins:
            return JSONResponse({"detail": "This request came from another website."}, 403)
        response = await call_next(request)
        headers = response.headers
        headers["X-Content-Type-Options"] = "nosniff"
        headers["X-Frame-Options"] = "DENY"
        headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        headers["Permissions-Policy"] = "geolocation=(self), camera=(), microphone=()"
        if request.url.path.startswith("/api/"):
            headers.setdefault("Cache-Control", "no-store")
        elif settings.secure or request.url.path not in ("/docs", "/redoc"):
            headers["Content-Security-Policy"] = CONTENT_POLICY
            headers.setdefault("Cache-Control", "no-cache")
        if settings.secure:
            headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    @app.exception_handler(psycopg.OperationalError)
    def database_down(request: Request, error: psycopg.OperationalError):
        log.error("The database can't be reached: %s", error)
        return JSONResponse({"detail": "The site can't reach its database right now. Try again in a minute."}, 503)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )
    register_routes(app)
    for module in (accounts, chores, shop, social, life, pets, web, admin):
        app.include_router(module.router)
    if settings.web_dir.is_dir():  # the built website, on the same address as the API
        app.mount("/", StaticFiles(directory=settings.web_dir, html=True))
    return app


# --- helpers ---------------------------------------------------------------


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


def _private_photo(request: Request, row: dict, places: list[dict]) -> dict:
    # Rounding keeps the link stable for an hour, so the browser can cache the image.
    expires = int(time.time()) // 3600 * 3600 + IMAGE_LINK_SECONDS
    signature = _signature(request.app.state.settings, row["id"], expires)
    settings = request.app.state.settings
    base = settings.app_url if settings.secure else str(request.base_url).rstrip("/")
    return _public_photo(row) | {
        "id": str(row["id"]),
        "src": f"{base}/api/photos/{row['id']}/image?expires={expires}&signature={signature}",
        "created_at": row["created_at"].isoformat(),
        "reasons": row["reasons"],
        "places": places,
    }


def _save_places(conn, places: list[Place]) -> None:
    for place in places:
        conn.execute(
            """INSERT INTO places VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO UPDATE
               SET name = EXCLUDED.name, kind = EXCLUDED.kind, lat = EXCLUDED.lat,
                   lon = EXCLUDED.lon, website = EXCLUDED.website""",
            (place.id, place.name, place.kind, place.lat, place.lon, place.website),
        )


def _places_by_photo(conn, photo_ids: list[UUID]) -> dict[UUID, list[dict]]:
    grouped = {photo_id: [] for photo_id in photo_ids}
    for row in conn.execute(
        """SELECT photo_id, id, name, kind, recommended FROM photo_places JOIN places ON id = place_id
           WHERE photo_id = ANY(%s) ORDER BY recommended DESC, name""",
        (photo_ids,),
    ):
        grouped[row.pop("photo_id")].append(row)
    return grouped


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
    def create_workspace(request: Request):
        limit(app, "album", client_key(request), 30, timedelta(hours=1), "Too many new albums from here. Try again in {minutes} minutes.")
        token = secrets.token_urlsafe(32)
        with pool() as conn:
            conn.execute("INSERT INTO workspaces (token_hash) VALUES (%s)", (hash_token(token),))
        return {"token": token}

    @app.get("/api/photos")
    def list_photos(request: Request, workspace: Workspace):
        with pool() as conn:
            rows = conn.execute(
                "SELECT * FROM photos WHERE workspace_id = %s ORDER BY created_at, id", (workspace,)
            ).fetchall()
            places = _places_by_photo(conn, [row["id"] for row in rows])
        return [_private_photo(request, row, places[row["id"]]) for row in rows]

    @app.post("/api/photos", status_code=201)
    def add_photo(
        request: Request,
        workspace: Workspace,
        image: Annotated[UploadFile, File()],
        find_places: Annotated[bool, Form()] = False,
    ):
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
        lookup, places, background = _find_places(data, photo) if find_places else ("off", [], None)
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
                if background is not None:
                    places = _recognise(conn, background, workspace)
                    lookup = "found" if places else lookup
                else:
                    _save_places(conn, places)
                for place_id in [getattr(p, "id", p) for p in places]:
                    conn.execute(
                        "INSERT INTO photo_places (photo_id, place_id) VALUES (%s, %s)", (row["id"], place_id)
                    )
                matched = _places_by_photo(conn, [row["id"]])[row["id"]]
                path = _photo_path(app.state.settings, row["id"])
                path.write_bytes(to_jpeg(photo))
        except Exception:
            if path:
                path.unlink(missing_ok=True)
            raise
        return _private_photo(request, row, matched) | {"place_lookup": lookup}

    def _find_places(data: bytes, photo: Image.Image):
        """Use the photo's GPS once. Without it, return the background so it can be compared."""
        position, lookup = gps(data), "no_location"
        if position:
            try:
                places = app.state.places.near(*position)
                return "found" if places else "none", places, None
            except PlacesError:
                lookup = "unavailable"
        return lookup, [], app.state.vision.background(photo)

    def _recognise(conn, background, workspace: UUID) -> list[str]:
        """The recommended place whose background looks most like this one, if any is close.

        An influencer's photos are only compared with their own, so nobody else's can be matched to them.
        """
        row = conn.execute(
            """SELECT place_id, 1 - (background <=> %s) AS similarity FROM photo_places JOIN photos p ON p.id = photo_id
               WHERE recommended AND background IS NOT NULL AND (p.workspace_id = %s OR NOT EXISTS
                   (SELECT 1 FROM users u WHERE u.workspace_id = p.workspace_id AND u.role = 'influencer'))
               ORDER BY background <=> %s LIMIT 1""",
            (background, workspace, background),
        ).fetchone()
        return [row["place_id"]] if row and row["similarity"] >= SAME_PLACE_SIMILARITY else []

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
            # Without an account, a link with nothing left to show is switched off. Account holders keep theirs until they delete it.
            conn.execute(
                """UPDATE shares s SET revoked_at = now() WHERE workspace_id = %s AND revoked_at IS NULL
                   AND NOT EXISTS (SELECT 1 FROM shared_copies c WHERE c.share_id = s.id AND NOT c.remove)
                   AND NOT EXISTS (SELECT 1 FROM users u WHERE u.workspace_id = s.workspace_id)""",
                (workspace,),
            )
        _photo_path(app.state.settings, photo_id).unlink(missing_ok=True)
        return {"copies_removed": remove_marked_copies(app)}

    @app.post("/api/places/search")
    def search_places(body: PlaceSearch, workspace: Workspace):
        try:
            places = app.state.places.search(body.name.strip())
        except PlacesError as error:
            raise HTTPException(503, str(error)) from error
        with pool() as conn:
            _save_places(conn, places)
        return [{"id": p.id, "name": p.name, "kind": p.kind} for p in places]

    @app.put("/api/photos/{photo_id}/places/{place_id}")
    def recommend_place(photo_id: UUID, place_id: str, workspace: Workspace):
        _require_photo(photo_id, workspace)
        try:
            with Image.open(_photo_path(app.state.settings, photo_id)) as private:
                background = app.state.vision.background(private.convert("RGB"))
            with pool() as conn:
                conn.execute(
                    """INSERT INTO photo_places VALUES (%s, %s, true, %s) ON CONFLICT (photo_id, place_id)
                       DO UPDATE SET recommended = true, background = EXCLUDED.background""",
                    (photo_id, place_id, background),
                )
                return _places_by_photo(conn, [photo_id])[photo_id]
        except (FileNotFoundError, psycopg.errors.ForeignKeyViolation) as error:
            raise HTTPException(404, "That photo or place no longer exists.") from error

    @app.delete("/api/photos/{photo_id}/places/{place_id}")
    def withdraw_place(photo_id: UUID, place_id: str, workspace: Workspace):
        _require_photo(photo_id, workspace)
        with pool() as conn:
            conn.execute(
                """UPDATE photo_places SET recommended = false, background = NULL
                   WHERE photo_id = %s AND place_id = %s""",
                (photo_id, place_id),
            )
            return _places_by_photo(conn, [photo_id])[photo_id]

    def _require_photo(photo_id: UUID, workspace: UUID) -> None:
        with pool() as conn:
            if not conn.execute(
                "SELECT 1 FROM photos WHERE id = %s AND workspace_id = %s", (photo_id, workspace)
            ).fetchone():
                raise HTTPException(404, "Photo not found.")

    @app.post("/api/places/nearby")
    def nearby_places(position: Position, request: Request):
        """Recommended places around someone. Their position is rounded and never stored.

        With `explore`, public parks, museums and similar places close by are added.
        """
        lat, lon = round(position.lat, 2), round(position.lon, 2)
        with pool() as conn:
            found = conn.execute(
                """SELECT id, name, kind, lat, lon, website FROM (
                       SELECT *, 12742 * asin(least(1, sqrt(
                           sin(radians(lat - %(lat)s) / 2) ^ 2 + cos(radians(lat)) * cos(radians(%(lat)s))
                           * sin(radians(lon - %(lon)s) / 2) ^ 2))) AS km
                       FROM places
                       WHERE EXISTS (SELECT 1 FROM photo_places WHERE place_id = places.id AND recommended)
                   ) nearby WHERE km <= %(limit)s ORDER BY km LIMIT 100""",
                {"lat": lat, "lon": lon, "limit": NEARBY_KM},
            ).fetchall()
        found = [place | {"recommended": True} for place in found]
        if position.explore:
            limit(app, "explore", client_key(request), 60, timedelta(hours=1), "Wait {minutes} minutes for more suggestions.")
            try:
                public = app.state.places.near(lat, lon, within=SEARCH_KM, most=30)
            except PlacesError:
                public = []  # people's own recommendations still work
            known = {place["id"] for place in found}
            found += [vars(place) | {"recommended": False} for place in public if place.id not in known]
        return found

    @app.get("/api/shares")
    def list_shares(workspace: Workspace):
        with pool() as conn:
            rows = conn.execute(
                """SELECT slug, mood, expires_at, s.created_at, count(c.basepic_id) AS photos
                   FROM shares s LEFT JOIN shared_copies c ON c.share_id = s.id AND NOT c.remove
                   WHERE workspace_id = %s AND revoked_at IS NULL AND expires_at > now()
                   GROUP BY s.id ORDER BY s.created_at DESC""",
                (workspace,),
            ).fetchall()
        return rows

    @app.post("/api/shares", status_code=201)
    def create_share(body: ShareRequest, request: Request, workspace: Workspace, user: MaybeUser):
        ids = list(dict.fromkeys(body.photo_ids))
        with pool() as conn:
            rows = conn.execute(
                "SELECT id, reasons FROM photos WHERE workspace_id = %s AND id = ANY(%s)", (workspace, ids)
            ).fetchall()
        if len(rows) != len(ids):
            raise HTTPException(404, "One of those photos no longer exists.")
        # Influencers see the warnings and tick each flagged photo themselves.
        if any(row["reasons"] for row in rows) and not (user and user["role"] == "influencer"):
            raise HTTPException(422, "A photo that may show a person, place or readable text can't be shared.")

        # Counted per account, or per visitor without one, so people sharing a network don't use up each other's links.
        again = "You can make 5 links an hour. Try again in {minutes} minutes."
        counted = limit(app, "share", str(user["id"]) if user else client_key(request), LINKS_PER_HOUR, timedelta(hours=1), again)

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
            # Don't leave half a share behind on BasePic, or use up someone's allowance.
            uncount(app, counted)
            with pool() as conn:
                _save_copies(conn, hosted, None)
            remove_marked_copies(app)
            if isinstance(error, (BasePicError, FileNotFoundError, psycopg.errors.ForeignKeyViolation)):
                raise HTTPException(502, "The link couldn't be created, so nothing was shared. Try again.") from error
            raise
        return {"slug": slug, "mood": body.mood, "expires_at": expires_at, "created_at": datetime.now(timezone.utc), "photos": len(ids)}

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

    # The admin page deletes albums and photos through the same code as their owners.
    app.state.stop_share, app.state.delete_photo = stop_share, delete_photo

    @app.get("/api/shared/{slug}")
    def shared_album(slug: str, user: MaybeUser):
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
            owner = conn.execute(
                "SELECT * FROM users WHERE workspace_id = %s AND disabled_at IS NULL", (share["workspace_id"],)
            ).fetchone()
            role = owner["role"] if owner and owner["role"] != "admin" else "regular"
            socials = social.pages(conn, owner["id"]) if role == "influencer" else []
            shop.remember(
                conn, user, owner["id"] if owner else None, "album", slug, role, f"{share['mood'].title()} album, {len(rows)} photos"
            )
            store = shop.card(conn, owner["id"]) if role == "craft" else None
            pet = pets.for_visitors(app, conn, owner) if owner else None
        return {
            "owner": {  # never a name, email or wallet, unless a shop chose to publish them
                "role": role, "icon": f"/api/images/{owner['icon_id']}" if owner and owner["icon_id"] else None,
                "socials": socials, "reels": any(page["reels"] for page in socials), "shop": store,
                "pet": pet and {"version": pet["version"], "mine": bool(user) and user["id"] == owner["id"]},
            },
            "mood": share["mood"],
            "expires_at": share["expires_at"],
            "photos": [_public_photo(row) | {"src": row["image_url"]} for row in rows],
        }
