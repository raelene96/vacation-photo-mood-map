"""Find public places in Wikidata (https://query.wikidata.org, CC0 data).

Only kinds listed in KINDS can ever be suggested, so homes, workplaces, schools and
clinics never appear. Coordinates are rounded to about 1 km before they are sent.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from math import asin, cos, radians, sin, sqrt

import httpx

# Checked in order, so a library inside a museum is listed as a museum.
KINDS = {
    "Q33506": "Museum", "Q1007870": "Gallery", "Q7075": "Library", "Q43501": "Zoo",
    "Q2281788": "Aquarium", "Q62832": "Observatory", "Q24354": "Theatre",
    "Q1060829": "Concert hall", "Q2190251": "Arts centre", "Q1531570": "Community centre",
    "Q40080": "Beach", "Q34038": "Waterfall", "Q23397": "Lake", "Q39715": "Lighthouse",
    "Q6017969": "Viewpoint", "Q1107656": "Garden", "Q22698": "Park", "Q473972": "Nature area",
    "Q8502": "Mountain", "Q4989906": "Monument", "Q2319498": "Landmark",
}

SEARCH_KM = 2.5
NEAR_PHOTO_KM = 1.5
MAX_RESULTS = 6
USER_AGENT = "vacation-photo-mood-map/1.0 (https://github.com/raelene96/vacation-photo-mood-map)"

# Leaves out places Wikidata marks as closed (P3999) or no longer existing (P576).
QUERY = """
SELECT ?item ?itemLabel ?loc ?kind ?site WHERE {
  %s
  VALUES ?kind { %s }
  ?item wdt:P31/wdt:P279* ?kind .
  FILTER NOT EXISTS { ?item wdt:P576 [] }
  FILTER NOT EXISTS { ?item wdt:P3999 [] }
  OPTIONAL { ?item wdt:P856 ?site }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,mul". }
} LIMIT 500"""


class PlacesError(RuntimeError):
    pass


@dataclass(frozen=True)
class Place:
    id: str
    name: str
    kind: str
    lat: float
    lon: float
    website: str | None = None


def distance_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    a = sin(radians(lat2 - lat1) / 2) ** 2
    b = cos(radians(lat1)) * cos(radians(lat2)) * sin(radians(lon2 - lon1) / 2) ** 2
    return 12742 * asin(min(1, sqrt(a + b)))


class Wikidata:
    def __init__(self, transport: httpx.BaseTransport | None = None):
        self._client = httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=30, transport=transport)
        self._cache: dict[tuple[float, float], list[Place]] = {}
        self._lock = threading.Lock()  # one request at a time keeps us within Wikidata's limits

    def near(self, lat: float, lon: float, within: float = NEAR_PHOTO_KM, most: int = MAX_RESULTS) -> list[Place]:
        """Public places close to a photo or a traveller, nearest first."""
        cell = (round(lat, 2), round(lon, 2))
        with self._lock:
            if cell not in self._cache:
                around = (
                    "SERVICE wikibase:around { ?item wdt:P625 ?loc . bd:serviceParam wikibase:center "
                    f'"Point({cell[1]} {cell[0]})"^^geo:wktLiteral ; wikibase:radius "{SEARCH_KM}" . }}'
                )
                if len(self._cache) >= 500:
                    self._cache.clear()
                self._cache[cell] = self._query(around)
            places = self._cache[cell]
        ranked = sorted((distance_km(lat, lon, p.lat, p.lon), p.name, p) for p in places)
        return [place for km, _, place in ranked if km <= within][:most]

    def search(self, name: str) -> list[Place]:
        """Public places by name, in Wikidata's order of relevance."""
        with self._lock:
            found = self._get(
                "https://www.wikidata.org/w/api.php",
                {"action": "wbsearchentities", "search": name, "language": "en", "limit": 20, "format": "json"},
            )
            ids = [entry["id"] for entry in found.get("search", []) if re.fullmatch(r"Q\d+", entry["id"])]
            if not ids:
                return []
            places = self._query(f"VALUES ?item {{ {' '.join('wd:' + i for i in ids)} }} ?item wdt:P625 ?loc .")
        return sorted(places, key=lambda place: ids.index(place.id))[:MAX_RESULTS]

    def _query(self, where: str) -> list[Place]:
        body = self._get(
            "https://query.wikidata.org/sparql",
            {"query": QUERY % (where, " ".join("wd:" + kind for kind in KINDS)), "format": "json"},
        )
        order = list(KINDS)
        best: dict[str, tuple[int, Place]] = {}
        for row in body["results"]["bindings"]:
            place_id, kind = (row[key]["value"].rsplit("/", 1)[1] for key in ("item", "kind"))
            point = re.fullmatch(r"Point\((\S+) (\S+)\)", row["loc"]["value"])
            name = row["itemLabel"]["value"]
            if not point or name == place_id:  # no usable location or no name
                continue
            website = row.get("site", {}).get("value", "")
            place = Place(
                place_id, name, KINDS[kind], float(point[2]), float(point[1]),
                website if website.startswith(("https://", "http://")) else None,
            )
            rank = order.index(kind)
            if place_id not in best or rank < best[place_id][0]:
                best[place_id] = (rank, place)
        return [place for _, place in best.values()]

    def _get(self, url: str, params: dict) -> dict:
        try:
            response = self._client.get(url, params=params)
            response.raise_for_status()
            return response.json()
        except (httpx.HTTPError, ValueError) as error:
            raise PlacesError("The place finder isn't available right now. Try again later.") from error

    def close(self) -> None:
        self._client.close()
