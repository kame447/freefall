"""Bounded Japanese voice shortcuts. Execute via the normal session safety gate."""
import asyncio
import re
from functools import lru_cache
from .lab_memory import norm

KEYS = {
    "cmd+w": "この画面閉じて|このウィンドウ閉じて|ウィンドウ閉じて|今の画面閉じて|このタブ閉じて|タブ閉じて|今のタブ閉じて",
    "cmd+m": "最小化して|この画面最小化して|ウィンドウ最小化して",
    "cmd+h": "このアプリ隠して|アプリ隠して",
    "cmd+t": "新しいタブ|新しいタブ開いて|新規タブ|新規タブ開いて|タブ開いて",
    "cmd+shift+t": "閉じたタブ戻して|タブ復元して|閉じたタブ開いて",
    "ctrl+tab": "次のタブ|次のタブに移動して|右のタブに移って",
    "ctrl+shift+tab": "前のタブ|前のタブに移動して|左のタブに移って",
    "cmd+l": "アドレスバー選択して|アドレスバー開いて",
    "cmd+f": "ページ内検索|このページで検索|検索欄開いて",
    "cmd+r": "再読み込みして|ページ更新して|リロードして",
    "cmd+c": "コピーして|これコピーして|選択範囲コピーして",
    "cmd+a": "全部選択して|全選択して|すべて選択して",
    "cmd+shift+3": "スクショ撮って|スクショ取って|スクリーンショット撮って|画面キャプチャして",
    "cmd+shift+4": "範囲指定でスクショ撮って|範囲指定でスクショ取って",
    "cmd+shift+5": "スクショメニュー開いて|スクリーンショットメニュー開いて",
    "cmd+plus": "拡大して|ズームインして",
    "cmd+-": "縮小して|ズームアウトして",
    "cmd+0": "ズーム戻して|ズームリセットして",
}
SHORTCUTS = {s:k for k,v in KEYS.items() for s in v.split("|")}
DM = re.compile(r"(?:(.{1,42}?)(?:さん|くん|君|様)?(?:の|との|に))?(?:dm|ダイレクトメッセージ|ディーエム)(?:を)?(?:見て|みて|確認して|開いて|ひらいて|表示して|チェックして|見せて|読んで)")
SCREEN = re.compile(r"(?:今の|この)?(?:画面|スクリーン)(?:を)?(?:見て|みて|確認して|説明して|読んで)(?:から)?")
INBOX = {"dm","ダイレクトメッセージ","メッセージ","directmessages","messages","チャット"}


def clean(text):
    s = norm(text).replace("ウインドウ","ウィンドウ")
    return re.sub(r"(?:ください|下さい|くれる|くれない|ほしい|欲しい|くれ|ね|よ)$","",s)


def normalize_request(text):
    return re.sub(r"(?:水論量|すいろんりょう|スイロンリョウ)", "推論量", text)


def intent(text):
    from .dm import message
    send = message(text)
    if send:
        return send
    s = clean(normalize_request(text))
    # Explicit actions are not guidance questions. Keep the target and
    # operation for the existing visual planner; never rewrite them as commands.
    if not re.search(r"閉じ|削除|送信|消して|しないで|ないで", s) and re.search(
        r"(?:エージェント.{0,12}(?:起動して|立ち上げて|作成して|追加して|増やして)"
        r"|(?:推論量|思考量|エフォート|effort).{0,20}(?:上げて|増やして|変更して|変えて|切り替えて))$", s
    ):
        return "planner", ""
    if SCREEN.fullmatch(s) or (re.search(
        r"(?:使い方|操作方法|やり方|どうすれば|どこ押す|どこを押す|何のアプリ|なんのアプリ|画面に何|画面に何が|画面の内容|画面の説明|設定の仕方|推論量|思考量|エフォート|effort|エージェント.{0,12}(?:起動|立ち上|作成|追加|増や)|設定.{0,10}(?:教えて|変えたい|いじりたい))", s
    ) and not re.search("閉じて|送信して", s)):
        return "screen", ""
    s = SCREEN.sub("", s, count=1) if SCREEN.match(s) else s
    m = DM.fullmatch(s)
    if not m and "メッセージ" in s and re.search("(?:の|との)メッセージ", s):
        m = DM.fullmatch(s.replace("メッセージ", "dm"))
    if m:
        return "dm", m[1] or ""
    person = re.fullmatch(r"(?:dmで|dmから|dm一覧から)(.{1,42}?)(?:さん|くん|様)?(?:を)?(?:探して|開いて|見せて)", s)
    named = re.fullmatch(r"(.{1,42}?)(?:さん|くん|様)(?:を)?(?:開いて|探して)", s)
    if person or named:
        return "dm", (person or named)[1]
    key = SHORTCUTS.get(s.replace("を",""))
    if key:
        return "key", key
    from .tabs import parse
    tab = parse(s)
    if tab:
        return tab
    if SCREEN.match(clean(text)) and re.search(
            r"(?:何|どれ|どう|どこ|なに|わかる|分かる|概要|意味|読んで|要約|説明|教えて|確認して|見える|思う|なの|かな|[？?])$", s):
        return "screen", ""
    if re.search(r"(?:どこにある|どこですか|何が見える|何色|何が映ってる|要約して|説明して|教えて|読んで)$", s):
        return "question", ""
    return None


