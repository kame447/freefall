"""Create local spectral templates from macOS speech synthesis, never the microphone."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import subprocess
import tempfile

import numpy as np
from freefall.audio.keyword import BANK, features
from freefall.audio.sources import read_wav

WORDS = "フリー フリーホール フリーフォール フリー素材 振り フリーズ 冬 無理 スリー フリーダイヤル 今日はフリーです 開いて フリマ フレーム ありがとう お疲れ様です ヘイシリ 古い フリック".split()
VOICES = [("Kyoko", 180), ("Eddy", 160), ("Flo", 190), ("Reed", 215), ("Sandy", 145), ("Rocko", 185), ("Shelley", 205)]


def build(directory):
    def sample(args):
        (name, speed), index = args
        wav = directory / f"{name}{index}.wav"
        if not wav.exists():
            voice = "Kyoko" if name == "Kyoko" else name + " (日本語（日本）)"
            aiff = wav.with_suffix(".aiff")
            subprocess.run(
                ["/usr/bin/say", "-v", voice, "-r", str(speed), "-o", str(aiff), WORDS[index]], check=True, timeout=30
            )
            subprocess.run(
                ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@24000", "-c", "1", str(aiff), str(wav)],
                check=True,
                timeout=30,
            )
        data, rate = read_wav(str(wav))
        if rate != 24000:
            raise ValueError("expected 24 kHz audio")
        item = features(bytes(5760) + data + bytes(5760))
        if item is None:
            raise ValueError("invalid template: " + wav.name)
        return *item, index < 3, index == 0

    with ThreadPoolExecutor(2) as pool:
        items = list(pool.map(sample, [(v, i) for i in range(len(WORDS)) for v in VOICES]))
    length, templates, positive, short = zip(*items)
    BANK.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=BANK.parent, delete=False) as f:
        np.savez(f, length=length, templates=templates, positive=positive, short=short)
    Path(f.name).replace(BANK)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as d:
        build(Path(d))
