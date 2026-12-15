"""Offline keyword detector. Never emit ambient transcripts."""
import json
import re
import sys
import unicodedata

from ..app_catalog import settings, standby, PREFIX
from ..voice_intents import intent
from . import personal
from .keyword import assess, read_bank
from .local_qwen import _load, _recognize

WORDS = ["フリー", "フリーフォール", "フリーホール"]


def vocabulary(extra=()):
    words = settings().get("hotwords", [])
    return WORDS + list(extra) + [w for w in words if isinstance(w, str) and 0 < len(w) < 40][:12]


def detect(text, command):
    clean = re.sub(r"[\s、。！？!?,.「」]", "", unicodedata.normalize("NFKC", text).casefold())
    clean = "".join(chr(ord(c)+96) if "ぁ" <= c <= "ゖ" else c for c in clean)
    wake = clean in {"フリー", "クリー", "フリィ", "フリーホル", "フリーホオル", "free", "フリーフォール", "フリーフォル", "フリーホール", "フリーコール", "freefall"}
    if not command:
        if wake:
            return "wake"
        # Only an unambiguous, explicitly addressed launch can skip a second
        # utterance. A bare name or words supplied as decoding hints are not consent.
        addressed = re.match(r"^(?:フリーフォール|フリーホール|フリー|ふりー)[、,。・\s]+", text.strip())
        if addressed:
            launch = standby(text.strip())
            if launch:
                return launch
        called = PREFIX.match(text.strip())
        if called:
            phrase = text.strip()[called.end():].strip()
            if re.match(r"^(?:素材|ダイヤル|ランス|タイム|プラン|ソフト|スペース)", phrase):
                return ""
            if intent(phrase):
                return "intent:" + phrase
        # A direct, addressed request can continue to the regular session.
        # Never route free-form ambient speech just because it starts with "free".
        if called and re.match(r"^(?:フリー(?:フォール|ホール)?|ふりー)", text.strip()):
            separated = re.search(r"[、,。 ]$", called[0])
            if separated and len(phrase.strip(" 。！？")) >= 2 and not re.search(r"(?:しないで|ないで|キャンセル|やめて)[。！]*$", phrase):
                return "intent:" + phrase[:500]
            if re.search(r"(?:して|押して|開いて|戻って|変えて|教えて|見て|選んで|切り替えて|覚えて|って言ったら.{1,32}|[てで]ください|[てで]くれる|お願い|ほしい|欲しい|[てで]みて|[てで]みよう|どう思う|[？?])[！!。？?]*$", phrase):
                return "intent:" + phrase[:500]
        return ""
    if wake or clean in {"", "キャンセル", "ヤメテ", "取リ消シ", "ナンデモナイ", "ハイ", "ゴ視聴アリガトウゴザイマシタ"}:
        return ""
    return text.strip()[:500]


def repeats_hotwords(text, hints):
    """Do not mistake a verbatim list of decoder hints for an instruction."""
    def key(value):
        return unicodedata.normalize("NFKC", value).strip(" 。.!！？").casefold()

    recognized = [part for raw in re.split(r"[,、，]+", text) if (part := key(raw))]
    expected = {key(word) for word in hints}
    return len(recognized) >= 2 and all(word in expected for word in recognized)


def classify(audio, command, bank):
    samples, words = personal.load()
    if command:
        text = _recognize(audio, 24000, words) if words else _recognize(audio, 24000)
        if repeats_hotwords(text, vocabulary(words)):
            return ""
        return detect(text, True)
    cue = assess(audio, bank)
    if cue == "wake":
        return "wake"
    hints = vocabulary(words)
    text = _recognize(audio, 24000, hints)
    if repeats_hotwords(text, hints):
        return ""
    result = detect(text, False)
    if not result and PREFIX.match(text.strip()):
        unprompted = _recognize(audio, 24000)
        if repeats_hotwords(unprompted, hints):
            return ""
        result = detect(unprompted, False)
    if result in ("", "wake") and cue in ("uncertain", "short", None):
        near = re.fullmatch(r"(フリー+|ふりー+|フリィ|フリ|ふり|振り|free)[、。！？!?,.]*", text.strip(), re.I)
        if near and personal.matches(audio, samples):
            return "wake"
        if result == "wake" and cue == "uncertain":
            # The decoder received the wake words as hints above. A short
            # canonical wake is accepted here only if the model also hears the
            # exact same word without those hints.
            def canonical(value):
                value = unicodedata.normalize("NFKC", value).strip(" 、。！？!?,.「」")
                return "".join(chr(ord(c) + 96) if "ぁ" <= c <= "ゖ" else c for c in value)

            word = canonical(text)
            if word in WORDS and canonical(_recognize(audio, 24000)) == word:
                return "wake"
            return ""
        if result == "wake" and cue == "short" and not near:
            return ""
    return result


def training_reply(audio, mode):
    if mode == 2:
        sample = personal.encode(audio)
        if not sample:
            return ""
        text = _recognize(audio, 24000, vocabulary()).strip()
        if re.fullmatch(r"(フリー+|ふりー+|フリィ|フリ|ふり|振り|free)[、。！？!?,.]*", text, re.I):
            return "sample:" + sample
        return ""
    if len(audio) < 2:
        return ""
    n = int.from_bytes(audio[:2], "little")
    try:
        words = json.loads(audio[2:2+n])
    except ValueError:
        return ""
    if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
        return ""
    text = _recognize(audio[2+n:], 24000, vocabulary(words[:8])).strip()
    return "trial:" + text[:100] if text else ""


def main():
    import numpy as np
    _load()
    bank = read_bank()
    # Compile the MLX inference path before the first utterance. No microphone data.
    tone = (400 * np.sin(np.arange(12000) * (2*np.pi*440/24000))).astype("<i2")
    _recognize(tone.tobytes(), 24000, vocabulary())
    source = sys.stdin.buffer
    while header := source.read(5):
        if len(header) != 5 or header[0] not in (0, 1, 2, 3, 4):
            return
        size = int.from_bytes(header[1:], "little")
        if not 0 < size <= 48000 * 16:
            return
        audio = source.read(size)
        if len(audio) != size:
            return
        if header[0] == 4:
            reply = "hit" if classify(audio, False, bank) == "wake" else "miss"
        elif header[0] >= 2:
            reply = training_reply(audio, header[0])
        else:
            reply = classify(audio, header[0], bank)
        del audio
        print(json.dumps(reply, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
