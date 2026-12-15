import base64
from types import SimpleNamespace

from freefall.audio.wake import detect
from freefall.providers import private_ssh
from freefall.server.dispatch import single_selection
from freefall.types import Message
from freefall.voice_intents import intent


def test_opt_in_image_and_explanation_are_separate(monkeypatch):
    monkeypatch.setattr(private_ssh, "describe", lambda _: "[]")
    frame = SimpleNamespace(jpeg=b"fake-jpeg")
    msg = Message("user", "右の青いアイコンを押して")
    req = private_ssh.payload([msg], frame, 128, vision=True)
    parts = req["messages"][-1]["content"]
    assert parts[0]["type"] == "text" and msg.content in parts[0]["text"]
    assert parts[1]["image_url"]["url"].endswith(base64.b64encode(frame.jpeg).decode())
    assert "image_url" not in str(private_ssh.payload([msg], frame, 128))
    read = private_ssh.payload([Message("system", "説明のみ"), msg], frame, 128, vision=True, reading=True)
    assert read["messages"][0]["content"] == "説明のみ"
    assert read["messages"][-1]["content"][0]["text"] == msg.content


def test_screen_request_vs_action():
    assert intent("画面見て右のボタン押して") is None
    assert intent("画面見て色を教えて")[0] in ("screen", "question")
    assert detect("フリー、右下をタップして", False).startswith("intent:")
    assert not detect("フリー素材を探して", False)
    assert single_selection("右の青いボタンを押して。")
    assert not single_selection("ダブルクリックして")
    assert not single_selection("2回クリックして")
