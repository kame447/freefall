"""Local acoustic wake templates. No transcript or microphone recordings on disk."""
from pathlib import Path

import numpy as np

BANK = Path.home() / "Library/Application Support/Freefall/Models/wake-v1.npz"
_BINS = np.geomspace(150, 8500, 34)
_FREQ = np.fft.rfftfreq(1024, 1 / 24000)
_FILTER = np.maximum(0, 1 - abs(np.log(np.maximum(1, _FREQ[:, None]) / _BINS)) /
                     np.log(_BINS[1] / _BINS[0]))
_FILTER /= _FILTER.sum(axis=0)
_WINDOW = np.hanning(720)


def features(pcm):
    nbytes = len(pcm) & ~1
    if not 8640 <= nbytes <= 124800:
        return None
    x = np.frombuffer(pcm[:nbytes], dtype="<i2").astype(float)
    if len(x) < 720:
        return None
    frames = np.lib.stride_tricks.sliding_window_view(x, 720)[::240]
    rms = np.sqrt((frames**2).mean(axis=1))
    peak = float(rms.max())
    noise = float(np.percentile(rms, 10))
    if peak < max(35.0, 2.5 * noise):
        return None
    idx = np.flatnonzero(rms > max(peak * 0.058, noise * 2.1))
    if len(idx) == 0:
        return None
    lo, hi = max(0, int(idx[0]) - 3), min(len(frames), int(idx[-1]) + 4)
    n = hi - lo
    if not 16 <= n <= 185:
        return None
    power = abs(np.fft.rfft(frames * _WINDOW, 1024)) ** 2 @ _FILTER
    power = np.maximum(0, power[lo:hi] - np.percentile(power, 10, axis=0))
    log = np.log1p(power / max(1, power.max() * 1e-5))
    log -= log.mean(axis=1, keepdims=True)
    log -= 0.55 * log.mean(axis=0)
    log /= np.maximum(1, np.linalg.norm(log, axis=1, keepdims=True))
    seq = np.stack([part.mean(axis=0) for part in np.array_split(log, 16)])
    return n, seq / max(0.1, np.linalg.norm(seq))


def read_bank(path=BANK):
    try:
        with np.load(path, allow_pickle=False) as f:
            return f["length"], f["templates"], f["positive"], f["short"]
    except (OSError, KeyError, ValueError):
        return None


def shift_freq(seq, shift):
    """Shift a (16, 34) log-frequency spectrogram by `shift` bins (formant/tone tolerance)."""
    if shift == 0:
        return seq
    out = np.zeros_like(seq)
    if shift > 0:
        out[:, shift:] = seq[:, :-shift]
        out[:, :shift] = seq[:, :1]
    else:
        out[:, :shift] = seq[:, -shift:]
        out[:, shift:] = seq[:, -1:]
    return out / max(0.1, float(np.linalg.norm(out)))


def duration_penalty(tmpl_len, n, *, stretch_free=1.75, compress_free=1.08, slope=0.17):
    """Asymmetric duration penalty: generous for elongated vowels, tighter for shortened words."""
    log_r = np.log(float(n) / np.maximum(1.0, tmpl_len))
    over = np.maximum(0.0, log_r - np.log(stretch_free))
    under = np.maximum(0.0, -log_r - np.log(compress_free))
    return slope * (over + under)


