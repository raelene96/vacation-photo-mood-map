"""Runs the real models on generated images, so no personal photos live in the repo."""

import pytest
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from app.vision import Vision


@pytest.fixture(scope="module")
def vision():
    return Vision()


def ocean_scene() -> Image.Image:
    image = Image.new("RGB", (1200, 800))
    draw = ImageDraw.Draw(image)
    for y in range(800):
        sky = (250 - y // 8, 170 + y // 10, 120 + y // 5)
        draw.line((0, y, 1200, y), fill=sky if y < 480 else (30, 90 + (y * 7) % 23, 130 + (y * 5) % 31))
    draw.ellipse((560, 370, 680, 490), fill=(255, 230, 160))
    draw.rectangle((0, 482, 1200, 500), fill=(24, 84, 120))
    return image.filter(ImageFilter.GaussianBlur(2))


def test_generated_ocean_is_clear(vision):
    result = vision.analyze(ocean_scene())
    assert result.reasons == []
    assert result.embedding.shape == (512,) and len(result.colors) == 3


def test_readable_text_is_flagged(vision):
    image = Image.new("RGB", (900, 500), "white")
    ImageDraw.Draw(image).text((60, 200), "42 Orchard Street", fill="black", font=ImageFont.load_default(80))
    assert "text" in vision.analyze(image).reasons
