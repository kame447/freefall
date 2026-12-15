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
