"""Local image analysis: CLIP embeddings, tagging, and the privacy check.

Nothing here sends an image anywhere. Faces are only *located*; no face
embeddings are computed or stored.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import httpx
import numpy as np
import onnxruntime
from fastembed import ImageEmbedding, TextEmbedding
from PIL import Image, ImageFilter
from rapidocr import RapidOCR

MODELS = Path(__file__).parent.parent / "models"
MODEL_SOURCE = "https://media.githubusercontent.com/media/opencv/opencv_zoo/main/models"
# Path under MODEL_SOURCE, and the SHA-256 it must match. YuNet is MIT, YOLOX is Apache-2.0.
FACE_MODEL = (
    "face_detection_yunet/face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
)
OBJECT_MODEL = (
    "object_detection_yolox/object_detection_yolox_2022nov.onnx",
    "c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063",
)

# Thresholds favour leaving a photo out over letting a risky one through.
# See the README for how they were measured.
FACE_SCORE = 0.75
PERSON_SCORE = 0.20
PERSON_LIMIT = 0.60
STREET_SCORE = 0.40
PLACE_LIMIT = 0.25
PLACE_SECTION_LIMIT = 0.60
TEXT_SCORE = 0.6

# COCO classes from the object detector. Vehicles and street furniture mean a street,
# and often number plates or signs.
PERSON_CLASS = 0
STREET_CLASSES = [2, 3, 5, 6, 7, 9, 10, 11, 12]

MOOD_PROMPTS = {
    "calm": "a calm, peaceful, quiet photo",
    "awe": "a vast, awe-inspiring, dramatic view",
    "playful": "a playful, colorful, cheerful photo",
    "reflective": "a quiet, contemplative, moody photo",
    "textured": "a close-up of rough texture and pattern",
    "surreal": "a surreal, dreamlike, strange photo",
}

# CLIP scores some prompts higher for every photo. Subtracting a typical score per
# mood (measured on a small mixed sample) stops "calm" and "awe" winning every time.
MOOD_BASELINES = {
    "calm": 0.225, "awe": 0.222, "playful": 0.210,
    "reflective": 0.214, "textured": 0.185, "surreal": 0.210,
}

TYPE_PROMPTS = {
    "nature": "a photo of nature, plants, water, animals or landscape",
    "art": "a photo of a painting, sculpture or artwork",
    "architecture": "a photo of a building or architecture",
    "detail": "a close-up photo of an object or food",
    "people": "a photo of a person or people",
}

# Decides whether an icon's pet gets arms and legs.
PET_PROMPTS = {
    "limbed": ["a cartoon character with a face", "an avatar of a person or creature", "an animal", "a robot or monster character"],
    "round": ["a round logo", "an abstract symbol", "a letter or a word mark", "a coin or badge", "a photo of an object or a landscape"],
}

# Each scene prompt belongs to one group, and the group totals decide the verdict.
# The value is the title a matching photo gets; file names are never used, since
# they can contain names or places.
SCENE_PROMPTS = {
    "person": {
        "a photo of a person": "One person",
        "a portrait of a person's face": "Portrait",
        "a group of people": "Together",
        "a person seen from behind": "Looking away",
    },
    "place": {
        "a famous landmark": "Landmark",
        "a photo of a monument or statue in a city": "Monument",
        "the exterior of a house": "House",
        "the exterior of a building": "Building",
        "a city street with buildings": "City street",
        "a city skyline": "Skyline",
        "a church, temple or castle": "Old walls",
        "a famous bridge": "Bridge",
        "a storefront with a sign": "Storefront",
        "the interior of a grand building or museum": "Interior",
        "a famous mountain or national park viewpoint": "Mountain view",
    },
    "clear": {
        "a forest with trees": "Among the trees",
        "a sandy beach with waves": "Waves on the sand",
        "the ocean": "Open water",
        "clouds in the sky": "Clouds",
        "a sunset": "Last light",
        "hills and mountains": "Distant hills",
        "a lake or river": "Still water",
        "a field of flowers": "Flowers",
        "a close-up of a plant": "Leaves up close",
        "a plate of food": "At the table",
        "an animal": "Animal encounter",
        "a close-up of an object": "Small detail",
        "an abstract texture or pattern": "Pattern",
    },
}

PALETTE = {
    "charcoal": (48, 48, 50), "slate": (100, 112, 124), "pearl": (222, 220, 214),
    "chalk": (246, 245, 242), "sand": (212, 188, 150), "ochre": (200, 142, 52),
    "terracotta": (188, 94, 64), "coral": (240, 128, 108), "crimson": (168, 36, 48),
    "rose": (222, 160, 172), "plum": (108, 58, 98), "cobalt": (36, 78, 170),
    "sky": (136, 186, 226), "teal": (28, 122, 128), "sea glass": (160, 206, 190),
    "sage": (150, 166, 130), "moss": (92, 108, 52), "pine": (32, 66, 48),
    "bark": (92, 66, 46), "sunshine": (244, 206, 66),
}


@dataclass
class Analysis:
    embedding: np.ndarray
    title: str
    photo_type: str
    colors: list[str]
    reasons: list[str] = field(default_factory=list)


def model_file(source: str, sha256: str) -> str:
    """Download a detector once, and refuse a file that isn't the expected one."""
    path = MODELS / Path(source).name
    if not path.exists():
        response = httpx.get(f"{MODEL_SOURCE}/{source}", follow_redirects=True, timeout=120)
        response.raise_for_status()
        if hashlib.sha256(response.content).hexdigest() != sha256:
            raise RuntimeError(f"{path.name} doesn't match its expected checksum.")
        MODELS.mkdir(exist_ok=True)
        partial = path.with_suffix(f".{os.getpid()}.part")
        partial.write_bytes(response.content)
        partial.replace(path)  # atomic, so another process never reads half a file
    return str(path)


