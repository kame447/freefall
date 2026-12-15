"""Local wake detection only. No transcription, app routing, GUI or model calls."""
import sys

import numpy as np

from . import personal
from .keyword import features, matches_bank, read_bank

_FRAME_BYTES = 480  # 10 ms hop at 24 kHz mono PCM16 (240 samples * 2 bytes)
_SILENCE_PAD = bytes(4800)  # 100 ms trailing silence for clean prefix framing
_PRE_ROLL_FRAMES = 12  # up to 120 ms pre-roll inside pause before command onset
_MIN_DIP_FRAMES = 3  # 30 ms minimum acoustic boundary dip
_MIN_TRAILING_ACTIVE = 12  # 120 ms minimum follow-up speech after boundary
_MIN_PREFIX_FRAMES = 16
_MAX_PREFIX_FRAMES = 125


def hit(audio, bank, samples):
    item = features(audio)
    return personal.matches(item, samples) or matches_bank(item, bank)


def find_wake(audio, bank, samples):
    """Classify an utterance as standalone wake, continuous wake+command, or none.

    Returns ("solo", 0), ("continuous", split_byte_offset), or ("none", 0).
    """
    nbytes = len(audio) & ~1
    if nbytes < 9600:
        return "none", 0
    if nbytes <= 110400 and hit(audio[:nbytes], bank, samples):
        return "solo", 0

    x = np.frombuffer(audio[:nbytes], dtype="<i2").astype(float)
    if len(x) < 720:
        return "none", 0
    frames = np.lib.stride_tricks.sliding_window_view(x, 720)[::240]
    rms = np.sqrt((frames**2).mean(axis=1))
    peak = float(rms.max())
    noise = float(np.percentile(rms, 10))
    if peak < max(70.0, 3.2 * noise):
        return "none", 0
    thr = max(70.0, peak * 0.058, noise * 2.1)
    active = rms > thr
    idx = np.flatnonzero(active)
    if len(idx) < _MIN_PREFIX_FRAMES + _MIN_TRAILING_ACTIVE:
        return "none", 0
    lo, hi = int(idx[0]), int(idx[-1])

    candidates = []
    quiet = 0
    for fi in range(lo + _MIN_PREFIX_FRAMES, min(hi, lo + _MAX_PREFIX_FRAMES)):
        if not active[fi]:
            quiet += 1
        else:
            if quiet >= _MIN_DIP_FRAMES:
                dip_start = fi - quiet
                dip_end = fi
                if int(active[dip_end : hi + 1].sum()) >= _MIN_TRAILING_ACTIVE:
                    candidates.append((dip_start, dip_end))
            quiet = 0

    for dip_start, dip_end in candidates:
        mid = (dip_start + dip_end) // 2
        cuts = (dip_start,) if mid == dip_start else (dip_start, mid)
        for cut in cuts:
            prefix = audio[: min(nbytes, cut * _FRAME_BYTES)] + _SILENCE_PAD
            if hit(prefix, bank, samples):
                follow_frame = max(dip_start, dip_end - _PRE_ROLL_FRAMES)
                offset = min(nbytes, follow_frame * _FRAME_BYTES)
                return "continuous", offset
    return "none", 0


def encode_result(kind, offset=0, *, continuous=False):
    if not continuous:
        return b"1" if kind != "none" else b"0"
    if kind == "continuous":
        return b"2" + int(max(0, offset)).to_bytes(4, "little")
    if kind == "solo":
        return b"1" + (0).to_bytes(4, "little")
    return b"0" + (0).to_bytes(4, "little")


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    continuous = "--continuous" in args
    bank = read_bank()
    samples = personal.load()
    if bank is None and not samples:
        raise RuntimeError("Missing wake templates. Run scripts/build_wake_bank.py")
    source = sys.stdin.buffer
    while header := source.read(4):
        size = int.from_bytes(header, "little")
        if len(header) != 4 or not 0 < size <= 48000 * 3:
            return
        audio = source.read(size)
        if len(audio) != size:
            return
        if continuous:
            kind, offset = find_wake(audio, bank, samples)
            sys.stdout.buffer.write(encode_result(kind, offset, continuous=True))
        else:
            sys.stdout.buffer.write(b"1" if hit(audio, bank, samples) else b"0")
        sys.stdout.buffer.flush()
        del audio


if __name__ == "__main__":
    main()
