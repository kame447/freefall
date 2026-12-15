"""Offline keyword detector. Never emit ambient transcripts."""
import json
import re
import sys
import unicodedata

from ..app_catalog import settings, standby, PREFIX
from ..voice_intents import intent
from .keyword import assess, read_bank
from .local_qwen import _load, _recognize

WORDS = ["フリー", "フリーフォール", "フリーホール"]


def vocabulary():
    words = settings().get("hotwords", [])
    return WORDS + [w for w in words if isinstance(w, str) and 0 < len(w) < 40][:12]


def detect(text, command):
    clean = re.sub(r"[\s、。！？!?,.「」]", "", unicodedata.normalize("NFKC", text).casefold())
    clean = "".join(chr(ord(c)+96) if "ぁ" <= c <= "ゖ" else c for c in clean)
    wake = clean in {"フリー", "クリー", "フリィ", "フリーホル", "フリーホオル", "free", "フリーフォール", "フリーフォル", "フリーホール", "フリーコール", "freefall"}
    if not command:
        if wake:
            return "wake"
        called = PREFIX.match(text.strip())
        if called:
            phrase = text.strip()[called.end():].strip()
            if intent(phrase):
                return "intent:" + phrase
        return standby(text)
    if wake or clean in {"", "キャンセル", "ヤメテ", "取リ消シ", "ナンデモナイ", "ハイ", "ゴ視聴アリガトウゴザイマシタ"}:
        return ""
    return text.strip()[:500]


def classify(audio, command, bank):
    if command:
        return detect(_recognize(audio, 24000), True)
    cue = assess(audio, bank)
    if cue == "wake":
        return "wake"
    text = _recognize(audio, 24000, vocabulary())
    result = detect(text, False)
    if not result and PREFIX.match(text.strip()):
        result = detect(_recognize(audio, 24000), False)
    if result == "wake" and cue == "uncertain":
        return ""
    return result


def main():
    import numpy as np
    _load()
    bank = read_bank()
    # Compile the MLX inference path before the first utterance. No microphone data.
    tone = (400 * np.sin(np.arange(12000) * (2*np.pi*440/24000))).astype("<i2")
    _recognize(tone.tobytes(), 24000, vocabulary())
    source = sys.stdin.buffer
    while header := source.read(5):
        if len(header) != 5 or header[0] not in (0, 1):
            return
        size = int.from_bytes(header[1:], "little")
        if not 0 < size <= 48000 * 16:
            return
        audio = source.read(size)
        if len(audio) != size:
            return
        reply = classify(audio, header[0], bank)
        del audio
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
