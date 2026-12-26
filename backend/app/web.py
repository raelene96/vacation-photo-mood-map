"""The photo web: which of someone's photos, and which of their shared albums, feel alike.

pgvector compares the CLIP embeddings that were saved when each photo was added, so no model
runs here. Everything is limited to the signed-in person's own album.
"""

from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Request

from .security import User

router = APIRouter(prefix="/api")

NEIGHBOURS = 3  # threads each photo keeps to the ones most like it
MOST_ALBUMS = 13  # a middle and two rings in the browser, newest first


def threads(pairs: list[dict], neighbours: int) -> list[dict]:
    """Turn every pair, closest first, into a web with no loose pieces.

    A pair is kept when it's among either one's nearest neighbours, or when it's the best way to
    join two parts that aren't connected yet.
    """
    group: dict[str, str] = {}

    def root(name: str) -> str:
        while group.setdefault(name, name) != name:
            name = group[name]
        return name

    used: Counter[str] = Counter()
    kept = []
    for pair in pairs:
        a, b = pair["a"], pair["b"]
        one, other = root(a), root(b)
        if used[a] < neighbours or used[b] < neighbours or one != other:
            kept.append(pair)
            group[one] = other
            used.update((a, b))
    return kept


@router.get("/web")
def web(request: Request, user: User):
    with request.app.state.pool.connection() as conn:
        photos = conn.execute(
            """SELECT a.id::text AS a, b.id::text AS b, 1 - (a.embedding <=> b.embedding) AS alike
               FROM photos a JOIN photos b ON a.id < b.id AND b.workspace_id = a.workspace_id
               WHERE a.workspace_id = %s ORDER BY a.embedding <=> b.embedding, a.id, b.id""",
            (user["workspace_id"],),
        ).fetchall()
        albums = conn.execute(
            """SELECT s.id, s.slug, s.mood, s.created_at, count(*) AS photos, (array_agg(p.id::text ORDER BY c.position))[1] AS cover
               FROM shares s JOIN shared_copies c ON c.share_id = s.id AND NOT c.remove JOIN photos p ON p.id = c.photo_id
               WHERE s.workspace_id = %s AND s.revoked_at IS NULL AND s.expires_at > now()
               GROUP BY s.id ORDER BY s.created_at DESC LIMIT %s""",
            (user["workspace_id"], MOST_ALBUMS),
        ).fetchall()
        # Each album is the average of its photos. The two photos that tie a pair of albums
        # together are the ones closest to the other album's average.
        links = conn.execute(
            """WITH inside AS MATERIALIZED (
                   SELECT s.slug, p.id, p.embedding FROM shares s
                   JOIN shared_copies c ON c.share_id = s.id AND NOT c.remove JOIN photos p ON p.id = c.photo_id
                   WHERE s.id = ANY(%s)
               ), feel AS MATERIALIZED (SELECT slug, avg(embedding) AS middle FROM inside GROUP BY slug
               ), bridge AS MATERIALIZED (
                   SELECT DISTINCT ON (i.slug, f.slug) i.slug, f.slug AS other, i.id::text AS photo
                   FROM inside i JOIN feel f ON f.slug <> i.slug ORDER BY i.slug, f.slug, i.embedding <=> f.middle, i.id
               )
               SELECT a.slug AS a, b.slug AS b, 1 - (a.middle <=> b.middle) AS alike, one.photo AS photo_a, two.photo AS photo_b,
                      (SELECT count(*) FROM inside x JOIN inside y USING (id) WHERE x.slug = a.slug AND y.slug = b.slug) AS in_both
               FROM feel a JOIN feel b ON a.slug < b.slug
               JOIN bridge one ON one.slug = a.slug AND one.other = b.slug
               JOIN bridge two ON two.slug = b.slug AND two.other = a.slug
               ORDER BY a.middle <=> b.middle, a.slug, b.slug""",
            ([album.pop("id") for album in albums],),
        ).fetchall()
    return {"threads": threads(photos, NEIGHBOURS), "albums": albums, "album_threads": threads(links, 2)}
