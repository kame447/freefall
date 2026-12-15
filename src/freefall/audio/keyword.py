"""Local acoustic wake templates. No transcript or microphone recordings on disk."""
from pathlib import Path

import numpy as np

BANK = Path.home() / "Library/Application Support/Freefall/Models/wake-v1.npz"
_BINS = np.geomspace(150, 8500, 34)
_FREQ = np.fft.rfftfreq(1024, 1/24000)
_FILTER = np.maximum(0, 1 - abs(np.log(np.maximum(1, _FREQ[:, None]) / _BINS)) /
                     np.log(_BINS[1] / _BINS[0]))
_FILTER /= _FILTER.sum(axis=0)
_WINDOW = np.hanning(720)


def features(pcm):
    if not 9600 <= len(pcm) <= 110400:
        return None
    x = np.frombuffer(pcm, dtype="<i2").astype(float)
    frames = np.lib.stride_tricks.sliding_window_view(x, 720)[::240]
    rms = np.sqrt((frames**2).mean(axis=1))
    peak = rms.max()
    noise = np.percentile(rms, 10)
    if peak < max(70, 3.2 * noise):
        return None
    idx = np.flatnonzero(rms > max(peak * .058, noise * 2.1))
    lo, hi = max(0, idx[0] - 3), min(len(frames), idx[-1] + 4)
    n = hi - lo
    if not 16 <= n <= 175:
        return None
    power = abs(np.fft.rfft(frames * _WINDOW, 1024))**2 @ _FILTER
    power = np.maximum(0, power[lo:hi] - np.percentile(power, 10, axis=0))
    log = np.log1p(power / max(1, power.max() * 1e-5))
    log -= log.mean(axis=1, keepdims=True)
    log -= .55 * log.mean(axis=0)
    log /= np.maximum(1, np.linalg.norm(log, axis=1, keepdims=True))
    seq = np.stack([part.mean(axis=0) for part in np.array_split(log, 16)])
    return n, seq / max(.1, np.linalg.norm(seq))


def read_bank(path=BANK):
    try:
        with np.load(path, allow_pickle=False) as f:
            return f["length"], f["templates"], f["positive"], f["short"]
    except (OSError, KeyError, ValueError):
        return None


def assess(pcm, bank):
    item = features(pcm) if bank is not None else None
    if item is None:
        return None
    n, seq = item
    lengths, templates, positive, short = bank
    sim = np.sum(templates * seq, axis=(1, 2)) - .17 * abs(np.log(lengths / n))
    best = int(sim.argmax())
    margin = sim[positive].max() - sim[~positive].max()
    if positive[best] and not short[best] and sim[best] >= .65 and margin >= .06:
        return "wake"
    # For a short near-homophone require both the recognizer and acoustic evidence.
    # A brief vowel is common in casual speech. Keep the ASR check and
    # require stronger acoustic evidence as the duration gets shorter.
    if 24 <= n < 40 and sim[short].max() >= .70 and margin >= -.055:
        return "short"
    if n < 31 or margin < -.02:
        return "uncertain"
    return None
