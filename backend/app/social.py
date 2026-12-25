"""Social pages and short videos that influencers link to.

Previews come from what each platform publishes: yt-dlp lists for YouTube and TikTok,
the official Instagram API when the owner adds a token, and Open Graph tags elsewhere.
No video is downloaded. A preview is a title, a cover image and a link to the original.
"""

from __future__ import annotations

import html
import logging
import re
from datetime import timedelta
from html.parser import HTMLParser
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import UUID

import httpx
import psycopg
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from .common import Text, background, save_image
from .images import BadImage, clean
from .security import InfluencerUser, client_key, limit, save_user_secret, user_secret

log = logging.getLogger("moodmap")
router = APIRouter(prefix="/api")

HOSTS = {
    "youtube.com": "YouTube", "youtu.be": "YouTube", "tiktok.com": "TikTok", "instagram.com": "Instagram",
    "facebook.com": "Facebook", "x.com": "X", "twitter.com": "X", "threads.net": "Threads", "threads.com": "Threads",
    "pinterest.com": "Pinterest",
}
# The server only ever downloads covers from the platforms' own image hosts.
COVER_HOSTS = (
    "ytimg.com", "googleusercontent.com", "ggpht.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com",
    "cdninstagram.com", "fbcdn.net", "twimg.com", "pinimg.com",
)
MAX_SOCIALS, MAX_REELS, MAX_BYTES = 10, 30, 4 * 1024 * 1024
INSTAGRAM = "https://graph.instagram.com/v27.0/me/media"
AGENT = "Mozilla/5.0 (compatible; TravelMoodMap/1.0; +https://travelmoodmap.com)"


class LinkBody(BaseModel):
    url: Text(500, 5)


class TokenBody(BaseModel):
    token: Text(1000, 20)


class Seen(BaseModel):
    exclude: list[UUID] = Field(default=[], max_length=60)


def _under(host: str, domains) -> str | None:
    return next((d for d in domains if host == d or host.endswith("." + d)), None)


def read_link(value: str) -> tuple[str, str]:
    """Platform and tidy address. Only known platforms are accepted, always over https."""
    parts = urlsplit(value if "://" in value else "https://" + value)
    domain = _under((parts.hostname or "").lower(), HOSTS)
    path = re.sub(r"/+", "/", parts.path).rstrip("/")
    if parts.scheme not in ("http", "https") or parts.username or not domain or (not path and not parts.query):
        raise HTTPException(422, "Use a link to a page on YouTube, TikTok, Instagram, Facebook, X, Threads or Pinterest.")
    if HOSTS[domain] == "YouTube":
        video = path[1:] if domain == "youtu.be" else (parse_qs(parts.query).get("v") or [""])[0]
        if video:
            path = f"/shorts/{re.sub(r'[^A-Za-z0-9_-]', '', video)}"
        domain = "youtube.com"
        path = re.sub(r"/(shorts|videos|featured|streams)$", "", path)
    return HOSTS[domain], f"https://www.{domain}{path}" if domain != "x.com" else f"https://x.com{path}"


def is_video(platform: str, url: str) -> bool:
    path = urlsplit(url).path
    return bool({
        "YouTube": re.match(r"^/shorts/[\w-]{6,}$", path), "TikTok": re.search(r"/video/\d+", path),
        "Instagram": re.search(r"/(reel|reels|p)/[\w-]+", path), "Facebook": re.search(r"/(reel|videos|watch|share)/", path + "/"),
        "X": re.search(r"/status/\d+", path), "Threads": re.search(r"/post/", path), "Pinterest": re.search(r"/pin/", path),
    }[platform])


# --- reading previews -----------------------------------------------------------------


