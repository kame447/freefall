"""No microphone, screen, subprocess, or network is used in these tests."""
import asyncio
import json
from unittest.mock import AsyncMock, Mock

import pytest

from freefall.audio.local_qwen import command_text
from freefall.audio.stt import make_stt
from freefall.config import Config
from freefall.providers import ProviderError, get_provider, ssh_compatible
from freefall.providers.openai_compatible import build_payload
from freefall.types import Frame, Message


@pytest.mark.parametrize("end", ["Brave, Obs", "Slack, Obsidian, �", "チャットG", "Slack,"])
def test_prompt_echo_stays_out_of_tasks(end):
    for prefix in ("フリー, ", ""):
        assert command_text(prefix + "フリーフォール, フリーホール, " + end) == ""


def test_plain_voice_goes_to_the_regular_session(monkeypatch):
    stt = make_stt("qwen-asr:ja", Config())
    monkeypatch.setattr("freefall.audio.local_qwen._recognize", lambda data, rate: "次のタブに移動して")
    assert asyncio.run(stt.transcribe(b"test", 24000)) == "次のタブに移動して"
    assert command_text("フリー素材を調べて") == "フリー素材を調べて"
    assert not command_text("キャンセル。")
    assert not command_text("フリー。")


def test_wake_needs_specific_acoustic_evidence(monkeypatch):
    np = pytest.importorskip("numpy")
    from freefall.audio import wake, personal, keyword
    feature = np.eye(16, 34) / 4
    item = (45, feature)
    assert not wake.hit(bytes(24000), None, [item, item])
    assert not personal.matches(item, [item])
    assert personal.matches(item, [item, item])
    bank = (np.array([45,45]), np.array([feature, -feature]),
            np.array([True, False]), np.array([True, False]))
    assert keyword.matches_bank(item, bank)
    assert not keyword.matches_bank((45, -feature), bank)


@pytest.mark.parametrize("share", [False, True])
def test_ssh_preserves_native_messages_and_image_order(tmp_path, monkeypatch, share):
    monkeypatch.setattr(ssh_compatible, "PRIVATE", tmp_path)
    cfg = dict(host="fixture", model="test", send_images=share)
    (tmp_path / "config.json").write_text(json.dumps(cfg))
    (tmp_path / "relay.py").write_text("# fixture")

    async def output():
        yield b'"done"\n'

    child = Mock(returncode=0, wait=AsyncMock(return_value=0), stdout=output())
    child.stdin.drain = AsyncMock()
    spawn = AsyncMock(return_value=child)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    frames = [Frame(b"first", 2, 2, 1), Frame(b"second", 2, 2, 2)]
    messages = [Message("system", "original"), Message("user", "次のタブ")]
    provider = get_provider("openai-ssh:test")

    async def run():
        return [t async for t in provider.stream(messages, images=frames, max_tokens=128)]

    if not share:
        with pytest.raises(ProviderError):
            asyncio.run(run())
        spawn.assert_not_called()
        return
    assert asyncio.run(run()) == ["done"]
    sent = json.loads(child.stdin.write.call_args.args[0])
    assert sent.pop("chat_template_kwargs") == {"enable_thinking": False}
    assert sent == build_payload("test", messages, frames, 128)


def _ssh_options(argv):
    opts = {}
    i = 0
    while i < len(argv):
        if argv[i] == "-o" and i + 1 < len(argv):
            k, _, v = argv[i + 1].partition("=")
            opts[k] = v
            i += 2
        else:
            i += 1
    return opts


