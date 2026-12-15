"""The lab profile is independent of cloud keys, the display and actual GPU."""
import asyncio
from argparse import Namespace

import pytest

from freefall.audio.stt import make_stt
from freefall.cli import _config_from_args, serve_notes
from freefall.decide.local import risk_level
from freefall.providers import get_provider
from freefall.providers import private_ssh
from freefall.server.session import Session
from freefall.types import Message


def profile():
    return _config_from_args(Namespace(provider="private_ssh:configured", decider="openai:x", stt="openai:y"))


def test_local_settings(monkeypatch):
    monkeypatch.setenv("FREEFALL_POINTER", "dexter")
    monkeypatch.setenv("OPENAI_API_KEY", "placeholder-key")
    cfg = profile()
    assert cfg.decider == "local" and cfg.stt == "qwen-asr:ja"
    assert not cfg.pointer and not cfg.live_provider and not cfg.grounder
    assert not cfg.api_key("openai") and not serve_notes(cfg)
    assert get_provider(cfg.provider, cfg).name == cfg.provider
    with pytest.raises(ValueError):
        get_provider("private_ssh:unexpected", cfg)
    assert asyncio.run(make_stt(cfg.stt, cfg).transcribe(b"\0" * 48000, 24000)) == ""


def test_cannot_switch_to_cloud():
    session = Session(profile())
    with pytest.raises(ValueError):
        session.brain(provider="openai:test")
    with pytest.raises(ValueError):
        session.brain(decider="gemini:test")
    with pytest.raises(ValueError):
        asyncio.run(session.live_start("gemini-live:test"))


def test_screen_uses_text_only(monkeypatch):
    monkeypatch.setattr(private_ssh, "describe", lambda _: '[[10, 20, "保存"]]')
    msg = Message("user", "保存をクリック")
    req = private_ssh.payload([msg], object(), 200)
    assert req["model"] == private_ssh.MODEL and req["stream"] is True
    assert "10, 20" in req["messages"][-1]["content"]
    assert "image_url" not in str(req)
    assert msg.content == "保存をクリック"


def test_japanese_confirmation():
    assert risk_level("メールを送信") == 4
    assert risk_level("ファイルを削除") == 4
    assert risk_level("タブを開く") == 0
