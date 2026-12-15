import asyncio
import json
from types import SimpleNamespace as NS

import pytest

from freefall import app_catalog
from freefall.config import Config
from freefall.providers.private_ssh import LabProvider
from freefall.providers.remote_model_lease import AppModelLease, LeaseEndpoint, LeaseError, RemoteModelLease
from freefall.server.session import Session


ENDPOINT = LeaseEndpoint("fixture")


class Lease(RemoteModelLease):
    def __init__(self, tag="lease", alive=True, release_gate=None):
        self.endpoint = ENDPOINT
        self.tag = tag
        self.up = alive
        self.closes = 0
        self.release_gate = release_gate

    @property
    def alive(self):
        return self.up

    async def close(self):
        self.closes += 1
        self.up = False
        if self.release_gate:
            await self.release_gate.wait()


def provider(owner, *, explicit):
    p = LabProvider()
    p.model_lease = owner
    p.allow_model_lease_restart = explicit
    return p


def test_failure_sticks_until_a_new_explicit_request_and_parallel_retries_coalesce():
    async def run():
        attempts = []
        gate = asyncio.Event()
        winner = Lease()

        async def acquire(endpoint):
            attempts.append(endpoint)
            if len(attempts) == 1:
                raise LeaseError("busy")
            await gate.wait()
            return winner

        owner = AppModelLease(ENDPOINT, acquire)
        owner.warm()
        for _ in range(3):
            with pytest.raises(LeaseError, match="busy"):
                await owner.ready()
        assert attempts == [ENDPOINT]
        left = asyncio.create_task(owner.ready(new_request=True))
        right = asyncio.create_task(owner.ready(new_request=True))
        await asyncio.sleep(0)
        gate.set()
        assert await asyncio.gather(left, right) == [winner, winner]
        assert attempts == [ENDPOINT, ENDPOINT]
        await asyncio.gather(owner.close(), owner.close())
        assert winner.closes == 1

    asyncio.run(run())


def test_disconnected_borrower_releases_only_its_generation_and_old_request_does_not_follow():
    async def run():
        old, replacement, another_owner = Lease("old"), Lease("new"), Lease("other")
        calls = []
        async def acquire(_):
            model = (old, replacement)[len(calls)]
            calls.append(model)
            return model

        owner = AppModelLease(ENDPOINT, acquire)
        first = provider(owner, explicit=True)
        await first.prepare_model_for_request()
        old.up = False
        with pytest.raises(LeaseError, match="disconnected"):
            await owner.ready()  # passive check must not reconnect
        later = provider(owner, explicit=True)
        await later.prepare_model_for_request()
        with pytest.raises(LeaseError, match="disconnected"):
            await first.prepare_model_for_request()
        assert calls == [old, replacement] and old.closes == 1
        assert replacement.closes == another_owner.closes == 0 and another_owner.alive
        await owner.close()
        assert old.closes == replacement.closes == 1 and another_owner.alive

    asyncio.run(run())


def test_short_wait_expires_request_but_keeps_background_warmup():
    async def run():
        gate = asyncio.Event()
        calls = []
        ready = Lease()

        async def acquire(endpoint):
            calls.append(endpoint)
            await gate.wait()
            return ready

        owner = AppModelLease(ENDPOINT, acquire, request_wait=.005)
        owner.warm()
        request = provider(owner, explicit=True)
        with pytest.raises(LeaseError, match="preparing"):
            await asyncio.wait_for(request.prepare_model_for_request(), .25)
        assert not owner.task.done()
        gate.set()
        await owner.task
        with pytest.raises(LeaseError, match="request_expired"):
            await request.prepare_model_for_request()
        await provider(owner, explicit=True).prepare_model_for_request()
        assert calls == [ENDPOINT] and ready.closes == 0
        await owner.close()

    asyncio.run(run())


def test_closing_during_retirement_does_not_spawn_or_release_twice():
    async def run():
        release_gate = asyncio.Event()
        old = Lease(release_gate=release_gate)
        calls = []
        async def acquire(endpoint):
            calls.append(endpoint)
            return old

        owner = AppModelLease(ENDPOINT, acquire)
        assert await owner.ready() is old
        old.up = False
        waiting = asyncio.create_task(owner.ready(new_request=True))
        for _ in range(20):
            if old.closes == 1:
                break
            await asyncio.sleep(0)
        assert old.closes == 1 and calls == [ENDPOINT]
        closing = asyncio.create_task(owner.close())
        await asyncio.sleep(0)
        assert not closing.done()
        release_gate.set()
        await closing
        await asyncio.gather(waiting, return_exceptions=True)
        await owner.close()
        assert old.closes == 1 and calls == [ENDPOINT]

    asyncio.run(run())


def test_changed_endpoint_never_sends_old_or_new_images(monkeypatch):
    async def run():
        def forbidden(*args, **kwargs):
            pytest.fail("private input or SSH on a changed endpoint")
        monkeypatch.setattr(app_catalog, "settings", lambda: {"host": "other-fixture", "model": "fixture"})
        monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
        async def acquire(_):
            return Lease()
        owner = AppModelLease(ENDPOINT, acquire)
        p = provider(owner, explicit=True)
        with pytest.raises(LeaseError, match="profile_changed"):
            await anext(p.stream([]))
        await owner.close()

    asyncio.run(run())


def test_only_new_explicit_session_input_retries_and_old_text_is_not_replayed(monkeypatch):
    async def run():
        attempts, planned, output = [], [], []
        async def acquire(endpoint):
            attempts.append(endpoint)
            if len(attempts) == 1:
                raise LeaseError("busy")
            return Lease()
        owner = AppModelLease(ENDPOINT, acquire)

        async def send(raw):
            output.append(json.loads(raw))

        session = Session(Config(provider="private_ssh:configured", decider="local"), NS(send=send))
        session.remote_model = owner
        def brain(*args, **kwargs):
            async def run(title):
                planned.append(title)
                return NS(status="done", summary="fixture")
            return NS(provider=provider(owner, explicit=False), run=run)

        monkeypatch.setattr(session, "brain", brain)
        owner.warm()
        await owner.task
        await session.start("old task", direct=False)
        await session.job
        assert planned == [] and attempts == [ENDPOINT]
        old = session.tasks.list()[0]
        await session.start("old task", key=old.id, direct=True)
        await session.job
        assert planned == [] and attempts == [ENDPOINT]
        await session.receive(json.dumps({"type":"input.text.append","data":{"text":"画面の青い試験用ボタン押して"}}))
        await session.job
        assert planned == ["画面の青い試験用ボタン押して"] and attempts == [ENDPOINT, ENDPOINT]
        assert sum(x["type"] == "error" and x["data"]["code"] == "remote_model_unavailable" for x in output) == 2
        await owner.close()
        session.tasks.close()

    asyncio.run(run())


def test_disconnect_during_local_payload_preparation_does_not_open_ssh(monkeypatch):
    import freefall.providers.private_ssh as private_ssh
    async def run():
        lease = Lease()
        async def get_lease(_):
            return lease
        owner = AppModelLease(ENDPOINT, get_lease)
        p = provider(owner, explicit=True)
        monkeypatch.setattr(app_catalog, "settings", lambda: {"host": ENDPOINT.host, "model": "fixture"})
        def payload(*args, **kwargs):
            lease.up = False
            return {}
        def forbidden(*args, **kwargs):
            pytest.fail("private input or SSH after the pinned lease disconnected")
        monkeypatch.setattr(private_ssh, "payload", payload)
        monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
        with pytest.raises(LeaseError, match="disconnected"):
            await anext(p.stream([]))
        await owner.close()
    asyncio.run(run())
