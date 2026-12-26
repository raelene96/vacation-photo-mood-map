"""A 3D pet for every account, built in Python from the account's icon.

The shape is chosen by comparing the icon's CLIP embedding with short descriptions. How it
moves is chosen by pgvector, from the average embedding of an album.
"""

from __future__ import annotations

import hashlib
import io
import logging
from pathlib import Path
from typing import Literal
from uuid import UUID

import numpy as np
import trimesh
from fastapi import APIRouter, HTTPException, Request, Response
from PIL import Image, ImageOps
from pydantic import BaseModel
from trimesh.transformations import rotation_matrix
from trimesh.visual import TextureVisuals
from trimesh.visual.material import PBRMaterial

from .common import load_image, save_image
from .images import to_jpeg
from .security import MaybeUser, User

log = logging.getLogger("moodmap")
router = APIRouter(prefix="/api")

ASSETS = Path(__file__).parent / "assets"
MODEL_VERSION = "2"  # raise this after changing the shapes below, and each pet is remade at its owner's next visit


class PetEdit(BaseModel):
    hidden: bool | None = None
    toured: bool | None = None


# --- the model -------------------------------------------------------------------------


def _material(image: Image.Image) -> PBRMaterial:
    return PBRMaterial(baseColorTexture=image, metallicFactor=0.0, roughnessFactor=0.55)


def _body(icon: Image.Image) -> trimesh.Trimesh:
    """A soft, flattened ball showing the icon on its front and back."""
    ball = trimesh.creation.icosphere(subdivisions=4)
    front = ball.triangles_center[:, 2] >= 0
    halves, uvs, normals = [], [], []
    for side, sign in ((front, 1.0), (~front, -1.0)):  # mirrored on the back, so text still reads
        part = ball.submesh([side], append=True)
        unit = part.vertices / np.linalg.norm(part.vertices, axis=1, keepdims=True)
        halves.append(trimesh.Trimesh(unit * (1, 1, 0.55), part.faces, process=False))
        uvs.append(np.column_stack([0.5 + sign * unit[:, 0] * 0.49, 0.5 + unit[:, 1] * 0.49]))
        slope = unit / (1, 1, 0.55)
        normals.append(slope / np.linalg.norm(slope, axis=1, keepdims=True))
    faces = np.vstack([halves[0].faces, halves[1].faces + len(halves[0].vertices)])
    return trimesh.Trimesh(
        np.vstack([h.vertices for h in halves]), faces, vertex_normals=np.vstack(normals), process=False,
        visual=TextureVisuals(uv=np.vstack(uvs), material=_material(icon)),
    )


def _limb(length: float, radius: float, colors: Image.Image, end: float) -> trimesh.Trimesh:
    """A rounded limb hanging down from its joint at the origin, with a hand or foot.

    The top of `colors` wraps the joint and the bottom wraps the hand or foot.
    """
    bone = trimesh.creation.capsule(height=length, radius=radius, count=(16, 16))
    bone.apply_transform(rotation_matrix(np.pi / 2, (1, 0, 0)))
    bone.apply_translation((0, -max(bone.bounds[1][1], 0), 0))
    # A capsule has no points between its ends, so the colours need some added to follow.
    bone = bone.subdivide().subdivide()
    tip = trimesh.creation.icosphere(subdivisions=2, radius=radius * end)
    tip.apply_translation((0, bone.bounds[0][1] + radius * 0.6, radius * 0.35))
    limb = trimesh.util.concatenate([bone, tip])
    low, high = limb.bounds
    across = 0.5 + limb.vertices[:, 0] / (high[0] - low[0]) * 0.96
    along = (limb.vertices[:, 1] - low[1]) / (high[1] - low[1]) * 0.96 + 0.02
    limb.visual = TextureVisuals(uv=np.column_stack([across, along]), material=_material(colors))
    return limb


def _limb_colors(icon: Image.Image, joint: tuple[float, float], inward: tuple[float, float]) -> Image.Image:
    """The icon's own colours for one limb, as a small soft picture.

    It starts with exactly what the body shows at the joint, then moves towards the middle of the
    icon, so the limb looks like the body's colours flowing into it. Plain backgrounds count for
    less than colour on the way, so a small bright subject isn't lost on a white one.
    """
    side = 128
    pixels = np.asarray(icon.resize((side, side)), dtype=float)
    weight = (np.ptp(pixels, axis=2) / 255)[..., None] ** 2 + 0.004
    soft = _blur(pixels, 4)
    vivid = _blur(pixels * weight, 9) / _blur(weight, 9)

    t, across = np.meshgrid(np.linspace(0, 1, 64), np.linspace(-0.3, 0.3, 32), indexing="ij")
    x = joint[0] + inward[0] * t + (across if inward[1] else 0)
    y = joint[1] + inward[1] * t + (across if inward[0] else 0)
    column = np.clip((0.5 + x * 0.49) * side, 0, side - 1).astype(int)
    row = np.clip((0.5 - y * 0.49) * side, 0, side - 1).astype(int)
    share = np.clip(t * 2.5, 0, 1)[..., None]
    mixed = soft[row, column] * (1 - share) + vivid[row, column] * share
    return Image.fromarray(np.clip(mixed, 0, 255).astype(np.uint8))