class _Tags(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found: dict[str, str] = {}

    def handle_starttag(self, tag, attrs):
        if tag == "meta":
            a = dict(attrs)
            name, value = a.get("property") or a.get("name"), a.get("content")
            if name and value:
                self.found.setdefault(name, value)


def _get(app, url: str, hosts) -> tuple[bytes, str]:
    """Download up to MAX_BYTES, checking the host again after every redirect."""
    for _ in range(4):
        parts = urlsplit(url)
        if parts.scheme != "https" or not _under(parts.hostname or "", hosts):
            break
        with app.state.http.stream("GET", url, headers={"User-Agent": AGENT, "Accept-Language": "en-US"}, timeout=15) as response:
            if response.is_redirect:
                url = urljoin(url, response.headers["location"])
                continue
            response.raise_for_status()
            data = b""
            for chunk in response.iter_bytes():
                data += chunk
                if len(data) > MAX_BYTES:
                    break
            return data[:MAX_BYTES], url
    raise httpx.InvalidURL("not an allowed address")


def open_graph(app, url: str) -> dict:
    """Title, description and image, or {} when the platform shows visitors a sign-in page."""
    try:
        data, landed = _get(app, url, HOSTS)
    except (httpx.HTTPError, httpx.InvalidURL):
        return {}
    if re.search(r"/(login|accounts|consent)", urlsplit(landed).path):
        return {}
    tags = _Tags()
    tags.feed(data.decode("utf-8", "replace"))
    title = html.unescape(tags.found.get("og:title", "")).strip()
    if not title or title.lower() in ("instagram", "facebook", "x", "tiktok", "threads", "log in to facebook"):
        return {}
    return {
        "title": title[:200], "description": html.unescape(tags.found.get("og:description", "")).strip()[:300],
        "image": tags.found.get("og:image", ""),
    }


def _cover(app, conn, url: str | None):
    if not url:
        return None
    try:
        return save_image(conn, clean(_get(app, url, COVER_HOSTS)[0]), 640)
    except (httpx.HTTPError, httpx.InvalidURL, BadImage):
        return None


def list_videos(url: str) -> dict:
    """Newest short videos on a public YouTube or TikTok page."""
    from yt_dlp import YoutubeDL  # slow to import, and only needed here

    options = {
        "extract_flat": True, "playlistend": MAX_REELS, "skip_download": True, "quiet": True, "no_warnings": True,
        "ignoreerrors": True, "socket_timeout": 15, "cachedir": False,
        "compat_opts": {"no-certifi"},  # trust the same certificates as the rest of the system
    }
    if "youtube.com" in url:
        url += "/shorts"
    with YoutubeDL(options) as reader:
        return reader.extract_info(url, download=False) or {}


def refresh(app, social_id: UUID) -> None:
    """Update one page's preview and its list of reels. Runs in the background."""
    try:
        _refresh(app, social_id)
    except Exception as error:  # a platform change must not leave the page stuck on "loading"
        log.warning("A social page couldn't be read: %s", type(error).__name__)
        with app.state.pool.connection() as conn:
            conn.execute(
                "UPDATE socials SET status = 'limited', checked_at = now(), note = %s WHERE id = %s",
                ("This page couldn't be read just now. It will be tried again.", social_id),
            )


def _refresh(app, social_id: UUID) -> None:
    with app.state.pool.connection() as conn:
        social = conn.execute("SELECT * FROM socials WHERE id = %s", (social_id,)).fetchone()
    if not social:
        return
    platform, videos, page = social["platform"], [], {}
    if platform in ("YouTube", "TikTok"):
        found = app.state.list_videos(social["url"])
        for entry in found.get("entries") or []:
            if not entry or not entry.get("id"):
                continue
            covers = [t.get("url") for t in entry.get("thumbnails") or [] if t.get("url")]
            link = f"https://www.youtube.com/shorts/{entry['id']}" if platform == "YouTube" else entry.get("url") or ""
            videos.append({"url": link, "title": entry.get("title"), "cover": covers[-1] if covers else None})
        page["title"] = found.get("channel") or found.get("uploader") or ""
        images = [t.get("url") for t in found.get("thumbnails") or [] if t.get("url")]
        page["image"] = images[-1] if images else ""
    elif platform == "Instagram" and (token := user_secret(app, social["user_id"], "instagram")):
        videos = _instagram(app, token)
    page = open_graph(app, social["url"]) | {k: v for k, v in page.items() if v}
    if not page.get("image") and videos:
        page["image"] = videos[0]["cover"]

    with app.state.pool.connection() as conn:
        known = {r["url"] for r in conn.execute("SELECT url FROM reels WHERE user_id = %s", (social["user_id"],))}
    for video in videos[:MAX_REELS]:
        if video["url"].startswith("https://") and video["url"] not in known:
            with app.state.pool.connection() as conn:
                _add_reel(app, conn, social, video["url"], video["title"], video["cover"], manual=False)
    with app.state.pool.connection() as conn:
        # Keep the newest ones from the platform; links the owner added by hand always stay.
        if videos:
            conn.execute(
                "DELETE FROM reels WHERE social_id = %s AND NOT manual AND NOT (url = ANY(%s))", (social_id, [v["url"] for v in videos])
            )
        count = conn.execute("SELECT count(*) AS n FROM reels WHERE social_id = %s", (social_id,)).fetchone()["n"]
        if platform in ("YouTube", "TikTok"):
            hint = "" if count else "No short videos were found. Add links to them below."
        elif count:
            hint = ""
        else:
            hint = f"{platform} doesn't list its videos publicly, so add links to your reels below."
        conn.execute(
            """UPDATE socials SET status = %s, note = %s, title = %s, description = %s, image_id = coalesce(%s, image_id), checked_at = now()
               WHERE id = %s""",
            ("ready" if page or count else "limited", hint, page.get("title") or social["title"],
             page.get("description") or social["description"], _cover(app, conn, page.get("image")), social_id),
        )


def _instagram(app, token: str) -> list[dict]:
    response = app.state.http.get(
        INSTAGRAM, timeout=20,
        params={"fields": "id,caption,media_type,thumbnail_url,permalink", "limit": 50, "access_token": token},
    )
    if response.is_error:
        raise RuntimeError("instagram refused")  # never raise_for_status: its message holds the token
    return [
        {"url": m["permalink"], "title": (m.get("caption") or "").split("\n")[0][:200], "cover": m.get("thumbnail_url")}
        for m in response.json().get("data", []) if m.get("media_type") == "VIDEO"
    ]


def _add_reel(app, conn, social: dict, url: str, title: str | None, cover: str | None, manual: bool):
    return conn.execute(
        """INSERT INTO reels (user_id, social_id, platform, url, title, image_id, manual) VALUES (%s, %s, %s, %s, %s, %s, %s)
           ON CONFLICT (user_id, url) DO NOTHING RETURNING *""",
        (social["user_id"], social["id"], social["platform"], url, (title or "").strip()[:200] or f"Video on {social['platform']}",
         _cover(app, conn, cover), manual),
    ).fetchone()


# --- routes ---------------------------------------------------------------------------------


def _reel(row: dict) -> dict:
    return {
        "id": str(row["id"]), "platform": row["platform"], "url": row["url"], "title": row["title"],
        "image": row["image_id"] and f"/api/images/{row['image_id']}",
    }


def pages(conn, user_id: UUID, private: bool = False) -> list[dict]:
    rows = conn.execute(
        """SELECT s.*, (SELECT count(*) FROM reels WHERE social_id = s.id) AS reels FROM socials s
           WHERE user_id = %s ORDER BY position, checked_at NULLS LAST""",
        (user_id,),
    ).fetchall()
    return [
        {
            "id": str(r["id"]), "platform": r["platform"], "url": r["url"], "title": r["title"], "description": r["description"],
            "image": r["image_id"] and f"/api/images/{r['image_id']}", "reels": r["reels"],
        } | ({"status": r["status"], "note": r["note"]} if private else {})
        for r in rows
    ]


@router.get("/socials")
def my_pages(request: Request, user: InfluencerUser):
    with request.app.state.pool.connection() as conn:
        manual = conn.execute("SELECT * FROM reels WHERE user_id = %s AND manual ORDER BY created_at DESC", (user["id"],)).fetchall()
        found = pages(conn, user["id"], private=True)
    return {"socials": found, "manual_reels": [_reel(r) for r in manual], "instagram_token": bool(user_secret(request.app, user["id"], "instagram"))}


@router.post("/socials", status_code=201)
def add_page(body: LinkBody, request: Request, user: InfluencerUser):
    app = request.app
    platform, url = read_link(body.url)
    if is_video(platform, url):
        raise HTTPException(422, "That is a single video. Add your page here, and videos in the reels section.")
    limit(app, "social", str(user["id"]), 20, timedelta(hours=1), "Wait {minutes} minutes before adding more.")
    try:
        with app.state.pool.connection() as conn:
            count = conn.execute("SELECT count(*) AS n FROM socials WHERE user_id = %s", (user["id"],)).fetchone()["n"]
            if count >= MAX_SOCIALS:
                raise HTTPException(409, f"You can link up to {MAX_SOCIALS} pages.")
            row = conn.execute(
                "INSERT INTO socials (user_id, platform, url, title, position) VALUES (%s, %s, %s, %s, %s) RETURNING id",
                (user["id"], platform, url, urlsplit(url).path.strip("/")[:100] or platform, count),
            ).fetchone()
    except psycopg.errors.UniqueViolation as error:
        raise HTTPException(409, "That page is already on your list.") from error
    background.submit(refresh, app, row["id"])
    return my_pages(request, user)


@router.post("/socials/{social_id}/refresh")
def refresh_page(social_id: UUID, request: Request, user: InfluencerUser):
    app = request.app
    limit(app, "social-refresh", str(user["id"]), 20, timedelta(hours=1), "Wait {minutes} minutes before refreshing again.")
    with app.state.pool.connection() as conn:
        if conn.execute(
            "UPDATE socials SET status = 'loading' WHERE id = %s AND user_id = %s RETURNING 1", (social_id, user["id"])
        ).fetchone():
            background.submit(refresh, app, social_id)
    return my_pages(request, user)


@router.delete("/socials/{social_id}")
def remove_page(social_id: UUID, request: Request, user: InfluencerUser):
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM socials WHERE id = %s AND user_id = %s", (social_id, user["id"]))
    return my_pages(request, user)


@router.put("/socials/instagram-token")
def save_token(body: TokenBody, request: Request, user: InfluencerUser):
    app = request.app
    try:
        _instagram(app, body.token)
    except (httpx.HTTPError, RuntimeError, ValueError) as error:
        raise HTTPException(422, "Instagram refused that token. It needs a professional account, and tokens expire after 60 days.") from error
    with app.state.pool.connection() as conn:
        save_user_secret(app, conn, user["id"], "instagram", body.token)
        rows = conn.execute("SELECT id FROM socials WHERE user_id = %s AND platform = 'Instagram'", (user["id"],)).fetchall()
    for row in rows:
        background.submit(refresh, app, row["id"])
    return my_pages(request, user)


@router.delete("/socials/instagram-token")
def forget_token(request: Request, user: InfluencerUser):
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM user_secrets WHERE user_id = %s AND key = 'instagram'", (user["id"],))
    return my_pages(request, user)


@router.post("/reels", status_code=201)
def add_reel(body: LinkBody, request: Request, user: InfluencerUser):
    app = request.app
    platform, url = read_link(body.url)
    if not is_video(platform, url):
        raise HTTPException(422, "That isn't a link to a single video or reel.")
    limit(app, "reel", str(user["id"]), 40, timedelta(hours=1), "Wait {minutes} minutes before adding more.")
    with app.state.pool.connection() as conn:
        social = conn.execute(
            "SELECT * FROM socials WHERE user_id = %s AND platform = %s ORDER BY position LIMIT 1", (user["id"], platform)
        ).fetchone()
    if not social:
        raise HTTPException(409, f"Add your {platform} page first, then its videos.")
    page = open_graph(app, url)
    with app.state.pool.connection() as conn:
        if not _add_reel(app, conn, social, url, page.get("title"), page.get("image"), manual=True):
            raise HTTPException(409, "That video is already in your reels.")
    return my_pages(request, user)


@router.delete("/reels/{reel_id}")
def remove_reel(reel_id: UUID, request: Request, user: InfluencerUser):
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM reels WHERE id = %s AND user_id = %s", (reel_id, user["id"]))
    return my_pages(request, user)


@router.post("/shared/{slug}/reel")
def random_reel(slug: str, body: Seen, request: Request):
    """One random reel the visitor hasn't seen. Each linked page is equally likely."""
    app = request.app
    limit(app, "reels", client_key(request), 240, timedelta(minutes=10), "That's a lot of reels. Wait {minutes} minutes.")
    with app.state.pool.connection() as conn:
        for skip in (body.exclude, body.exclude[-5:], []):  # start over once everything was seen
            row = conn.execute(
                """SELECT * FROM (SELECT DISTINCT ON (r.social_id) r.* FROM reels r JOIN users u ON u.id = r.user_id
                       JOIN shares s ON s.workspace_id = u.workspace_id
                       WHERE s.slug = %s AND s.revoked_at IS NULL AND s.expires_at > now() AND u.role = 'influencer'
                         AND NOT (r.id = ANY(%s)) ORDER BY r.social_id, random()) one_each ORDER BY random() LIMIT 1""",
                (slug, skip),
            ).fetchone()
            if row:
                return _reel(row)
    raise HTTPException(404, "There are no reels here yet.")


def refresh_stale(app) -> str:
    with app.state.pool.connection() as conn:
        rows = conn.execute(
            """SELECT id FROM socials WHERE checked_at < now() - interval '1 day'
               OR (checked_at IS NULL AND status = 'loading') ORDER BY checked_at NULLS FIRST LIMIT 10"""
        ).fetchall()
    for row in rows:
        refresh(app, row["id"])
    return f"{len(rows)} refreshed"
