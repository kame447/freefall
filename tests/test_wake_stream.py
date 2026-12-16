"""Only practice trims audio. The live path must preserve the actual cue."""

import pytest

np = pytest.importorskip("numpy")
ws = pytest.importorskip("freefall.audio.wake_stream")


def sound(hz, frames):
    t = np.arange(960 * frames) / 24000
    return (7000 * np.sin(2 * np.pi * hz * t)).astype("<i2").tobytes()


cue = sound(420, 5) + sound(730, 5)
command = sound(1310, 8) + sound(1920, 7)
silence = bytes(ws.CHUNK * 14)


def bank():
    items = [ws.features(ws.PAD + x + ws.PAD) for x in [cue, command, sound(2100, 10)]]
    return (
        np.array([x[0] for x in items]),
        np.stack([x[1] for x in items]),
        np.array([True, False, True]),
        np.array([True, False, False]),
    )


def feed(stream, data):
    return [
        r for i in range(0, len(data), ws.CHUNK) if (r := stream.feed(data[i : i + ws.CHUNK].ljust(ws.CHUNK, b"\0")))
    ]


@pytest.mark.parametrize("gap", [0, 100, 200, 240, 280, 400])
def test_one_command_with_no_lost_samples(gap):
    stream = ws.Stream(ws.Matcher(bank(), []))
    assert not feed(stream, silence + cue)
    assert stream.best is not None
    results = feed(stream, bytes(48 * gap) + command + silence)
    assert len(results) == 1
    assert results[0][0] == "command"
    assert command in results[0][1]


def test_no_unprefixed_followup():
    stream = ws.Stream(ws.Matcher(bank(), []), full_audio=True)
    assert feed(stream, cue + silence * 2)[0][0] == "solo"
    assert feed(stream, command + silence)[0][0] == "none"
    feed(stream, cue + silence)
    stream.reset()
    assert feed(stream, command + silence)[0][0] == "none"


@pytest.mark.parametrize("gap", [0, 200, 560, 800])
def test_verification_receives_complete_utterance(gap):
    stream = ws.Stream(ws.Matcher(bank(), []), full_audio=True)
    audio = cue + bytes(gap * 48) + command
    result = feed(stream, audio + silence)
    assert len(result) == 1
    assert result[0][0] == "command"
    assert audio in result[0][1]


def test_private_examples(tmp_path):
    p = tmp_path / "samples.npz"
    assert ws.practice("test", cue + command, bank(), p)["kind"] == "command"
    assert not p.exists()
    assert ws.practice("word", silence, bank(), p)["kind"] == "retry"
    assert ws.practice("word", cue, bank(), p)["count"] == 1
    assert ws.practice("phrase", cue + command, bank(), p)["count"] == 2
    with np.load(p, allow_pickle=False) as f:
        assert set(f.files) == {"length", "templates"}
        assert f["templates"].shape == (2, 16, 34)
    assert ws.practice("remove-0", b"", bank(), p)["count"] == 1
    ws.practice("clear", b"", bank(), p)
    assert not p.exists()
