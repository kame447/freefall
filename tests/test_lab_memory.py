import asyncio
import json
from types import SimpleNamespace

import pytest
from freefall import lab_memory as memory
from freefall.cli import _config_from_args
from freefall.server.session import Session
from argparse import Namespace


def test_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "ROOT", tmp_path)
    assert memory.teach("青い箱って言ったら青い棚ね")
    assert "青い棚" in memory.context("青い箱を探して")
    assert "青い棚" not in memory.context("別の指示")
    memory.teach("青い箱って言ったら白い棚ね")
    assert "青い棚" not in memory.context("青い箱")
    assert "白い棚" in memory.context("青い箱")
    memory.teach("覚えて、回答は短く")
    assert "回答は短く" in memory.context("回答はどうする")
    memory.teach("覚えて、パスワードはサンプル")
    assert "サンプル" not in (tmp_path / "MEMORY.md").read_text()
    assert "白い棚" in memory.recall("青い箱は何？")


def test_dispatch(tmp_path, monkeypatch):
    monkeypatch.setattr(memory, "ROOT", tmp_path)
    from freefall import app_catalog as apps
    monkeypatch.setattr(apps, "catalog", lambda: [apps.App(tmp_path,"org.example.editor",("SampleEditor",))])
    async def run():
        messages = []
        async def send(s):
            messages.append(json.loads(s))
        session = Session(_config_from_args(Namespace(provider="private_ssh:configured")), SimpleNamespace(send=send))
        for text in ("SampleEditorを開いて", "会議って言ったら週報ね"):
            await session.receive(json.dumps(dict(type="input.text.append", data=dict(text=text))))
            await session.job
        replies = [x["data"]["text"] for x in messages if x["type"] == "say"]
        assert "Drive" in replies[0] and "週報" in replies[1]
        assert "週報" in memory.context("会議")
        session.tasks.close()
    asyncio.run(run())


def test_wake():
    from freefall.audio.wake import detect
    assert detect("フリーホール！", False) == "wake"
    assert detect("フリーフォール", False) == "wake"
    assert detect("Free Fall", False) == "wake"
    assert detect("フリーフォールを使う", False) == ""
    for word in ["フリー", "ふりー", "フリーホール", "フリーフォール", "Free!"]:
        assert detect(word, False) == "wake"
    for word in ["フリー素材", "フリーダイヤル", "今日はフリー", "テストを開かないで"]:
        assert detect(word, False) == ""
    assert detect("やめて", True) == ""
    assert detect("キャンセル", True) == ""


def test_wake_shortcuts():
    from freefall.audio.wake import detect
    assert detect("この画面閉じて", False) == ""
    assert detect("この画面閉じて", True) == "この画面閉じて"


def test_asr_routing(monkeypatch):
    from freefall.audio import wake
    calls = []
    def fake(*args):
        calls.append(args)
        return "この画面閉じて" if len(args)==2 else "フリー"
    monkeypatch.setattr(wake, "_recognize", fake)
    monkeypatch.setattr(wake, "assess", lambda *_: "wake")
    assert wake.classify(b"", False, None) == "wake" and not calls
    assert wake.classify(b"", True, None) == "この画面閉じて"
    monkeypatch.setattr(wake, "assess", lambda *_: "uncertain")
    assert wake.classify(b"", False, None) == ""
    monkeypatch.setattr(wake, "assess", lambda *_: None)
    assert wake.classify(b"", False, None) == "wake"
