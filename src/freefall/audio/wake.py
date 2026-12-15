"""Local wake detection only. No transcription, app routing, GUI or model calls."""
import sys

import numpy as np

from . import personal
from .keyword import bank_scores, features, read_bank

_FRAME_BYTES = 480  # 10 ms hop at 24 kHz mono PCM16 (240 samples * 2 bytes)
_SILENCE_PAD = bytes(4800)  # 100 ms trailing silence for clean prefix framing
_PRE_ROLL_FRAMES = 12  # up to 120 ms pre-roll inside pause before command onset
_MIN_DIP_FRAMES = 4  # 40 ms minimum strict acoustic boundary dip
_MIN_SOFT_DIP_FRAMES = 6  # 60 ms minimum reverberant soft dip
_MIN_TRAILING_ACTIVE = 18  # 180 ms minimum follow-up speech after boundary
_MIN_PREFIX_FRAMES = 20
_MAX_PREFIX_FRAMES = 125
_MAX_LEADING_NOISE_FRAMES = 30  # up to 300 ms tap/sigh before solo wake


def _match_audio(audio, bank, samples, *, prefix_mode=False):
    item = features(audio)
    if item is None:
        return False
    n, _ = item
    min_short = 28 if prefix_mode else 20
    b_res = (
        bank_scores(
            item,
            bank,
            max_shift=1 if prefix_mode else 2,
            dtw_offset=0.105 if prefix_mode else 0.09,
        )
        if bank is not None
        else None
    )
    bank_margin = None
    if b_res is not None:
        pos_s, neg_s, is_short, h_s, t_s = b_res
        bank_margin = pos_s - neg_s
        if is_short:
            if (min_short <= n <= 95) and pos_s >= 0.72 and bank_margin >= 0.02 and h_s >= 0.55 and t_s >= 0.60:
                return True
        elif pos_s >= 0.66 and bank_margin >= 0.05 and h_s >= 0.50 and t_s >= 0.55:
            return True
    return personal.matches(
        item,
        samples,
        bank_margin=bank_margin,
        min_frames=min_short,
        prefix_mode=prefix_mode,
    )


def hit(audio, bank, samples):
    return _match_audio(audio, bank, samples, prefix_mode=False)


_DEFAULT_HIT = hit


def _check_hit(audio, bank, samples, *, prefix_mode=False):
    if hit is _DEFAULT_HIT:
        return _match_audio(audio, bank, samples, prefix_mode=prefix_mode)
    return hit(audio, bank, samples)


def find_wake(audio, bank, samples):
    """Classify an utterance as standalone wake, continuous wake+command, or none.

    Returns ("solo", 0), ("continuous", split_byte_offset), or ("none", 0).
    """
    nbytes = len(audio) & ~1
    if nbytes < 8640:
        return "none", 0
    if nbytes <= 124800 and _check_hit(audio[:nbytes], bank, samples, prefix_mode=False):
        return "solo", 0

    x = np.frombuffer(audio[:nbytes], dtype="<i2").astype(float)
    if len(x) < 720:
        return "none", 0
    frames = np.lib.stride_tricks.sliding_window_view(x, 720)[::240]
    rms = np.sqrt((frames**2).mean(axis=1))
    peak = float(rms.max())
    noise = float(np.percentile(rms, 10))
    if peak < max(35.0, 2.5 * noise):
        return "none", 0
    thr = max(35.0, peak * 0.058, noise * 2.1)
    active = rms > thr
    idx = np.flatnonzero(active)
    if len(idx) < _MIN_PREFIX_FRAMES + _MIN_TRAILING_ACTIVE:
        return "none", 0
    lo, hi = int(idx[0]), int(idx[-1])

    # Trim a short leading breath/tap/click (<= 300 ms) followed by >= 40 ms silence before solo wake.
    lead_q = 0
    for fi in range(lo + 2, min(hi, lo + _MAX_LEADING_NOISE_FRAMES + 6)):
        if not active[fi]:
            lead_q += 1
        else:
            if lead_q >= _MIN_DIP_FRAMES and (fi - lead_q - lo) <= _MAX_LEADING_NOISE_FRAMES:
                suffix = _SILENCE_PAD + audio[max(0, (fi - 3) * _FRAME_BYTES) : nbytes]
                if len(suffix) <= 124800 and _check_hit(suffix, bank, samples, prefix_mode=False):
                    return "solo", 0
                break
            lead_q = 0

    candidates = []
    for dip_thr, min_q in ((thr, _MIN_DIP_FRAMES), (max(thr, peak * 0.085), _MIN_SOFT_DIP_FRAMES)):
        quiet = 0
        for fi in range(lo + _MIN_PREFIX_FRAMES, min(hi, lo + _MAX_PREFIX_FRAMES)):
            if rms[fi] <= dip_thr:
                quiet += 1
            else:
                if quiet >= min_q:
                    dip_start = fi - quiet
                    dip_end = fi
                    if int(active[dip_end : hi + 1].sum()) >= _MIN_TRAILING_ACTIVE and (dip_start, dip_end) not in candidates:
                        candidates.append((dip_start, dip_end))
                quiet = 0

    for dip_start, dip_end in candidates:
        mid = (dip_start + dip_end) // 2
        cuts = (dip_start,) if mid == dip_start else (dip_start, mid)
        for cut in cuts:
            prefix = audio[: min(nbytes, cut * _FRAME_BYTES)] + _SILENCE_PAD
            if _check_hit(prefix, bank, samples, prefix_mode=True):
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
