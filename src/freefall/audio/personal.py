"""Device-only wake samples. Each stores duration and a quantized spectral summary."""
import base64
import json
from pathlib import Path

import numpy as np

PROFILE = Path.home() / "Library/Application Support/Freefall/Private/voice.json"


def load():
    try:
        if PROFILE.is_symlink() or PROFILE.stat().st_size > 16384:
            return []
        obj = json.loads(PROFILE.read_text(encoding="utf8"))
        if not isinstance(obj, dict) or not isinstance(obj.get("samples"), list) or len(obj["samples"]) != 5:
            return []
        samples = []
        for value in obj["samples"]:
            raw = base64.b64decode(value, validate=True)
            if len(raw) != 545 or not 16 <= raw[0] <= 105:
                return []
            x = np.frombuffer(raw[1:], dtype="i1").astype(float).reshape(16, 34)
            samples.append((raw[0], x / max(1, np.linalg.norm(x))))
        return samples
    except (OSError, TypeError, ValueError, KeyError, IndexError):
        return []


def matches(item, samples):
    if item is None or len(samples) < 2:
        return False
    n, seq = item
    scores = [np.sum(seq * template) - .17 * abs(np.log(length/n))
              for length, template in samples]
    return sum(score >= .70 for score in scores) >= 2
