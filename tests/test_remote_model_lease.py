import asyncio
import json
from types import SimpleNamespace

import pytest

from freefall.providers.remote_model_lease import (
    LeaseEndpoint, LeaseError, acquire, parse_ready, select_endpoint,
)


HOST = "fixture@vision-host"
ENDPOINT = LeaseEndpoint(HOST)
READY = b'{"status":"ready","ownership":"borrowed"}\n'


def test_opt_in_requires_app_owned_private_ssh_and_literal_boolean():
    enabled = {"host": HOST, "manage_remote_model": True}
    assert select_endpoint(enabled, provider="private_ssh:configured", owned_by_app=True) == ENDPOINT
    for owned, provider, cfg in [
        (False, "private_ssh:configured", enabled),
        (True, "ollama:other", enabled),
        (True, "private_ssh:other", enabled),
        (True, "private_ssh:configured", {"host": HOST}),
        (True, "private_ssh:configured", {"host": HOST, "manage_remote_model": False}),
        (True, "private_ssh:configured", {"host": HOST, "manage_remote_model": 1}),
        (True, "private_ssh:configured", {"host": HOST, "manage_remote_model": "true"}),
    ]:
        assert select_endpoint(cfg, provider=provider, owned_by_app=owned) is None


def test_argv_has_only_existing_host_and_fixed_remote_command():
    argv = ENDPOINT.argv()
    assert argv[0] == "/usr/bin/ssh"
    assert argv[-2:] == (HOST, "/usr/bin/env freefall-model-lease")
    assert set(argv[3:-2:2]) == {
        "BatchMode=yes", "ConnectTimeout=7", "ClearAllForwardings=yes", "ForwardAgent=no",
        "StrictHostKeyChecking=yes", "ControlMaster=no", "ControlPath=none",
        "ServerAliveInterval=5", "ServerAliveCountMax=2",
    }


@pytest.mark.parametrize("host", [None, False, "", "-Ffoo", "ok bad", "ok\nbad", "evil;rm", "ssh://host", "x"*254])
def test_malformed_hosts_are_not_used(host):
    with pytest.raises(LeaseError, match="invalid_host"):
        select_endpoint({"host": host, "manage_remote_model": True},
                        provider="private_ssh:configured", owned_by_app=True)


@pytest.mark.parametrize("line,reason", [
    (b"", "invalid_response"),
    (READY[:-1], "invalid_response"),
    (b"\xff\n", "invalid_response"),
    (b"not json\n", "invalid_response"),
    (b"[]\n", "invalid_response"),
    (b'{"status":"ready","status":"ready","ownership":"borrowed"}\n', "invalid_response"),
    (b'{"status":"ready","ownership":"remote-data-not-for-logs"}\n', "invalid_response"),
    (b'{"status":"ready","ownership":"managed","key":"extra"}\n', "invalid_response"),
    (b'{"status":"failed","reason":"busy"}\n', "busy"),
    (b'{"status":"failed","reason":"unavailable"}\n', "unavailable"),
    (b'{"status":"failed","reason":"cannot-provide-private-host-name"}\n', "invalid_response"),
    (b" " * 512 + READY, "invalid_response"),
])
def test_protocol_rejects_malformed_ready_and_uses_only_stable_errors(line, reason):
    with pytest.raises(LeaseError) as exc:
        parse_ready(line)
    assert exc.value.reason == reason
    assert "remote-data" not in str(exc.value) and "private-host" not in str(exc.value)


class FakeChannel:
    def __init__(self, *, line=READY, stuck=False, exited=False):
        self.events = []
        self.returncode = 2 if exited else None
        self.finished = asyncio.Event()
        self.stdout = asyncio.StreamReader(limit=512)
        if line is not None:
            self.stdout.feed_data(line)
            self.stdout.feed_eof()

        def close_stdin():
            self.events.append("stdin_eof")
            if not stuck:
                self.returncode = 0
                self.finished.set()

        self.stdin = SimpleNamespace(close=close_stdin)

    async def wait(self):
        await self.finished.wait()
        return self.returncode

    def terminate(self):
        self.events.append("local_terminate")

    def kill(self):
        self.events.append("local_kill")
        self.returncode = -9
        self.finished.set()


