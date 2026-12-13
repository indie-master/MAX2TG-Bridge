"""Loss-aware MAX/Telegram message conversions."""
from html import escape
from math import isfinite
from urllib.parse import urlsplit
from telegram import InlineKeyboardButton, InlineKeyboardMarkup

_TAGS = {"STRONG":"b", "EMPHASIZED":"i", "UNDERLINE":"u",
         "STRIKETHROUGH":"s", "MONOSPACED":"code", "CODE":"pre",
         "QUOTE":"blockquote", "HEADING":"b", "SPOILER":"tg-spoiler"}


def safe_url(value):
    if not isinstance(value, str) or any(ord(c) < 32 for c in value):
        return None
    try:
        p = urlsplit(value)
        if p.scheme in ("https", "http") and p.hostname and not p.username and not p.password:
            return value
    except ValueError:
        pass
    return None


def render_max_text(text, raw=None):
    """Render validated UTF-16 spans, preserving text even if spans are invalid."""
    elements = raw.get("elements") if isinstance(raw,dict) else None
    if not isinstance(elements,list) or not text:
        return escape(text)
    bounds = {0:0}
    offset = 0
    for i,c in enumerate(text,1):
        offset += 2 if ord(c)>0xffff else 1
        bounds[offset] = i
    spans=[]
    for e in elements[:256]:
        if not isinstance(e,dict):
            continue
        a=e.get("from",e.get("from_"))
        n=e.get("length")
        if type(a) is not int or type(n) is not int or n<=0 or a not in bounds or a+n not in bounds:
            continue
        kind=e.get("type")
        if kind=="LINK":
            attrs=e.get("attributes")
            url=safe_url(attrs.get("url")) if isinstance(attrs,dict) else None
            if not url:
                continue
            tag="a"
            opening='<a href="'+escape(url,quote=True)+'">'
        elif isinstance(kind,str) and kind in _TAGS:
            tag=_TAGS[kind]
            opening="<"+tag+">"
        else:
            continue
        a,b=bounds[a],bounds[a+n]
        if any(a<d and c<b and (a<c<b<d or c<a<d<b or
             tag in ("pre","code","blockquote") or other in ("pre","code","blockquote") or
             tag==other=="a") for c,d,other,_ in spans):
            continue
        spans.append((a,b,tag,opening))
    result=[]
    active=[]
    for i in range(len(text)+1):
        while active and active[-1][1]==i:
            result.append("</"+active.pop()[2]+">")
        for span in sorted((s for s in spans if s[0]==i),key=lambda s:-s[1]):
            result.append(span[3])
            active.append(span)
        if i<len(text):
            result.append(escape(text[i]))
    rendered="".join(result)
    return rendered if len(rendered)<=3500 else escape(text)


def coordinates(attach):
    def first(*keys):
        return next((attach[k] for k in keys if attach.get(k) is not None),None)
    try:
        lat=float(first("lat","latitude"))
        lon=float(first("lon","lng","longitude"))
        if isfinite(lat) and isfinite(lon) and -90<=lat<=90 and -180<=lon<=180:
            return lat,lon
    except (ValueError,TypeError,OverflowError):
        pass
    return None


def contact_details(attach):
    name=str(attach.get("name") or " ".join(
        str(attach.get(k) or "") for k in ("firstName","lastName")).strip() or
        " ".join(str(attach.get(k) or "") for k in ("first_name","last_name")).strip()
        or "Контакт MAX")
    return name,str(attach.get("phone") or attach.get("phoneNumber") or "")


def poll_answers(attach):
    a=attach.get("answers")
    return [v for v in a if isinstance(v,dict)] if isinstance(a,list) else []


def poll_flags(attach):
    n=attach.get("settings",0)
    return n if type(n) is int and n>=0 else 0


def answer_id(answer):
    return answer.get("answerId",answer.get("answer_id"))


