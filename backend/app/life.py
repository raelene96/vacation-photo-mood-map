"""Private money, car and sustainable lists for regular accounts."""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import AfterValidator, BaseModel, Field

from .common import Text, WebLink
from .eco_data import ECO, TODOS
from .security import RegularUser, limit

router = APIRouter(prefix="/api")

MAX_ROWS = 200


def _keywords(values: list[str]) -> list[str]:
    """Short plain words only, so nobody's plate, phone number or address can slip through."""
    words = []
    for value in values:
        word = re.sub(r"\s+", " ", value.strip().lower())
        if not re.fullmatch(r"[a-z0-9][a-z0-9 \-/]{1,29}", word) or re.search(r"\d(?:[\s\-/]*\d){4,}", word):
            raise ValueError("Keywords are short words such as brake noise, without phone numbers or addresses.")
        words.append(word)
    return list(dict.fromkeys(words))


class Todo(BaseModel):
    title: Text(200)
    due: Text(80, 0) = ""
    done: bool = False


class Site(BaseModel):
    name: Text(100)
    url: WebLink
    note: Text(500, 0) = ""


class Vehicle(BaseModel):
    make: Text(40)
    model: Text(60)
    year: int = Field(ge=1900, le=2100)
    registration_due: date | None = None
    registration_cost_cents: int | None = Field(default=None, ge=0, le=1_000_000)


class Issue(BaseModel):
    problem: Text(500)
    solution: Text(1000, 0) = ""
    cost_cents: int | None = Field(default=None, ge=0, le=100_000_000)
    keywords: Annotated[list[str], Field(max_length=8), AfterValidator(_keywords)] = []
    shared: bool = False


class CarSearch(BaseModel):
    make: Text(40)
    model: Text(60)
    words: Text(60, 0) = ""


def seed_todos(conn, user_id: UUID) -> None:
    for title, due in TODOS:
        conn.execute("INSERT INTO todos (user_id, title, due) VALUES (%s, %s, %s)", (user_id, title, due))


def seed_eco(conn) -> None:
    """Once only, so entries the admin deletes stay deleted."""
    if conn.execute(
        "INSERT INTO job_runs VALUES ('starter eco list', now(), true, 'added') ON CONFLICT DO NOTHING RETURNING 1"
    ).fetchone():
        for kind, states, name, detail, url in ECO:
            conn.execute(
                "INSERT INTO eco_resources (kind, states, name, detail, url) VALUES (%s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (kind, states, name, detail, url),
            )


