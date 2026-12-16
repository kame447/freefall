"""Incremental acoustic prefix detection. PCM stays in RAM and never enters a model here."""

import json
import os
import struct
import sys
import tempfile

import numpy as np

from .keyword import BANK, features, read_bank

CHUNK = 1920
HOP = 480
PAD = bytes(4800)
PROFILE = BANK.with_name("wake-personal-v2.npz")
LIMIT = 32


def personal(path):
    if not path.exists():
        return []
    if path.is_symlink() or path.stat().st_size > 200000:
        raise ValueError("invalid profile")
    with np.load(path, allow_pickle=False) as f:
        n, x = f["length"], f["templates"]
        if x.shape != (len(n), 16, 34) or len(n) > LIMIT or not np.isfinite(x).all():
            raise ValueError("invalid templates")
        return list(zip(n, x))


def save(path, rows):
    if not rows:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        n, x = zip(*rows)
        np.savez(f, length=n, templates=np.asarray(x, dtype="float32"))
    os.replace(f.name, path)


class Matcher:
    def __init__(self, bank, rows):
        lengths, templates, pos, short = bank
        self.lengths = np.r_[lengths, [n for n, _ in rows]]
        self.templates = np.concatenate((templates, np.array([x for _, x in rows]).reshape(-1, 16, 34)))
        self.pos = np.r_[pos, np.ones(len(rows), bool)]
        self.short = np.r_[short, np.ones(len(rows), bool)]

    def scores(self, item, mask=None):
        n, x = item
        sims = np.sum(self.templates * x, axis=(1, 2)) - 0.12 * np.abs(np.log(self.lengths / n))
        i = int(np.argmax(np.where(self.pos if mask is None else mask, sims, -1)))
        return float(sims[i]), float(sims[~self.pos].max()), self.short[i]


