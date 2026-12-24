"""API tests against a real PostgreSQL + pgvector database, with BasePic faked.

Set TEST_DATABASE_URL to use a different database. Its tables are dropped first.
"""

from __future__ import annotations

import io
import os

import httpx
import numpy as np
import psycopg
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app.basepic import BasePic
from app.config import Settings
from app.main import create_app
from app.vision import MOOD_PROMPTS, Analysis

DATABASE = os.getenv("TEST_DATABASE_URL", "postgresql://moodmap:moodmap@localhost:5432/moodmap_test")
RED, BLUE = (200, 20, 20), (20, 20, 200)


class FakeVision:
    """Red photos contain a face; blue photos are clear."""

    mood_vectors = {m: np.eye(512, dtype=np.float32)[i] for i, m in enumerate(MOOD_PROMPTS)}
    broken = False

    def analyze(self, image):
        if self.broken:
            raise RuntimeError("detector failed")
        red = image.getpixel((1, 1))[0] > 100
        vector = np.zeros(512, dtype=np.float32)
        vector[:2] = 0.9, 0.4
        return Analysis(vector, "Clouds", "nature", ["sky", "chalk", "sand"], ["face"] if red else [])


class FakeBasePic:
    def __init__(self):
        self.images, self.uploads, self.fail_after, self.fail_delete = {}, [], None, False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            if self.fail_after is not None and len(self.uploads) >= self.fail_after:
                return httpx.Response(500, json={"error": "no"})
            self.uploads.append(request.read())
            key = f"img{len(self.uploads)}"
            self.images[key] = "key-" + key
            return httpx.Response(
                201, json={"id": key, "image_url": f"https://cdn/{key}.jpg", "delete_key": "key-" + key}
            )
        key = request.url.path.rsplit("/", 1)[1]
        assert request.headers["X-Delete-Key"] == "key-" + key
        if self.fail_delete:
            return httpx.Response(500)
        self.images.pop(key, None)
        return httpx.Response(200, json={})


@pytest.fixture
def remote():
    return FakeBasePic()


@pytest.fixture
def vision():
    return FakeVision()


@pytest.fixture
def client(tmp_path, remote, vision):
    with psycopg.connect(DATABASE) as conn:
        conn.execute("DROP TABLE IF EXISTS shared_copies, shares, photos, mood_anchors, workspaces")
    settings = Settings(database_url=DATABASE, photo_dir=tmp_path / "photos")
    basepic = BasePic("https://basepic.test", transport=httpx.MockTransport(remote))
    app = create_app(settings, vision, basepic)
    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client


@pytest.fixture
def auth(client):
    return new_album(client)


def new_album(client):
    return {"Authorization": "Bearer " + client.post("/api/workspaces").json()["token"]}


def jpeg(color=BLUE, exif=None, size=(80, 60)):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "JPEG", **({"exif": exif} if exif else {}))
    return buffer.getvalue()


def upload(client, auth, data, name="Grandmas-house-Pasadena.jpg"):
    return client.post("/api/photos", headers=auth, files={"image": (name, data, "image/jpeg")})


def share(client, auth, ids, **extra):
    return client.post("/api/shares", headers=auth, json={"photo_ids": ids, **extra})


def test_upload_uses_pgvector_moods_and_strips_metadata(client, auth, tmp_path, remote):
    exif = Image.Exif()
    exif[0x010F] = "SecretCamera"
    exif[0x0112] = 6  # rotated 90 degrees
    exif.get_ifd(0x8825)[1] = "N"
    response = upload(client, auth, jpeg(exif=exif))
    assert response.status_code == 201
    photo = response.json()
    assert photo["moods"] == ["calm", "awe"]
    assert "Pasadena" not in response.text
    stored = next((tmp_path / "photos").iterdir()).read_bytes()
    assert b"SecretCamera" not in stored
    saved = Image.open(io.BytesIO(stored))
    assert not saved.getexif() and saved.size == (60, 80)
    assert remote.uploads == []  # uploading alone sends nothing to BasePic


