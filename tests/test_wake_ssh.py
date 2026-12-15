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


def test_command_text_strips_continuous_wake_prefix_without_breaking_compounds():
    assert command_text("フリー、Slack閉じて") == "Slack閉じて"
    assert command_text("フリー、スラック閉じて。") == "スラック閉じて。"
    assert command_text("フリーフォール、下にスクロールして") == "下にスクロールして"
    assert command_text("フリーホール 次のタブに移動して") == "次のタブに移動して"
    assert command_text("フリー、キャンセル。") == ""
    assert command_text("フリー、はい。") == ""
    # Compound Japanese words starting with フリー must remain untouched
    assert command_text("フリー素材を調べて") == "フリー素材を調べて"
    assert command_text("フリーズした") == "フリーズした"


def test_find_wake_splits_continuous_boundary_and_rejects_short_noise(monkeypatch):
    np = pytest.importorskip("numpy")
    from freefall.audio import wake

    sr = 24000
    t_wake = np.arange(int(sr * 0.35)) / sr
    t_cmd = np.arange(int(sr * 0.45)) / sr
    wake_pcm = (np.sin(2 * np.pi * 440 * t_wake) * 9000).astype("<i2").tobytes()
    cmd_pcm = (np.sin(2 * np.pi * 880 * t_cmd) * 9000).astype("<i2").tobytes()
    silence_lead = bytes(4800)  # 100 ms
    pause_100ms = bytes(4800)  # 100 ms dip
    short_click = (np.sin(2 * np.pi * 880 * np.arange(int(sr * 0.04)) / sr) * 9000).astype("<i2").tobytes()

    # Mock `hit` so only ~350 ms wake bursts (<= 650 ms padded) match, mimicking wake templates.
    monkeypatch.setattr(wake, "hit", lambda audio, bank, samples: 12000 <= len(audio) <= 32000)

    # Standalone wake
    solo_pcm = silence_lead + wake_pcm + silence_lead
    assert wake.find_wake(solo_pcm, None, []) == ("solo", 0)

    # Continuous wake + 100ms pause + command
    cont_pcm = silence_lead + wake_pcm + pause_100ms + cmd_pcm + silence_lead
    kind, offset = wake.find_wake(cont_pcm, None, [])
    assert kind == "continuous"
    assert offset % 2 == 0
    cmd_start = len(silence_lead) + len(wake_pcm) + len(pause_100ms)
    # Offset must stay inside/after the wake end and before command onset (zero leading clipping)
    assert len(silence_lead) + len(wake_pcm) - 1920 <= offset <= cmd_start

    # Wake + pause + tiny 40ms click (< 120ms trailing speech) is NOT continuous
    click_pcm = silence_lead + wake_pcm + pause_100ms + short_click + silence_lead
    assert wake.find_wake(click_pcm, None, []) == ("none", 0)

    # Wire encoding: legacy 1-byte and --continuous 5-byte
    assert wake.encode_result("none", 0, continuous=False) == b"0"
    assert wake.encode_result("solo", 0, continuous=False) == b"1"
    assert wake.encode_result("none", 0, continuous=True) == b"0\x00\x00\x00\x00"
    assert wake.encode_result("solo", 0, continuous=True) == b"1\x00\x00\x00\x00"
    encoded = wake.encode_result("continuous", offset, continuous=True)
    assert len(encoded) == 5 and encoded[:1] == b"2"
    assert int.from_bytes(encoded[1:], "little") == offset


def test_japanese_continuous_and_solo_wake_against_local_bank(tmp_path):
    pytest.importorskip("numpy")
    import shutil
    import subprocess
    import wave
    from freefall.audio import keyword, wake

    bank = keyword.read_bank()
    if bank is None or not shutil.which("say") or not shutil.which("afconvert"):
        pytest.skip("local wake bank or macOS speech synthesizer unavailable")

    def synth(name, text):
        aiff = tmp_path / f"{name}.aiff"
        wav = tmp_path / f"{name}.wav"
        subprocess.run(["/usr/bin/say", "-v", "Kyoko", "-r", "180", "-o", str(aiff), text], check=True, timeout=20)
        subprocess.run(
            ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@24000", "-c", "1", str(aiff), str(wav)],
            check=True, timeout=20,
        )
        with wave.open(str(wav), "rb") as w:
            return bytes(5760) + w.readframes(w.getnframes()) + bytes(5760)

    # Standalone wake phrases
    for idx, phrase in enumerate(("フリー", "フリーフォール")):
        kind, offset = wake.find_wake(synth(f"solo_{idx}", phrase), bank, [])
        assert (kind, offset) == ("solo", 0), phrase

    # Continuous one-breath wake + Japanese command phrases
    for idx, phrase in enumerate(("フリー、Slack閉じて", "フリー、次のタブに移動して", "フリーフォール、下にスクロールして")):
        pcm = synth(f"cont_{idx}", phrase)
        kind, offset = wake.find_wake(pcm, bank, [])
        assert kind == "continuous", phrase
        assert 0 < offset < len(pcm) - 9600, phrase

    # Negative phrases must not false-trigger
    for idx, phrase in enumerate(("フリー素材を調べて", "フリーズした", "フリーダイヤルにかけて", "今日はフリーです", "スリー、閉じて", "ありがとう")):
        kind, _ = wake.find_wake(synth(f"neg_{idx}", phrase), bank, [])
        assert kind == "none", phrase


