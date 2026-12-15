"""Exercise Freefall's real voice and image path with synthetic data, no GUI events."""
import asyncio
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from websockets.asyncio.client import connect
from freefall.audio.sources import read_wav
from freefall.server.session import HEADER
from PIL import Image, ImageDraw, ImageFont
from io import BytesIO
from freefall.types import Frame

def fixture():
    image = Image.new("RGB", (720, 420), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("/System/Library/Fonts/ヒラギノ角ゴシック W5.ttc", 28)
    for x, label in [(170, "キャンセル"), (550, "保存")]:
        draw.rounded_rectangle((x-106, 264, x+106, 336), 12, "#064398")
        draw.text((x, 300), label, "white", font, anchor="mm")
    buf = BytesIO()
    image.save(buf, format="JPEG", quality=94)
    return Frame(buf.getvalue(), 720, 420, 0)


async def send(ws, kind, **data):
    await ws.send(json.dumps(dict(type=kind, data=data)))


async def check(port, audio, text, expected_x):
    started = time.monotonic()
    async with connect(f"ws://127.0.0.1:{port}/v1/session", proxy=None) as ws:
        await send(ws, "session.create", mode="dry-run", modes=["dry-run"])
        session = json.loads(await ws.recv())
        assert session["type"] == "session.created"
        assert session["data"]["provider"] == "private_ssh:configured"
        assert session["data"]["decider"] == "local"
        await ws.send(HEADER.pack(1, 0.5, 17) + fixture().jpeg)
        if audio:
            await ws.send(HEADER.pack(2, 0.6, 1) + audio)
            await send(ws, "input.audio.end")
        else:
            await send(ws, "input.text.append", text=text)
        clicks = 0
        async with asyncio.timeout(190):
            while True:
                event = json.loads(await ws.recv())
                data = event["data"]
                if event["type"] == "task.updated":
                    print(data["title"], data["state"], round(time.monotonic()-started, 2), flush=True)
                    assert data["state"] != "stopped", data["notes"]
                    if data["state"] == "done":
                        assert clicks == 1, clicks
                        return
                if event["type"] == "error":
                    raise AssertionError(data)
                if event["type"] == "computer.commands":
                    for cmd in data["cmds"]:
                        assert cmd["mode"] == "dry-run"
                        print("simulated",cmd["line"],round(time.monotonic()-started, 2), flush=True)
                        if cmd["line"].startswith("click "):
                            point = cmd["target"]
                            assert abs(point["x"] - expected_x) < 35 and abs(point["y"] - 300) < 18
                            clicks += 1
                        else:
                            assert cmd["line"].split()[0] in ("done", "say", "note", "wait")
                        await send(ws, "computer.command.results",
                                   results=[dict(cmd_id=cmd["cmd_id"], at=1, ok=True, error="")])


async def main():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    with tempfile.TemporaryDirectory() as base:
        aiff, wav = Path(base)/"speech.aiff", Path(base)/"speech.wav"
        subprocess.run(["say","-v","Kyoko","-o",str(aiff),"保存ボタンをクリックしてください。"],check=True)
        subprocess.run(["afconvert","-f","WAVE","-d","LEI16@24000","-c","1",str(aiff),str(wav)],check=True)
        audio, rate = read_wav(wav)
        assert rate == 24000
        child = await asyncio.create_subprocess_exec(
            sys.executable, "-m", "freefall.cli", "serve", "--host", "127.0.0.1", "--port", str(port),
            "--provider", "private_ssh:configured", cwd=base, stdout=asyncio.subprocess.PIPE)
        try:
            line = await asyncio.wait_for(child.stdout.readline(),20)
            print(line.decode().strip(), flush=True)
            assert b"provider=private_ssh:" in line and b"decider=local" in line
            await asyncio.sleep(0.6)
            await check(port,None,"キャンセルボタンをクリックしてください",170)
            await check(port,audio,None,550)
            await check(port,audio,None,550)
            print("PASS: text + voice (cold/warm), dry run only", flush=True)
        finally:
            if child.returncode is None:
                child.terminate()
            await child.wait()
            from freefall.server import socket_path
            socket_path(port).unlink(missing_ok=True)


if __name__ == "__main__":
    asyncio.run(main())