def _yolox_grid() -> tuple[np.ndarray, np.ndarray]:
    """Cell position and size for each row of YOLOX output, used to turn it into boxes."""
    cells = [np.stack(np.meshgrid(np.arange(640 // s), np.arange(640 // s)), 2).reshape(-1, 2) for s in (8, 16, 32)]
    return np.concatenate(cells), np.repeat((8, 16, 32), [len(c) for c in cells])


GRID, STRIDE = _yolox_grid()


def _softmax(values: np.ndarray) -> np.ndarray:
    exp = np.exp(values - values.max())
    return exp / exp.sum()


def _unit(rows) -> np.ndarray:
    matrix = np.asarray(list(rows), dtype=np.float32)
    return matrix / np.linalg.norm(matrix, axis=1, keepdims=True)


class Vision:
    def __init__(self) -> None:
        text = TextEmbedding("Qdrant/clip-ViT-B-32-text")
        self._image = ImageEmbedding("Qdrant/clip-ViT-B-32-vision")
        self._ocr = RapidOCR(params={"Global.log_level": "error"})
        self._objects = onnxruntime.InferenceSession(model_file(*OBJECT_MODEL), providers=["CPUExecutionProvider"])
        self._faces = cv2.FaceDetectorYN.create(model_file(*FACE_MODEL), "", (320, 320), FACE_SCORE)
        self._lock = threading.Lock()  # the OpenCV detector is not thread-safe

        self.mood_vectors = dict(zip(MOOD_PROMPTS, _unit(text.embed(list(MOOD_PROMPTS.values())))))
        self._type_names = list(TYPE_PROMPTS)
        self._type_vectors = _unit(text.embed(list(TYPE_PROMPTS.values())))
        self._scene_groups = [g for g, prompts in SCENE_PROMPTS.items() for _ in prompts]
        self._scene_titles = [t for prompts in SCENE_PROMPTS.values() for t in prompts.values()]
        self._scene_vectors = _unit(text.embed([p for ps in SCENE_PROMPTS.values() for p in ps]))

        self.pet_vectors = {body: _unit(text.embed(prompts)) for body, prompts in PET_PROMPTS.items()}

    def embed(self, image: Image.Image) -> np.ndarray:
        with self._lock:
            return _unit(self._image.embed([image]))[0]

    def analyze(self, image: Image.Image) -> Analysis:
        """Analyse an upright RGB image. Any detector error propagates, so nothing is saved."""
        with self._lock:
            embedding = _unit(self._image.embed([image]))[0]
            scene = self.scene_scores(embedding)
            section_place = max(self.scene_scores(v)["place"] for v in _unit(self._image.embed(sections(image))))
            person, street = self.object_scores(image)
            faces = self.count_faces(image)
            has_text = self.has_text(image)

        reasons = []
        if faces:
            reasons.append("face")
        elif person >= PERSON_SCORE or scene["person"] >= PERSON_LIMIT:
            reasons.append("person")
        if scene["place"] >= PLACE_LIMIT or section_place >= PLACE_SECTION_LIMIT or street >= STREET_SCORE:
            reasons.append("place")
        if has_text:
            reasons.append("text")

        photo_type = self._type_names[int(np.argmax(self._type_vectors @ embedding))]
        # A photo that passed never gets a title naming a person or place.
        allowed = np.array([bool(reasons) or group == "clear" for group in self._scene_groups])
        title = self._scene_titles[int(np.argmax(np.where(allowed, self._scene_vectors @ embedding, -1)))]
        return Analysis(embedding, title, photo_type, dominant_colors(image), reasons)

    def scene_scores(self, embedding: np.ndarray) -> dict[str, float]:
        probabilities = _softmax(100 * (self._scene_vectors @ embedding))
        scores = dict.fromkeys(SCENE_PROMPTS, 0.0)
        for group, probability in zip(self._scene_groups, probabilities):
            scores[group] += float(probability)
        return scores

    def background(self, image: Image.Image) -> np.ndarray | None:
        """Embed the scene with everyone blurred out, to recognise the same place again.

        Returns None when people fill over half the photo, since blurred portraits all look alike.
        """
        with self._lock:
            found, scale = self._detect(image)
            scene = image.copy()
            covered = np.zeros((image.height, image.width), bool)
            blurred = image.filter(ImageFilter.GaussianBlur(max(image.size) / 25))
            for index in np.flatnonzero(found[:, 4] * found[:, 5 + PERSON_CLASS] >= PERSON_SCORE):
                x, y = (found[index, :2] + GRID[index]) * STRIDE[index] / scale
                w, h = np.exp(found[index, 2:4]) * STRIDE[index] / scale * 1.1
                box = tuple(int(v) for v in (max(0, x - w / 2), max(0, y - h / 2),
                                             min(image.width, x + w / 2), min(image.height, y + h / 2)))
                if box[0] < box[2] and box[1] < box[3]:
                    scene.paste(blurred.crop(box), box)
                    covered[box[1]:box[3], box[0]:box[2]] = True
            if covered.mean() > 0.5:
                return None
            return _unit(self._image.embed([scene]))[0]

    def object_scores(self, image: Image.Image) -> tuple[float, float]:
        """Highest score for a person at any angle, and for a vehicle or street sign."""
        found, _ = self._detect(image)
        scores = found[:, 4:5] * found[:, 5:]
        return float(scores[:, PERSON_CLASS].max()), float(scores[:, STREET_CLASSES].max())

    def _detect(self, image: Image.Image) -> tuple[np.ndarray, float]:
        scale = 640 / max(image.size)
        view = image.resize((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
        canvas = np.full((640, 640, 3), 114, dtype=np.float32)
        canvas[: view.height, : view.width] = np.asarray(view)
        name = self._objects.get_inputs()[0].name
        return self._objects.run(None, {name: canvas.transpose(2, 0, 1)[None]})[0][0], scale

    def count_faces(self, image: Image.Image) -> int:
        """Look at two scales and sideways, since small or rotated faces are easy to miss."""
        best = 0
        for longest, angle in ((640, 0), (1600, 0), (960, 90), (960, 270)):
            view = image.rotate(angle, expand=True) if angle else image
            scale = longest / max(view.size)
            view = view.resize((max(1, round(view.width * scale)), max(1, round(view.height * scale))))
            pixels = cv2.cvtColor(np.asarray(view), cv2.COLOR_RGB2BGR)
            self._faces.setInputSize(view.size)
            _, found = self._faces.detect(pixels)
            best = max(best, 0 if found is None else len(found))
        return best

    def has_text(self, image: Image.Image) -> bool:
        """True when readable text such as a sign, address or number plate is present."""
        result = self._ocr(cv2.cvtColor(np.asarray(image), cv2.COLOR_RGB2BGR))
        pairs = zip(result.txts or (), result.scores or ())
        return any(score >= TEXT_SCORE and len(re.sub(r"\W", "", text)) >= 3 for text, score in pairs)


def sections(image: Image.Image) -> list[Image.Image]:
    """Nine overlapping half-size views, so a building in one corner still stands out."""
    w, h = image.size
    return [
        image.crop((int(x * w), int(y * h), int((x + 0.5) * w) + 1, int((y + 0.5) * h) + 1))
        for x in (0, 0.25, 0.5)
        for y in (0, 0.25, 0.5)
    ]


def dominant_colors(image: Image.Image, count: int = 3) -> list[str]:
    small = np.asarray(image.resize((48, 48))).reshape(-1, 3).astype(np.float32)
    names = list(PALETTE)
    swatches = np.asarray([PALETTE[n] for n in names], dtype=np.float32)
    nearest = np.linalg.norm(small[:, None] - swatches[None], axis=2).argmin(axis=1)
    order = np.bincount(nearest, minlength=len(names)).argsort()[::-1]
    return [names[i] for i in order[:count]]
