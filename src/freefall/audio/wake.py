"""Local wake detection only. No transcription, app routing, GUI or model calls."""
import sys

from . import personal
from .keyword import features, matches_bank, read_bank


def hit(audio, bank, samples):
    item = features(audio)
    return personal.matches(item, samples) or matches_bank(item, bank)


def main():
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
        sys.stdout.buffer.write(b"1" if hit(audio, bank, samples) else b"0")
        sys.stdout.buffer.flush()
        del audio


if __name__ == "__main__":
    main()