def _blur(values: np.ndarray, radius: int) -> np.ndarray:
    """Three box blurs in each direction, which is close to a Gaussian."""
    kernel = np.ones(radius * 2 + 1) / (radius * 2 + 1)
    for _ in range(3):
        for axis in (0, 1):
            pad = [(radius, radius) if i == axis else (0, 0) for i in range(3)]
            values = np.apply_along_axis(np.convolve, axis, np.pad(values, pad, mode="edge"), kernel, "valid")
    return values


def render(icon: Image.Image, body: str) -> bytes:
    """glTF binary. Limbs are separate named nodes, so the browser can move them."""
    icon = ImageOps.fit(icon.convert("RGB"), (512, 512))
    scene = trimesh.Scene()
    scene.add_geometry(_body(icon), node_name="body", geom_name="body")
    if body == "limbed":
        # Where each limb joins, how far its colours reach into the icon, and its length, width and tip.
        limbs = {
            "arm_left": ((-0.9, 0.12), (0.8, 0), 0.45, 0.11, 1.5), "arm_right": ((0.9, 0.12), (-0.8, 0), 0.45, 0.11, 1.5),
            "leg_left": ((-0.36, -0.86), (0, 0.8), 0.3, 0.13, 1.6), "leg_right": ((0.36, -0.86), (0, 0.8), 0.3, 0.13, 1.6),
        }
        for name, (joint, inward, length, radius, end) in limbs.items():
            mesh = _limb(length, radius, _limb_colors(icon, joint, inward), end)
            matrix = np.eye(4)
            matrix[:3, 3] = (*joint, 0)
            scene.add_geometry(mesh, node_name=name, geom_name=name, transform=matrix)
    return scene.export(file_type="glb")


# --- choosing and saving --------------------------------------------------------------------


def _default_icon(app) -> tuple[Image.Image, bool]:
    """The site logo, and whether the admin replaced it."""
    custom = app.state.settings.photo_dir / "_default-icon.jpg"
    return Image.open(custom if custom.exists() else ASSETS / "logo.png").convert("RGB"), custom.exists()


def _shape(app, embedding) -> str:
    prompts = getattr(app.state.vision, "pet_vectors", None)
    if prompts is None or embedding is None:
        return "round"
    icon = np.asarray(embedding.to_numpy() if hasattr(embedding, "to_numpy") else embedding, dtype=np.float32)
    scores = {name: float(np.max(vectors @ icon)) for name, vectors in prompts.items()}
    return max(scores, key=scores.get)


def build(app, conn, user: dict) -> None:
    """Make or remake a pet. Its tour and visibility settings are kept."""
    if user["icon_id"]:
        icon = load_image(conn, user["icon_id"])
        body = _shape(app, conn.execute("SELECT embedding FROM images WHERE id = %s", (user["icon_id"],)).fetchone()["embedding"])
    else:
        icon, custom = _default_icon(app)
        body = _shape(app, app.state.vision.embed(icon)) if custom else "round"
    version = hashlib.sha256(MODEL_VERSION.encode() + body.encode() + icon.tobytes()).hexdigest()[:16]
    model = render(icon, body)
    conn.execute(
        """INSERT INTO pets (user_id, body, model, version, shapes) VALUES (%s, %s, %s, %s, %s) ON CONFLICT (user_id)
           DO UPDATE SET body = EXCLUDED.body, model = EXCLUDED.model, version = EXCLUDED.version, shapes = EXCLUDED.shapes""",
        (user["id"], body, model, version, MODEL_VERSION),
    )


def refresh(app, conn, user: dict) -> None:
    """Remake a pet that was built before the shapes last changed."""
    if conn.execute("SELECT 1 FROM pets WHERE user_id = %s AND shapes <> %s", (user["id"], MODEL_VERSION)).fetchone():
        build(app, conn, user)


def for_visitors(app, conn, owner: dict) -> dict | None:
    """The pet shown on someone's shared albums, as it looks now. None if they hid it."""
    refresh(app, conn, owner)
    return conn.execute("SELECT model, version FROM pets WHERE user_id = %s AND NOT hidden", (owner["id"],)).fetchone()


def use_builtin_icon(app, conn, user_id: UUID, name: Literal["jupiter"]) -> UUID:
    with Image.open(ASSETS / f"{name}.png") as file:
        rgba = file.convert("RGBA")
    icon = Image.new("RGB", rgba.size, "white")
    icon.paste(rgba, mask=rgba.getchannel("A"))
    icon_id = save_image(conn, icon, 512, app.state.vision.embed(icon), square=True)
    conn.execute("UPDATE users SET icon_id = %s, icon_source = %s WHERE id = %s", (icon_id, name, user_id))
    return icon_id


