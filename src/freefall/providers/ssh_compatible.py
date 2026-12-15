"""OpenAI-compatible requests over the user's existing authenticated SSH relay."""
import asyncio
import atexit
import hashlib
import json
import os
import re
import shlex
import stat
import subprocess
import time
from pathlib import Path

from .base import ProviderError, StreamTiming
from .openai_compatible import OpenAICompatibleProvider

PRIVATE = Path.home() / "Library/Application Support/Freefall/Private"
CONTROL_DIR = Path.home() / ".freefall" / "ssh"
DEFAULT_CONTROL_PERSIST = 180
MAX_CONTROL_PERSIST = 300
MAX_CONTROL_PATH_BYTES = 100
_STALE_RETRY_WINDOW_S = 2.0

_ACTIVE_CONTROLS: dict[Path, str] = {}
_ATEXIT_REGISTERED = False


def _ensure_private_dir(path: Path) -> bool:
    """Create or verify a non-symlink 0700 directory owned by the current user."""
    try:
        uid = os.getuid()
        parents = [path.parent, path] if path.parent.name == ".freefall" else [path]
        for directory in parents:
            try:
                st = os.lstat(directory)
            except FileNotFoundError:
                directory.mkdir(mode=0o700, exist_ok=True)
                st = os.lstat(directory)
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
                return False
            if st.st_uid != uid:
                return False
            if st.st_mode & 0o022:
                return False
            if st.st_mode & 0o077:
                os.chmod(directory, 0o700)
                st = os.lstat(directory)
                if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o077):
                    return False
        return True
    except (OSError, AttributeError):
        return False


def _control_persist(cfg: dict) -> int:
    raw = cfg.get("ssh_control_persist")
    if raw is None:
        return DEFAULT_CONTROL_PERSIST
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise ProviderError("Check ssh_control_persist in Private/config.json")
    if raw <= 0:
        return 0
    return min(raw, MAX_CONTROL_PERSIST)


def _control_path(host: str, persist_s: int) -> Path | None:
    if persist_s <= 0 or not _ensure_private_dir(CONTROL_DIR):
        return None
    digest = hashlib.sha256(host.encode("utf-8")).hexdigest()[:16]
    sock = CONTROL_DIR / f"ff-{os.getpid()}-{digest}.sock"
    raw = str(sock)
    if "%" in raw or len(raw.encode("utf-8")) > MAX_CONTROL_PATH_BYTES:
        return None
    return sock


def _ssh_argv(host: str, relay: str, control_path: Path | None, persist_s: int) -> list[str]:
    argv = [
        "/usr/bin/ssh", "-T",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=7",
        "-o", "ClearAllForwardings=yes",
        "-o", "ForwardAgent=no",
        "-o", "ForwardX11=no",
        "-o", "PermitLocalCommand=no",
        "-o", "StrictHostKeyChecking=yes",
        "-o", "ServerAliveInterval=15",
        "-o", "ServerAliveCountMax=2",
    ]
    if control_path is not None and persist_s > 0:
        argv.extend([
            "-o", "ControlMaster=auto",
            "-o", f"ControlPersist={persist_s}",
            "-o", f"ControlPath={control_path}",
        ])
    else:
        argv.extend([
            "-o", "ControlMaster=no",
            "-o", "ControlPath=none",
        ])
    argv.extend(["--", host, "python3 -I -B -u -c " + shlex.quote(relay)])
    return argv


def _register_control(control_path: Path, host: str) -> None:
    global _ATEXIT_REGISTERED
    _ACTIVE_CONTROLS[control_path] = host
    if not _ATEXIT_REGISTERED:
        atexit.register(close_control_masters)
        _ATEXIT_REGISTERED = True


def _socket_present(control_path: Path) -> bool:
    try:
        os.lstat(control_path)
        return True
    except OSError:
        return False


def _evict_control(control_path: Path, host: str) -> None:
    _ACTIVE_CONTROLS.pop(control_path, None)
    if _socket_present(control_path):
        try:
            subprocess.run(
                [
                    "/usr/bin/ssh", "-o", "BatchMode=yes",
                    "-o", f"ControlPath={control_path}",
                    "-O", "exit", "--", host,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=2,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass
    try:
        control_path.unlink(missing_ok=True)
    except OSError:
        pass


async def _evict_control_async(control_path: Path, host: str) -> None:
    _ACTIVE_CONTROLS.pop(control_path, None)
    if _socket_present(control_path):
        proc = None
        try:
            proc = await asyncio.create_subprocess_exec(
                "/usr/bin/ssh", "-o", "BatchMode=yes",
                "-o", f"ControlPath={control_path}",
                "-O", "exit", "--", host,
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            async with asyncio.timeout(2):
                await proc.wait()
        except (OSError, TimeoutError):
            if proc is not None and proc.returncode is None:
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
                try:
                    await proc.wait()
                except OSError:
                    pass
    try:
        control_path.unlink(missing_ok=True)
    except OSError:
        pass


def close_control_masters() -> None:
    """Close any active short-lived SSH ControlMasters created by this process."""
    for path, host in list(_ACTIVE_CONTROLS.items()):
        _evict_control(path, host)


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
        persist_s = _control_persist(cfg)
        control_path = _control_path(host, persist_s)
        # Preserve Freefall's system prompt, conversation and every labelled frame.
        body = self.payload(messages, images, max_tokens)
        body["chat_template_kwargs"] = {"enable_thinking": False}
        payload_bytes = json.dumps(body, allow_nan=False).encode()
        argv = _ssh_argv(host, relay, control_path, persist_s)
        try:
            for attempt in range(2):
                reused = control_path is not None and _socket_present(control_path)
                if control_path is not None:
                    _register_control(control_path, host)
                attempt_start = time.monotonic()
                proc = await asyncio.create_subprocess_exec(
                    *argv,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                try:
                    async with asyncio.timeout(100):
                        try:
                            proc.stdin.write(payload_bytes)
                            await proc.stdin.drain()
                            proc.stdin.close()
                        except (BrokenPipeError, ConnectionResetError):
                            pass
                        async for line in proc.stdout:
                            token = json.loads(line)
                            if not isinstance(token, str):
                                raise ProviderError("Invalid SSH relay response")
                            self.timing.mark_headers()
                            self.timing.mark_token()
                            yield token
                        rc = await proc.wait()
                        if rc == 0 and self.timing.first_token_at is not None:
                            return
                        if (
                            attempt == 0
                            and reused
                            and control_path is not None
                            and rc == 255
                            and self.timing.first_token_at is None
                            and (time.monotonic() - attempt_start) < _STALE_RETRY_WINDOW_S
                        ):
                            await _evict_control_async(control_path, host)
                            continue
                        raise ProviderError("The SSH relay returned no completion")
                finally:
                    if proc.returncode is None:
                        try:
                            proc.kill()
                        except ProcessLookupError:
                            pass
                        await proc.wait()
        finally:
            self.timing.mark_done()


def create(model, config):
    return SSHCompatible(model)
