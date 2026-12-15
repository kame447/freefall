"""OpenAI-compatible requests over the user's existing authenticated SSH relay."""
import asyncio
import json
import re
import shlex
from pathlib import Path

from .base import ProviderError, StreamTiming
from .openai_compatible import OpenAICompatibleProvider

PRIVATE = Path.home() / "Library/Application Support/Freefall/Private"


class SSHCompatible(OpenAICompatibleProvider):
    vendor = "openai-ssh"

    def __init__(self, model):
        super().__init__(model, None, "")

    async def stream(self, messages, *, images=(), tools=(), max_tokens=800):
        self.timing = StreamTiming()
        try:
            cfg = json.loads((PRIVATE / "config.json").read_text())
            relay = (PRIVATE / "relay.py").read_text()
        except (OSError, ValueError) as exc:
            raise ProviderError("Check the private SSH configuration and relay") from exc
        host = cfg.get("host", "")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", host) or cfg.get("model") != self.model:
            raise ProviderError("Check the SSH alias and model in Private/config.json")
        if images and cfg.get("send_images") is not True:
            raise ProviderError("Image sharing is disabled for this SSH model")
        # Preserve Freefall's system prompt, conversation and every labelled frame.
        body = self.payload(messages, images, max_tokens)
        body["chat_template_kwargs"] = {"enable_thinking": False}
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=7",
            "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no", "-o", "StrictHostKeyChecking=yes",
            host, "python3 -I -B -u -c " + shlex.quote(relay),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(100):
                proc.stdin.write(json.dumps(body, allow_nan=False).encode())
                await proc.stdin.drain()
                proc.stdin.close()
                async for line in proc.stdout:
                    token = json.loads(line)
                    if not isinstance(token, str):
                        raise ProviderError("Invalid SSH relay response")
                    self.timing.mark_headers()
                    self.timing.mark_token()
                    yield token
                if await proc.wait() or self.timing.first_token_at is None:
                    raise ProviderError("The SSH relay returned no completion")
        finally:
            if proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                await proc.wait()
            self.timing.mark_done()


def create(model, config):
    return SSHCompatible(model)