def test_dtw_handles_elongation_freq_shift_and_rejects_head_tail_mismatch():
    np = pytest.importorskip("numpy")
    from freefall.audio import keyword, personal

    rng = np.random.default_rng(42)
    base = rng.normal(size=(16, 34))
    base -= base.mean(axis=1, keepdims=True)
    base /= np.linalg.norm(base)
    samples = [(35, base), (38, base)]
    neg = -base
    bank = (
        np.array([35, 35], dtype=float),
        np.array([base, neg]),
        np.array([True, False]),
        np.array([True, False]),
    )

    # 1. Elongated tail (e.g. "フリーーー", 65 frames, tail bins stretched smoothly) still matches
    smooth = np.stack([base[max(0, i - 1) : min(16, i + 2)].mean(axis=0) for i in range(16)])
    smooth /= np.linalg.norm(smooth)
    samples = [(35, smooth), (38, smooth)]
    bank = (
        np.array([35, 35], dtype=float),
        np.array([smooth, -smooth]),
        np.array([True, False]),
        np.array([True, False]),
    )
    warp_idx = [0, 1, 2, 3, 4, 5, 6, 8, 10, 11, 12, 13, 14, 15, 15, 15]
    elongated = smooth[warp_idx].copy()
    elongated /= np.linalg.norm(elongated)
    assert personal.matches((65, elongated), samples)
    assert keyword.matches_bank((65, elongated), bank)

    # 2. Slight log-frequency formant/tone shift (+1 bin) still matches
    shifted = keyword.shift_freq(smooth, 1)
    assert personal.matches((36, shifted), samples)
    assert keyword.matches_bank((36, shifted), bank)

    # 3. Confusable head mismatch (different leading consonant, same vowel tail) is rejected
    bad_head = smooth.copy()
    bad_head[:5] = -bad_head[:5]
    bad_head /= np.linalg.norm(bad_head)
    assert not personal.matches((36, bad_head), samples)
    assert not keyword.matches_bank((36, bad_head), bank)

    # 4. Confusable tail mismatch (same head, different coda) is rejected
    bad_tail = smooth.copy()
    bad_tail[11:] = -bad_tail[11:]
    bad_tail /= np.linalg.norm(bad_tail)
    assert not personal.matches((36, bad_tail), samples)
    assert not keyword.matches_bank((36, bad_tail), bank)

    # 5. Strong negative bank margin vetoes a borderline personal match
    noisy = smooth * 0.80 + rng.normal(scale=0.025, size=(16, 34))
    noisy /= np.linalg.norm(noisy)
    assert personal.matches((36, noisy), samples, bank_margin=0.0)
    assert not personal.matches((36, noisy), samples, bank_margin=-0.06)


def test_natural_japanese_wake_variations_and_leading_tap_resilience(tmp_path):
    np = pytest.importorskip("numpy")
    scipy_signal = pytest.importorskip("scipy.signal")
    import shutil
    import subprocess
    import wave
    from freefall.audio import keyword, wake

    bank = keyword.read_bank()
    if bank is None or not shutil.which("say") or not shutil.which("afconvert"):
        pytest.skip("local wake bank or macOS speech synthesizer unavailable")

    def synth_raw(name, text, rate=180):
        aiff = tmp_path / f"{name}.aiff"
        wav = tmp_path / f"{name}.wav"
        subprocess.run(["/usr/bin/say", "-v", "Kyoko", "-r", str(rate), "-o", str(aiff), text], check=True, timeout=20)
        subprocess.run(
            ["/usr/bin/afconvert", "-f", "WAVE", "-d", "LEI16@24000", "-c", "1", str(aiff), str(wav)],
            check=True, timeout=20,
        )
        with wave.open(str(wav), "rb") as w:
            return w.readframes(w.getnframes())

    def pad(pcm):
        return bytes(5760) + pcm + bytes(5760)

    def shift_voice(pcm, factor):
        x = np.frombuffer(pcm, dtype="<i2").astype(np.float64)
        y = scipy_signal.resample_poly(x, int(round(100 * factor)), 100)
        return np.clip(np.round(y), -32768, 32767).astype("<i2").tobytes()

    # Unseen deeper voice (1.24x formant shift) with 5 enrolled crisp samples
    enrolled = [keyword.features(pad(shift_voice(synth_raw(f"e_{i}", "フリー", r), 1.24))) for i, r in enumerate((200, 210, 220, 230, 240))]
    base = shift_voice(synth_raw("base", "フリー", 215), 1.24)

    # Quiet voice (0.02x amplitude)
    quiet = np.clip(np.round(np.frombuffer(base, dtype="<i2").astype(np.float64) * 0.02), -32768, 32767).astype("<i2").tobytes()
    assert wake.find_wake(pad(quiet), bank, enrolled) == ("solo", 0)

    # Leading short desk tap (60 ms) + 100 ms gap before "フリー"
    rng = np.random.default_rng(7)
    tap = (rng.normal(0, 4000, 1440) * np.exp(-np.linspace(0, 6, 1440))).astype("<i2").tobytes()
    assert wake.find_wake(pad(tap + bytes(4800) + base), bank, enrolled) == ("solo", 0)

    # Deeper/slower voice variation (+11% deeper, slower rate)
    deep_slow = shift_voice(synth_raw("deep", "フリー", 150), 1.36)
    assert wake.find_wake(pad(deep_slow), bank, enrolled) == ("solo", 0)

    # Unseen voice (bank-only, no personal profile) still triggers on natural "フリー"
    assert wake.find_wake(pad(base), bank, []) == ("solo", 0)

    # Confusable negatives must not trigger (even with personal samples)
    for idx, phrase in enumerate(("スリー", "無理", "古い", "ブリーフ", "フリー素材を調べて", "フリーズした")):
        neg_pcm = pad(shift_voice(synth_raw(f"neg_m_{idx}", phrase, 210), 1.24))
        assert wake.find_wake(neg_pcm, bank, enrolled) == ("none", 0), phrase
