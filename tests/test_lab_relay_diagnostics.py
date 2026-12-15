import json

import pytest

from freefall.providers.base import ProviderError
from freefall.providers.private_ssh import relay_error, relay_line


@pytest.mark.parametrize("status", [401, 403, 404, 429, 500, 502])
def test_http_failure_diagnostics_are_numeric_only(status):
    with pytest.raises(ProviderError, match=f"relay HTTP {status}$"):
        relay_line(json.dumps({"relay_http_status": status}))


@pytest.mark.parametrize("value", [
    b"not JSON secret-fixture", b'{"relay_http_status":"secret-fixture"}',
    b'{"relay_http_status":true}', b'{"relay_http_status":999}',
    b'{"relay_http_status":401,"body":"secret-fixture"}',
])
def test_untrusted_response_details_do_not_enter_error(value):
    with pytest.raises(ProviderError) as error:
        relay_line(value)
    assert "secret-fixture" not in str(error.value)


def test_token_and_legacy_exit_compatibility():
    assert relay_line(json.dumps('{"relay_http_status":401}')) == '{"relay_http_status":401}'
    assert relay_error(0, True) is None
    assert "without text" in str(relay_error(0, False))
    assert "SSH" in str(relay_error(255, False))
    assert "status not reported" in str(relay_error(3, False))
    assert "stream error" in str(relay_error(4, False))


def test_relay_source_and_payload_use_stdin_without_dropping_buffered_json():
    import subprocess
    import sys
    from freefall.providers.private_ssh import _RELAY_RUNNER, relay_packet

    relay = "import json, sys\nprint(json.load(sys.stdin)['fixture'])\n"
    packet = relay_packet(relay, {"fixture": "日本語"})
    cmd = [sys.executable, "-I", "-B", "-u", "-c", _RELAY_RUNNER]
    assert relay not in cmd
    r = subprocess.run(cmd, input=packet, capture_output=True, check=True, timeout=2)
    assert r.stdout.decode().strip() == "日本語"
    bad = subprocess.run(cmd, input=b"\x00\x00\x00\x03ab", capture_output=True, timeout=2)
    assert bad.returncode == 2 and not bad.stdout


def test_loopback_port_is_configurable_but_not_a_remote_url():
    from freefall.providers.base import ProviderError
    from freefall.providers.private_ssh import configured_loopback_port
    assert configured_loopback_port({}) == 8000
    assert configured_loopback_port({"inference_port": 9443}) == 9443
    for invalid in [True, 0, 65536, -1, "9443", "https://example.invalid:9443"]:
        with pytest.raises(ProviderError):
            configured_loopback_port({"inference_port": invalid})
