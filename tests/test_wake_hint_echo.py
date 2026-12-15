import pytest
from freefall.audio import wake


@pytest.fixture
def hints(monkeypatch):
    monkeypatch.setattr(wake.personal, "load", lambda: ([], []))
    monkeypatch.setattr(wake.personal, "matches", lambda *_: False)
    monkeypatch.setattr(wake, "settings", lambda: {"hotwords": ["Demo App", "Editor", "Reader"]})
    monkeypatch.setattr(wake, "assess", lambda *_: "short")
    return wake.vocabulary()


def test_decoder_hint_echo_is_not_a_command(hints, monkeypatch):
    echo = ", ".join(hints)
    assert wake.detect(echo, False).startswith("intent:")
    calls = []
    def recognize(*args):
        calls.append(args)
        return echo
    monkeypatch.setattr(wake, "_recognize", recognize)
    assert wake.classify(b"synthetic", False, None) == ""
    assert len(calls) == 1


def test_contiguous_hint_list_with_fullwidth_punctuation(hints):
    assert wake.repeats_hotwords("、".join(hints[1:5]) + "。", hints)


@pytest.mark.parametrize("text,result", [
    ("フリー", "wake"),
    ("フリー、右の青いボタンを押して", "intent:右の青いボタンを押して"),
    ("フリー、Demo App、Editor、Readerを比べて", "intent:Demo App、Editor、Readerを比べて"),
])
def test_genuine_wake_and_addressed_requests_survive(text, result, hints, monkeypatch):
    monkeypatch.setattr(wake, "_recognize", lambda *args: text)
    assert wake.classify(b"synthetic", False, None) == result

@pytest.mark.parametrize("without_hints,expected", [
    ("フリー。", "wake"),
    ("ふりー", "wake"),
    ("振り", ""),
    ("フリー素材", ""),
    ("", ""),
])
def test_uncertain_standalone_wake_needs_unprompted_exact_confirmation(
    without_hints, expected, hints, monkeypatch
):
    monkeypatch.setattr(wake, "assess", lambda *_: "uncertain")
    calls = []
    def recognize(*args):
        calls.append(len(args))
        return "フリー" if len(args) == 3 else without_hints
    monkeypatch.setattr(wake, "_recognize", recognize)
    assert wake.classify(b"synthetic", False, None) == expected
    assert calls == [3, 2]

def test_bare_application_name_is_not_a_one_shot_launch(monkeypatch):
    monkeypatch.setattr(wake, "standby", lambda _: "launch:synthetic")
    assert wake.detect("Demo Appを開いて", False) == ""
    assert wake.detect("フリー、Demo Appを開いて", False) == "launch:synthetic"
    assert wake.detect("フリー", False) == "wake"


@pytest.mark.parametrize("which", [(2, 0), (4, 0, 3), (1, 1)])
def test_hint_only_lists_are_rejected_even_after_wake(which, hints, monkeypatch):
    echo = "、".join(hints[i] for i in which)
    monkeypatch.setattr(wake, "_recognize", lambda *args: echo)
    assert wake.classify(b"synthetic", False, None) == ""
    assert wake.classify(b"synthetic", True, None) == ""


def test_post_wake_needs_no_fixed_verb_or_registered_phrase(hints, monkeypatch):
    text = "見えている項目をまとめて"
    monkeypatch.setattr(wake, "_recognize", lambda *args: text)
    assert wake.classify(b"synthetic", True, None) == text
