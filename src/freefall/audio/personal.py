"""Device-only wake samples. Each stores duration and a quantized spectral summary."""
import base64
import json
from pathlib import Path

import numpy as np

from .keyword import features

PROFILE = Path.home() / "Library/Application Support/Freefall/Private/voice.json"


def encode(pcm):
    item = features(pcm)
    if item is None or not 16 <= item[0] <= 105:
        return ""
    n, seq = item
    values = np.rint(seq * 600).clip(-127, 127).astype("i1")
    return base64.b64encode(bytes([n]) + values.tobytes()).decode("ascii")


def load():
    try:
        if PROFILE.is_symlink() or PROFILE.stat().st_size > 16384:
            return [], []
        obj = json.loads(PROFILE.read_text(encoding="utf8"))
        if not isinstance(obj, dict) or not isinstance(obj.get("samples"), list) or len(obj["samples"]) != 5:
            return [], []
        samples = []
        for value in obj["samples"]:
            raw = base64.b64decode(value, validate=True)
            if len(raw) != 545 or not 16 <= raw[0] <= 105:
                return [], []
            x = np.frombuffer(raw[1:], dtype="i1").astype(float).reshape(16, 34)
            samples.append((raw[0], x / max(1, np.linalg.norm(x))))
        words = obj.get("words", [])
        return samples, [w for w in words if isinstance(w, str) and 0 < len(w) < 40][:8]
    except (OSError, TypeError, ValueError):
        return [], []


def matches(pcm, samples):
    item = features(pcm) if samples else None
    if item is None:
        return False
    n, seq = item
    scores = [np.sum(seq * template) - .17 * abs(np.log(length/n))
              for length, template in samples]
    return sum(score >= .78 for score in scores) >= 2