def render_poll(attach,instruction=True):
    state=attach.get("state")
    state=state if isinstance(state,dict) else {}
    counts={}
    results=state.get("result")
    for r in results if isinstance(results,list) else []:
        if isinstance(r,dict):
            k=answer_id(r)
            n=r.get("voteCount",r.get("vote_count"))
            if type(k) is int and type(n) is int and n>=0:
                counts[k]=n
    flags=poll_flags(attach)
    parts=["📊 <b>"+escape(str(attach.get("title") or "Опрос MAX"))+"</b>"]
    for i,a in enumerate(poll_answers(attach),1):
        k=answer_id(a)
        n=counts.get(k) if type(k) is int else None
        parts.append(f"{i}. {escape(str(a.get('text') or '—'))}"+(f" — {n} голос." if n is not None else ""))
    total=state.get("total")
    if type(total) is int and total>=0:
        parts.append(f"Всего голосов: {total}")
    if flags&8:
        parts.append("Опрос закрыт.")
    elif instruction:
        parts.append("Ответь: /vote 1"+(" 3" if flags&2 else "")+" (номер варианта). /poll — результаты.")
    if flags & 1:
        parts.append("Анонимный опрос.")
    if flags & 2:
        parts.append("Можно выбрать несколько вариантов.")
    if flags & 16:
        parts.append("Викторина MAX.")
    parts.append("<i>Голосование в MAX от общего аккаунта.</i>")
    return "\n".join(parts)


def poll_keyboard(attach):
    rows=[]
    if not poll_flags(attach)&(2|8):
        for a in poll_answers(attach)[:10]:
            k=answer_id(a)
            if type(k) is int and 0<=k<2**63:
                rows.append([InlineKeyboardButton(str(a.get("text") or "—")[:64],callback_data=f"mp:v:{k}")])
    rows.append([InlineKeyboardButton("Обновить результаты",callback_data="mp:r")])
    return InlineKeyboardMarkup(rows)


def poll_selection(attach,numbers):
    answers=poll_answers(attach)
    flags=poll_flags(attach)
    if flags&8:
        raise ValueError("Опрос закрыт.")
    if not numbers or len(set(numbers))!=len(numbers) or len(numbers)>1 and not flags&2:
        raise ValueError("Недопустимый набор вариантов.")
    if any(type(n) is not int or not 1<=n<=len(answers) for n in numbers):
        raise ValueError("Номер варианта вне диапазона.")
    ids=[answer_id(answers[n-1]) for n in numbers]
    if any(type(i) is not int for i in ids) or len(set(ids))!=len(ids):
        raise ValueError("MAX не передал корректные ID ответов.")
    return ids


def inline_keyboard_text(attach, interactive=True):
    keyboard=attach.get("keyboard")
    rows=keyboard.get("buttons") if isinstance(keyboard,dict) else None
    if not isinstance(rows,list):
        return "<i>[кнопки MAX: данные недоступны]</i>"
    parts=["<b>Кнопки MAX:</b>"]
    for row in rows[:20]:
        if not isinstance(row,list):
            continue
        for button in row[:10]:
            if not isinstance(button,dict):
                continue
            name=escape(str(button.get("text") or "Кнопка"))
            url=safe_url(button.get("url")) if button.get("type")=="LINK" else None
            if url:
                parts.append('<a href="'+escape(url,quote=True)+'">'+name+"</a>")
            elif interactive and _callback_token(attach,button):
                parts.append(name+" <i>(кнопка ниже)</i>")
            else:
                parts.append(name+" <i>(действие только в MAX)</i>")
    return "\n".join(parts)


