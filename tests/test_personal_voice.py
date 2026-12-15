import json
from types import SimpleNamespace as NS
import numpy as np

from freefall import lab_memory, tabs
from freefall.audio import personal, wake
from freefall.voice_intents import intent


def test_private_profile(tmp_path, monkeypatch):
    monkeypatch.setattr(personal, "PROFILE", tmp_path/"voice.json")
    t = np.arange(8400)/24000
    signal = bytes(11520)+(3000*np.sin(2*np.pi*(300+200*t)*t)).astype("<i2").tobytes()+bytes(11520)
    monkeypatch.setattr(wake, "_recognize", lambda *args: "フリー。")
    sample = wake.training_reply(signal, 2)
    assert sample.startswith("sample:")
    assert not personal.PROFILE.exists()
    personal.PROFILE.write_text(json.dumps({"samples":[sample[7:]]*5, "words":["テスト"]}))
    samples, words = personal.load()
    assert words == ["テスト"] and personal.matches(signal, samples)
    assert not personal.matches(bytes(len(signal)), samples)
    monkeypatch.setattr(wake, "assess", lambda *_:"uncertain")
    assert wake.classify(signal, False, None) == "wake"
    monkeypatch.setattr(wake, "_recognize", lambda *args: "フリー素材")
    assert wake.classify(signal, False, None) == ""
    personal.PROFILE.write_text("broken")
    assert personal.load() == ([], [])


def test_trial_is_not_command(monkeypatch):
    monkeypatch.setattr(wake, "_recognize", lambda *args:"フリー、この画面閉じて")
    assert wake.training_reply(b"\x02\x00[]"+bytes(20000),3).startswith("trial:")
    assert wake.training_reply(bytes(30000),2) == ""


def test_tabs():
    for text, expected in [
        ("右のタブにして", ("key","ctrl+tab")),
        ("別のタブ選択して", ("key","ctrl+tab")),
        ("前のタブに戻って", ("key","ctrl+shift+tab")),
        ("画面見て、左から二番目のタブにして", ("tab",2)),
        ("３番目のタブを開いて", ("tab",3)),
        ("GitHubのタブに戻って", ("tab","github")),
    ]:
        assert intent(text) == expected
        assert wake.detect("フリー、"+text,False).startswith("intent:")
    assert not intent("右のタブを選ばないで")
    assert tabs.command(None,2,"com.brave.Browser") == "press cmd+2"
    a,b = NS(title="GitHub - A"),NS(title="GitHub - B")
    assert tabs.choose([a,b],"github") is None
    assert tabs.choose([a,b],"github-a") == a
    assert tabs.choose([a],"ギットハブ") == a


def test_starter_notes(tmp_path, monkeypatch):
    monkeypatch.setattr(lab_memory,"ROOT",tmp_path)
    (tmp_path/"Starter.md").write_text("- 要約の頼み方 → 結論を3行で")
    assert "結論を3行で" in lab_memory.recall("要約の頼み方を教えて")
    assert wake.detect("フリー、要約の頼み方を教えて",False).startswith("intent:")
    assert not wake.detect("今日はフリー素材を探して",False)
