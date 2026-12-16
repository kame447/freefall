"""No real audio, users, planner, desktop or provider calls."""

import asyncio
import base64
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from freefall.audio import wake_check as wc
from freefall.config import Config
from freefall.decide import Answer
from freefall.server.session import Session

PCM = b"\x00\x10" * 12000
AUDIO = base64.b64encode(PCM).decode()


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("フリーSlack開いて。", "Slack開いて"),
        ("フリイ、次のタブを開いて。", "次のタブを開いて"),
        ("フリー、次のタブを開いて", "次のタブを開いて"),
        ("フリー スラックを閉じてください。", "スラックを閉じてください"),
        ("フリーフォール、下にスクロールして", "下にスクロールして"),
        ("フリー止めて", "止めて"),
        ("Free fall, scroll down!", "scroll down"),
    ],
)
def test_direct_request(text, expected):
    assert wc.wake_request(text) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "Slackを開いて",
        "今日はフリー、Slack開いて",
        "。",
        "フリー",
        "フリー。",
        "フリー、はい。",
        "フリーソ素材を検索して",
        "フリーソザイを検索して",
        "フリー素材を検索して",
        "フリーダイヤルを開いて",
        "フリーズして",
        "フリーランスについて検索して",
        "フリー、検索してたよ",
        "フリー、開いてって言ったよ",
        "フリー、見せないで",
        "フリー、ちょっと待って。あとで開いて",
        "フリー、<think>開いて</think>",
        "フリー、音声を文字起こししてください",
        "フリー、開いて開いて開いて",
        "Freefall, see you tomorrow",
        "フリー、フリー",
        "Freefalling, click",
        "フリー、[noise]",
        "フリー、" + "あ" * 200 + "開いて",
    ],
)
def test_side_talk_never_sent_to_decider_or_planner(monkeypatch, raw):
    stt = SimpleNamespace(transcribe=AsyncMock(return_value=raw))
    monkeypatch.setattr(wc, "make_stt", lambda *_: stt)
    monkeypatch.setattr(wc, "get_decider", lambda *_: pytest.fail("unexpected decider"))
    assert asyncio.run(wc.verify_wake(AUDIO, Config())) == ("", False)


@pytest.mark.parametrize("bad", ["!", "", "A" * 1024004, "AAAA", None, base64.b64encode(bytes(12000)).decode()])
def test_bad_audio_never_leaves_client(monkeypatch, bad):
    monkeypatch.setattr(wc, "make_stt", lambda *_: pytest.fail("invalid audio"))
    assert asyncio.run(wc.verify_wake(bad, Config())) == ("", False)


@pytest.mark.parametrize("p", [0.1, 0.5, 0.79, 1.1, float("nan"), True, None, "yes", "timeout", "missing", 0.92])
def test_wire_check_is_not_execution(monkeypatch, p):
    stt = SimpleNamespace(transcribe=AsyncMock(), transcribe_raw=AsyncMock(return_value="フリーSlack開いて。"))
    monkeypatch.setattr(wc, "make_stt", lambda *_: stt)
    responses = [] if p == "missing" else [Answer("addressed_to_agent", "predicate", probability=p)]
    decide = AsyncMock(return_value=responses)
    if p == "timeout":
        decide.side_effect = TimeoutError("private speech")
    monkeypatch.setattr(wc, "get_decider", lambda *_: SimpleNamespace(decide=decide))

    async def run():
        ws = SimpleNamespace(send=AsyncMock())
        s = Session(Config(provider="fake:demo", decider="local", stt="fake:demo"), ws)
        s.start = AsyncMock()
        await s.receive(json.dumps({"type": "input.wake.check", "data": {"token": "1", "audio": AUDIO}}))
        await s.wake_check
        stt.transcribe.assert_not_awaited()
        stt.transcribe_raw.assert_awaited_once_with(PCM, 24000)
        assert decide.await_args.kwargs == {"text": "Slack開いて"}
        assert decide.await_args.args[0][0].name == "addressed_to_agent"
        s.start.assert_not_awaited()
        assert not s.audio
        ws.send.assert_awaited_once()
        result = json.loads(ws.send.await_args.args[0])
        assert result["type"] == "wake.checked"
        assert result["data"] == {"token": "1", "text": "Slack開いて" if p == 0.92 else "", "stop": False}

    asyncio.run(run())


def test_failure_and_stop(monkeypatch):
    stt = SimpleNamespace(transcribe=AsyncMock(side_effect=[RuntimeError("private"), "フリー、止めて。"]))
    monkeypatch.setattr(wc, "make_stt", lambda *_: stt)
    monkeypatch.setattr(wc, "get_decider", lambda *_: pytest.fail("not an action"))
    cfg = Config()
    assert asyncio.run(wc.verify_wake(AUDIO, cfg)) == ("", False)
    assert asyncio.run(wc.verify_wake(AUDIO, cfg)) == ("", True)


def test_busy_or_manual_input_not_consumed(monkeypatch):
    monkeypatch.setattr(wc, "make_stt", lambda *_: pytest.fail("must stay isolated"))

    async def run():
        s = Session(Config())
        s.emit = AsyncMock()
        s.audio.extend(PCM)
        await s.receive(json.dumps({"type": "input.wake.check", "data": {"token": "1", "audio": AUDIO}}))
        assert s.audio == PCM
        s.emit.assert_awaited_once_with("wake.checked", token="1", text="", stop=False)
        assert s.wake_check is None

    asyncio.run(run())


def test_stopping_cancels_verification_without_a_task(monkeypatch):
    async def run():
        started = asyncio.Event()

        async def wait_forever(*args):
            started.set()
            await asyncio.Future()

        monkeypatch.setattr(wc, "verify_wake", wait_forever)
        s = Session(Config())
        s.start = AsyncMock()
        s.emit = AsyncMock()
        await s.receive(json.dumps({"type": "input.wake.check", "data": {"token": "1", "audio": AUDIO}}))
        await started.wait()
        await s.stop(notify=False)
        await asyncio.gather(s.wake_check, return_exceptions=True)
        assert s.wake_check.cancelled()
        assert not any(call.args[0] == "wake.checked" for call in s.emit.await_args_list)
        s.start.assert_not_awaited()

    asyncio.run(run())


@pytest.mark.parametrize("body", ["Slackを開いて", "下にスクロールして", "このタブを閉じて"])
def test_local_addressed_in_japanese(monkeypatch, body):
    stt = SimpleNamespace(transcribe=AsyncMock(return_value="フリー" + body))
    monkeypatch.setattr(wc, "make_stt", lambda *_: stt)
    assert asyncio.run(wc.verify_wake(AUDIO, Config(decider="local"))) == (body, False)
