"""Mac-only app routing. Neither the catalog nor aliases go to the SSH planner."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass
from difflib import SequenceMatcher
import http.client
import json
import os
from pathlib import Path
import plistlib
import re
import tempfile
import time

from . import lab_memory as memory

ROOTS = (Path("/Applications"), Path("/System/Applications"),
         Path("/System/Cryptexes/App/System/Applications"), Path.home() / "Applications")
_cache = None
OPEN = re.compile(r"(?:ねえ|じゃあ|今|ちょっと)?(.{1,64}?)(?:の?(?:アプリ|アップ))?(?:を|に)?"
                  r"(?:開いて|ひらいて|開く|開いたい|起動して|起動|立ち上げて|表示して|出して|前に出して|切り替えて)"
                  r"(?:ください|下さい|くれる|くれない|くれ|ほしい|欲しい|よ|ね|もらえる|もらっていい|てくれる|てください)?")
TEACH = re.compile(r"(.{1,40}?)(?:って言ったら|と言ったら|といったら|っていうのは|→)(.{1,64}?)(?:だよ|ね)?")
PREFIX = re.compile(r"^(?:フリーフォール|フリーホール|フリー|フリィ|フリ(?=[、,。 ])|クリー|freefall|free)[、,。・ ]*", re.I)


def settings():
    try:
        path = memory.ROOT.parent / "Private/config.json"
        obj = json.loads(memory.read(path))
        return obj if isinstance(obj, dict) else {}
    except (OSError, ValueError):
        return {}


@dataclass(frozen=True)
class App:
    path: Path
    bundle: str
    names: tuple[str, ...]


def inspect_app(path):
    try:
        if path.is_symlink() or not path.is_dir():
            return None
        with (path / "Contents/Info.plist").open("rb") as f:
            info = plistlib.load(f)
        bundle = info.get("CFBundleIdentifier", "")
        if not re.fullmatch(r"[a-zA-Z0-9_.-]+", bundle) or info.get("LSBackgroundOnly"):
            return None
        names = [path.stem, info.get("CFBundleDisplayName"), info.get("CFBundleName")]
        try:
            from Foundation import NSFileManager
            names.append(str(NSFileManager.defaultManager().displayNameAtPath_(str(path))).removesuffix(".app"))
        except (ImportError, AttributeError):
            pass
        return App(path, bundle, tuple(dict.fromkeys(x for x in names if isinstance(x, str) and x)))
    except (OSError, ValueError, TypeError, plistlib.InvalidFileException):
        return None


def catalog():
    global _cache
    if _cache and time.monotonic() < _cache[0]:
        return _cache[1]
    paths = {Path("/System/Library/CoreServices/Finder.app")}
    for root in ROOTS:
        paths.update(root.glob("*.app"))
        for path in root.glob("*/*.app"):
            if not path.parent.is_symlink() and path.parent.suffix != ".app":
                paths.add(path)
    apps = tuple(a for p in sorted(paths) if (a := inspect_app(p)))
    _cache = (time.monotonic() + 60, apps)
    return apps


def aliases():
    lines = memory.read(memory.ROOT / "Apps.md", 65536).splitlines()
    return {memory.norm(k[2:]): v.strip() for line in lines if line.startswith("- ") and " → " in line
            for k, v in [line.split(" → ", 1)]}


def latin(name):
    if name.isascii():
        return name
    try:
        from Foundation import NSString
        return str(NSString.stringWithString_(name).stringByApplyingTransform_reverse_(
            "Any-Latin; Latin-ASCII", False)).casefold()
    except (ImportError, AttributeError):
        return name


def resolve(name, apps):
    key = memory.norm(name)
    target = aliases().get(key)
    hits = [a for a in apps if (a.bundle == target if target else
            any(memory.norm(x) == key for x in a.names))]
    if len(hits) > 1 and not target:
        exact = [a for a in hits if memory.norm(a.path.stem) == key]
        if len(exact) == 1:
            return exact[0]
    if not hits and not target and re.fullmatch(r"[ァ-ヿー]+", key):
        roman = latin(key)
        hits = [a for a in apps if any(memory.norm(x) == roman for x in a.names)]
    return hits[0] if len(hits) == 1 else None


def opening(text):
    match = OPEN.fullmatch(memory.norm(text).replace("・",""))
    return match[1] if match else None


def standby(text):
    for phrase in (text, PREFIX.sub("", text.strip())):
        name = opening(phrase)
        if name and resolve(name, catalog()):
            return "launch:" + name + "を開いて"
    return ""


def save_alias(name, app):
    memory.setup()
    path = memory.ROOT / "Apps.md"
    if path.is_symlink() or path.stat().st_size > 64000:
        return "Apps.mdを確認してください。"
    if memory.SENSITIVE.search(name) or not name.isprintable() or "→" in name:
        return "この呼び名は保存できません。"
    lines = memory.read(path, 65536).splitlines()
    lines = [x for x in lines if not (x.startswith("- ") and " → " in x and
             memory.norm(x[2:].split(" → ", 1)[0]) == memory.norm(name))]
    lines.append(f"- {name} → {app.bundle}")
    with tempfile.NamedTemporaryFile(mode="w", dir=memory.ROOT, encoding="utf8", delete=False) as f:
        f.write("\n".join(lines) + "\n")
    os.replace(f.name, path)
    return f"「{name}」で「{app.names[0]}」を開くと覚えました。"


def suggest(name, apps):
    # Only an installed, loopback model can suggest a name. Its output never launches anything.
    roman = latin(name)
    def score(app):
        return max(SequenceMatcher(None, k, memory.norm(n)).ratio()
                   for n in app.names for k in (name, roman))
    ranked = sorted(apps, key=score, reverse=True)
    model = settings().get("resolver")
    if ranked and score(ranked[0]) >= .32 and model and re.fullmatch(r"qwen3:[0-9.]+b", model):
        names = [a.names[0] for a in ranked[:24] if score(a) >= .32]
        body = dict(model=model, stream=False, think=False, keep_alive="60s",
                    options=dict(temperature=0, num_predict=24, num_ctx=4096),
                    messages=[dict(role="system", content="日本語の呼び名をアプリ名に対応させる。候補から正式名だけを返す。不明なら?。"),
                              dict(role="user", content=json.dumps(dict(query=name, choices=names), ensure_ascii=False))])
        conn = http.client.HTTPConnection("127.0.0.1", 11434, timeout=8)
        try:
            conn.request("POST", "/api/chat", json.dumps(body, ensure_ascii=False).encode(),
                         {"Content-Type": "application/json"})
            reply = json.loads(conn.getresponse().read(32768))["message"]["content"].strip()
            if reply in names and names.count(reply) == 1 and score(ranked[names.index(reply)]) >= .65:
                return reply
        except (OSError, ValueError, KeyError, TypeError, AttributeError, http.client.HTTPException):
            pass
        finally:
            conn.close()
    if ranked and score(ranked[0]) >= .68:
        return ranked[0].names[0]
    return None


async def route(session, text):
    clean = text.strip(" 。！？!")
    if PREFIX.match(clean) and not resolve(opening(clean) or "", await asyncio.to_thread(catalog)):
        clean = PREFIX.sub("", clean)

    pair = TEACH.fullmatch(clean)
    name = opening(clean)
    if not (pair or name):
        return None
    apps = await asyncio.to_thread(catalog)
    if pair:
        target = pair[2].strip()
        app = resolve(target, apps) or resolve(opening(target) or "", apps)
        if app:
            return save_alias(pair[1].strip(), app)
        if opening(target):
            return "アプリ名を確認できません。正式名で教えてください。"
        return None
    app = resolve(name, apps)
    if not app and name.startswith(("この", "その", "あの", "今の")):
        return None
    if not app:
        if any(word in name for word in ("ボタン", "ファイル", "フォルダ", "ページ", "タブ", "ウィンドウ", "画面", "リンク")):
            return None
        if memory.SENSITIVE.search(name):
            return "アプリ名を確認してください。"
        pick = await asyncio.to_thread(suggest, name, apps)
        return (f"「{pick}」ですか？「{name}って言ったら{pick}」で登録できます。" if pick
                else "アプリを特定できません。『呼び名って言ったらアプリの正式名』と教えてください。")
    if session.mode != "drive" or not session.consent:
        return f"「{app.names[0]}」を認識しました。起動にはDriveが必要です。"
    if session.local or session.target_app or session.guard_tripped() or session.stopping:
        return "現在のセッションでは起動できません。"
    session.validate_mode("drive")
    if inspect_app(app.path) != app:
        return "アプリが変更されました。もう一度お試しください。"
    proc = await asyncio.create_subprocess_exec("/usr/bin/open", str(app.path))
    return f"「{app.names[0]}」の起動を要求しました。" if await proc.wait() == 0 else "起動できませんでした。"
