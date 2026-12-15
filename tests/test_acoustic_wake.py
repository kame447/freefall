"""Wake detection must never transcribe or submit standby audio."""
import pytest


def test_wake_requires_distinct_match(monkeypatch):
    np = pytest.importorskip("numpy")
    from freefall.audio import wake
    seq = np.eye(16, 34) / 4
    mask = np.array([True, False])
    assert not wake.hit(bytes(24000), None)
    monkeypatch.setattr(wake, "features", lambda data: (45, seq))
    for target, other, expected in [(seq, -seq, True), (seq, seq, False), (-seq, seq, False)]:
        bank = np.array([45, 45]), np.array([target, other]), mask, mask
        assert bool(wake.hit(b"", bank)) is expected


def test_worker_outputs_only_one_bit_per_utterance(monkeypatch):
    import io
    from types import SimpleNamespace
    pytest.importorskip("numpy")
    from freefall.audio import wake
    packet = lambda data: len(data).to_bytes(4, "little") + data
    source = io.BytesIO(packet(b"other") + packet(b"wake"))
    sink = io.BytesIO()
    monkeypatch.setattr(wake, "sys", SimpleNamespace(stdin=SimpleNamespace(buffer=source),
                                                     stdout=SimpleNamespace(buffer=sink)))
    monkeypatch.setattr(wake, "read_bank", lambda: object())
    monkeypatch.setattr(wake, "hit", lambda data, bank: data == b"wake")
    wake.main()
    assert sink.getvalue() == b"01"