def literal_max_elements(text, elements):
    """Convert the bridge's persisted codepoint offsets to PyMax UTF-16.

    Existing outbox rows retain the same JSON schema; conversion happens
    only at the API boundary.
    """
    boundaries=[0]
    for ch in text:
        boundaries.append(boundaries[-1]+(2 if ord(ch)>0xffff else 1))
    result=[]
    supported={"STRONG","EMPHASIZED","STRIKETHROUGH","UNDERLINE","MONOSPACED","LINK"}
    for e in elements or []:
        if not isinstance(e,dict):
            continue
        a,n,kind=e.get("from"),e.get("length"),e.get("type")
        if type(a) is not int or type(n) is not int or not 0<=a<a+n<=len(text) or not isinstance(kind,str) or kind not in supported:
            continue
        value={"type":kind,"from":boundaries[a],"length":boundaries[a+n]-boundaries[a]}
        if kind=="LINK":
            attrs=e.get("attributes")
            url=safe_url(attrs.get("url")) if isinstance(attrs,dict) else None
            if not url:
                continue
            value["attributes"]={"url":url}
        result.append(value)
    return result


async def send_literal_max_message(service, chat_id, text, elements, attachments, reply_to=None):
    """PyMax 2.5.0 has no public explicit-element argument.

    Use the pinned service's own attachment preparation, CID counter and
    attachment-ready recovery; replace only its Markdown parsing step.
    No global monkeypatch and no retry on ambiguous delivery errors.
    """
    from pymax.api.messages.payloads import SendMessagePayload, SendMessagePayloadMessage, ReplyLink
    from pymax.api.binding import bind_api_model
    from pymax.api.response import require_payload_model
    from pymax.exceptions import ApiError
    from pymax.protocol import Opcode
    from pymax.types.domain import Message

    attaches=await service._upload_attachments(attachments)
    message=SendMessagePayloadMessage(text=text,cid=service._next_cid(),
                elements=literal_max_elements(text,elements),attaches=attaches,
                link=ReplyLink(message_id=int(reply_to)) if reply_to else None)
    frame=SendMessagePayload(chat_id=int(chat_id),message=message,notify=True)
    try:
        response=await service.app.invoke(Opcode.MSG_SEND,frame.to_payload())
    except ApiError as exc:
        if exc.error!="attachment.not.ready":
            raise
        await service._process_attachment_error(attaches)
        response=await service.app.invoke(Opcode.MSG_SEND,frame.to_payload())
    return bind_api_model(service.app,require_payload_model(response,Message))


def _keyboard_rows(attach):
    keyboard=attach.get("keyboard")
    rows=keyboard.get("buttons") if isinstance(keyboard,dict) else None
    return rows if isinstance(rows,list) else []


def _callback_token(attach,button):
    import hashlib
    import json
    cid=attach.get("callbackId",attach.get("callback_id"))
    payload=button.get("payload")
    if button.get("type")!="CALLBACK" or not isinstance(cid,str) or not cid or not isinstance(payload,str):
        return None
    material=json.dumps([cid,payload,button.get("text"),button.get("intent")],
                        ensure_ascii=False,separators=(",",":")).encode()
    return hashlib.sha256(material).hexdigest()[:32]


def max_keyboard_markup(attach,interactive=True):
    rows=[]
    for row in _keyboard_rows(attach)[:20]:
        if not isinstance(row,list):
            continue
        buttons=[]
        for button in row[:8]:
            if not isinstance(button,dict):
                continue
            label=str(button.get("text") or "Кнопка")[:64]
            if button.get("type")=="LINK":
                url=safe_url(button.get("url"))
                if url:
                    buttons.append(InlineKeyboardButton(label,url=url))
            elif interactive:
                token=_callback_token(attach,button)
                if token:
                    buttons.append(InlineKeyboardButton(label,callback_data="mk:"+token))
        if buttons:
            rows.append(buttons)
    return InlineKeyboardMarkup(rows) if rows else None


def find_max_callback(attaches, token):
    """Match only buttons still present on the actual fetched MAX message."""
    import hmac
    for attach in attaches:
        if not isinstance(attach,dict) or attach.get("_type")!="INLINE_KEYBOARD":
            continue
        for row in _keyboard_rows(attach):
            if not isinstance(row,list):
                continue
            for b in row:
                if isinstance(b,dict):
                    expected=_callback_token(attach,b)
                    if expected and hmac.compare_digest(expected,token):
                        return attach.get("callbackId",attach.get("callback_id")),b["payload"]
    return None


