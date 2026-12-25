from __future__ import annotations

import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def _origins() -> list[str]:
    raw = os.getenv("ALLOWED_ORIGINS", "http://localhost:4200,https://raelene96.github.io")
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def _flag(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    database_url: str = field(
        default_factory=lambda: os.getenv("DATABASE_URL", "postgresql://moodmap:moodmap@localhost:5432/moodmap")
    )
    photo_dir: Path = field(default_factory=lambda: Path(os.getenv("PHOTO_DIR", "data/photos")))
    # Signs private image links and encrypts saved keys. Without a fixed value, links
    # reset when the server restarts and saving payment keys is refused.
    secret_key: str = field(default_factory=lambda: os.getenv("SECRET_KEY", "").strip())
    secret_key_fixed: bool = field(init=False)
    basepic_url: str = field(default_factory=lambda: os.getenv("BASEPIC_URL", "https://basepic.com"))
    basepic_key: str | None = field(default_factory=lambda: os.getenv("BASEPIC_API_KEY") or None)
    allowed_origins: list[str] = field(default_factory=_origins)
    # The address people type in. An https address switches on secure cookies and HSTS.
    app_url: str = field(default_factory=lambda: os.getenv("APP_URL", "http://localhost:4200").rstrip("/"))
    # Turn on only behind a Cloudflare Tunnel, where visitors can't forge CF-Connecting-IP.
    behind_cloudflare: bool = field(default_factory=lambda: _flag("BEHIND_CLOUDFLARE", "false"))
    run_jobs: bool = field(default_factory=lambda: _flag("RUN_JOBS", "true"))
    check_email_dns: bool = True
    web_dir: Path = field(
        default_factory=lambda: Path(
            os.getenv("WEB_DIR", str(Path(__file__).parents[2] / "dist" / "vacation-photo-mood-map" / "browser"))
        )
    )

    def __post_init__(self) -> None:
        self.secret_key_fixed = len(self.secret_key) >= 32
        self.secret_key = self.secret_key or secrets.token_hex(32)
        if self.secure and not self.secret_key_fixed:
            raise RuntimeError("Set SECRET_KEY to at least 32 random characters before using an https APP_URL.")
        if self.app_url not in self.allowed_origins:
            self.allowed_origins = [*self.allowed_origins, self.app_url]

    @property
    def secure(self) -> bool:
        return self.app_url.startswith("https://")
