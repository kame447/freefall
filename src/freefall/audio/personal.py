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


from .keyword import dtw_scores, duration_penalty, shift_freq


def score_samples(item, samples):
    """Score `item` against enrolled personal samples with DTW + ±1 log-freq shift."""
    if item is None or len(samples) < 2:
        return None
    n, seq = item
    lengths = np.array([float(length) for length, _ in samples])
    templates = np.stack([template for _, template in samples])
    pen = duration_penalty(lengths, n, stretch_free=1.80, compress_free=1.25, slope=0.15)
    best = np.full(len(samples), -1e9)
    best_h = np.zeros(len(samples))
    best_t = np.zeros(len(samples))
    for sh, sh_pen in ((0, 0.0), (-1, 0.022), (1, 0.022)):
        lin, dtw, hc, tc = dtw_scores(shift_freq(seq, sh), templates)
        comb = np.maximum(lin, dtw - 0.055) - pen - sh_pen
        mask = comb > best
        best = np.where(mask, comb, best)
        best_h = np.where(mask, hc, best_h)
        best_t = np.where(mask, tc, best_t)
    return best, best_h, best_t


def matches(item, samples, *, bank_margin=None, min_frames=20, prefix_mode=False):
    if item is None or len(samples) < 2:
        return False
    n, _ = item
    if n < min_frames:
        return False
    scored = score_samples(item, samples)
    if scored is None:
        return False
    scores, hs, ts = scored
    order = np.argsort(scores)
    s2 = float(scores[order[-2]])
    h2 = float(np.median(hs[order[-2:]]))
    t2 = float(np.median(ts[order[-2:]]))
    # Strong personal match passes unless the negative bank strongly favors a confusable word (e.g. スリー).
    if s2 >= 0.81 and h2 >= 0.55 and t2 >= 0.62:
        if bank_margin is None or s2 >= 0.90 or bank_margin >= -0.045:
            return True
    # Moderate personal match requires bank contrast not to prefer a negative template.
    if s2 >= 0.72 and h2 >= 0.58 and t2 >= 0.64:
        min_margin = -0.01 if prefix_mode else -0.02
        if bank_margin is None or bank_margin >= min_margin:
            return True
    return False
