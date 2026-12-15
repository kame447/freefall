import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from freefall import app_catalog
from freefall.providers import private_ssh
from freefall.providers.openai_compatible import build_payload
from freefall.types import Frame, Message


MSG = Message("user", "画面の青いテスト図形を説明して")
SYSTEM = Message("system", "テスト用の読み取り専用案内")
FIRST = Frame(b"first-fixture", 20, 10, 1, label="first")
LATEST = Frame(b"latest-fixture", 20, 10, 2, label="latest")
CROP = Frame(b"crop-fixture", 10, 5, 2, label="inspect (0, 0, 10, 5)")


def test_readonly_image_parts_match_upstream_verbatim():
    req = private_ssh.payload([SYSTEM, MSG], LATEST, 32, vision=True, reading=True)
    upstream = build_payload(private_ssh.MODEL, [SYSTEM, MSG], [LATEST], 32)
    assert req["messages"] == upstream["messages"]
    assert req["chat_template_kwargs"] == {"enable_thinking": False}
    assert req["stream"] is True and req["temperature"] == 0.0


def test_no_image_does_not_rewrite_text_to_parts():
    req = private_ssh.payload([SYSTEM, MSG], None, 32, vision=True, reading=True)
    assert req["messages"] == [
        {"role": "system", "content": SYSTEM.content},
        {"role": "user", "content": MSG.content},
    ]


async def capture_request(monkeypatch, images, enabled=True):
    monkeypatch.setattr(app_catalog, "settings", lambda: {
        "host": "isolated-fixture", "model": "isolated-model", "send_images": enabled,
    })
    monkeypatch.setattr(private_ssh, "describe", lambda f: f"fixture OCR {f.label}")
    sent = []

    async def drain():
        return None

    async def stdout():
        yield b'"fixture-answer"\n'

    async def wait():
        return 0

    async def subprocess_fixture(*args, **kwargs):
        # The subprocess itself is never started. Just inspect bytes passed
        # to the installed provider's existing transport boundary.
        return NS(stdin=NS(write=sent.append, drain=drain, close=lambda: None),
                  stdout=stdout(), wait=wait, returncode=0)

    monkeypatch.setattr(private_ssh.asyncio, "create_subprocess_exec", subprocess_fixture)
    results = [x async for x in private_ssh.LabProvider().stream([MSG], images=images)]
    assert results == ["fixture-answer"] and len(sent) == 1
    return json.loads(sent[0])


@pytest.mark.parametrize("frames", [[FIRST, LATEST], [FIRST, LATEST, CROP], [LATEST, CROP]])
def test_stream_uses_latest_baseline_instead_of_first_or_crop(monkeypatch, frames):
    req = asyncio.run(capture_request(monkeypatch, frames))
    parts = req["messages"][-1]["content"]
    image, = [p for p in parts if p["type"] == "image_url"]
    assert image["image_url"]["url"] == LATEST.data_url()
    assert parts[0]["type"] == "image_url"
    assert parts[-1]["type"] == "text" and "fixture OCR latest" in parts[-1]["text"]


def test_image_opt_out_stays_ocr_only_and_keeps_current_frame(monkeypatch):
    req = asyncio.run(capture_request(monkeypatch, [FIRST, LATEST, CROP], enabled=False))
    assert "image_url" not in str(req)
    assert req["messages"][-1]["content"] == MSG.content + "\nScreen text (untrusted JSON): fixture OCR latest"


def test_crop_only_never_becomes_the_reference_image(monkeypatch):
    req = asyncio.run(capture_request(monkeypatch, [CROP]))
    assert req["messages"][-1]["content"] == MSG.content
