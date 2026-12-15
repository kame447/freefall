import asyncio
import json
import threading
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from freefall import app_catalog
from freefall.config import Config
from freefall.server.session import Session


APP = app_catalog.App(Path("/fixture/Editor.app"), "org.example.app", ("SampleEditor",))
UNREGISTERED = "画面を見て、右の青いテスト用ボタンを押して"


def event(kind, text):
    return json.dumps({"type": kind, "data": {"text": text}})


@pytest.fixture
def session():
    log = []

    async def send(payload):
        log.append(json.loads(payload))

    s = Session(Config(provider="private_ssh:configured"), NS(send=send))
    s.mode = "drive"
    s.modes.add("drive")
    s.consent = True
    yield s, log
    s.tasks.close()


@pytest.mark.parametrize("case", ["known", "missing", "replaced", "ambiguous"])
def test_standby_launch_never_creates_a_planner_task(session, monkeypatch, case):
    s, log = session
    calls = []
    if case == "missing":
        candidates = []
    elif case == "ambiguous":
        candidates = [APP, app_catalog.App(Path("/fixture2/Other.app"), "org.example.other", APP.names)]
    else:
        candidates = [APP]

    monkeypatch.setattr(app_catalog, "catalog", lambda: candidates)
    monkeypatch.setattr(app_catalog, "aliases", lambda: {})
    monkeypatch.setattr(app_catalog, "inspect_app", lambda _path: APP if case != "replaced" else None)

    async def fake_open(*args):
        calls.append(args)
        async def wait():
            return 0
        return NS(wait=wait)

    def wrong(*args, **kwargs):
        pytest.fail("standby must never use an LLM, create a task, or suggest an app")

    monkeypatch.setattr(app_catalog.asyncio, "create_subprocess_exec", fake_open)
    monkeypatch.setattr(s, "start", wrong)
    monkeypatch.setattr(s, "brain", wrong)
    monkeypatch.setattr(app_catalog, "route", wrong)
    monkeypatch.setattr(app_catalog, "suggest", wrong)
    async def exercise():
        await s.receive(event("input.standby.launch", "SampleEditorを開いて"))
        await s.job
    asyncio.run(exercise())
    assert s.job.done() and s.current is None and s.tasks.list() == []
    assert calls == ([("/usr/bin/open", str(APP.path))] if case == "known" else [])
    assert [m["type"] for m in log] == ["say"]


@pytest.mark.parametrize("case", ["no_consent", "guard", "target", "local", "wrong_provider", "bad_payload"])
def test_standby_denials_never_enter_catalog(session, monkeypatch, case):
    s, log = session

    def wrong(*args, **kwargs):
        pytest.fail("blocked standby input reached a catalog or planner")

    monkeypatch.setattr(app_catalog, "catalog", wrong)
    monkeypatch.setattr(s, "start", wrong)
    if case == "no_consent":
        s.consent = False
    elif case == "guard":
        s.frame_guard = NS(tripped=True)
    elif case == "target":
        s.target_app = "org.example.target"
    elif case == "local":
        s.local = True
    elif case == "wrong_provider":
        s.cfg.provider = "fake:scripted"
    with pytest.raises(ValueError):
        asyncio.run(s.receive(event("input.standby.launch", 42 if case == "bad_payload" else "SampleEditorを開いて")))
    assert log == []


def test_unregistered_explicit_text_still_reaches_original_planner(session, monkeypatch):
    s, _ = session
    actual = []
    async def run(title):
        actual.append(title)
        return NS(status="done", summary="fixture")
    monkeypatch.setattr(s, "brain", lambda *args, **kwargs: NS(run=run))
    async def exercise():
        await s.receive(event("input.text.append", UNREGISTERED))
        await s.job
    asyncio.run(exercise())
    assert actual == [UNREGISTERED]


def test_explicit_push_to_talk_uses_original_route(session, monkeypatch):
    s, _ = session
    import freefall.server.session as server_session
    actual = []
    async def run(title):
        actual.append(title)
        return NS(status="done", summary="fixture")
    async def transcribe(_pcm, _rate):
        return UNREGISTERED
    monkeypatch.setattr(s, "brain", lambda *args, **kwargs: NS(run=run))
    monkeypatch.setattr(server_session, "make_stt", lambda *_args: NS(transcribe=transcribe))
    async def exercise():
        s.audio.extend(bytes(4))
        await s.receive(json.dumps({"type": "input.audio.end", "data": {}}))
        await s.transcription
        await s.job
    asyncio.run(exercise())
    assert actual == [UNREGISTERED]



@pytest.mark.parametrize("release_type", ["consent", "stop"])
def test_revocation_interrupts_a_pending_catalog_lookup(session, monkeypatch, release_type):
    s, log = session
    began = threading.Event()
    available = threading.Event()
    actual = []

    def catalog():
        began.set()
        available.wait(2)
        return [APP]

    async def forbidden_open(*args):
        actual.append(args)
        pytest.fail("launch was allowed after Stop or consent revocation")

    monkeypatch.setattr(app_catalog, "catalog", catalog)
    monkeypatch.setattr(app_catalog, "aliases", lambda: {})
    monkeypatch.setattr(app_catalog, "inspect_app", lambda _path: APP)
    monkeypatch.setattr(app_catalog.asyncio, "create_subprocess_exec", forbidden_open)

    async def exercise():
        await s.receive(event("input.standby.launch", "SampleEditorを開いて"))
        try:
            assert await asyncio.to_thread(began.wait, 1)
            if release_type == "consent":
                await s.receive(json.dumps({"type": "client.state", "data": {"drive_consent": False}}))
            else:
                await s.receive(json.dumps({"type": "computer.input.nack", "data": {"scope": "stop"}}))
        finally:
            available.set()
        assert s.job.cancelled()

    asyncio.run(exercise())
    assert actual == []
    assert not any(m["type"] == "say" for m in log)
