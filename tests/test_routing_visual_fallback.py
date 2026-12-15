import asyncio
from types import SimpleNamespace as NS

import pytest

from freefall import app_catalog, app_guide, tabs, voice_intents
from freefall.audio import wake
from freefall.server.session import Session


def test_explicit_screen_actions_reach_existing_planner(monkeypatch):
    monkeypatch.setattr(wake, "standby", lambda _: "")
    cases = (
        "画面見て右の青いボタン押して",
        "Orreryで新しいエージェントを起動して",
        "今のエージェントの推論量を上げて",
        "エージェントのeffortを変更して",
    )
    for phrase in cases:
        expected = None if "青いボタン" in phrase else ("planner", "")
        assert voice_intents.intent(phrase) == expected
        assert wake.detect("フリー、" + phrase, False) == "intent:" + phrase

    assert voice_intents.intent("画面を説明して") == ("screen", "")
    assert voice_intents.intent("今開いている画面を説明して") == ("question", "")
    assert voice_intents.intent("エージェントを起動する方法を教えて") == ("screen", "")
    assert voice_intents.intent("エージェントの推論量を上げたい") == ("screen", "")
    assert voice_intents.intent("別のタブに切り替えて") == ("key", "ctrl+tab")
    assert voice_intents.intent("GitHubのタブに戻って") == ("tab", "github")
    assert voice_intents.intent("テストさんに「こんにちは」と送って") == ("send", ("テスト", "こんにちは"))


@pytest.mark.parametrize("outcome", ("resolved", "visual_fallback", "images_off", "foreground_changed", "stale", "no_consent", "stopped", "ambiguous"))
def test_lab_plan_with_missing_named_tab(monkeypatch, outcome):
    trace = []
    frame = NS(t=1.0)
    monkeypatch.setattr(app_catalog, "settings", lambda: {"send_images": outcome != "images_off"})

    front = ["org.example.Test"]
    monkeypatch.setattr(app_guide, "foreground", lambda: front[0])

    def command(candidate, name, bundle, *, allow_visual_fallback):
        assert candidate is frame and name == "github" and bundle == front[0]
        trace.append("target_lookup")
        if outcome == "foreground_changed":
            front[0] = "org.example.Other"
        assert allow_visual_fallback is (outcome != "images_off")
        if outcome == "resolved":
            return "press cmd+2"
        return tabs.VISUAL_LOOKUP if outcome in ("visual_fallback", "foreground_changed") else None

    monkeypatch.setattr(tabs, "command", command)

    async def nop(*args, **kwargs):
        pass

    async def fresh():
        trace.append("fresh")

    async def send(*args, **kwargs):
        trace.append(("reply", kwargs.get("text")))

    async def raw(lines):
        trace.append(("fast_path", lines))
        return ["command (ok)"]

    async def run(title):
        trace.append(("planner", title))
        return NS(summary="test action preview", status="done")

    b = NS(raw=raw, run=run)
    s = NS(local=False, target_app=None, guard_tripped=lambda: False, stopping=outcome == "stopped",
           mode="drive", consent=outcome != "no_consent", validate_mode=lambda mode: None,
           clock=NS(now=lambda: 10 if outcome == "stale" else 1),
           fresh=fresh, ring=NS(newest=lambda: frame), cfg=NS(max_seconds=3, provider="private_ssh:configured"),
           publish_tasks=nop, label=nop, emit=send, stopped=set(), remote_model=None,
           tasks=NS(note=lambda *args: None, done=lambda *args: None))
    s.lab_request = lambda brain, task, direct: Session.lab_request(s, brain, task, direct)
    phrase = "GitHubのタブに戻って"
    asyncio.run(Session.plan(s, b, NS(id="test", title=phrase), direct=True))
    if outcome == "visual_fallback":
        assert trace == ["fresh", "target_lookup", "fresh", ("planner", phrase)]
    elif outcome == "resolved":
        assert trace == ["fresh", "target_lookup", ("fast_path", ["press cmd+2"]), ("reply", "操作しました。")]
    else:
        assert not any(isinstance(entry, tuple) and entry[0] in ("planner", "fast_path") for entry in trace)
        assert any(isinstance(entry, tuple) and entry[0] == "reply" for entry in trace)


@pytest.mark.parametrize("case,expected", [
    ("no_group", True), ("unique_nonmatch", True), ("duplicate_title", False),
    ("several_groups", False), ("no_permission", False), ("numbered", False),
])
def test_ax_boundary_limits_visual_lookup(monkeypatch, case, expected):
    import sys
    from freefall.act import ax as ff_ax

    bundle = "org.example.Test"
    hit = NS(title="GitHub", description="", x=0, y=0, w=50, h=20, ref="a")
    duplicate = NS(title="GitHub", description="", x=70, y=0, w=50, h=20, ref="b")
    other = NS(title="Other", description="", x=0, y=0, w=50, h=20, ref="c")
    elements = {
        "window": {"AXRole": "AXWindow", "AXChildren": []},
        "g0": {"AXRole": "AXTabGroup", "AXTabs": [other]},
        "g1": {"AXRole": "AXTabGroup", "AXTabs": [hit]},
    }
    if case not in {"no_group", "numbered"}:
        elements["window"]["AXChildren"] = ["g0"]
    if case == "duplicate_title":
        elements["g0"]["AXTabs"] = [hit, duplicate]
    if case == "several_groups":
        elements["window"]["AXChildren"] = ["g0", "g1"]

    app = NS(bundleIdentifier=lambda: bundle, processIdentifier=lambda: 1)
    monkeypatch.setitem(sys.modules, "ApplicationServices", NS(AXUIElementCreateApplication=lambda _: "root"))
    monkeypatch.setitem(sys.modules, "Quartz", NS())
    monkeypatch.setitem(sys.modules, "AppKit", NS(NSWorkspace=NS(sharedWorkspace=lambda: NS(frontmostApplication=lambda: app))))
    monkeypatch.setattr(ff_ax, "is_trusted", lambda: case != "no_permission")
    monkeypatch.setattr(ff_ax, "_attr", lambda _, item, key: "window" if item == "root" and key == "AXFocusedWindow" else elements[item].get(key))
    monkeypatch.setattr(ff_ax, "_describe", lambda _, element: element)
    name = 2 if case == "numbered" else "github"
    assert (tabs.command(None, name, bundle, allow_visual_fallback=True) is tabs.VISUAL_LOOKUP) is expected
    assert tabs.command(None, name, bundle, allow_visual_fallback=False) is None


@pytest.mark.parametrize("images,allow", [(True, True), (False, False)])
def test_explicit_action_uses_only_existing_visual_route(monkeypatch, images, allow):
    monkeypatch.setattr(app_catalog, "settings", lambda: {"send_images": images})
    async def explain(*args):
        pytest.fail("The explicit action must not be converted to a read-only guide")
    monkeypatch.setattr(app_guide, "explain", explain)

    s = NS(local=False, target_app=None, guard_tripped=lambda: False, stopping=False, mode="drive",
           consent=True, validate_mode=lambda mode: None, clock=NS(now=lambda: 1),
           fresh=lambda: asyncio.sleep(0), ring=NS(newest=lambda: NS(t=1)))
    outcome = asyncio.run(voice_intents.handle(s, None, "今のエージェントの推論量を上げて"))
    if allow:
        assert outcome is None
    else:
        assert "画像を研究室に送る設定" in outcome
