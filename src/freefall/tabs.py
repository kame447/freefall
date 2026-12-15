"""Route Japanese tab requests. Only target tabs exposed by the focused window."""
import re
from collections import deque

from .lab_memory import norm

_END = r"(?:を|に|へ)?(?:変えて|かえて|切り替えて|切りかえて|切替えて|移って|移動して|選択して|選択|選んで|開いて|ひらいて|表示して|戻って|して|行って|いって|見せて|押して|クリックして)?"
VISUAL_LOOKUP = object()  # The current window does not expose a matching named tab via AX.
_NUM = r"([1-9一二三四五六七八九])"
_BROWSERS = {"com.brave.Browser", "com.google.Chrome", "com.apple.Safari",
             "org.mozilla.firefox", "com.microsoft.edgemac"}


def parse(s):
    s = re.sub(r"^(?:この画面の|今の画面の|ブラウザの|ブラウザーの)", "", s)
    m = re.fullmatch(r"(?:ひとつ|一つ|1つ)?(次|右|隣|別|ほか|他|左|前)(?:側)?の?タブ" + _END, s)
    if m:
        return "key", "ctrl+shift+tab" if m[1] in ("左", "前") else "ctrl+tab"
    if re.fullmatch(r"タブ(?:を)?(?:変えて|かえて|切り替えて|切りかえて|切替えて)", s):
        return "key", "ctrl+tab"
    if re.fullmatch(r"(?:一番左|先頭|最初|左端)の?タブ" + _END, s):
        return "tab", 1
    if re.fullmatch(r"(?:一番右|最後|右端)の?タブ" + _END, s):
        return "tab", -1
    m = re.fullmatch(r"(?:左から)?" + _NUM + r"(?:番目|番|つ目|個目)の?(?:タブ)?" + _END, s)
    if not m:
        m = re.fullmatch(r"タブ" + _NUM + r"(?:番目|番)?" + _END, s)
    if m and ("タブ" in s or "左から" in s or "選" in s):
        return "tab", int(m[1].translate(str.maketrans("一二三四五六七八九", "123456789")))
    m = re.fullmatch(r"(.{2,40}?)のタブ" + _END, s)
    if m and m[1] not in ("今", "現在", "この", "新規", "新しい") and not re.search("閉じ|削除|送信|消して", s):
        return "tab", m[1]
    return None


def choose(rows, name):
    if isinstance(name, int):
        return rows[name-1 if name > 0 else -1] if len(rows) >= abs(name) else None
    hits = matching_titles(rows, name)
    return hits[0] if len(hits) == 1 else None


def matching_titles(rows, name):
    key = norm(name)
    key = {"ギットハブ": "github", "ユーチューブ": "youtube", "チャットgpt": "chatgpt"}.get(key, key)
    exact = [r for r in rows if norm(r.title or r.description) == key]
    return exact or [r for r in rows if len(key) >= 2 and key in norm(r.title or r.description)]


def command(frame, name, bundle, *, allow_visual_fallback=False):
    if isinstance(name, int) and bundle in _BROWSERS and name != 9:
        return "press cmd+" + str(9 if name == -1 else name)
    import ApplicationServices as ax
    import Quartz
    from AppKit import NSWorkspace
    from .act.ax import _attr, _describe, element_chain, is_trusted
    if not is_trusted():
        return None
    app = NSWorkspace.sharedWorkspace().frontmostApplication()
    if not app or app.bundleIdentifier() != bundle:
        return None
    root = ax.AXUIElementCreateApplication(app.processIdentifier())
    window = _attr(ax, root, "AXFocusedWindow")
    if not window:
        return None
    queue = deque([window])
    groups = {}
    for _ in range(200):
        if not queue:
            break
        el = queue.popleft()
        role = _attr(ax, el, "AXRole")
        if role in ("AXTextArea", "AXTextField", "AXTable", "AXOutline", "AXList"):
            continue
        if role == "AXWebArea" and bundle in _BROWSERS:
            continue
        if role == "AXTabGroup":
            tabs = _attr(ax, el, "AXTabs") or [
                c for c in _attr(ax, el, "AXChildren") or []
                if _attr(ax, c, "AXRole") == "AXRadioButton" or _attr(ax, c, "AXSubrole") == "AXTabButton"]
            if tabs:
                # Chromium can expose the same tab strip via several AX paths.
                rows = [_describe(ax, t) for t in tabs]
                signature = tuple((r.x,r.y,r.w,r.h,r.title,r.description) for r in rows)
                groups.setdefault(signature, rows)
                continue
        queue.extend(list(_attr(ax, el, "AXChildren") or [])[:60])
    if not groups:
        return VISUAL_LOOKUP if allow_visual_fallback and isinstance(name, str) else None
    if len(groups) != 1:
        return None  # Multiple AX groups are ambiguous: never hand them to a fallback.
    rows = next(iter(groups.values()))
    if isinstance(name, str):
        hits = matching_titles(rows, name)
        if not hits:
            return VISUAL_LOOKUP if allow_visual_fallback else None
        if len(hits) != 1:
            return None  # A title collision must still fail closed.
        tab = hits[0]
    else:
        tab = choose(rows, name)
    if tab and bundle in _BROWSERS:
        # Browser hit testing may return the whole strip. Prefer a numbered key.
        index = rows.index(tab) + 1
        if index <= 8 or index == len(rows):
            return "press cmd+" + str(index if index <= 8 else 9)
    if not tab or tab.w < 10 or tab.h < 8:
        return None
    x, y = tab.x + tab.w/2, tab.y + tab.h/2
    if not any(item.ref == tab.ref for item in element_chain(x,y)):
        return None
    bounds = Quartz.CGDisplayBounds(frame.meta.get("display") or Quartz.CGMainDisplayID())
    if not bounds.size.width or not bounds.size.height:
        return None
    px = round((x-bounds.origin.x)*frame.width/bounds.size.width)
    py = round((y-bounds.origin.y)*frame.height/bounds.size.height)
    if 0 <= px < frame.width and 0 <= py < frame.height:
        return f"click {px} {py} left"
    return None
