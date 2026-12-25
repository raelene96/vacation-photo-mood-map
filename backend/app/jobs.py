"""Scheduled work, run by the API itself so there is nothing extra to install."""

from __future__ import annotations

import logging
import threading

from . import shop, social, solana
from .common import drop_unused_images
from .security import IDLE_DAYS, passwords

log = logging.getLogger("moodmap")


def check_password_hashes(app) -> str:
    """Report how many passwords still use older settings.

    A hash can't be turned back into a password, so a job can't rehash it. Each one is
    upgraded at its owner's next sign-in, and this shows how many are left.
    """
    with app.state.pool.connection() as conn:
        rows = conn.execute("SELECT password_hash FROM users WHERE password_hash LIKE '$argon2%'").fetchall()
    old = sum(passwords.check_needs_rehash(r["password_hash"]) for r in rows)
    return f"{old} of {len(rows)} waiting for their owner's next sign-in"


def clean_up(app) -> str:
    from .main import remove_marked_copies

    remove_marked_copies(app)
    with app.state.pool.connection() as conn:
        conn.execute("DELETE FROM sessions WHERE expires_at < now() OR last_seen_at < now() - make_interval(days => %s)", (IDLE_DAYS,))
        conn.execute("DELETE FROM email_tokens WHERE expires_at < now()")
        conn.execute("DELETE FROM wallet_nonces WHERE expires_at < now()")
        conn.execute("DELETE FROM rate_events WHERE created_at < now() - interval '31 days'")
        images = drop_unused_images(conn)
    return f"{images} unused images removed"


# Name, how often in seconds, and what to run.
JOBS = [
    ("solana payments", 60, solana.settle_open),
    ("pending checkouts", 120, shop.settle_pending),
    ("late orders and refunds", 600, shop.refund_overdue),
    ("parcel tracking", 1800, shop.track_parcels),
    ("social pages", 3600, social.refresh_stale),
    ("clean up", 3600, clean_up),
    ("password check", 7 * 86400, check_password_hashes),
]


def run_due(app) -> None:
    for name, seconds, job in JOBS:
        with app.state.pool.connection() as conn:
            # Claiming the slot first means two servers never run the same job together.
            if not conn.execute(
                """INSERT INTO job_runs VALUES (%s, now(), true, 'running') ON CONFLICT (name) DO UPDATE
                   SET ran_at = now(), result = 'running' WHERE job_runs.ran_at < now() - make_interval(secs => %s) RETURNING 1""",
                (name, seconds),
            ).fetchone():
                continue
        try:
            ok, result = True, job(app)
        except Exception as error:  # one broken job must not stop the others
            log.exception("The %s job failed", name)
            ok, result = False, type(error).__name__
        with app.state.pool.connection() as conn:
            conn.execute("UPDATE job_runs SET ok = %s, result = %s WHERE name = %s", (ok, result, name))


def start(app) -> threading.Event:
    stop = threading.Event()

    def loop() -> None:
        while not stop.wait(20):
            try:
                run_due(app)
            except Exception:
                log.exception("The scheduler couldn't reach the database")

    threading.Thread(target=loop, name="moodmap-jobs", daemon=True).start()
    return stop
