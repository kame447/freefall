import asyncio
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall import app_catalog as ac
from freefall import lab_memory
from freefall.audio import wake


@pytest.fixture
def apps(monkeypatch, tmp_path):
    monkeypatch.setattr(lab_memory, "ROOT", tmp_path / "Memory")
    items = [ac.App(Path("/Applications") / (name + ".app"), "org.example." + name, (name,))
             for name in ["Alpha", "Beta"]]
    monkeypatch.setattr(ac, "catalog", lambda: items)
    monkeypatch.setattr(ac, "settings", lambda: {})
    return items


def test_correction_stays_local(apps):
    dry = SimpleNamespace(mode="dry-run")
    for app in apps:
        result = asyncio.run(ac.route(dry, f"青い箱って言ったら{app.names[0]}ね"))
        assert "覚えました" in result
        assert ac.resolve("青い箱", apps) == app
    assert (lab_memory.ROOT / "Apps.md").read_text().count("青い箱") == 1
    assert "青い箱" not in lab_memory.context("青い箱")
    assert ac.resolve("青い箱", apps[:1]) is None
    assert "Drive" in asyncio.run(ac.route(dry, "青い箱を開いて"))


def test_standby_known_only(apps):
    assert wake.detect("フリー、Alphaを開いて", False).startswith("launch:")
    assert wake.detect("Betaを開いて", True) == "Betaを開いて"
    for text in ["Alphaを開かないで", "Alphaを開いて削除", "知らないアプリを開いて", "Alphaを開いてと書いて"]:
        assert not wake.detect(text, False)


def test_duplicate_and_suggestion_do_not_execute(apps, monkeypatch):
    assert not ac.resolve("Alpha", apps + apps)
    monkeypatch.setattr(ac, "suggest", lambda *_: "Beta")
    assert "ですか" in asyncio.run(ac.route(None, "青い箱を開いて"))


def test_launch_is_fixed_path_and_guarded(apps, monkeypatch):
    calls = []
    async def spawn(*args):
        calls.append(args)
        return SimpleNamespace(wait=lambda: asyncio.sleep(0, result=0))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(ac, "inspect_app", lambda path: apps[0])
    s = SimpleNamespace(mode="drive", consent=True, local=False, target_app=None,
                        guard_tripped=lambda: False, stopping=True, validate_mode=lambda _: None)
    asyncio.run(ac.route(s, "Alphaを開いて"))
    assert not calls
    s.stopping = False
    asyncio.run(ac.route(s, "Alphaを開いて"))
    assert calls == [("/usr/bin/open", str(apps[0].path))]


def test_suggestion_never_contacts_local_inference(apps, monkeypatch):
    import http.client

    def must_not_connect(*args, **kwargs):
        pytest.fail("application-name matching must not contact local inference")

    monkeypatch.setattr(http.client, "HTTPConnection", must_not_connect)
    monkeypatch.setattr(ac, "settings", lambda: {"resolver": "qwen3:0.6b"})
    assert ac.suggest("alphaa", apps) == "Alpha"
    assert ac.suggest("無関係", apps) is None