@lru_cache(maxsize=512)
def reading(text):
    try:
        import CoreFoundation as cf
        t = cf.CFStringTokenizerCreate(None, text, (0,len(text.encode("utf-16-le"))//2),
                                       cf.kCFStringTokenizerUnitWord, cf.CFLocaleCreate(None,"ja_JP"))
        parts = []
        while cf.CFStringTokenizerAdvanceToNextToken(t):
            parts.append(str(cf.CFStringTokenizerCopyCurrentTokenAttribute(t,cf.kCFStringTokenizerAttributeLatinTranscription) or ""))
        return norm("".join(parts))
    except (ImportError, TypeError, ValueError):
        return ""


def contact_target(rows, name):
    people = [(x,y,norm(label)) for x,y,label in rows if len(label)<=48]
    if not name:
        hits = [r for r in people if r[2] in INBOX]
    else:
        key = norm(name)
        if not key:
            return None
        sound = reading(key)
        hits = [r for r in people if r[2]==key or (sound and len(sound)>=4 and reading(r[2])==sound)]
        if any(r[2]!=key and r[2].startswith(key) for r in people):
            return None
    return hits[0][:2] if len(hits)==1 else None


async def handle(session, brain, text):
    what = intent(text)
    if not what:
        return None
    kind,arg = what
    if session.local or session.target_app or session.guard_tripped() or session.stopping:
        return "現在は操作できません。"
    if session.mode != "drive" or not session.consent:
        return "この操作にはDriveが必要です。"
    session.validate_mode("drive")
    await session.fresh()
    frame = session.ring.newest()
    if frame is None or session.clock.now()-frame.t > 4:
        return "画面を確認できません。設定の画面読み取りと画面収録の許可を確認してください。"
    if kind == "send":
        from .dm import compose
        return await compose(session, brain, arg, frame)
    if kind in ("screen", "question"):
        from .app_guide import explain
        return await explain(session, brain, normalize_request(text), frame)
    if kind == "planner":
        from .app_catalog import settings
        if settings().get("send_images") is not True:
            return "画面を使う操作には、画像を研究室に送る設定が必要です。"
        if session.stopping or session.guard_tripped() or not session.consent or session.mode != "drive":
            return "操作を中止しました。"
        return None  # Keep the normal planner, action gate, and client acknowledgement.
    if kind == "tab":
        from .app_catalog import settings
        from .app_guide import foreground
        from .tabs import VISUAL_LOOKUP, command
        visual = settings().get("send_images") is True
        app = foreground()
        line = await asyncio.to_thread(command, frame, arg, app, allow_visual_fallback=visual)
        if not app or foreground() != app or session.clock.now() - frame.t > 4:
            return "画面が変わったため、タブの選択を中止しました。"
        if line is VISUAL_LOOKUP:
            if not visual or session.stopping or session.guard_tripped() or not session.consent or session.mode != "drive":
                return "操作を中止しました。"
            return None  # No deterministic action was sent.
        if not line:
            return "対象のタブを特定できません。次のタブ、前のタブ、またはブラウザの番号で指定してください。"
    elif kind == "key":
        line = "press " + arg
    else:
        from .providers._lab_ocr import labels
        from .app_guide import foreground
        app = foreground()
        rows = await asyncio.to_thread(labels, frame)
        if arg and not any(norm(r[2]) in INBOX for r in rows):
            return "DM一覧を表示してから、相手のフルネームを指定してください。"
        point = contact_target(rows,arg)
        if point is None:
            return "候補を一つに絞れません。DM一覧と相手の表示名を確認してください。"
        if not app or app != foreground() or session.clock.now()-frame.t > 4:
            return "画面を再確認できないため選択を中止しました。"
        if session.ring.newest() is not frame:
            newer = session.ring.newest()
            if newer is None or newer.jpeg != frame.jpeg:
                return "画面が変わったため選択を中止しました。"
        line = f"click {point[0]} {point[1]} left"
    if session.stopping or session.guard_tripped() or not session.consent or session.mode != "drive":
        return "操作を中止しました。"
    result = await brain.raw([line])
    if not result or not result[-1].endswith("(ok)"):
        return "操作を確認できませんでした。"
    return "DMの表示を選択しました。" if kind == "dm" else "操作しました。"
