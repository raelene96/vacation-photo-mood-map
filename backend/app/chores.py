"""Garden tasks that NFT owners post, bid on, and settle in SOL."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from . import solana
from .common import Text
from .security import NftUser, limit

router = APIRouter(prefix="/api")

STEP = 2_500_000  # 0.0025 SOL
MOST = 1_000_000_000  # 1 SOL


class NewChore(BaseModel):
    kind: Literal["water", "fertilize", "trim", "spray"]
    title: Text(100, 3)
    area: Text(80, 2)
    instructions: Text(1500, 0) = ""
    private_notes: Text(500, 0) = ""


class NewBid(BaseModel):
    lamports: int = Field(ge=STEP, le=MOST, multiple_of=STEP)
    message: Text(300, 0) = ""


class Sent(BaseModel):
    signature: str = Field(max_length=100)


class Failed(BaseModel):
    code: Literal["rejected", "insufficient_funds", "wallet_error"]


def short(wallet: str) -> str:
    return f"{wallet[:4]}…{wallet[-4:]}"


def _chore(conn, chore_id: UUID, lock: bool = False) -> dict:
    chore = conn.execute(f"SELECT * FROM chores WHERE id = %s {'FOR UPDATE' if lock else ''}", (chore_id,)).fetchone()
    if not chore:
        raise HTTPException(404, "That task is gone.")
    return chore


def _own(conn, chore_id: UUID, user: dict) -> dict:
    chore = _chore(conn, chore_id, lock=True)
    if chore["poster_id"] != user["id"]:
        raise HTTPException(403, "Only the person who posted this task can do that.")
    return chore


def _describe(conn, chore: dict, user: dict) -> dict:
    mine = chore["poster_id"] == user["id"]
    bids = conn.execute(
        """SELECT b.id, b.bidder_id, b.lamports, b.message, u.wallet, u.icon_id FROM bids b
           JOIN users u ON u.id = b.bidder_id WHERE chore_id = %s ORDER BY lamports, b.created_at""",
        (chore["id"],),
    ).fetchall()
    chosen = next((b for b in bids if b["id"] == chore["accepted_bid_id"]), None)
    helping = chosen is not None and chosen["bidder_id"] == user["id"]
    poster = conn.execute("SELECT wallet, icon_id FROM users WHERE id = %s", (chore["poster_id"],)).fetchone()
    payment = conn.execute(
        "SELECT * FROM sol_payments WHERE chore_id = %s ORDER BY (status = 'confirmed') DESC, created_at DESC LIMIT 1",
        (chore["id"],),
    ).fetchone()
    return {
        "id": str(chore["id"]), "kind": chore["kind"], "title": chore["title"], "area": chore["area"],
        "instructions": chore["instructions"], "status": chore["status"], "created_at": chore["created_at"],
        "private_notes": chore["private_notes"] if mine or helping else None,
        "mine": mine, "helping": helping,
        "poster": short(poster["wallet"]), "poster_icon": poster["icon_id"] and f"/api/images/{poster['icon_id']}",
        "bids": [
            {
                "id": str(b["id"]), "lamports": b["lamports"], "message": b["message"], "bidder": short(b["wallet"]),
                "icon": b["icon_id"] and f"/api/images/{b['icon_id']}", "mine": b["bidder_id"] == user["id"],
                "accepted": b["id"] == chore["accepted_bid_id"],
            }
            for b in bids
        ],
        "payment": solana.public(payment) if payment and (mine or helping) else None,
    }


@router.get("/chores")
def list_chores(request: Request, user: NftUser):
    """Open tasks from everyone, plus the ones this person posted or is helping with."""
    with request.app.state.pool.connection() as conn:
        rows = conn.execute(
            """SELECT c.* FROM chores c LEFT JOIN bids b ON b.id = c.accepted_bid_id
               WHERE c.status = 'open' OR c.poster_id = %(id)s OR b.bidder_id = %(id)s
               ORDER BY c.created_at DESC LIMIT 100""",
            {"id": user["id"]},
        ).fetchall()
        return [_describe(conn, row, user) for row in rows]


@router.post("/chores", status_code=201)
def add_chore(body: NewChore, request: Request, user: NftUser):
    limit(request.app, "chore", str(user["id"]), 10, timedelta(hours=1), "Wait {minutes} minutes before posting another task.")
    with request.app.state.pool.connection() as conn:
        chore = conn.execute(
            """INSERT INTO chores (poster_id, kind, title, area, instructions, private_notes)
               VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
            (user["id"], body.kind, body.title, body.area, body.instructions, body.private_notes),
        ).fetchone()
        return _describe(conn, chore, user)


@router.put("/chores/{chore_id}/bid")
def bid(chore_id: UUID, body: NewBid, request: Request, user: NftUser):
    """Offer to do the task for an amount. Bidding again replaces the earlier offer."""
    with request.app.state.pool.connection() as conn:
        chore = _chore(conn, chore_id, lock=True)
        if chore["status"] != "open":
            raise HTTPException(409, "This task isn't taking bids any more.")
        if chore["poster_id"] == user["id"]:
            raise HTTPException(422, "You can't bid on your own task.")
        conn.execute(
            """INSERT INTO bids (chore_id, bidder_id, lamports, message) VALUES (%s, %s, %s, %s)
               ON CONFLICT (chore_id, bidder_id) DO UPDATE SET lamports = EXCLUDED.lamports, message = EXCLUDED.message""",
            (chore_id, user["id"], body.lamports, body.message),
        )
        return _describe(conn, chore, user)


