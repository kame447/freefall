import asyncio
from types import SimpleNamespace as NS

from freefall import app_guide, lab_memory
from freefall.audio.wake import detect
from freefall.commands import Command, parse_line
from freefall.providers import _lab_ocr
from freefall.voice_intents import KEYS, contact_target, handle, intent


def test_voice_commands():
    for key in KEYS:
        assert isinstance(parse_line("press " + key), Command)
    for phrase in ["この画面を閉じてください", "次のタブ", "スクショ取って", "画面みてDM見て",
                   "推論量を上げたい", "エージェントを起動して"]:
        assert detect("フリー、" + phrase, False) == "intent:" + phrase
    assert not detect("フリー、この画面を閉じないで", False)
    assert not intent("この画面のファイルを削除して")
    assert intent("画面見て、テストさんとのDM見て") == ("dm", "テスト")
    assert intent("DMでテストさんを探して") == ("dm", "テスト")
    assert intent("メッセージを開いて") is None


def test_contact_disambiguation(monkeypatch):
    monkeypatch.setattr("freefall.voice_intents.reading", lambda s: "same" if s in {"甲", "乙"} else "")
    rows = [(0, 0, "DM")] + [(0, i, "other") for i in range(190)] + [(10, 20, "甲")]
    assert contact_target(rows, "乙") == (10, 20)
    assert contact_target(rows + [(30, 20, "乙")], "甲") is None
    assert contact_target(rows + [(10, 40, "甲")], "甲") is None
    assert contact_target(rows + [(10, 40, "甲太郎")], "甲") is None


def test_read_only_foreground_guide(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_memory, "ROOT", tmp_path / "Memory")
    d = tmp_path / "Private" / "Guides"
    d.mkdir(parents=True)
    (d / "example.app.md").write_text("Example manual")
    assert not app_guide.guide("../example.app")
    assert not app_guide.guide("other.app")
    monkeypatch.setattr(app_guide, "foreground", lambda: "example.app")
    monkeypatch.setattr(_lab_ocr, "labels", lambda frame: [(10, 10, "title")])

    async def stream(messages, **kwargs):
        assert "Example manual" in messages[-1].content
        yield "click 1 2 left"

    s = NS(local=False, target_app=None, guard_tripped=lambda: False, stopping=False,
           mode="drive", consent=True, validate_mode=lambda _: None, clock=NS(now=lambda: 1),
           fresh=lambda: asyncio.sleep(0), ring=NS(newest=lambda: NS(t=1)))
    brain = NS(provider=NS(stream=stream))
    assert asyncio.run(handle(s, brain, "画面見て")) == "click 1 2 left"
    s.consent = False
    assert "Drive" in asyncio.run(handle(s, brain, "この画面閉じて"))


def test_message():
    from freefall.dm import message
    assert message("テストさんに「明日よろしく」って送って。") == ("send", ("テスト", "明日よろしく"))
    assert message("メッセージ送って") == ("send", None)
    assert message("送らないで") is None
    assert message("テストさんにこれ送って") == ("send", None)


def test_confirm_visible_message(monkeypatch):
    from freefall import dm
    monkeypatch.setattr(dm, "foreground", lambda: "test.app")
    f = NS(t=1, width=1000, height=800, jpeg=b"frame")
    sent = []

    async def wait(*args):
        return f

    async def respond(*args, **kwargs):
        return approved

    async def raw(lines):
        sent.extend(lines)
        return ["command (ok)"]

    def labels(_):
        draft = len(sent) >= 2
        return [(310, 80, "テスト"), (310, 700, "こんにちは" if draft else "メッセージを入力"),
                (650, 700, "送信" if show else "icon")]

    monkeypatch.setattr(dm, "labels", labels)
    s = NS(guard_tripped=lambda: False, stopping=False, mode="drive", consent=True, held=set(),
           clock=NS(now=lambda: 1), ring=NS(newest=lambda: f, wait_for=wait),
           request=respond, label=respond, emit=respond)
    for approved, show, expected in [(False, True, 2), (None, True, 2), (True, False, 2), (True, True, 3)]:
        sent.clear()
        asyncio.run(dm.compose(s, NS(raw=raw), ("テスト", "こんにちは"), f))
        assert len(sent) == expected
        if expected == 3:
            assert sent[-1] == "click 650 700 left"
