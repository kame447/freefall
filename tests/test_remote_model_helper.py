import io
import pytest

from freefall.providers.remote_model_helper import Lease, serve
from freefall.providers.remote_model_lease import LeaseError, parse_ready


@pytest.mark.parametrize("borrowed", [True, False])
def test_helper_and_mac_client_agree_without_exposing_tokens(borrowed):
    calls = []
    class Fake:
        def acquire(self):
            return Lease("sensitive-generation", "sensitive-token", borrowed)

        def release(self, generation, token, *, borrowed):
            calls.append((generation, token, borrowed))

    out = io.StringIO()
    assert serve(Fake(), io.BytesIO(b"ignored payload"), out) == 0
    assert parse_ready(out.getvalue().encode()) == ("borrowed" if borrowed else "managed")
    assert "sensitive" not in out.getvalue()
    assert calls == [("sensitive-generation", "sensitive-token", borrowed)]


def test_private_acquire_details_are_not_on_the_wire():
    class Fake:
        def acquire(self):
            raise RuntimeError("sensitive-error")

    out = io.StringIO()
    assert serve(Fake(), io.BytesIO(), out) == 1
    with pytest.raises(LeaseError, match="unavailable"):
        parse_ready(out.getvalue().encode())
    assert "sensitive" not in out.getvalue()
