"""Verify a whole acoustic candidate. Never plan, capture, log or execute here."""

from __future__ import annotations

import asyncio
import base64
import re

from ..decide import get_decider
from ..decide.base import addressed_to_agent
from .stt import make_stt
from .utterance import clean_transcript, heard_speech, is_stop

# As in upstream #279, the name is never evidence for the intent check.
ENGLISH_PREFIX = re.compile(r"^(?:free[ -]?fall(?:[\s,.:;!?–—、。，：！？]+|$))+", re.IGNORECASE)
_JA = re.compile(r"^(?:フリーフォール|フリーホール|フリー|フリイ|ふりー)")
_SEPARATOR = re.compile(r"^[\s,.:;!?–—、。，：！？]+")
_COMPOUND = re.compile(
    r"^(?:ソ?素材|ソザイ|そざい|ダイヤル|ランス|ソフト|プラン|サイズ|マーケット|ドリンク|タイム|スペース|ゲーム|ウェア|アドレス|ズ|ザ|ター|キック|の|は|で|が|って|を|に|な|と)"
)
# The local decider also matches verbs in quotes, questions and narration.
# A Japanese request must actually end as a request, even with a remote decider.
_REQUEST = re.compile(
    r"(?:[てで](?:ください|下さい|くれる|ほしい|欲しい|もらえる|くれますか|もらえますか)?|"
    r"お願い(?:します)?|に移動|を起動|を検索|を表示|を終了|をクリック|を選択|を閉じる|を開く|スクロール|クリック)$"
)
_INVALID = re.compile(
    r"[<>\[\]「」『』\x00-\x1f]|(?:文字起こし|音声認識|ご視聴|字幕|って言|と言っ|しないで|やらないで)|(.{2,18})\1\1"
)


def wake_request(raw: str) -> str:
    """Allow adjacent Japanese speech. Don't turn a mention into a prefix."""
    if not isinstance(raw, str) or len(raw) > 192:
        return ""
    text = raw.strip()
    if _INVALID.search(text):
        return ""
    text = clean_transcript(text)
    match = _JA.match(text)
    if match:
        body = _SEPARATOR.sub("", text[match.end() :])
        if _COMPOUND.match(body) or _JA.match(body):
            return ""
    else:
        body, matched = ENGLISH_PREFIX.subn("", text, count=1)
        if not matched:
            return ""
    body = body.strip().rstrip("。.!?、,！？ ").strip()
    if (
        not body
        or len(body) > 120
        or not clean_transcript(body)
        or re.search(r"free[ -]?fall|フリー|ふりー|[。!?！？]", body, re.I)
    ):
        return ""
    if is_stop(body):
        return body
    body = re.sub("スクロールシテ$", "スクロールして", body)
    if re.search(r"[ぁ-ヿ一-鿿]", body):
        if not _REQUEST.search(body) or re.search(r"(?:ないで|なくて|ので|だけで|について|ということで)$", body):
            return ""
    elif not re.match(
        r"(?i)^(?:please |can you |could you )?(?:open|search|click|go to|find|show|type|scroll|close|play|write|move|start|switch)\b",
        body,
    ):
        return ""
    return body


async def verify_wake(encoded, cfg) -> tuple[str, bool]:
    """Return only an addressed command, a stop signal, or an empty rejection."""
    rejected = ("", False)
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 1024000:
        return rejected
    try:
        pcm = base64.b64decode(encoded, validate=True)
        if not 9600 <= len(pcm) <= 16 * 48000 or len(pcm) % 2 or not heard_speech(pcm, 24000):
            return rejected
        async with asyncio.timeout(10):
            stt = make_stt(cfg.stt, cfg)
            transcribe = getattr(stt, "transcribe_raw", stt.transcribe)
            body = wake_request(await transcribe(pcm, 24000))
            if not body:
                return rejected
            if is_stop(body):
                return "", True
            decider = get_decider(cfg.decider, cfg)
            question = addressed_to_agent()
            question.instructions += (
                " Only accept a direct, complete instruction to operate the computer."
                " Reject conversation, narration, quotes and ambiguous requests."
            )
            answers = await decider.decide([question], text=body)
            if len(answers) != 1:
                return rejected
            answer = answers[0]
            p = answer.probability
            if (
                answer.name != question.name
                or answer.kind != "predicate"
                or type(p) not in (float, int)
                or not 0.8 <= p <= 1
            ):
                return rejected
            return body, False
    except Exception:
        # Provider errors may contain private speech. Never retry as manual input.
        return rejected