def test_ssh_control_master_security_and_fallback(tmp_path, monkeypatch):
    ctrl_dir = tmp_path / "ssh"
    monkeypatch.setattr(ssh_compatible, "PRIVATE", tmp_path)
    monkeypatch.setattr(ssh_compatible, "CONTROL_DIR", ctrl_dir)
    monkeypatch.setattr(ssh_compatible, "MAX_CONTROL_PATH_BYTES", 256)
    (tmp_path / "relay.py").write_text("# fixture")

    def run_once(cfg):
        (tmp_path / "config.json").write_text(json.dumps(cfg))

        async def output():
            yield b'"done"\n'

        child = Mock(returncode=0, wait=AsyncMock(return_value=0), stdout=output())
        child.stdin.drain = AsyncMock()
        spawn = AsyncMock(return_value=child)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
        provider = get_provider("openai-ssh:test")

        async def go():
            return [t async for t in provider.stream([Message("user", "hi")], max_tokens=16)]

        assert asyncio.run(go()) == ["done"]
        return spawn.call_args.args

    # Default: short-lived ControlMaster with strict security flags, persist capped at MAX_CONTROL_PERSIST
    argv = run_once(dict(host="fixture", model="test", ssh_control_persist=9999))
    opts = _ssh_options(argv)
    assert "-T" in argv
    assert opts["BatchMode"] == "yes"
    assert opts["ClearAllForwardings"] == "yes"
    assert opts["ForwardAgent"] == "no"
    assert opts["ForwardX11"] == "no"
    assert opts["PermitLocalCommand"] == "no"
    assert opts["StrictHostKeyChecking"] == "yes"
    assert opts["ControlMaster"] == "auto"
    assert opts["ControlPersist"] == str(ssh_compatible.MAX_CONTROL_PERSIST)
    assert opts["ControlPath"].startswith(str(ctrl_dir) + "/")
    assert (ctrl_dir.stat().st_mode & 0o077) == 0

    # Explicit opt-out disables multiplexing
    argv_off = run_once(dict(host="fixture", model="test", ssh_control_persist=0))
    opts_off = _ssh_options(argv_off)
    assert opts_off["ControlMaster"] == "no"
    assert opts_off["ControlPath"] == "none"

    # Insecure group/world-writable dir fails closed to non-multiplexed SSH
    insecure = tmp_path / "bad"
    insecure.mkdir()
    insecure.chmod(0o777)
    monkeypatch.setattr(ssh_compatible, "CONTROL_DIR", insecure)
    argv_bad = run_once(dict(host="fixture", model="test"))
    opts_bad = _ssh_options(argv_bad)
    assert opts_bad["ControlMaster"] == "no"
    assert opts_bad["ControlPath"] == "none"

    # Symlink control dir also fails closed
    link = tmp_path / "link"
    link.symlink_to(ctrl_dir)
    monkeypatch.setattr(ssh_compatible, "CONTROL_DIR", link)
    argv_link = run_once(dict(host="fixture", model="test"))
    assert _ssh_options(argv_link)["ControlMaster"] == "no"
    ssh_compatible.close_control_masters()


def test_ssh_stale_control_socket_retries_once(tmp_path, monkeypatch):
    ctrl_dir = tmp_path / "ssh"
    monkeypatch.setattr(ssh_compatible, "PRIVATE", tmp_path)
    monkeypatch.setattr(ssh_compatible, "CONTROL_DIR", ctrl_dir)
    monkeypatch.setattr(ssh_compatible, "MAX_CONTROL_PATH_BYTES", 256)
    (tmp_path / "config.json").write_text(json.dumps(dict(host="fixture", model="test")))
    (tmp_path / "relay.py").write_text("# fixture")

    sock = ssh_compatible._control_path("fixture", 180)
    assert sock is not None
    sock.write_text("")  # simulate stale socket file on disk

    async def empty():
        if False:
            yield b""

    async def ok_out():
        yield b'"ok"\n'

    calls = []

    async def fake_spawn(*args, **kwargs):
        calls.append(args)
        if "-O" in args:
            return Mock(returncode=0, wait=AsyncMock(return_value=0))
        if len(calls) == 1:
            child = Mock(returncode=255, wait=AsyncMock(return_value=255), stdout=empty())
            child.stdin.drain = AsyncMock()
            return child
        child = Mock(returncode=0, wait=AsyncMock(return_value=0), stdout=ok_out())
        child.stdin.drain = AsyncMock()
        return child

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_spawn)
    provider = get_provider("openai-ssh:test")

    async def go():
        return [t async for t in provider.stream([Message("user", "hi")], max_tokens=16)]

    try:
        assert asyncio.run(go()) == ["ok"]
        assert len(calls) == 3  # stale attempt -> -O exit eviction -> fresh retry
        assert "-O" in calls[1] and "exit" in calls[1]
        assert not sock.exists()
    finally:
        ssh_compatible.close_control_masters()


