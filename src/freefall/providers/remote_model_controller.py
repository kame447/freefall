"""Pure coordinator for a pre-provisioned adapter; no process or network APIs."""
from dataclasses import dataclass
from enum import Enum
from secrets import token_urlsafe
from threading import Lock
from typing import Protocol

from .remote_model_helper import Lease


class Occupancy(Enum):
    UNKNOWN = "unknown"
    ACTIVE = "active"
    IDLE = "idle"


@dataclass(frozen=True)
class Service:
    generation: str
    owner: str | None
    healthy: bool


class Adapter(Protocol):
    def inspect(self) -> Service | None: ...
    def occupancy(self, generation: str) -> Occupancy: ...
    def stop_if_same_owner_and_idle(self, generation: str, owner: str) -> bool:
        """Atomically verify identity, owner and zero requests against admission.

        If any criterion is unknown, do nothing and return False.
        Generation must identify an instance, not just a PID or listener.
        """
        ...


class Controller:
    def __init__(self, adapter: Adapter, *, provisioned_owner: str):
        if not provisioned_owner:
            raise ValueError("A provisioned owner identifier is required")
        self._adapter = adapter
        self._owner = provisioned_owner
        self._leases: dict[str, Lease] = {}
        self._pending: set[str] = set()
        self._lock = Lock()

    def acquire(self) -> Lease:
        with self._lock:
            service = self._adapter.inspect()
            if not service or not service.healthy or not service.generation:
                raise RuntimeError("Inference is unavailable")
            lease = Lease(service.generation, token_urlsafe(32), service.owner != self._owner)
            self._leases[lease.token] = lease
            return lease

    def release(self, generation: str, token: str, *, borrowed: bool) -> None:
        with self._lock:
            lease = self._leases.get(token)
            if lease is None or lease.generation != generation or lease.borrowed != borrowed:
                return
            del self._leases[token]
            if not lease.borrowed:
                self._pending.add(generation)
                self._try_stop(generation)

    def retry_pending(self) -> None:
        with self._lock:
            for generation in tuple(self._pending):
                self._try_stop(generation)

    def _try_stop(self, generation: str) -> None:
        if any(lease.generation == generation for lease in self._leases.values()):
            return
        service = self._adapter.inspect()
        if not service or not service.healthy:
            return
        if service.generation != generation or service.owner != self._owner:
            self._pending.discard(generation)
            return
        if self._adapter.occupancy(generation) is not Occupancy.IDLE:
            return
        if self._adapter.stop_if_same_owner_and_idle(generation, self._owner):
            self._pending.discard(generation)
