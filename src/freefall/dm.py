"""Direct messages in a visible conversation. Never infer a send key."""
import asyncio
import re
import uuid
from unicodedata import normalize

from .app_guide import foreground
from .commands import quote
from .lab_memory import norm
from .providers._lab_ocr import labels

SEND = re.compile(r"(?:送って|おくって|送信して|送ってほしい|送ってください|送信して下さい|送信してほしい|送信)$")
FIELD = {"メッセージを入力", "メッセージを書く", "メッセージを作成", "メッセージを送信",
         "メッセージを送る", "新しいメッセージを作成", "writeamessage", "typeamessage", "startanewmessage"}
BUTTON = {"送信", "send"}
HELP = "相手とのDMを開き、「○○さんに『明日よろしく』って送って」のように宛先と本文を言ってください。"


def message(text):
    text = text.strip(" 、。!?！？")
    if not SEND.search(text):
        return None
    text = SEND.sub("", text).strip(" 、,")
    text = re.sub(r"^(?:画面を?[見み]て|(?:DM|ディーエム|メッセージ)で)[、, ]*", "", text, flags=re.I)
    m = re.fullmatch(r"(.{1,35}?)(?:さん|くん|様)?に[、, ]*(?:DMで|メッセージで)?(.+?)(?:って|と|を)?", text)
    if not m:
        return "send", None
    name, body = m.groups()
    body = body.strip(" 、,")
    if (body[:1], body[-1:]) in {("「","」"),("『","』"),('"','"')}:
        body = body[1:-1]
    if (not norm(name) or not body.strip() or len(body) > 90 or
            any(ord(c) < 32 for c in body) or norm(body) in {"dm","メッセージ","これ","それ","写真","ファイル"}):
        return "send", None
    return "send", (name, body)


def locate(frame, rows, name, body=None):
    from .voice_intents import contact_target
    headers = [r for r in rows if r[1] < frame.height * .34]
    header = contact_target(headers, name)
    if not header:
        return None
    def literal(s):
        return normalize("NFC", s).strip()
    fields = [(x,y) for x,y,t in rows if y > frame.height * .52 and
              (literal(t) == literal(body) if body is not None else norm(t) in FIELD)]
    if len(fields) != 1:
        return None
    x,y = fields[0]
    if abs(x-header[0]) > frame.width * .4:
        return None
    buttons = [(u,v) for u,v,t in rows if norm(t) in BUTTON and
               u > x and abs(v-y) < max(28, frame.height * .05)]
    return (header, fields[0], buttons[0] if len(buttons)==1 else None)


async def compose(session, brain, arg, frame):
    if not arg:
        return HELP
    name, body = arg
    app = foreground()

    def valid():
        return (app and foreground() == app and session.mode == "drive" and session.consent
                and not session.stopping and not session.guard_tripped() and not session.held)

    async def check(f, draft):
        if not f or not valid():
            return None
        rows = await asyncio.to_thread(labels, f)
        latest = session.ring.newest()
        if not valid() or not latest or f.jpeg != latest.jpeg or session.clock.now()-f.t > 4:
            return None
        return locate(f, rows, name, draft)

    async def run(line):
        if not valid():
            return False
        result = await brain.raw([line])
        return bool(result and result[-1].endswith("(ok)"))

    async def newer():
        t = session.clock.now()
        return await session.ring.wait_for(lambda f: f.t > t + .15, 3)

    start = await check(frame, None)
    if not start:
        return "宛先と空のメッセージ欄を確認できません。入力していません。" + HELP
    x,y = start[1]
    if not await run(f"click {x} {y} left"):
        return "入力欄を選択できません。"
    if await check(await newer(), None) != start:
        return "入力欄が変わったため中止しました。"
    if not await run("type " + quote(body)):
        return "入力を確認できません。送信していません。"
    draft = await check(await newer(), body)
    if not draft or draft[0] != start[0] or not draft[2] or abs(draft[1][1]-y) > 40:
        return "宛先・本文・送信ボタンを確認できません。送信していません。入力欄を確認してください。"
    key = uuid.uuid4().hex
    await session.emit("say", text=f"{name} 宛の下書き「{body}」を確認してください。")
    await session.label("Waiting for you")
    approved = await session.request(key, "confirm.request", 12, confirm_id=key, cmd_id=None,
                                     summary=f"{name}に送信「{body}」", countdown_s=10)
    await session.label("Working")
    if approved is not True or not valid():
        return "送信していません。下書きは入力欄に残しています。"
    if await check(await newer(), body) != draft:
        return "画面が変わったので送信していません。"
    u,v = draft[2]
    if not await run(f"click {u} {v} left"):
        return "送信を確認できません。再送前に会話を確認してください。"
    return "送信ボタンを押しました。配信結果は会話で確認してください。"
