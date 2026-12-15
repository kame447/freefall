"""WebSocket sessions and an owner-only local control channel."""

import asyncio
import json
import os
import struct
from pathlib import Path

from websockets.asyncio.server import serve as listen
from websockets.exceptions import ConnectionClosed

from .dispatch import DryRunOnly
from .session import Session


def socket_path(port):
    directory = Path.home() / ".freefall"
    directory.mkdir(mode=0o700, exist_ok=True)
    info = directory.stat()
    if info.st_uid == os.getuid() and info.st_mode & 0o077 and not info.st_mode & 0o022:
        # Made earlier under the default umask: others could read it but never
        # write to it, so nothing can have been planted and tightening is safe.
        directory.chmod(0o700)
        info = directory.stat()
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError("~/.freefall must be private (0700)")
    return directory / f"control-{port}.sock"


class Hub:
    def __init__(self, cfg, remote_model=None):
        self.cfg = cfg
        self.remote_model = remote_model
        self.sessions = set()

    async def websocket(self, ws):
        if ws.request.path != "/v1/session":
            await ws.close(1008, "expected /v1/session")
            return
        s = Session(self.cfg, ws)
        s.remote_model = self.remote_model
        try:
            raw = await asyncio.wait_for(ws.recv(), 10)
            if not isinstance(raw, str):
                raise ValueError
            first = json.loads(raw)
            if not isinstance(first["data"], dict):
                raise ValueError
            if first["type"] != "session.create":
                raise ValueError
            await s.create(first["data"])
            self.sessions.add(s)
            async for msg in ws:
                try:
                    await s.receive(msg)
                except DryRunOnly as exc:
                    await s.emit("error", code="dry_run_only", message=str(exc))
                except (
                    ValueError,
                    TypeError,
                    KeyError,
                    AttributeError,
                    RecursionError,
                    OverflowError,
                    SyntaxError,
                    struct.error,
                    OSError,
                ):
                    await s.emit(
                        "error",
                        code="bad_event",
                        message="Invalid event or busy session",
                    )
        except (ValueError, TypeError, KeyError, IndexError, RecursionError, TimeoutError):
            await ws.close(1008, "invalid session.create or missing consent")
        except ConnectionClosed:
            pass
        finally:
            self.sessions.discard(s)
            await s.close()

    async def control(self, reader, writer):
        try:
            req = json.loads(await asyncio.wait_for(reader.readline(), 5))
            if not self.sessions:
                result = {"offline": True}
            elif len(self.sessions) > 1:
                raise ValueError("connect only one app for MCP control")
            else:
                result = {"value": await next(iter(self.sessions)).call(**req)}
        except ValueError as exc:
            result = {"error": str(exc)}
        except Exception:
            result = {"error": "control request failed"}
        try:
            writer.write(json.dumps(result).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()


async def serve(host, port, cfg):
    remote_model = None
    if os.environ.get("FREEFALL_EXIT_WITH_APP") == "1" and cfg.provider == "private_ssh:configured":
        from ..app_catalog import settings
        from ..providers.remote_model_lease import AppModelLease, LeaseError, select_endpoint
        try:
            endpoint = select_endpoint(settings(), provider=cfg.provider, owned_by_app=True)
        except LeaseError:
            # A malformed opt-in profile must not disable the local microphone
            # or fixed commands, nor silently try the remote request unmanaged.
            remote_model = AppModelLease(None)
        else:
            if endpoint is not None:
                remote_model = AppModelLease(endpoint)
    hub = Hub(cfg, remote_model)
    try:
        async with listen(hub.websocket, host, port, max_size=8 << 20, origins=[None]):
            async with await asyncio.start_unix_server(hub.control, socket_path(port)):
                if remote_model is not None and remote_model.endpoint is not None:
                    remote_model.warm()
                await asyncio.Future()
    finally:
        if remote_model is not None:
            await remote_model.close()
