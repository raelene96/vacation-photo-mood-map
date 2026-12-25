"""Create the one admin account, or reset its password.

    python -m app.set_admin you@example.com

It asks for a password without showing it. Press Enter to have a random one made.
"""

from __future__ import annotations

import getpass
import secrets
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row

from .accounts import clean_email, make_user, set_password
from .config import Settings


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    load_dotenv(Path(__file__).parents[1] / ".env")
    email = clean_email(sys.argv[1], check_dns=False)
    typed = getpass.getpass("Admin password (Enter for a random one): ").strip()
    if typed and len(typed) < 14:
        raise SystemExit("Use at least 14 characters.")
    password = typed or secrets.token_urlsafe(18)
    with psycopg.connect(Settings().database_url, row_factory=dict_row) as conn:
        conn.execute((Path(__file__).parents[1] / "schema.sql").read_text())
        admin = conn.execute("SELECT * FROM users WHERE role = 'admin'").fetchone()
        try:
            if admin:
                conn.execute("UPDATE users SET email = %s WHERE id = %s", (email, admin["id"]))
                set_password(conn, admin["id"], password)
            else:
                make_user(conn, "admin", email=email, password_hash="pending")
                set_password(conn, conn.execute("SELECT id FROM users WHERE role = 'admin'").fetchone()["id"], password)
        except psycopg.errors.UniqueViolation as error:
            raise SystemExit("Another account already uses that email. Close it first.") from error
    print(f"Admin {'updated' if admin else 'created'}: {email}")
    if not typed:
        print(f"Password, shown once: {password}")


if __name__ == "__main__":
    main()
