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
from app.places import Wikidata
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


    def embed(self, image):
        vector = np.zeros(512, dtype=np.float32)
        vector[2 if image.getpixel((1, 1))[0] > 100 else 0] = 1
        return vector

    # Red icons look like a character, others like a logo.
    pet_vectors = {"limbed": np.eye(512, dtype=np.float32)[[2]], "round": np.eye(512, dtype=np.float32)[[0]]}
    portrait = False

    def background(self, image):
        return None if self.portrait else self.analyze(image).embedding


class FakeWikidata:
    """One park at 34.150, -118.140 and one library further away."""

    down = False

    def __init__(self):
        self.requests = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request.url.params)
        if self.down:
            return httpx.Response(429)
        if request.url.params.get("action") == "wbsearchentities":
            return httpx.Response(200, json={"search": [{"id": "Q1"}]})
        row = lambda i, name, kind, lat, lon: {  # noqa: E731
            "item": {"value": f"http://x/{i}"}, "itemLabel": {"value": name},
            "kind": {"value": f"http://x/{kind}"}, "loc": {"value": f"Point({lon} {lat})"},
            "site": {"value": "javascript:alert(1)"},
        }
        rows = [row("Q1", "Central Park", "Q22698", 34.150, -118.140), row("Q2", "Q2", "Q7075", 34.150, -118.140),
                row("Q3", "Far Library", "Q7075", 34.170, -118.140)]
        if "VALUES ?item" in request.url.params["query"]:
            rows = rows[:1]  # a name search only returns the places it asked about
        return httpx.Response(200, json={"results": {"bindings": rows}})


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
def wikidata():
    return FakeWikidata()


def make_app(tmp_path, remote, vision, wikidata, outside=None, **options):
    with psycopg.connect(DATABASE) as conn:
        tables = [row[0] for row in conn.execute("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")]
        if tables:
            conn.execute(f"DROP TABLE {', '.join(tables)} CASCADE")
    options = {"secret_key": "test-secret-" * 4, "run_jobs": False, "check_email_dns": False, "web_dir": tmp_path / "no-site"} | options
    settings = Settings(database_url=DATABASE, photo_dir=tmp_path / "photos", **options)
    basepic = BasePic("https://basepic.test", transport=httpx.MockTransport(remote))
    outside = outside or (lambda request: httpx.Response(500))
    return create_app(settings, vision, basepic, Wikidata(httpx.MockTransport(wikidata)), httpx.MockTransport(outside))


@pytest.fixture
def client(tmp_path, remote, vision, wikidata):
    with TestClient(make_app(tmp_path, remote, vision, wikidata), raise_server_exceptions=False) as test_client:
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


def gps_exif(lat=(34, 9, 1.234), lon=(118, 8, 25.678)):
    exif = Image.Exif()
    exif[0x8825] = {1: "N", 2: lat, 3: "W", 4: lon}
    return exif


def upload(client, auth, data, name="Grandmas-house-Pasadena.jpg", **form):
    return client.post("/api/photos", headers=auth, files={"image": (name, data, "image/jpeg")}, data=form)


def nearby(client, lat=34.1512, lon=-118.1423):
    return client.post("/api/places/nearby", json={"lat": lat, "lon": lon}).json()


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


def test_places_are_only_looked_up_when_asked(client, auth, wikidata):
    photo = upload(client, auth, jpeg(RED, gps_exif())).json()
    assert photo["place_lookup"] == "off" and photo["places"] == []
    assert wikidata.requests == []