def replace_default(app, image: Image.Image) -> int:
    """Admin: change the logo, and the pet of everyone who still uses it."""
    side = min(512, *image.size)
    (app.state.settings.photo_dir / "_default-icon.jpg").write_bytes(to_jpeg(ImageOps.fit(image, (side, side))))
    with app.state.pool.connection() as conn:
        users = conn.execute("SELECT * FROM users WHERE icon_id IS NULL AND disabled_at IS NULL").fetchall()
        for user in users:
            build(app, conn, user)
    return len(users)


# --- routes -----------------------------------------------------------------------------------


@router.get("/images/{image_id}")
def image(image_id: UUID, request: Request):
    with request.app.state.pool.connection() as conn:
        row = conn.execute("SELECT data, mime FROM images WHERE id = %s", (image_id,)).fetchone()
    if not row:
        raise HTTPException(404, "Image not found.")
    return Response(bytes(row["data"]), media_type=row["mime"], headers={"Cache-Control": "public, max-age=31536000, immutable"})


@router.get("/icon")
def default_icon(request: Request):
    buffer = io.BytesIO()
    _default_icon(request.app)[0].save(buffer, "PNG")
    return Response(buffer.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=300"})


@router.get("/pet/model")
def model(request: Request, user: User):
    with request.app.state.pool.connection() as conn:
        row = conn.execute("SELECT model, version FROM pets WHERE user_id = %s", (user["id"],)).fetchone()
    if not row:
        raise HTTPException(404, "This account doesn't have a pet yet.")
    return _model_file(row)


@router.get("/shared/{slug}/pet")
def shared_model(slug: str, request: Request):
    """The pet of whoever shared an album, for anyone holding its open link."""
    with request.app.state.pool.connection() as conn:
        owner = conn.execute(
            """SELECT u.* FROM shares s JOIN users u ON u.workspace_id = s.workspace_id AND u.disabled_at IS NULL
               WHERE s.slug = %s AND s.revoked_at IS NULL AND s.expires_at > now()""",
            (slug,),
        ).fetchone()
        row = for_visitors(request.app, conn, owner) if owner else None
    if not row:
        raise HTTPException(404, "This album doesn't have a pet.")
    return _model_file(row)


def _model_file(row: dict) -> Response:
    return Response(bytes(row["model"]), media_type="model/gltf-binary", headers={"Cache-Control": "private, max-age=86400", "ETag": f'"{row["version"]}"'})


@router.get("/pet/motion")
def motion(request: Request, user: MaybeUser, share: str = ""):
    """The mood closest to an album's average photo. pgvector does the averaging and comparing."""
    if share:
        album = """SELECT p.embedding FROM photos p JOIN shared_copies c ON c.photo_id = p.id AND NOT c.remove
                   JOIN shares s ON s.id = c.share_id WHERE s.slug = %s AND s.revoked_at IS NULL AND s.expires_at > now()"""
        value = share
    elif user:
        album, value = "SELECT embedding FROM photos WHERE workspace_id = %s", user["workspace_id"]
    else:
        return {"mood": "calm"}
    with request.app.state.pool.connection() as conn:
        row = conn.execute(
            f"""SELECT m.mood FROM mood_anchors m, (SELECT avg(embedding) AS middle FROM ({album}) photos) a
                WHERE a.middle IS NOT NULL ORDER BY (1 - (m.embedding <=> a.middle)) - m.baseline DESC LIMIT 1""",
            (value,),
        ).fetchone()
    return {"mood": row["mood"] if row else "calm"}


@router.put("/pet")
def edit_pet(body: PetEdit, request: Request, user: User):
    with request.app.state.pool.connection() as conn:
        if body.hidden is not None:
            conn.execute("UPDATE pets SET hidden = %s WHERE user_id = %s", (body.hidden, user["id"]))
        if body.toured is not None:
            conn.execute("UPDATE pets SET toured_at = CASE WHEN %s THEN now() END WHERE user_id = %s", (body.toured, user["id"]))
    return {"ok": True}


@router.get("/history")
def history(request: Request, user: User):
    """Shared links this person opened. `open` is false once the owner turned a link off."""
    with request.app.state.pool.connection() as conn:
        return conn.execute(
            """SELECT slug, category, kind, title, visited_at,
                      CASE kind WHEN 'album' THEN EXISTS (SELECT 1 FROM shares s WHERE s.slug = h.slug AND revoked_at IS NULL AND expires_at > now())
                      ELSE EXISTS (SELECT 1 FROM shops s JOIN users u ON u.id = s.user_id WHERE s.slug = h.slug AND u.disabled_at IS NULL) END AS open
               FROM link_history h WHERE user_id = %s ORDER BY visited_at DESC LIMIT 200""",
            (user["id"],),
        ).fetchall()


@router.delete("/history/{kind}/{slug}")
def forget(kind: Literal["album", "shop"], slug: str, request: Request, user: User):
    with request.app.state.pool.connection() as conn:
        conn.execute("DELETE FROM link_history WHERE user_id = %s AND kind = %s AND slug = %s", (user["id"], kind, slug))
    return history(request, user)