def factory_for(process, calls):
    async def factory(*argv, **kwargs):
        calls.append((argv, kwargs))
        return process
    return factory


@pytest.mark.parametrize("ownership", ["borrowed", "managed"])
def test_close_is_eof_only_on_the_correct_channel(ownership):
    async def run():
        calls = []
        line = json.dumps({"status": "ready", "ownership": ownership}).encode() + b"\n"
        one, two = FakeChannel(line=line), FakeChannel()
        a = await acquire(ENDPOINT, spawn=factory_for(one, calls))
        b = await acquire(ENDPOINT, spawn=factory_for(two, calls))
        assert a.ownership == ownership and a.alive and b.alive
        assert one.events == two.events == []
        assert [entry[0] for entry in calls] == [ENDPOINT.argv(), ENDPOINT.argv()]
        assert all(entry[1]["stderr"] == asyncio.subprocess.DEVNULL for entry in calls)
        await asyncio.gather(a.close(), a.close())
        assert one.events == ["stdin_eof"] and not a.alive and b.alive and two.events == []
        async with b:
            assert b.alive
        assert two.events == ["stdin_eof"]
    asyncio.run(run())


@pytest.mark.parametrize("line,reason,exited", [
    (None, "timeout", False),
    (READY, "disconnected", True),
    (b'{"status":"failed","reason":"busy"}\n', "busy", False),
    (b"x" * 600 + b"\n", "invalid_response", False),
])
def test_failed_readiness_releases_the_connection(line, reason, exited):
    async def run():
        process = FakeChannel(line=line, exited=exited)
        with pytest.raises(LeaseError) as exc:
            await acquire(ENDPOINT, ready_timeout=.003, spawn=factory_for(process, []))
        assert exc.value.reason == reason
        assert process.events == ["stdin_eof"]
    asyncio.run(run())


def test_client_cancellation_releases_even_before_ready():
    async def run():
        process = FakeChannel(line=None)
        task = asyncio.create_task(acquire(ENDPOINT, spawn=factory_for(process, [])))
        await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert process.events == ["stdin_eof"]
    asyncio.run(run())


def test_only_the_local_wedged_ssh_child_is_signalled_after_close():
    async def run():
        process = FakeChannel(stuck=True)
        lease = await acquire(ENDPOINT, close_timeout=.003, spawn=factory_for(process, []))
        await lease.close()
        assert process.events == ["stdin_eof", "local_terminate", "local_kill"]
    asyncio.run(run())


def test_real_local_pipe_eof_without_network():
    async def run():
        import sys
        children = []

        async def local_child(*argv, **kwargs):
            assert argv == ENDPOINT.argv()
            process = await asyncio.create_subprocess_exec(
                sys.executable, "-I", "-B", "-c",
                "import sys; print('{\"status\":\"ready\",\"ownership\":\"borrowed\"}', flush=True); "
                "sys.exit(0 if sys.stdin.buffer.read() == b'' else 19)",
                **kwargs,
            )
            children.append(process)
            return process

        async with await acquire(ENDPOINT, spawn=local_child) as lease:
            assert lease.alive and children[0].returncode is None
        assert children[0].returncode == 0

    asyncio.run(run())


def test_app_lease_warms_once_and_waiter_cancellation_does_not_release_other_waiters():
    from freefall.providers.remote_model_lease import AppModelLease, RemoteModelLease

    async def scenario():
        calls = []
        gate = asyncio.Event()

        class Managed(RemoteModelLease):
            alive = True

            def __init__(self):
                pass

            async def close(self):
                calls.append("close")

        async def acquire(endpoint):
            calls.append(endpoint)
            await gate.wait()
            return Managed()
        owner = AppModelLease("synthetic", acquire)
        owner.warm()
        owner.warm()
        first = asyncio.create_task(owner.ready())
        second = asyncio.create_task(owner.ready())
        await asyncio.sleep(0)
        first.cancel()
        await asyncio.gather(first, return_exceptions=True)
        assert calls == ["synthetic"]
        gate.set()
        await second
        assert calls == ["synthetic"]
        await owner.close()
        assert owner.closed
        assert calls == ["synthetic", "close"]
    asyncio.run(scenario())