def dtw_scores(seq, templates, *, band=3, warp_cost=0.12):
    """Vectorized energy-weighted Sakoe-Chiba DTW (cost-minimization) plus linear similarity.

    Minimizes non-negative step cost `(1 - cos_sim) * w` (+ `warp_cost * w` on off-diagonal
    warps) so the alignment cannot inflate scores by zig-zagging.
    `seq`: (16, 34), `templates`: (N, 16, 34).
    Returns (linear_sim, dtw_sim, head_sim, tail_sim), each shape (N,).
    """
    lin = np.sum(templates * seq, axis=(1, 2))
    s_norm = np.linalg.norm(seq, axis=-1, keepdims=True)
    t_norm = np.linalg.norm(templates, axis=-1, keepdims=True)
    s_u = seq / np.maximum(1e-6, s_norm)
    t_u = templates / np.maximum(1e-6, t_norm)
    sim_mat = np.einsum("id,njd->nij", s_u, t_u)
    weights = np.sqrt(s_norm[None, :, 0, None] * t_norm[:, None, :, 0])
    step_cost = np.maximum(0.0, 1.0 - sim_mat) * weights
    warp_extra = warp_cost * weights
    count = sim_mat.shape[0]
    inf = 1e9
    dp = np.full((count, 16, 16), inf, dtype=np.float64)
    wsum = np.ones((count, 16, 16), dtype=np.float64)
    dp[:, 0, 0] = step_cost[:, 0, 0]
    wsum[:, 0, 0] = weights[:, 0, 0]
    for i in range(16):
        j_lo = max(0, i - band)
        j_hi = min(16, i + band + 1)
        for j in range(j_lo, j_hi):
            if i == 0 and j == 0:
                continue
            best = np.full(count, inf)
            best_w = np.ones(count)
            if i > 0 and j > 0:
                best = dp[:, i - 1, j - 1] + step_cost[:, i, j]
                best_w = wsum[:, i - 1, j - 1] + weights[:, i, j]
            if i > 0 and abs((i - 1) - j) <= band:
                cand = dp[:, i - 1, j] + step_cost[:, i, j] + warp_extra[:, i, j]
                mask = cand < best
                best = np.where(mask, cand, best)
                best_w = np.where(mask, wsum[:, i - 1, j] + weights[:, i, j], best_w)
            if j > 0 and abs(i - (j - 1)) <= band:
                cand = dp[:, i, j - 1] + step_cost[:, i, j] + warp_extra[:, i, j]
                mask = cand < best
                best = np.where(mask, cand, best)
                best_w = np.where(mask, wsum[:, i, j - 1] + weights[:, i, j], best_w)
            dp[:, i, j] = best
            wsum[:, i, j] = best_w
    dtw_sim = 1.0 - dp[:, 15, 15] / np.maximum(1e-6, wsum[:, 15, 15])
    pad_w = min(2, band)
    head_sim = sim_mat[:, : 5 + pad_w, :5].max(axis=1).mean(axis=1)
    tail_sim = sim_mat[:, 11 - pad_w :, 11:].max(axis=1).mean(axis=1)
    return lin, dtw_sim, head_sim, tail_sim


def bank_scores(item, bank, *, max_shift=2, dtw_offset=0.09):
    """Score `item` against positive and negative bank templates with DTW + log-freq shift."""
    if item is None or bank is None:
        return None
    n, seq = item
    lengths, templates, positive, short = bank
    pos_idx = np.flatnonzero(positive)
    neg_idx = np.flatnonzero(~positive)
    if len(pos_idx) == 0:
        return None
    pen = duration_penalty(lengths, n, stretch_free=1.75, compress_free=1.08, slope=0.17)
    shifts = ((0, 0.0), (-1, 0.022), (1, 0.022))
    if max_shift >= 2:
        shifts += ((-2, 0.045), (2, 0.045))

    lin_all = np.full(len(lengths), -1e9)
    for sh, sh_pen in shifts:
        sc = np.sum(templates * shift_freq(seq, sh), axis=(1, 2)) - pen - sh_pen
        lin_all = np.maximum(lin_all, sc)

    # Fast early exit for clearly non-wake utterances (keeps CPU load minimal).
    if float(lin_all[pos_idx].max()) < 0.45:
        pi_g = int(pos_idx[lin_all[pos_idx].argmax()])
        neg_s = float(lin_all[neg_idx].max()) if len(neg_idx) else -1.0
        return float(lin_all[pi_g]), neg_s, bool(short[pi_g]), 0.0, 0.0

    top_n = neg_idx[np.argsort(lin_all[neg_idx])[-14:]] if len(neg_idx) > 14 else neg_idx
    sub = np.concatenate([pos_idx, top_n])
    sub_tmpls = templates[sub]
    sub_pen = pen[sub]
    best = np.full(len(sub), -1e9)
    best_h = np.zeros(len(sub))
    best_t = np.zeros(len(sub))
    for sh, sh_pen in shifts:
        lin, dtw, hc, tc = dtw_scores(shift_freq(seq, sh), sub_tmpls)
        comb = np.maximum(lin, dtw - dtw_offset) - sub_pen - sh_pen
        mask = comb > best
        best = np.where(mask, comb, best)
        best_h = np.where(mask, hc, best_h)
        best_t = np.where(mask, tc, best_t)

    n_pos = len(pos_idx)
    pi_local = int(best[:n_pos].argmax())
    pi_global = int(pos_idx[pi_local])
    neg_s = float(best[n_pos:].max()) if len(sub) > n_pos else -1.0
    return float(best[pi_local]), neg_s, bool(short[pi_global]), float(best_h[pi_local]), float(best_t[pi_local])


def matches_bank(item, bank, *, min_short_frames=20, max_shift=2, dtw_offset=0.09):
    res = bank_scores(item, bank, max_shift=max_shift, dtw_offset=dtw_offset)
    if res is None:
        return False
    n, _ = item
    pos_s, neg_s, is_short, h_s, t_s = res
    margin = pos_s - neg_s
    # Require a clear positive over similar words (e.g. スリー / 振り) and coherent head/tail.
    if is_short:
        return (min_short_frames <= n <= 95) and pos_s >= 0.72 and margin >= 0.02 and h_s >= 0.55 and t_s >= 0.60
    return pos_s >= 0.66 and margin >= 0.05 and h_s >= 0.50 and t_s >= 0.55