@router.get("/life")
def everything(request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        rows = lambda query: conn.execute(query, (user["id"],)).fetchall()  # noqa: E731
        vehicles = rows("SELECT id, make, model, year, registration_due, registration_cost_cents FROM vehicles WHERE user_id = %s ORDER BY created_at")
        issues = rows("SELECT i.* FROM vehicle_issues i JOIN vehicles v ON v.id = i.vehicle_id WHERE v.user_id = %s ORDER BY i.created_at DESC")
        return {
            "todos": rows("SELECT id, title, due, done FROM todos WHERE user_id = %s ORDER BY done, created_at"),
            "sites": rows("SELECT id, name, url, note FROM money_sites WHERE user_id = %s ORDER BY created_at"),
            "vehicles": [v | {"issues": [i for i in issues if i["vehicle_id"] == v["id"]]} for v in vehicles],
            "saved": [str(r["resource_id"]) for r in rows("SELECT resource_id FROM eco_saved WHERE user_id = %s")],
        }


def _room(conn, table: Literal["todos", "money_sites", "vehicles"], user_id: UUID) -> None:
    if conn.execute(f"SELECT count(*) AS n FROM {table} WHERE user_id = %s", (user_id,)).fetchone()["n"] >= MAX_ROWS:
        raise HTTPException(409, f"This list is full. The limit is {MAX_ROWS}.")


def _changed(row) -> None:
    if not row:
        raise HTTPException(404, "That entry no longer exists.")


@router.post("/life/todos", status_code=201)
def add_todo(body: Todo, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        _room(conn, "todos", user["id"])
        conn.execute("INSERT INTO todos (user_id, title, due, done) VALUES (%s, %s, %s, %s)", (user["id"], body.title, body.due, body.done))
    return everything(request, user)


@router.put("/life/todos/{todo_id}")
def edit_todo(todo_id: UUID, body: Todo, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        _changed(conn.execute(
            "UPDATE todos SET title = %s, due = %s, done = %s WHERE id = %s AND user_id = %s RETURNING 1",
            (body.title, body.due, body.done, todo_id, user["id"]),
        ).fetchone())
    return everything(request, user)


@router.post("/life/sites", status_code=201)
def add_site(body: Site, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        _room(conn, "money_sites", user["id"])
        conn.execute("INSERT INTO money_sites (user_id, name, url, note) VALUES (%s, %s, %s, %s)", (user["id"], body.name, body.url, body.note))
    return everything(request, user)


@router.put("/life/sites/{site_id}")
def edit_site(site_id: UUID, body: Site, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        _changed(conn.execute(
            "UPDATE money_sites SET name = %s, url = %s, note = %s WHERE id = %s AND user_id = %s RETURNING 1",
            (body.name, body.url, body.note, site_id, user["id"]),
        ).fetchone())
    return everything(request, user)


@router.post("/life/vehicles", status_code=201)
def add_vehicle(body: Vehicle, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        _room(conn, "vehicles", user["id"])
        conn.execute(
            """INSERT INTO vehicles (user_id, make, model, year, registration_due, registration_cost_cents)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (user["id"], body.make, body.model, body.year, body.registration_due, body.registration_cost_cents),
        )
    return everything(request, user)


@router.put("/life/vehicles/{vehicle_id}")
def edit_vehicle(vehicle_id: UUID, body: Vehicle, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        _changed(conn.execute(
            """UPDATE vehicles SET make = %s, model = %s, year = %s, registration_due = %s, registration_cost_cents = %s
               WHERE id = %s AND user_id = %s RETURNING 1""",
            (body.make, body.model, body.year, body.registration_due, body.registration_cost_cents, vehicle_id, user["id"]),
        ).fetchone())
    return everything(request, user)


@router.post("/life/vehicles/{vehicle_id}/issues", status_code=201)
def add_issue(vehicle_id: UUID, body: Issue, request: Request, user: RegularUser):
    if body.shared and not body.keywords:
        raise HTTPException(422, "Add a few keywords to share this, since they are all other people see.")
    with request.app.state.pool.connection() as conn:
        _changed(conn.execute(
            """INSERT INTO vehicle_issues (vehicle_id, problem, solution, cost_cents, keywords, shared)
               SELECT id, %s, %s, %s, %s, %s FROM vehicles WHERE id = %s AND user_id = %s
               AND (SELECT count(*) FROM vehicle_issues WHERE vehicle_id = vehicles.id) < %s RETURNING 1""",
            (body.problem, body.solution, body.cost_cents, body.keywords, body.shared, vehicle_id, user["id"], MAX_ROWS),
        ).fetchone())
    return everything(request, user)


@router.delete("/life/{kind}/{entry_id}")
def delete_entry(kind: Literal["todos", "sites", "vehicles", "issues"], entry_id: UUID, request: Request, user: RegularUser):
    queries = {
        "todos": "DELETE FROM todos WHERE id = %s AND user_id = %s",
        "sites": "DELETE FROM money_sites WHERE id = %s AND user_id = %s",
        "vehicles": "DELETE FROM vehicles WHERE id = %s AND user_id = %s",
        "issues": "DELETE FROM vehicle_issues WHERE id = %s AND vehicle_id IN (SELECT id FROM vehicles WHERE user_id = %s)",
    }
    with request.app.state.pool.connection() as conn:
        conn.execute(queries[kind], (entry_id, user["id"]))
    return everything(request, user)


@router.post("/life/car-search")
def car_search(body: CarSearch, request: Request, user: RegularUser):
    """What other owners of the same make and model fixed. Only their keywords are returned."""
    limit(request.app, "cars", str(user["id"]), 60, timedelta(minutes=10), "Wait {minutes} minutes before searching again.")
    words = [w for w in re.split(r"\W+", body.words.lower()) if w]
    with request.app.state.pool.connection() as conn:
        rows = conn.execute(
            """SELECT i.keywords FROM vehicle_issues i JOIN vehicles v ON v.id = i.vehicle_id
               WHERE i.shared AND i.solution <> '' AND lower(v.make) = lower(%(make)s) AND lower(v.model) = lower(%(model)s) AND v.user_id <> %(id)s
                 AND (%(words)s::text[] = '{}' OR EXISTS (
                     SELECT 1 FROM unnest(i.keywords) k, unnest(%(words)s::text[]) w WHERE strpos(k, w) > 0))
               ORDER BY i.created_at DESC LIMIT 100""",
            {"make": body.make, "model": body.model, "id": user["id"], "words": words},
        ).fetchall()
    return {"make": body.make, "model": body.model, "solved": [r["keywords"] for r in rows]}


@router.get("/eco")
def eco(request: Request, state: str = ""):
    """Public. The state is chosen in the browser and isn't stored."""
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            """SELECT id, kind, states, name, detail, url FROM eco_resources
               WHERE states = '{}' OR %s = ANY(states) ORDER BY kind, states = '{}', name""",
            (state.upper()[:2],),
        ).fetchall()


@router.put("/life/eco/{resource_id}")
def save_eco(resource_id: UUID, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        conn.execute(
            "INSERT INTO eco_saved SELECT %s, id FROM eco_resources WHERE id = %s ON CONFLICT DO NOTHING", (user["id"], resource_id)
        )
    return everything(request, user)


@router.delete("/life/saved-eco/{resource_id}")
def unsave_eco(resource_id: UUID, request: Request, user: RegularUser):
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM eco_saved WHERE user_id = %s AND resource_id = %s", (user["id"], resource_id))
    return everything(request, user)
