"""Small client for the BasePic API (https://basepic.com/developers)."""

from __future__ import annotations

from dataclasses import dataclass

import httpx


class BasePicError(RuntimeError):
    pass


@dataclass
class Hosted:
    id: str
    image_url: str
    delete_key: str


class BasePic:
    def __init__(self, url: str, key: str | None = None, transport: httpx.BaseTransport | None = None):
        headers = {"Authorization": f"Bearer {key}"} if key else {}
        self._client = httpx.Client(base_url=url, headers=headers, timeout=60, transport=transport)

    def upload(self, jpeg: bytes, filename: str, expires_in_days: int) -> Hosted:
        try:
            response = self._client.post(
                "/api/v1/images",
                files={"image": (filename, jpeg, "image/jpeg")},
                data={"expires_in_days": str(expires_in_days)},
            )
            response.raise_for_status()
            body = response.json()
            return Hosted(body["id"], body["image_url"], body["delete_key"])
        except (httpx.HTTPError, ValueError, KeyError) as error:
            raise BasePicError("BasePic didn't accept the upload.") from error

    def delete(self, image_id: str, delete_key: str) -> bool:
        """True once the image is gone, including when it had already expired."""
        try:
            response = self._client.delete(
                f"/api/v1/images/{image_id}", headers={"X-Delete-Key": delete_key}
            )
        except httpx.HTTPError:
            return False
        return response.is_success or response.status_code in (404, 410)

    def close(self) -> None:
        self._client.close()