def test_recommended_place_reaches_others_without_the_photo(client, auth, wikidata, tmp_path):
    photo = upload(client, auth, jpeg(RED, gps_exif()), find_places="true").json()
    assert photo["reasons"] == ["face"]
    assert [p["name"] for p in photo["places"]] == ["Central Park"]  # not the unnamed or distant one
    sent = wikidata.requests[0]["query"]
    assert "Point(-118.14 34.15)" in sent  # rounded, not 34.15034, -118.14047
    with psycopg.connect(DATABASE) as conn:
        stored = str(conn.execute("SELECT * FROM photos").fetchall() + conn.execute("SELECT * FROM places").fetchall())
    assert "34.1503" not in stored and "118.1404" not in stored
    assert nearby(client) == []  # a match alone is not a recommendation

    changed = client.put(f"/api/photos/{photo['id']}/places/Q1", headers=auth).json()
    assert changed[0]["recommended"] is True
    assert nearby(client) == [
        {"id": "Q1", "name": "Central Park", "kind": "Park", "lat": 34.15, "lon": -118.14, "website": None, "recommended": True}
    ]
    assert nearby(client, lat=40.7, lon=-74.0) == []

    client.delete(f"/api/photos/{photo['id']}/places/Q1", headers=auth)
    assert nearby(client) == []


def test_same_place_listed_once_and_removed_with_its_photos(client, auth):
    ids = [upload(client, auth, jpeg(exif=gps_exif()), find_places="true").json()["id"] for _ in range(2)]
    for photo_id in ids:
        client.put(f"/api/photos/{photo_id}/places/Q1", headers=auth)
    assert len(nearby(client)) == 1
    client.delete(f"/api/photos/{ids[0]}", headers=auth)
    assert len(nearby(client)) == 1
    client.delete(f"/api/photos/{ids[1]}", headers=auth)
    assert nearby(client) == []


def test_photo_without_location_is_matched_by_background(client, auth):
    first = upload(client, auth, jpeg(), find_places="true").json()
    assert first["place_lookup"] == "no_location" and first["places"] == []
    found = client.post("/api/places/search", headers=auth, json={"name": "central"}).json()
    client.put(f"/api/photos/{first['id']}/places/{found[0]['id']}", headers=auth)

    second = upload(client, new_album(client), jpeg(), find_places="true").json()
    assert second["place_lookup"] == "found"
    assert second["places"] == [{"id": "Q1", "name": "Central Park", "kind": "Park", "recommended": False}]


def test_portraits_are_not_matched_by_background(client, auth, vision):
    vision.portrait = True
    first = upload(client, auth, jpeg(exif=gps_exif()), find_places="true").json()
    assert client.put(f"/api/photos/{first['id']}/places/Q1", headers=auth).status_code == 200
    assert len(nearby(client)) == 1  # it can still be recommended
    vision.portrait = False
    assert upload(client, auth, jpeg(), find_places="true").json()["places"] == []


def test_place_finder_outage_does_not_block_uploads(client, auth, wikidata):
    wikidata.down = True
    photo = upload(client, auth, jpeg(exif=gps_exif()), find_places="true")
    assert photo.status_code == 201 and photo.json()["place_lookup"] == "unavailable"
    assert client.post("/api/places/search", headers=auth, json={"name": "park"}).status_code == 503


def test_only_the_owner_can_recommend(client, auth):
    photo = upload(client, auth, jpeg(exif=gps_exif()), find_places="true").json()
    other = new_album(client)
    assert client.put(f"/api/photos/{photo['id']}/places/Q1", headers=other).status_code == 404
    assert client.put(f"/api/photos/{photo['id']}/places/Q999", headers=auth).status_code == 404
    assert client.post("/api/places/search", json={"name": "park"}).status_code == 401


def test_bad_gps_is_ignored(client, auth):
    exif = gps_exif(lat=(0, 0, 0), lon=(0, 0, 0))
    assert upload(client, auth, jpeg(exif=exif), find_places="true").json()["place_lookup"] == "no_location"


def test_a_database_restart_does_not_break_the_next_request(client):
    client.post("/api/workspaces")
    with psycopg.connect(DATABASE, autocommit=True) as conn:
        conn.execute("SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = current_database() AND pid <> pg_backend_pid()")
    assert client.post("/api/workspaces").status_code == 201


def test_an_unreachable_database_gives_a_clear_message(client, monkeypatch):
    def refuse(*_, **__):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(client.app.state.pool, "connection", refuse)
    reply = client.post("/api/workspaces")
    assert reply.status_code == 503 and "database" in reply.json()["detail"]