def test_local_qwen_prepare_warmup_idle_and_refcount_lifecycle(monkeypatch):
    np = pytest.importorskip("numpy")
    import time
    from types import SimpleNamespace
    from freefall.audio import local_qwen

    local_qwen.unload()
    monkeypatch.setattr(local_qwen, "_holders", 0)
    monkeypatch.setattr(local_qwen, "_weights_available", lambda: True)
    monkeypatch.setattr(local_qwen, "_get_resampler", lambda: (lambda x, up, down: x))

    loads = []
    clears = []
    generates = []

    class FakeModel:
        def generate(self, x, **kw):
            generates.append((len(x), kw))
            return SimpleNamespace(text="次のタブに移動して")

    monkeypatch.setattr(local_qwen, "_load_weights", lambda: loads.append(1) or FakeModel())
    monkeypatch.setattr(local_qwen, "_clear_mlx_cache", lambda: clears.append(1))
    monkeypatch.setenv("FREEFALL_QWEN_ASR_IDLE_S", "0.08")

    try:
        stt = make_stt("qwen-asr:ja", Config())
        assert not stt.is_ready()

        # First prepare loads once and runs 1-token warmup
        assert asyncio.run(stt.prepare()) is True
        assert stt.is_ready()
        assert len(loads) == 1
        assert len(generates) == 1 and generates[0][1]["max_tokens"] == 1

        # Second prepare is an instant no-op
        assert asyncio.run(stt.prepare()) is True
        assert len(loads) == 1 and len(generates) == 1

        # Real transcribe reuses the warmed model without reloading
        pcm = (np.ones(24000, dtype=np.int16) * 1000).tobytes()
        assert asyncio.run(stt.transcribe(pcm, 24000)) == "次のタブに移動して"
        assert len(loads) == 1 and len(generates) == 2

        # Idle timer automatically unloads model and clears MLX cache
        deadline = time.monotonic() + 2.0
        while stt.is_ready() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert not stt.is_ready()
        assert len(clears) >= 1

        # Session refcount: two holders keep model alive until the last releases
        monkeypatch.setenv("FREEFALL_QWEN_ASR_IDLE_S", "60")
        stt.acquire()
        stt.acquire()
        assert asyncio.run(stt.prepare()) is True
        assert stt.is_ready()
        assert stt.release() is False
        assert stt.is_ready()
        assert stt.release() is True
        assert not stt.is_ready()
    finally:
        local_qwen.unload()


def test_session_prepares_and_releases_local_qwen(monkeypatch):
    from freefall.audio import local_qwen
    from freefall.server.session import HEADER, Session

    events = []

    class StubQwen:
        name = "qwen-asr:ja"

        def __init__(self):
            self.ready = False

        def is_ready(self):
            return self.ready

        def acquire(self):
            events.append("acquire")

        def release(self):
            events.append("release")
            self.ready = False
            return True

        async def prepare(self):
            events.append("prepare")
            self.ready = True
            return True

        async def transcribe(self, pcm, rate):
            return ""

    stub = StubQwen()
    monkeypatch.setattr("freefall.server.session.make_stt", lambda spec, cfg: stub)

    class DummyWS:
        async def send(self, msg):
            pass

    async def scenario():
        s = Session(Config(stt="qwen-asr:ja"), ws=DummyWS())
        await s.create({"modes": ["dry-run"], "displays": []})
        await asyncio.sleep(0.02)
        assert events == ["acquire", "prepare"]
        # Subsequent audio after simulated idle unload re-triggers prepare once
        stub.ready = False
        s.media(HEADER.pack(2, 0.0, 1) + bytes(160))
        await asyncio.sleep(0.02)
        assert events == ["acquire", "prepare", "prepare"]
        await s.close()
        assert events == ["acquire", "prepare", "prepare", "release"]

    asyncio.run(scenario())
    local_qwen.unload()
