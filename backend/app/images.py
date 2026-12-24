"""Decode uploads safely and re-encode them without any metadata."""

from __future__ import annotations

import io

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError
from pillow_heif import register_heif_opener

register_heif_opener()

FORMATS = ("JPEG", "PNG", "WEBP", "HEIF")
MAX_PIXELS = 60_000_000
PRIVATE_EDGE = 2400
SHARED_EDGE = 1600


class BadImage(ValueError):
    pass


def clean(data: bytes) -> Image.Image:
    """Return an upright sRGB image built from pixels only, so no EXIF or GPS survives."""
    try:
        image = Image.open(io.BytesIO(data), formats=FORMATS)
        if image.width * image.height > MAX_PIXELS:
            raise BadImage("That photo is too large. The limit is 60 megapixels.")
        profile = image.info.get("icc_profile")
        image = ImageOps.exif_transpose(image)
        if profile and image.mode == "RGB":
            try:
                image = ImageCms.profileToProfile(
                    image, ImageCms.ImageCmsProfile(io.BytesIO(profile)), ImageCms.createProfile("sRGB")
                )
            except ImageCms.PyCMSError:
                pass  # an unreadable color profile only affects tint
        if image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info:
            rgba = image.convert("RGBA")
            image = Image.new("RGB", rgba.size, "white")
            image.paste(rgba, mask=rgba.getchannel("A"))
        pixels = image.convert("RGB")
    except (UnidentifiedImageError, Image.DecompressionBombError, OSError, SyntaxError) as error:
        raise BadImage("That file isn't a readable JPG, PNG, WebP or HEIC photo.") from error
    pixels.thumbnail((PRIVATE_EDGE, PRIVATE_EDGE))
    bare = Image.new("RGB", pixels.size)
    bare.paste(pixels)
    return bare


def to_jpeg(image: Image.Image, longest: int | None = None) -> bytes:
    copy = image.copy()
    if longest:
        copy.thumbnail((longest, longest))
    buffer = io.BytesIO()
    copy.save(buffer, "JPEG", quality=86, optimize=True)
    return buffer.getvalue()
