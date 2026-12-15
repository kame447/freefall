"""Dependency-injected stdio lease adapter; no default system backend."""
from dataclasses import dataclass
import json
from typing import Protocol


@dataclass(frozen=True)
class Lease:
    generation: str
    token: str
    borrowed: bool


class Backend(Protocol):
    def acquire(self) -> Lease: ...
    def release(self, generation: str, token: str, *, borrowed: bool) -> None: ...


def serve(backend: Backend, stdin, stdout) -> int:
    """Keep one lease until stdin closes; stdout contains one startup record."""
    def emit(record: dict) -> None:
        stdout.write(json.dumps(record, separators=(",", ":")) + "\n")
        stdout.flush()

    try:
        lease = backend.acquire()
    except Exception:
        emit({"status": "failed", "reason": "unavailable"})
        return 1

    failure = 0
    try:
        emit({"status": "ready", "ownership": "borrowed" if lease.borrowed else "managed"})
        # Pipe is the lifetime signal. No received text is a command.
        while stdin.read(4096):
            pass
    except (OSError, ValueError):
        failure = 1
    finally:
        try:
            backend.release(lease.generation, lease.token, borrowed=lease.borrowed)
        except Exception:
            failure = 1
    return failure
