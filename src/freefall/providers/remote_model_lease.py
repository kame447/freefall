"""Opt-in private SSH model lease; owns one local SSH channel, never a unit."""

from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass

_READY_LINE_LIMIT = 512
_OWNERSHIPS = ("borrowed", "managed")
_FAILURES = ("busy", "unavailable")
_REMOTE = "/usr/bin/env freefall-model-lease"
_SSH = (
    "/usr/bin/ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=7",
    "-o", "ClearAllForwardings=yes", "-o", "ForwardAgent=no",
    "-o", "StrictHostKeyChecking=yes", "-o", "ControlMaster=no",
    "-o", "ControlPath=none", "-o", "ServerAliveInterval=5",
    "-o", "ServerAliveCountMax=2",
)


class LeaseError(RuntimeError):
    """Stable reason only: never prints the host, SSH stderr, or server data."""

    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"Remote model lease: {reason}")


@dataclass(frozen=True)
class LeaseEndpoint:
    host: str

    def argv(self):
        if (not re.fullmatch(r"[A-Za-z0-9_.@:%+\[\]-]{1,253}", self.host)
                or self.host.startswith("-")):
            raise LeaseError("invalid_host")
        return (*_SSH, self.host, _REMOTE)


def select_endpoint(cfg, *, provider, owned_by_app):
    """Old/default profiles and manually started brains do not open a lease."""
    if (not owned_by_app or provider != "private_ssh:configured"
            or cfg.get("manage_remote_model") is not True):
        return None
    host = cfg.get("host")
    if not isinstance(host, str):
        raise LeaseError("invalid_host")
    endpoint = LeaseEndpoint(host)
    endpoint.argv()
    return endpoint


def _unique_object(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate object member")
        value[key] = item
    return value


def parse_ready(line):
    if not line or len(line) > _READY_LINE_LIMIT or not line.endswith(b"\n"):
        raise LeaseError("invalid_response")
    try:
        value = json.loads(line, object_pairs_hook=_unique_object)
    except (UnicodeError, ValueError, RecursionError):
        raise LeaseError("invalid_response") from None
    if not isinstance(value, dict):
        raise LeaseError("invalid_response")
    if set(value) == {"status", "ownership"} and value["status"] == "ready" and value["ownership"] in _OWNERSHIPS:
        return value["ownership"]
    if set(value) == {"status", "reason"} and value["status"] == "failed" and value["reason"] in _FAILURES:
        raise LeaseError(value["reason"])
    raise LeaseError("invalid_response")


def _signal_local_child(process, method):
    if process.returncode is None:
        try:
            getattr(process, method)()
        except ProcessLookupError:
            pass


async def _exit_local_child(process, timeout):
    # No release command or service name is sent. Closing stdin releases
    # only this client. A wedged local SSH child cannot keep our app blocked.
    if process.stdin is not None:
        try:
            process.stdin.close()
        except OSError:
            pass
    if process.returncode is not None:
        return
    for method in (None, "terminate", "kill"):
        if method:
            _signal_local_child(process, method)
        try:
            await asyncio.wait_for(process.wait(), timeout)
            return
        except TimeoutError:
            pass


class RemoteModelLease:
    def __init__(self, endpoint, process, ownership, close_timeout):
        self.endpoint = endpoint
        self._process = process
        self.ownership = ownership
        self._close_timeout = close_timeout
        self._close_task = None

    @property
    def alive(self):
        return self._close_task is None and self._process.returncode is None

    async def close(self):
        if self._close_task is None:
            self._close_task = asyncio.create_task(_exit_local_child(self._process, self._close_timeout))
        await asyncio.shield(self._close_task)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        await self.close()


async def acquire(endpoint, *, ready_timeout=180, close_timeout=1, spawn=None):
    """Acquire after app startup on the caller's event loop; close even on failure."""
    factory = spawn if spawn is not None else asyncio.create_subprocess_exec
    try:
        process = await factory(*endpoint.argv(), stdin=asyncio.subprocess.PIPE,
                                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
                                limit=_READY_LINE_LIMIT)
    except OSError:
        raise LeaseError("unavailable") from None
    try:
        try:
            line = await asyncio.wait_for(process.stdout.readline(), ready_timeout)
        except TimeoutError:
            raise LeaseError("timeout") from None
        except (OSError, ValueError):
            raise LeaseError("invalid_response") from None
        ownership = parse_ready(line)
        if process.returncode is not None:
            raise LeaseError("disconnected")
        return RemoteModelLease(endpoint, process, ownership, close_timeout)
    except BaseException:
        close = asyncio.create_task(_exit_local_child(process, close_timeout))
        await asyncio.shield(close)
        raise


class AppModelLease:
    """One opt-in lease for the local GUI brain, not for each user command."""

    def __init__(self, endpoint, acquire_fn=acquire):
        self.endpoint = endpoint
        self.acquire_fn = acquire_fn
        self.task = None
        self.closed = False

    async def _prepare(self):
        try:
            return await self.acquire_fn(self.endpoint)
        except LeaseError as error:
            return error

    def warm(self):
        if not self.closed and self.task is None:
            self.task = asyncio.create_task(self._prepare())

    async def ready(self):
        if self.closed:
            raise LeaseError("disconnected")
        self.warm()
        result = await asyncio.shield(self.task)
        if isinstance(result, LeaseError):
            raise result
        if not result.alive:
            raise LeaseError("disconnected")

    async def close(self):
        self.closed = True
        if self.task is not None:
            self.task.cancel()
            result, = await asyncio.gather(self.task, return_exceptions=True)
            if isinstance(result, RemoteModelLease):
                await result.close()