def test_rejects_files_that_are_not_photos(client, auth):
    assert upload(client, auth, b"<svg onload=alert(1)>").status_code == 415
    assert client.get("/api/photos", headers=auth).json() == []


def test_detector_failure_stores_nothing(client, auth, vision, tmp_path):
    vision.broken = True
    assert upload(client, auth, jpeg()).status_code == 500
    assert client.get("/api/photos", headers=auth).json() == []
    assert list((tmp_path / "photos").iterdir()) == []


def test_albums_are_private(client, auth):
    photo = upload(client, auth, jpeg()).json()
    other = new_album(client)
    assert client.get("/api/photos").status_code == 401
    assert client.get("/api/photos", headers=other).json() == []
    assert client.delete(f"/api/photos/{photo['id']}", headers=other).status_code == 404
    assert share(client, other, [photo["id"]]).status_code == 404
    assert client.get(photo["src"]).status_code == 200
    assert client.get(f"/api/photos/{photo['id']}/image?expires=9999999999&signature=bad").status_code == 403


def test_flagged_photo_cannot_be_shared(client, auth, remote):
    good, bad = upload(client, auth, jpeg()).json(), upload(client, auth, jpeg(RED)).json()
    assert bad["reasons"] == ["face"]
    assert share(client, auth, [good["id"], bad["id"]]).status_code == 422
    assert remote.uploads == []


def test_share_then_stop(client, auth, remote):
    photo = upload(client, auth, jpeg()).json()
    created = share(client, auth, [photo["id"]], mood="calm", expires_in_days=7).json()
    public = client.get(f"/api/shared/{created['slug']}")
    body = public.json()
    assert body["mood"] == "calm" and body["photos"][0]["src"] == "https://cdn/img1.jpg"
    assert set(body["photos"][0]) == {"title", "type", "moods", "colors", "caption", "src"}
    assert photo["id"] not in public.text and "key-" not in public.text
    assert b"Pasadena" not in remote.uploads[0] and b"photo-1.jpg" in remote.uploads[0]

    stopped = client.delete(f"/api/shares/{created['slug']}", headers=auth)
    assert stopped.json() == {"copies_removed": True}
    assert remote.images == {}
    assert client.get(f"/api/shared/{created['slug']}").status_code == 404


def test_failed_share_cleans_up(client, auth, remote):
    ids = [upload(client, auth, jpeg()).json()["id"] for _ in range(2)]
    remote.fail_after = 1
    assert share(client, auth, ids).status_code == 502
    assert remote.images == {}
    assert client.get("/api/shares", headers=auth).json() == []


def test_deleting_a_photo_removes_its_shared_copy(client, auth, remote):
    ids = [upload(client, auth, jpeg()).json()["id"] for _ in range(2)]
    slug = share(client, auth, ids).json()["slug"]
    client.delete(f"/api/photos/{ids[0]}", headers=auth)
    assert len(client.get(f"/api/shared/{slug}").json()["photos"]) == 1
    client.delete(f"/api/photos/{ids[1]}", headers=auth)
    assert client.get(f"/api/shared/{slug}").status_code == 404
    assert remote.images == {}


def test_failed_delete_turns_link_off_and_retries(client, auth, remote):
    ids = [upload(client, auth, jpeg()).json()["id"] for _ in range(2)]
    first, second = (share(client, auth, [i]).json()["slug"] for i in ids)
    remote.fail_delete = True
    assert client.delete(f"/api/shares/{first}", headers=auth).json() == {"copies_removed": False}
    assert client.get(f"/api/shared/{first}").status_code == 404
    remote.fail_delete = False
    assert client.delete(f"/api/shares/{second}", headers=auth).json() == {"copies_removed": True}
    assert remote.images == {}


def test_expired_link_is_closed(client, auth):
    photo = upload(client, auth, jpeg()).json()
    slug = share(client, auth, [photo["id"]]).json()["slug"]
    with psycopg.connect(DATABASE) as conn:
        conn.execute("UPDATE shares SET expires_at = now() - interval '1 minute'")
    assert client.get(f"/api/shared/{slug}").status_code == 404
