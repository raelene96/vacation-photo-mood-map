from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def _origins() -> list[str]:
    raw = os.getenv("ALLOWED_ORIGINS", "http://localhost:4200,https://raelene96.github.io")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


@dataclass
class Settings:
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL", "postgresql://moodmap:moodmap@localhost:5432/moodmap")
    )
    photo_dir: Path = field(default_factory=lambda: Path(os.getenv("PHOTO_DIR", "data/photos")))
    # Signs private image links. Without a fixed value, links reset when the server restarts.
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY") or secrets.token_hex(32))
    basepic_url: str = field(default_factory=lambda: os.getenv("BASEPIC_URL", "https://basepic.com"))
    basepic_key: str | None = field(default_factory=lambda: os.getenv("BASEPIC_API_KEY") or None)
    allowed_origins: list[str] = field(default_factory=_origins)