def sticker_asset(data):
    """Recognize native Telegram sticker formats without trusting extensions.

    Convert bounded Lottie JSON to TGS; an invalid/oversized animation is
    retained as a document. No animation engine or external resource loader.
    """
    import gzip
    import io
    import json
    if data[:6] in (b"GIF87a",b"GIF89a"):
        return data,"sticker.gif","animation"
    if data[:4]==b"\x1a\x45\xdf\xa3":
        return data,"sticker.webm","sticker"
    if data[:4]==b"RIFF" and data[8:12]==b"WEBP":
        return data,"sticker.webp","sticker"
    if data[:2]==b"\x1f\x8b" or data.lstrip().startswith(b"{"):
        compressed=data[:2]==b"\x1f\x8b"
        try:
            if compressed:
                with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
                    raw=stream.read(1_000_001)
            else:
                raw=data
            if len(raw)<=1_000_000:
                obj=json.loads(raw)
                if isinstance(obj,dict) and isinstance(obj.get("layers"),list) and all(
                    k in obj for k in ("v","w","h","fr","ip","op")):
                    tgs=data if compressed else gzip.compress(raw,mtime=0)
                    if len(tgs)<=64*1024:
                        return tgs,"sticker.tgs","sticker"
        except (OSError,ValueError,TypeError,EOFError,RecursionError):
            pass
        return data,("sticker.tgs" if compressed else "sticker.json"),"document"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return data,"sticker.png","document"
    return data,"sticker.bin","document"


def standalone_custom_emoji(text,entities):
    if not text or not entities or len(entities)!=1:
        return None
    e=entities[0]
    cid=getattr(e,"custom_emoji_id",None)
    if getattr(e,"type",None)=="custom_emoji" and getattr(e,"offset",None)==0 and \
       getattr(e,"length",None)==len(text.encode("utf-16-le"))//2 and \
       isinstance(cid,str) and cid.isdecimal() and len(cid)<=32:
        return cid
    return None


def native_poll_spec(attach):
    """Exact options, no truncation or reinterpretation of MAX answer IDs."""
    question=attach.get("title")
    answers=poll_answers(attach)
    flags=poll_flags(attach)
    pid=attach.get("pollId",attach.get("poll_id"))
    if not isinstance(question,str) or not 1<=len(question)<=300 or not question.strip():
        return None
    if type(pid) is not int or flags&16 or not 2<=len(answers)<=12:
        return None
    ids=[answer_id(a) for a in answers]
    texts=[a.get("text") for a in answers]
    if any(type(i) is not int for i in ids) or len(set(ids))!=len(ids):
        return None
    if any(not isinstance(t,str) or not t.strip() or len(t)>100 for t in texts):
        return None
    return {"question":question,"poll_id":pid,"ids":ids,"texts":texts,
            "multiple":bool(flags&2),"anonymous":bool(flags&1),"closed":bool(flags&8)}


def native_poll_refresh_keyboard():
    return InlineKeyboardMarkup([[InlineKeyboardButton("Обновить результаты MAX",callback_data="mp:r")]])


def native_poll_vote_ids(record, fresh, indexes):
    """Resolve the displayed indexes to stored answer IDs, not current order."""
    spec=native_poll_spec(fresh)
    if not spec or spec["closed"] or spec["poll_id"]!=record["max_poll_id"]:
        raise ValueError("Исходный опрос MAX изменён или закрыт.")
    if not indexes or len(set(indexes))!=len(indexes) or (len(indexes)>1 and not spec["multiple"]):
        raise ValueError("Недопустимый набор вариантов.")
    if any(type(i) is not int or not 0<=i<len(record["ids"]) for i in indexes):
        raise ValueError("Некорректный вариант.")
    displayed=dict(zip(record["ids"],record["texts"]))
    live=dict(zip(spec["ids"],spec["texts"]))
    selected=[record["ids"][i] for i in indexes]
    if any(i not in live or live[i]!=displayed[i] for i in selected):
        raise ValueError("Варианты изменились в MAX. Голосуй в оригинале.")
    return selected