class Stream:
    """One utterance at a time. Score prefixes during speech, not after it.

    The best prefix is provisional until the command ends: later audio may
    match a negative template (e.g. フリー素材). Never dispatch a partial.
    """

    def __init__(self, matcher, *, full_audio=False):
        self.full_audio = full_audio
        self.matcher = matcher
        self.floor = 45.0
        self.levels = [18.0] * 8
        self.reset()

    def reset(self):
        self.buf = bytearray()
        self.voiced = self.quiet = 0
        self.best = None
        self.veto = False
        self.discard = False

    def finish(self):
        buf = bytes(self.buf)
        if self.veto or self.best is None:
            return "none", b"", None
        _, cut, item = self.best
        tail = np.frombuffer(buf[cut:], dtype="<i2").astype(float)
        voiced = np.sqrt(np.mean(tail[: len(tail) // 240 * 240].reshape(-1, 240) ** 2, axis=1)) > self.floor * 2.2
        if voiced.sum() < 10:
            s, neg, _ = self.matcher.scores(item)
            if s < 0.71 or s - neg < (0.0 if s >= 0.90 else 0.015):
                return "none", b"", None
            return "solo", b"", item
        # Keep the consonant at the boundary even if the best template runs slightly long.
        return "command", buf[max(0, cut - 6 * HOP) :], item

    def feed(self, chunk):
        rms = float(np.sqrt(np.mean(np.frombuffer(chunk, dtype="<i2").astype(float) ** 2)))
        self.levels.append(rms)
        del self.levels[:-80]
        if len(self.levels) >= 20:
            self.floor = max(18, min(500, sorted(self.levels)[len(self.levels) // 6]))
        active = rms > max(45, self.floor * 2.2)
        self.quiet = 0 if active else self.quiet + 1
        if self.discard:
            if self.quiet >= 12:
                self.reset()
            return
        if not self.voiced and not active:
            self.floor = max(18, min(180, 0.92 * self.floor + 0.08 * rms))
            self.buf.extend(chunk)
            del self.buf[: -3 * CHUNK]
            return
        self.voiced += int(active)
        self.buf.extend(chunk)
        if len(self.buf) > 16 * 48000:
            self.reset()
            self.discard = True
            return
        if len(self.buf) <= 48000 * 1.7 and self.quiet <= 1:
            for length in (len(self.buf) - 2 * HOP, len(self.buf)):
                if length < 8640:
                    continue
                item = features(PAD + self.buf[:length] + PAD)
                if item is None:
                    continue
                s, neg, _ = self.matcher.scores(item, self.matcher.short)
                long_score, _, _ = self.matcher.scores(item, self.matcher.pos & ~self.matcher.short)
                if self.best and length > self.best[1] + 9 * HOP and neg >= 0.90 and neg > max(s, long_score) + 0.04:
                    self.veto = True
                if 18 <= item[0] <= 95 and s >= 0.675 and s - neg >= (-0.11 if s >= 0.71 else -0.04):
                    if self.best is None or s > self.best[0]:
                        self.best = (s, length, item)
                if long_score >= 0.78 and long_score - neg >= 0.055:
                    if self.best is None or long_score > self.best[0]:
                        self.best = (long_score, length, item)
        if self.quiet < 12:
            return
        result = self.finish() if self.voiced >= 3 else ("none", b"", None)
        # Allow a short pause *inside* a request. A completed call alone
        # never arms a later utterance. Practice still previews just the tail.
        if result[0] == "solo" and self.quiet < 24:
            return
        if result[0] == "command" and self.full_audio:
            result = ("command", bytes(self.buf), result[2])
        self.reset()
        return result


def practice(mode, pcm, bank, path=PROFILE):
    rows = personal(path)
    if mode == "clear":
        rows = []
    elif mode.startswith("remove-"):
        index = int(mode.split("-")[1])
        if not 0 <= index < len(rows):
            raise ValueError("invalid index")
        rows.pop(index)
    elif mode == "list":
        return dict(count=len(rows))
    else:
        matcher = Matcher(bank, rows)
        stream = Stream(matcher)
        result = None
        for i in range(0, len(pcm) + 24 * CHUNK, CHUNK):
            result = stream.feed(pcm[i : i + CHUNK].ljust(CHUNK, b"\0"))
            if result:
                break
        kind, tail, item = result or ("none", b"", None)
        if mode == "test":
            return dict(count=len(rows), kind=kind, offset=max(0, i + CHUNK - len(tail)) if tail else -1)
        if mode == "word":
            item = features(PAD + pcm + PAD)
            if item is not None:
                s, neg, short = matcher.scores(item)
                if not short or not 18 <= item[0] <= 100 or s < 0.46 or neg > s + 0.04 or (neg >= 0.90 and neg >= s):
                    item = None
        elif mode != "phrase" or kind != "command" or not item or not matcher.scores(item)[2]:
            item = None
        if item is None:
            return dict(count=len(rows), kind="retry")
        if len(rows) >= LIMIT:
            return dict(count=len(rows), kind="full")
        rows.append(item)
    save(path, rows)
    return dict(count=len(rows), kind="saved")


def main():
    # R drops the partial utterance. Only complete, cue-inclusive audio
    # leaves the detector. Use a separate mode from the old command-only pipe.
    mode = sys.argv[1]
    bank = read_bank()
    if mode == "stream":
        return  # incompatible legacy client: never feed unverified push-to-talk
    if mode != "verify-stream":
        print(json.dumps(practice(mode, sys.stdin.buffer.read(48000 * 8), bank)))
        return
    stream = Stream(Matcher(bank, personal(PROFILE)), full_audio=True)
    source = sys.stdin.buffer
    while op := source.read(1):
        if op == b"R":
            stream.reset()
            continue
        chunk = source.read(CHUNK)
        if op != b"A" or len(chunk) != CHUNK:
            return
        _, data, _ = stream.feed(chunk) or ("none", b"", None)
        sys.stdout.buffer.write(struct.pack("<I", len(data)) + data)
        sys.stdout.buffer.flush()


if __name__ == "__main__":
    main()