@router.delete("/chores/{chore_id}/bid")
def withdraw(chore_id: UUID, request: Request, user: NftUser):
    with request.app.state.pool.connection() as conn:
        chore = _chore(conn, chore_id, lock=True)
        if chore["status"] != "open":
            raise HTTPException(409, "Bidding has closed, so this bid can't be withdrawn.")
        conn.execute("DELETE FROM bids WHERE chore_id = %s AND bidder_id = %s", (chore_id, user["id"]))
        return _describe(conn, chore, user)


@router.post("/chores/{chore_id}/accept/{bid_id}")
def accept(chore_id: UUID, bid_id: UUID, request: Request, user: NftUser):
    with request.app.state.pool.connection() as conn:
        chore = _own(conn, chore_id, user)
        if chore["status"] != "open":
            raise HTTPException(409, "You already chose someone for this task.")
        if not conn.execute("SELECT 1 FROM bids WHERE id = %s AND chore_id = %s", (bid_id, chore_id)).fetchone():
            raise HTTPException(404, "That bid was withdrawn.")
        return _move(conn, chore, user, "assigned", bid_id)


@router.post("/chores/{chore_id}/done")
def done(chore_id: UUID, request: Request, user: NftUser):
    with request.app.state.pool.connection() as conn:
        chore = _chore(conn, chore_id, lock=True)
        helper = conn.execute("SELECT bidder_id FROM bids WHERE id = %s", (chore["accepted_bid_id"],)).fetchone()
        if chore["status"] != "assigned" or not helper or helper["bidder_id"] != user["id"]:
            raise HTTPException(409, "Only the chosen helper can mark this task done.")
        return _move(conn, chore, user, "done", chore["accepted_bid_id"])


@router.post("/chores/{chore_id}/cancel")
def cancel(chore_id: UUID, request: Request, user: NftUser):
    with request.app.state.pool.connection() as conn:
        chore = _own(conn, chore_id, user)
        if chore["status"] not in ("open", "assigned"):
            raise HTTPException(409, "The work is already done, so this task can't be cancelled.")
        if conn.execute(
            "SELECT 1 FROM sol_payments WHERE chore_id = %s AND status IN ('pending', 'submitted', 'confirmed')", (chore_id,)
        ).fetchone():
            raise HTTPException(409, "A payment for this task is on its way, so it can't be cancelled.")
        return _move(conn, chore, user, "cancelled", chore["accepted_bid_id"])


def _move(conn, chore: dict, user: dict, status: str, bid_id: UUID | None) -> dict:
    row = conn.execute(
        "UPDATE chores SET status = %s, accepted_bid_id = %s WHERE id = %s RETURNING *", (status, bid_id, chore["id"])
    ).fetchone()
    return _describe(conn, row, user)


# --- paying ----------------------------------------------------------------------


@router.post("/chores/{chore_id}/pay", status_code=201)
def pay(chore_id: UUID, request: Request, user: NftUser):
    """Prepare the transfer. The wallet that signed in must be the one that signs it."""
    app = request.app
    limit(app, "pay", str(user["id"]), 20, timedelta(minutes=15), "Wait {minutes} minutes, then try again.")
    with app.state.pool.connection() as conn:
        chore = _own(conn, chore_id, user)
        if chore["status"] not in ("assigned", "done"):
            raise HTTPException(409, "Choose a helper before paying." if chore["status"] == "open" else "This task is closed.")
        chosen = conn.execute(
            "SELECT b.lamports, u.wallet FROM bids b JOIN users u ON u.id = b.bidder_id WHERE b.id = %s",
            (chore["accepted_bid_id"],),
        ).fetchone()
        if not chosen:
            raise HTTPException(409, "The helper's account is gone, so this can't be paid.")
    return solana.prepare(app, chore, user["wallet"], chosen["wallet"], chosen["lamports"])


def _payment(app, payment_id: UUID, user: dict) -> dict:
    with app.state.pool.connection() as conn:
        payment = conn.execute(
            "SELECT * FROM sol_payments WHERE id = %s AND %s IN (payer_wallet, payee_wallet)", (payment_id, user["wallet"])
        ).fetchone()
    if not payment:
        raise HTTPException(404, "That payment wasn't found.")
    return payment


@router.get("/sol-payments")
def my_payments(request: Request, user: NftUser):
    with request.app.state.pool.connection() as conn:
        rows = conn.execute(
            """SELECT p.*, c.title FROM sol_payments p LEFT JOIN chores c ON c.id = p.chore_id
               WHERE %s IN (payer_wallet, payee_wallet) ORDER BY p.created_at DESC LIMIT 100""",
            (user["wallet"],),
        ).fetchall()
    return [solana.public(r) | {"title": r["title"], "sent": r["payer_wallet"] == user["wallet"]} for r in rows]


@router.get("/sol-payments/{payment_id}")
def payment_status(payment_id: UUID, request: Request, user: NftUser):
    return solana.public(solana.check(request.app, _payment(request.app, payment_id, user)))


@router.post("/sol-payments/{payment_id}/sent")
def payment_sent(payment_id: UUID, body: Sent, request: Request, user: NftUser):
    payment = _payment(request.app, payment_id, user)
    if payment["payer_wallet"] != user["wallet"]:
        raise HTTPException(403, "Only the payer can report this payment.")
    return solana.public(solana.submitted(request.app, payment, body.signature))


@router.post("/sol-payments/{payment_id}/failed")
def payment_failed(payment_id: UUID, body: Failed, request: Request, user: NftUser):
    payment = _payment(request.app, payment_id, user)
    if payment["payer_wallet"] != user["wallet"]:
        raise HTTPException(403, "Only the payer can report this payment.")
    return solana.public(solana.failed(request.app, payment, body.code))
