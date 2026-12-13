import asyncio
import logging
import os
from collections import Counter
from dataclasses import fields as _dataclass_fields
from dataclasses import replace as _dataclass_replace
from datetime import datetime
from html import escape
from urllib.parse import urlsplit, urlunsplit
from typing import Any

from app import outbox
from app.config import Settings
from app.delete_sync import delete_copies
from app.message_compat import (render_max_text, render_poll, poll_keyboard, coordinates,
                                contact_details, inline_keyboard_text, max_keyboard_markup,
                                sticker_asset, native_poll_spec, native_poll_refresh_keyboard)
from app.outbox import Outbox
from app.pymax_client import MaxMessage, MaxReactionEvent, MaxReadEvent, PyMaxClient
from app.resolver import SAVED_MESSAGES_TITLE, ContactResolver
from app.tg_sender import (
    NEUTRAL_REACTION,
    READ_RECEIPT_REACTION,
    TelegramSender,
    TopicGone,
    telegram_reaction,
)

log = logging.getLogger(__name__)

PHOTO_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}


def _max_message_to_payload(msg: MaxMessage) -> dict:
    """Like dataclasses.asdict(msg), but shallow.

    asdict() recursively copy.deepcopy()'s every nested value, all the
    way down. msg.raw/attaches/link are already plain dict/list (built by
    _model_dict in pymax_client.py) and about to be json.dumps(...,
    default=str)'d by Outbox.add() anyway, so a deep copy buys nothing —
    it only adds a way to crash before we ever reach json.dumps's
    graceful degradation. That crash is exactly what happened in
    production: pymax occasionally hits an unresolved-schema edge case
    right after startup (see the MockValSer handling in _model_dict) and
    falls back to grabbing a pydantic model's raw internal attributes,
    one of which turned out to be a generator — copy.deepcopy has no
    idea how to copy a generator and raises immediately, taking down the
    whole inbound-event dispatch (not just this one message). A shallow
    copy sidesteps deepcopy entirely, so worst case json.dumps just
    stringifies whatever the odd value was.
    """
    return {f.name: getattr(msg, f.name) for f in _dataclass_fields(msg)}


ATTACHMENT_LABELS = {
    "PHOTO": "📷 <i>[фото — не удалось загрузить]</i>",
    "VIDEO": "🎬 <i>[видео — не удалось загрузить]</i>",
    "FILE": "📎 <i>[файл — не удалось загрузить]</i>",
    "AUDIO": "🎵 <i>[аудио — не удалось загрузить]</i>",
    "STICKER": "🏷 <i>[стикер — не удалось загрузить]</i>",
    "LOCATION": "📍 <i>[геолокация — не удалось загрузить]</i>",
    "CONTACT": "👤 <i>[контакт — не удалось загрузить]</i>",
    "SHARE": "🔗 <i>[ссылка — не удалось загрузить]</i>",
}


def _attachment_failure(attach: dict) -> str:
    atype = attach.get("_type", "")
    if atype == "UNSUPPORTED" and attach.get("audioId") is not None:
        return "🎙 <i>[голосовое сообщение — не удалось загрузить]</i>"
    return ATTACHMENT_LABELS.get(
        atype,
        f"📎 <i>[вложение {escape(atype or 'неизвестного типа')} — не удалось загрузить]</i>",
    )


def _header(sender_label: str, chat_label: str, is_dm: bool,
            is_manual_self: bool = False) -> str:
    if is_manual_self:
        # Typed on your own phone/other MAX client, not through the bridge.
        return "📱 <b>Вы (с телефона)</b>" if is_dm else f"📱 <b>Вы (с телефона)</b> в {chat_label}"
    if is_dm:
        return f"✉ <b>{sender_label}</b>"
    return f"💬 <b>{chat_label}</b> | {sender_label}" if sender_label else f"💬 <b>{chat_label}</b>"


def _message_header(msg, resolver, settings, raw_sender, raw_chat, is_dm):
    name = "" if msg.sender_id is None else escape(str(raw_sender))
    chat = escape(str(raw_chat))
    if getattr(settings, "tg_sender_profile_links", False) is True and name:
        raw = resolver.contacts_raw.get(msg.sender_id) or {}
        link = raw.get("link")
        if isinstance(link, str):
            try:
                url = urlsplit(link)
                if (url.scheme == "https" and url.netloc.lower() in {"max.ru", "web.max.ru"}
                        and url.path.startswith("/u/") and len(url.path) > 3):
                    name = f'<a href="{escape(urlunsplit(url._replace(netloc="web.max.ru")), quote=True)}">{name}</a>'
            except ValueError:
                pass
    if (getattr(settings, "tg_compact_header", False) is True
            and not is_dm and not msg.is_self and name):
        return f"💬 <b>{name}</b>"
    return _header(name, chat, is_dm, msg.is_self)


def _extract_photo_url(attach: dict) -> str | None:
    """Extract the best available URL for a PHOTO attachment."""
    return attach.get("baseUrl") or attach.get("url")


def _is_animated_photo(attach: dict) -> bool:
    # MAX represents GIFs as PHOTO with a still baseUrl and a playable
    # mp4Url. PyMax CamelModel retains these additional wire fields.
    return attach.get("gif") is True or any(
        isinstance(attach.get(k), str) and bool(attach[k])
        for k in ("mp4Url", "mp4_url")
    )


async def _send_animated_photo(attach, client, sender, caption, thread_id, chat_id):
    # Prefer the server-provided animation, never silently send its poster.
    urls = dict.fromkeys(u for u in (attach.get("mp4Url"), attach.get("mp4_url"),
                        attach.get("baseUrl"), attach.get("url"))
                        if isinstance(u, str) and u)
    for url in urls:
        data = await client.download_file(url)
        if not data:
            continue
        if data[:6] in (b"GIF87a", b"GIF89a"):
            filename = "animation.gif"
        elif data[4:8] == b"ftyp":
            filename = "animation.mp4"
        else:
            continue
        # No second send after an ambiguous Telegram response. The caller
        # retains the durable outbox row when delivery is not confirmed.
        return await sender.send_animation(data, caption=caption, filename=filename,
                                           message_thread_id=thread_id, chat_id=chat_id)
    log.warning("MAX animated PHOTO: playable original unavailable; not forwarding still preview")
    return None


def _extract_file_url(attach: dict) -> str | None:
    """Extract download URL for a FILE attachment (url field takes priority)."""
    url = attach.get("url")
    if url and url.startswith("http"):
        return url
    return None


def _guess_media_kind(filename: str) -> str:
    name_lower = filename.lower()
    for ext in PHOTO_EXTENSIONS:
        if name_lower.endswith(ext):
            return "photo"
    for ext in VIDEO_EXTENSIONS:
        if name_lower.endswith(ext):
            return "video"
    return "document"


async def _try_send_media_group(
    attaches: list[dict],
    client: PyMaxClient,
    sender: TelegramSender,
    caption: str,
    thread_id: int | None,
    msg: MaxMessage,
    target_chat_id: str | int | None = None,
):
    """Group compatible MAX attachments into one Telegram album.

    Returns the sent Telegram ``Message`` on success (so callers can track
    it the same way as any other forwarded message, for read-receipt
    mirroring), ``False`` if we had everything downloaded but Telegram
    itself failed to send the album, or ``None`` if grouping wasn't
    attempted at all (fewer than 2 attaches, unsupported mix of types, or
    a download failed) — callers fall back to sending attachments one by
    one in that case.
    """
    if len(attaches) < 2:
        return None

    types = {attach.get("_type") for attach in attaches}
    if types <= {"PHOTO", "VIDEO"}:
        items: list[tuple[str, bytes, str]] = []
        for index, attach in enumerate(attaches):
            if attach.get("_type") == "PHOTO":
                if _is_animated_photo(attach):
                    return None  # animated photos require sendAnimation, not an album photo
                url = _extract_photo_url(attach)
                data = await client.download_file(url) if url else None
                if not data:
                    return None
                if data[:6] in (b"GIF87a", b"GIF89a"):
                    return None  # animation must not become a still album image
                items.append(("photo", data, f"photo-{index + 1}.jpg"))
            else:
                if attach.get("videoType", attach.get("video_type")) == 1:
                    return None  # round videos have a separate Telegram API
                video_id = attach.get("videoId")
                if video_id is None:
                    return None
                url = await client.download_video_url(
                    video_id, chat_id=msg.chat_id, message_id=msg.message_id
                )
                data = await client.download_file(url) if url else None
                if not data:
                    return None
                items.append(("video", data, f"{video_id}.mp4"))
        sent = await sender.send_media_group(
            items, caption=caption, message_thread_id=thread_id, chat_id=target_chat_id
        )
        return sent if sent is not None else False

    if types == {"FILE"}:
        items = []
        for attach in attaches:
            name = attach.get("name") or "file"
            url = _extract_file_url(attach)
            if not url and attach.get("fileId") is not None:
                url = await client.resolve_file_url(
                    msg.chat_id, msg.message_id, attach["fileId"]
                )
            data = await client.download_file(url) if url else None
            if not data:
                return None
            items.append(("document", data, name))
        sent = await sender.send_media_group(
            items, caption=caption, message_thread_id=thread_id, chat_id=target_chat_id
        )
        return sent if sent is not None else False

    return None


async def _resolve_file_download_url(
    attach: dict, client: PyMaxClient, msg: MaxMessage | None,
) -> str | None:
    """FILE attaches sometimes arrive with only a ``fileId`` and no direct
    ``url`` — resolve it via PyMax's native file-URL resolver, same as we
    already do for audio/video."""
    direct = _extract_file_url(attach)
    if direct:
        return direct
    file_id = attach.get("fileId")
    if file_id is None or msg is None or not msg.message_id:
        return None
    return await client.resolve_file_url(msg.chat_id, msg.message_id, file_id)


async def _native_header(sender, sent, header, thread_id, chat_id):
    """Native stickers, contacts, locations and notes cannot carry captions."""
    if sent is not None and header:
        try:
            await sender.send(header, message_thread_id=thread_id, chat_id=chat_id,
                              reply_to_message_id=sent.message_id)
        except Exception:
            log.warning("Native message delivered but its context could not be sent")
    return sent


async def _send_attach(
    attach: dict,
    client: PyMaxClient,
    sender: TelegramSender,
    header_text: str,
    thread_id: int | None = None,
    msg: MaxMessage | None = None,
    chat_id: str | int | None = None,
):
    """Process and send a single attachment. Returns the sent Telegram
    Message (for read-receipt/reaction tracking), or None if unhandled."""
    atype = attach.get("_type", "")
    log.info("Processing attach _type=%s keys=%s", atype, list(attach.keys()))

    if atype == "CONTROL":
        return None
    if atype == "POLL":
        spec=native_poll_spec(attach)
        if spec and msg is not None and msg.message_id and chat_id is not None and thread_id is not None:
            from types import SimpleNamespace
            from telegram.error import BadRequest
            box=client.outbox
            existing=await box.native_poll_record(mc=msg.chat_id,mid=msg.message_id,
                                                  tc=chat_id,thread=thread_id)
            if existing is not None:
                return SimpleNamespace(message_id=existing["tm"])
            try:
                sent=await sender.send_native_max_poll(spec,header_text,
                                   message_thread_id=thread_id,chat_id=chat_id)
            except BadRequest:
                # A definite API rejection is safe to represent as text.
                log.warning("Telegram rejected native poll; using interactive text")
            else:
                if sent is None:
                    return None  # uncertain delivery: let the existing outbox retry
                try:
                    await box.register_native_poll(sent.poll.id,msg.chat_id,msg.message_id,
                                                   chat_id,sent.message_id,thread_id,spec)
                except Exception:
                    # Do not recreate an already sent poll if SQLite fails.
                    log.exception("Native poll delivered but its vote mapping could not be saved")
                    try:
                        await sender.send("Опрос доставлен, но связь голосования с MAX не сохранена. Голосуй в MAX.",
                                          chat_id=chat_id,message_thread_id=thread_id,
                                          reply_to_message_id=sent.message_id)
                    except Exception:
                        log.warning("Could not notify about native poll mapping failure")
                return sent
        return await sender.send(f"{header_text}\n{render_poll(attach)}",
                                 message_thread_id=thread_id, chat_id=chat_id,
                                 reply_markup=poll_keyboard(attach))
    if atype == "INLINE_KEYBOARD":
        return await sender.send(f"{header_text}\n{inline_keyboard_text(attach)}",
                                 message_thread_id=thread_id, chat_id=chat_id,
                                 reply_markup=max_keyboard_markup(attach))

    # MAX's newer client sends voice messages with `_type=UNSUPPORTED` plus an
    # `audioId` + `token` (our ver=11 client doesn't speak its native AUDIO
    # variant). Treat this shape as audio.
    if atype == "UNSUPPORTED" and attach.get("audioId", attach.get("audio_id")) is not None:
        return await _send_attach({**attach, "_type":"AUDIO"}, client, sender,
                                  header_text, thread_id=thread_id, msg=msg, chat_id=chat_id)

    if atype == "PHOTO":
        if _is_animated_photo(attach):
            return await _send_animated_photo(attach, client, sender, header_text, thread_id, chat_id)
        url = _extract_photo_url(attach)
        if not url:
            log.warning("PHOTO attach has no URL: %s", attach)
            return await sender.send(
                f"{header_text}\n{_attachment_failure(attach)}",
                message_thread_id=thread_id, chat_id=chat_id,
            )
        data = await client.download_file(url)
        if data:
            if data[:6] in (b"GIF87a", b"GIF89a"):
                sent = await sender.send_animation(data, caption=header_text, filename="animation.gif",
                                                   message_thread_id=thread_id, chat_id=chat_id)
            else:
                sent = await sender.send_photo(data, caption=header_text, message_thread_id=thread_id, chat_id=chat_id)
            if sent:
                return sent
        return await sender.send(f"{header_text}\n<i>[фото — не удалось загрузить]</i>", message_thread_id=thread_id, chat_id=chat_id)

    if atype == "VIDEO":
        # Resolve the actual playable MP4 (not just a thumbnail) via the
        # dedicated VIDEO_DOWNLOAD_URL opcode when we have enough context.
        video_id = attach.get("videoId") or attach.get("video_id")
        video_url = None
        if video_id is not None and msg is not None and msg.message_id:
            video_url = await client.download_video_url(
                video_id, msg.chat_id, msg.message_id,
            )
        elif video_id is not None:
            log.warning(
                "Cannot resolve VIDEO without chat/message context: videoId=%s",
                video_id,
            )
        if video_url:
            data = await client.download_file(video_url)
            if data:
                sent = None
                if attach.get("videoType", attach.get("video_type")) == 1:
                    sent = await sender.send_video_note(data, message_thread_id=thread_id, chat_id=chat_id)
                    if sent:
                        return await _native_header(sender, sent, header_text, thread_id, chat_id)
                if sent is None:
                    sent = await sender.send_video(data, caption=header_text, filename=f"{video_id}.mp4",
                                                   message_thread_id=thread_id, chat_id=chat_id)
                if sent:
                    return sent

        thumb = attach.get("thumbnail")
        if thumb:
            data = await client.download_file(thumb)
            if data:
                sent = await sender.send_photo(data, caption=f"{header_text}\n<i>[видео — превью, не удалось скачать полностью]</i>",
                                                message_thread_id=thread_id, chat_id=chat_id)
                if sent:
                    return sent
        return await sender.send(f"{header_text}\n<i>[видео — не удалось загрузить]</i>", message_thread_id=thread_id, chat_id=chat_id)

    if atype == "FILE":
        name = attach.get("name", "file")
        size = attach.get("size", 0)
        file_id = attach.get("fileId")
        token_url = await _resolve_file_download_url(attach, client, msg)
        data = await client.download_file(token_url) if token_url else None
        # A direct CDN URL may have expired. Request a new one by ID once.
        if not data and _extract_file_url(attach) and file_id is not None and msg is not None and msg.message_id:
            fresh = await client.resolve_file_url(msg.chat_id, msg.message_id, file_id)
            if fresh and fresh != token_url:
                data = await client.download_file(fresh)
        if data:
            # An explicitly sent file must keep its original document form.
            sent = await sender.send_document(data, caption=header_text, filename=name,
                                              message_thread_id=thread_id, chat_id=chat_id)
            if sent:
                return sent
        log.warning("FILE content unavailable; sending metadata only: fileId=%s name=%r", file_id, name)
        size_str = f" ({_human_size(size)})" if size else ""
        return await sender.send(
            f"{header_text}\n📎 <b>{escape(name)}</b>{size_str}\n"
            "<i>[файл — не удалось загрузить]</i>",
            message_thread_id=thread_id, chat_id=chat_id,
        )

    if atype == "AUDIO":
        url = attach.get("url")
        audio_id = attach.get("audioId", attach.get("audio_id"))
        if not url and audio_id is not None and msg is not None and msg.message_id:
            url = await client.download_audio_url(audio_id, msg.chat_id, msg.message_id,
                                                  token=attach.get("token"))
        if url:
            data = await client.download_file(url)
            if not data and audio_id is not None and msg is not None and msg.message_id and attach.get("token"):
                fresh = await client.download_audio_url(audio_id, msg.chat_id, msg.message_id,
                                                        token=attach.get("token"))
                if fresh and fresh != url:
                    data = await client.download_file(fresh)
            if data:
                # Telegram accepts an Ogg/Opus voice message; recognized
                # non-Ogg containers need a real conversion, not a .ogg suffix.
                original = data
                if data[:4] != b"OggS":
                    from app.pymax_client import _transcode_audio
                    converted = await _transcode_audio(data, ["-vn","-c:a","libopus","-ar","48000",
                                                               "-ac","1","-b:a","32k","-f","ogg"])
                    if converted:
                        data = converted
                sent = await sender.send_voice(data, caption=header_text, message_thread_id=thread_id, chat_id=chat_id)
                if sent:
                    return sent
                sent = await sender.send_document(original, caption=header_text, filename="recording.bin",
                                                  message_thread_id=thread_id, chat_id=chat_id)
                if sent:
                    return sent
        return await sender.send(f"{header_text}\n{_attachment_failure(attach)}", message_thread_id=thread_id, chat_id=chat_id)

    if atype == "STICKER":
        # Prefer the original animation asset over a static thumbnail.
        urls = list(dict.fromkeys(u for u in (attach.get("lottieUrl"), attach.get("lottie_url"),
                                              attach.get("url")) if isinstance(u,str) and u))
        for url in urls:
            data = await client.download_file(url)
            if not data:
                continue
            asset, filename, kind = sticker_asset(data)
            sent = None
            if kind == "animation":
                sent = await sender.send_animation(asset, caption=header_text, filename=filename,
                                                   message_thread_id=thread_id, chat_id=chat_id)
            elif kind == "sticker":
                extra = {} if filename == "sticker.webp" else {"filename":filename}
                sent = await sender.send_sticker(asset, message_thread_id=thread_id, chat_id=chat_id, **extra)
                if sent:
                    return await _native_header(sender, sent, header_text, thread_id, chat_id)
            if sent:
                return sent
            sent = await sender.send_document(asset, caption=header_text, filename=filename,
                                              message_thread_id=thread_id, chat_id=chat_id)
            if sent:
                return sent
        return await sender.send(f"{header_text}\n{_attachment_failure(attach)}",
                                 message_thread_id=thread_id, chat_id=chat_id)

    if atype == "SHARE":
        share_url = attach.get("url", "")
        title = attach.get("title", "")
        desc = attach.get("description", "")
        parts = [header_text]
        if title:
            parts.append(f"🔗 <b>{escape(title)}</b>")
        if share_url:
            parts.append(escape(share_url))
        if desc:
            parts.append(f"<i>{escape(desc[:200])}</i>")
        return await sender.send("\n".join(parts), message_thread_id=thread_id, chat_id=chat_id)

    if atype == "LOCATION":
        pair = coordinates(attach)
        if pair is not None:
            sent = await sender.send_location(*pair, message_thread_id=thread_id, chat_id=chat_id)
            if sent:
                return await _native_header(sender, sent, header_text, thread_id, chat_id)
            return await sender.send(f"{header_text}\n📍 {pair[0]}, {pair[1]}",
                                     message_thread_id=thread_id, chat_id=chat_id)
        return await sender.send(f"{header_text}\n<i>[геолокация: координаты недоступны]</i>",
                                 message_thread_id=thread_id, chat_id=chat_id)

    if atype == "CONTACT":
        name, phone = contact_details(attach)
        if phone:
            sent = await sender.send_contact(phone, name, message_thread_id=thread_id, chat_id=chat_id)
            if sent:
                return await _native_header(sender, sent, header_text, thread_id, chat_id)
        text = f"{header_text}\n👤 {escape(name)}"
        if phone:
            text += f" — {escape(phone)}"
        contact_id = attach.get("contactId", attach.get("contact_id"))
        if type(contact_id) is int:
            text += f" (MAX ID: {contact_id})"
        return await sender.send(text, message_thread_id=thread_id, chat_id=chat_id)

    if atype == "CALL":
        kind = {"AUDIO":"Аудиозвонок", "VIDEO":"Видеозвонок"}.get(attach.get("callType"), "Звонок")
        outcome = {"MISSED":"пропущен","REJECTED":"отклонён","CANCELED":"отменён","HUNGUP":"завершён"}.get(attach.get("hangupType"))
        return await sender.send(f"{header_text}\n📞 {kind}" + (f" — {outcome}" if outcome else ""),
                                 message_thread_id=thread_id, chat_id=chat_id)

    log.info("Unknown attach type %s, sending as info", atype)
    return await sender.send(f"{header_text}\n<i>[вложение: {escape(atype or 'unknown')}]</i>", message_thread_id=thread_id, chat_id=chat_id)


async def _handle_linked_message(
    link: dict,
    link_type: str,
    header_text: str,
    client: PyMaxClient,
    sender: TelegramSender,
    resolver: ContactResolver,
    thread_id: int | None = None,
    msg: MaxMessage | None = None,
    chat_id: str | int | None = None,
):
    """Handle FORWARD or REPLY link inside a message. Returns the last sent
    Telegram Message (for read-receipt/reaction tracking), or None."""
    inner = link.get("message") or link
    fwd_sender_id = inner.get("sender") or link.get("sender")
    fwd_text = inner.get("text", "") or link.get("text", "")
    fwd_attaches = inner.get("attaches") or link.get("attaches") or []

    fwd_sender_label = ""
    if fwd_sender_id:
        fwd_sender_label = escape(await resolver.resolve_user(fwd_sender_id))

    if link_type == "FORWARD":
        prefix = "↩️ <b>Переслано</b>"
        if fwd_sender_label:
            prefix = f"↩️ <b>Переслано от {fwd_sender_label}</b>"
    else:
        prefix = "↩ <b>Ответ</b>"
        if fwd_sender_label:
            prefix = f"↩ <b>Ответ на {fwd_sender_label}</b>"

    full_header = f"{header_text}\n{prefix}"

    fwd_meaningful = [
        a for a in fwd_attaches
        if isinstance(a, dict) and a.get("_type") not in ("CONTROL", None)
    ]
    # A quoted message's video or file belongs to that message, and MAX
    # looks it up by that message's id — asked with the reply's own id it
    # answers not.found. Forwards keep the message that carries them.
    if link_type == "REPLY" and msg is not None and inner.get("id"):
        msg = _dataclass_replace(
            msg, chat_id=link.get("chatId") or msg.chat_id, message_id=str(inner["id"]))

    last_message = None
    if fwd_meaningful:
        group_caption = full_header
        if fwd_text:
            group_caption = f"{full_header}\n{escape(fwd_text)}"
        try:
            grouped = await _try_send_media_group(
                fwd_meaningful, client, sender, group_caption, thread_id, msg, chat_id
            ) if msg else None
        except Exception:
            log.exception("Failed to prepare linked attachment group")
            grouped = None
        if grouped is not None and grouped is not False:
            return grouped
        if grouped is False:
            return await sender.send(
                f"{group_caption}\n<i>[группа вложений — не удалось загрузить]</i>",
                message_thread_id=thread_id, chat_id=chat_id,
            )

        text_sent = False
        for i, attach in enumerate(fwd_meaningful):
            if i == 0 and fwd_text:
                cap = f"{full_header}\n{escape(fwd_text)}"
                text_sent = True
            else:
                cap = full_header
            try:
                if attach.get("_type") == "POLL":
                    result = await sender.send(f"{cap}\n{render_poll(attach, instruction=False)}",
                                               message_thread_id=thread_id, chat_id=chat_id)
                elif attach.get("_type") == "INLINE_KEYBOARD":
                    result = await sender.send(f"{cap}\n{inline_keyboard_text(attach,interactive=False)}",
                                               message_thread_id=thread_id, chat_id=chat_id,
                                               reply_markup=max_keyboard_markup(attach,interactive=False))
                else:
                    result = await _send_attach(attach, client, sender, cap, thread_id=thread_id, msg=msg, chat_id=chat_id)
                if result is not None:
                    last_message = result
            except Exception:
                log.exception(
                    "Failed to forward linked attach _type=%s",
                    attach.get("_type"),
                )
                await sender.send(
                    f"{cap}\n{_attachment_failure(attach)}",
                    message_thread_id=thread_id, chat_id=chat_id,
                )

        if fwd_text and not text_sent:
            last_message = await sender.send(f"{full_header}\n{escape(fwd_text)}", message_thread_id=thread_id, chat_id=chat_id)
    elif fwd_text:
        last_message = await sender.send(f"{full_header}\n{escape(fwd_text)}", message_thread_id=thread_id, chat_id=chat_id)
    else:
        last_message = await sender.send(f"{full_header}\n<i>[без содержимого]</i>", message_thread_id=thread_id, chat_id=chat_id)

    return last_message


def _reactions_of_others(counters, your_reaction) -> list[tuple[str, int]]:
    """``(emoji, count)`` from MAX's counters without our own reaction,
    most given first."""
    result = []
    for counter in counters or []:
        reaction = counter.get("reaction")
        count = int(counter.get("count") or 0)
        if reaction and reaction == your_reaction:
            count -= 1
        if reaction and count > 0:
            result.append((reaction, count))
    result.sort(key=lambda item: -item[1])
    return result


def _meaningful_attaches(attaches) -> list[dict]:
    """Attachments that carry content, as opposed to MAX's service ones."""
    return [
        a for a in attaches or []
        if isinstance(a, dict) and a.get("_type") not in ("CONTROL", "WIDGET", None)
    ]


def _human_size(n: int) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if n < 1024:
            return f"{n:.0f} {unit}" if unit == "Б" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} ТБ"


async def _topic_title_for_message(msg: MaxMessage, resolver: ContactResolver,
                                    raw_sender: str, is_dm: bool) -> tuple[str, bool]:
    """Decide the forum-topic title for a Max chat, and whether it's now a
    *confirmed* real title that should force-overwrite a previously wrong one.

    This is what fixes topics being created with the name of whoever added
    the bridge's account to a group, instead of the group's own name: a
    chat that isn't in the startup snapshot yet used to fall back straight
    to the sender's name. Now, for anything that isn't a DM, we first try a
    live MAX lookup (``resolver.resolve_chat``) for the real chat title
    before ever considering the sender as a fallback.
    """
    if is_dm and resolver.is_saved_messages(msg.chat_id):
        # A chat with yourself: the sender's name is your own, which says
        # nothing about what the topic is.
        return SAVED_MESSAGES_TITLE, True

    if is_dm:
        return raw_sender, False

    raw_chat = resolver.chat_name(msg.chat_id)
    chat_title_known = raw_chat != str(msg.chat_id) and not raw_chat.startswith("DM:")
    if chat_title_known:
        return raw_chat, True

    # Not in the snapshot (brand-new group/channel) — ask MAX directly.
    fetched = await resolver.resolve_chat(msg.chat_id)
    fetched_known = fetched != str(msg.chat_id) and not fetched.startswith("DM:")
    if fetched_known:
        return fetched, True

    # Genuinely unresolvable (fetch failed) — fall back to the numeric chat
    # ID rather than the sender's name, since that was the actual bug: a
    # topic named after the adder is worse than one named by chat ID (the
    # latter self-heals via force_rename on the next message once MAX
    # answers the lookup, since resolver caches failures but a later
    # snapshot/refresh will still populate the real title).
    return str(msg.chat_id), False



async def _control_event_line(msg, resolver) -> str | None:
    """Render MAX's service events — someone added, removed, left, the
    chat renamed — instead of calling them "нетекстовое сообщение".

    They arrive as a CONTROL attachment: ``{"_type": "CONTROL", "event":
    "add", "userIds": [...], "title": ...}``. The event names come from
    live traffic, so an unfamiliar one is shown as itself rather than
    swallowed — that's how the next one gets recognised.
    """
    control = next(
        (a for a in (msg.attaches or [])
         if isinstance(a, dict) and a.get("_type") == "CONTROL"),
        None,
    )
    if control is None:
        return None

    event = str(control.get("event") or "").lower()
    title = control.get("title")

    names = []
    for user_id in (control.get("userIds") or control.get("userids") or []):
        try:
            names.append(await resolver.resolve_user(user_id))
        except Exception:                              # noqa: BLE001
            names.append(str(user_id))
    who = ", ".join(escape(str(name)) for name in names)

    if event == "add":
        return f"➕ добавил(а) в чат: {who}" if who else "➕ добавил(а) участника"
    if event in ("remove", "kick"):
        return f"➖ убрал(а) из чата: {who}" if who else "➖ убрал(а) участника"
    if event == "leave":
        return "🚪 вышел(а) из чата"
    if event == "new":
        return (f"🆕 создал(а) чат «{escape(str(title))}»" if title
                else "🆕 создал(а) чат")
    if event in ("title", "rename"):
        return (f"✏️ переименовал(а) чат: «{escape(str(title))}»" if title
                else "✏️ переименовал(а) чат")
    if event == "pin":
        return "📌 закрепил(а) сообщение"
    return f"ℹ️ служебное событие MAX: {escape(event or '?')}"


def create_pymax_client(settings: Settings, sender: TelegramSender) -> PyMaxClient:
    client = PyMaxClient(settings)
    return configure_pymax_client(client, sender)


def configure_pymax_client(client: PyMaxClient, sender: TelegramSender):
    resolver = ContactResolver(client=client)
    # Expose for tg_handler commands like /profile.
    client.resolver = resolver

    # Shared by both directions (see app/outbox.py); tg_handler.py reaches
    # it via max_client.outbox the same way it already reaches .resolver.
    _settings = getattr(client, "settings", None)
    state_dir = getattr(_settings, "state_dir", None) or "state"
    client.outbox = Outbox(os.path.join(state_dir, "outbox.db"))

    # How many recent messages a freshly bound topic pulls in (0 = off).
    # Read off the client so tg_handler's /bind and /add don't need the
    # whole Settings object plumbed through build_tg_app.
    client.backfill_limit = (
        getattr(_settings, "backfill_limit", 0)
        if getattr(_settings, "backfill_enabled", False) else 0
    )

    # Someone new writing in a dialog goes into the account's MAX contacts
    # (MAX_AUTO_ADD_CONTACTS, on by default). Off without settings.
    auto_add_contacts = bool(getattr(_settings, "auto_add_contacts", False))
    # Senders already tried this run: a refusal (a service account, say)
    # is not asked again for every message they send.
    _contact_attempted: set[int] = set()

    _first_connect = True
    # Reconnect ("восстановлено") should only ever follow a disconnect
    # notice the user actually saw — otherwise pymax's internal
    # reconnects (or a throttled/suppressed disconnect) make "✅
    # восстановлено" show up with no matching "⚠️ потеряно" before it.
    _last_disconnect_notif_time: datetime | None = None
    _disconnect_notice_pending = False
    # The most recent Telegram message in each Max chat's topic:
    # max_chat_id -> (tg_chat_id, tg_message_id). Used to mirror MAX "read"
    # events as a reaction on that message (see @client.on_read below) —
    # same idea as the delivery reaction already put on Telegram→MAX
    # replies once MAX confirms delivery. Lives on the client rather than
    # in this closure because the reply side (app/tg_handler.py) records
    # into it too, and because it is restored from the outbox at startup.

    def _can_notify_disconnect() -> bool:
        if _last_disconnect_notif_time is None:
            return True
        elapsed = (datetime.now() - _last_disconnect_notif_time).total_seconds()
        return elapsed >= 3600  # не чаще раза в час

    @client.on_ready
    async def handle_ready(snapshot: dict):
        nonlocal _first_connect, _disconnect_notice_pending
        participant_ids = resolver.load_snapshot(snapshot)

        if participant_ids:
            log.info("Batch-resolving %d participants...", len(participant_ids))
            await resolver.resolve_users_batch(participant_ids)
            log.info("Resolved users: %s", resolver.users)

            log.info("Known chats: %s", resolver.chats)
            log.info("Known users: %s", resolver.users)

        await _store_chats_and_contacts(snapshot)

        # Status notifications go out to every Telegram group the bridge is
        # currently routing to (not just the default one) — otherwise
        # someone only watching a non-default group would never see them.
        if not _first_connect:
            if _disconnect_notice_pending:
                await sender.broadcast("✅ <b>Max:</b> соединение восстановлено")
                _disconnect_notice_pending = False
        else:
            chat_count = len(resolver.chats)
            await sender.broadcast(f"✅ <b>Max:</b> подключён | чатов: {chat_count}")
        _first_connect = False

        await _restore_read_state()

        if getattr(_settings, "catchup_enabled", False):
            asyncio.create_task(_catch_up_missed())

    async def _store_chats_and_contacts(snapshot: dict) -> None:
        """Keep the account's MAX chats and contacts in the database.

        Every login asks MAX for both in full (app/pymax_auth.py), so this
        is the whole list rather than what changed since the last login.
        An empty contact list is read as "MAX sent none" — the stored one
        stays — since telling it from "the account has none" isn't
        possible.
        """
        box = getattr(client, "outbox", None)
        if box is None:
            return
        chats = snapshot.get("chats") or []
        contacts = [c for c in snapshot.get("contacts") or []
                    if isinstance(c, dict) and c.get("id") is not None]
        try:
            await box.save_max_chats(chats, complete=bool(snapshot.get("chats_complete")))
            if contacts:
                await box.replace_max_contacts([
                    (c["id"], resolver._extract_name_from_contact(c) or None, c)
                    for c in contacts
                ])
            client.contact_ids = await box.max_contact_ids() or None
            db_chats, db_contacts = await box.max_list_counts()
        except Exception:
            log.exception("Could not store the MAX chat and contact lists")
            return
        statuses = Counter(str(c.get("status") or "-") for c in contacts)
        log.info("MAX lists at login: chats %d from MAX, %d in DB; contacts %d from "
                 "MAX (statuses: %s), %d in DB, %d of them current",
                 len(chats), db_chats, len(contacts), dict(statuses),
                 db_contacts, len(client.contact_ids or ()))

    def _maybe_add_contact(msg: MaxMessage, is_dm: bool, new_topic: bool) -> None:
        """Someone not in the MAX contacts writing in a dialog: add them.

        Only the sender is certain to be that person — a dialog's id is
        not their user id — so a message of our own adds no one. With the
        contact list known (client.contact_ids) anyone missing from it is
        added; without it, only someone whose dialog is new to the bridge,
        the one sign of "new" left.
        """
        if getattr(client, "contacts_restricted", False):
            return   # MAX refused this profile adding contacts (see add_contact)
        if not (auto_add_contacts and is_dm and not msg.is_self
                and msg.sender_id is not None
                and not resolver.is_saved_messages(msg.chat_id)):
            return
        try:
            sender_id = int(msg.sender_id)
        except (TypeError, ValueError):
            return
        known = getattr(client, "contact_ids", None)
        if known is None:
            if not new_topic:
                return
        elif sender_id in known:
            return
        if sender_id in _contact_attempted:
            return
        _contact_attempted.add(sender_id)
        asyncio.create_task(client.add_contact(sender_id))

    async def _restore_read_state() -> None:
        """Bring back what the read markers need across a restart.

        Both halves used to live only in memory, and both are consulted
        long after the message they point at: the id a reply marks the MAX
        chat read up to, and the Telegram message a MAX read marker ticks
        with a reaction. After a restart a reply marked nothing and an
        arriving
        read marker had nothing to tick — the two symptoms this restores.

        Never overwrites what this run already knows: a live message that
        arrived before this ran is newer than anything in the database.
        """
        try:
            seen_ids = await client.outbox.seen_message_ids()
            anchors = await client.outbox.last_tg_messages()
        except Exception:
            log.exception("Could not restore the read-marker state from the outbox")
            return
        for chat_id, message_id in seen_ids.items():
            client.last_message_ids.setdefault(_as_chat_key(chat_id), message_id)
        for chat_id, anchor in anchors.items():
            client.last_tg_message.setdefault(_as_chat_key(chat_id), anchor)
        log.info(
            "Restored read state: %d chats with a known MAX message id, "
            "%d with a Telegram message to mark",
            len(seen_ids), len(anchors),
        )

    async def _catch_up_missed() -> None:
        """Forward what MAX received while the bridge was down.

        Only chats that already have a topic are considered — a chat with
        no topic was never bridged, and pulling its history in on the
        first connect would open a topic full of old messages nobody
        asked for. The per-chat mark comes from the outbox database, so
        it survives restarts; chats with no mark are skipped for the same
        reason.
        """
        limit = getattr(_settings, "catchup_limit", 0) or 0
        if limit <= 0:
            return
        try:
            marks = await client.outbox.seen_marks()
        except Exception:
            log.exception("Catch-up: cannot read the seen marks")
            return
        if not marks:
            # Nothing forwarded on this version yet. Start the count from
            # where each chat stands now instead of skipping chats until
            # their first message arrives — otherwise a quiet chat stays
            # uncovered for as long as it stays quiet.
            await _seed_seen_marks()
            return
        total = 0
        for chat_id, mark in marks.items():
            key = _as_chat_key(chat_id)
            if sender.topic_store.get_topic(key) is None:
                continue
            try:
                total += await _ingest_history(key, limit, since=mark,
                                               what="подхват пропущенного")
            except Exception:
                log.exception("Catch-up failed for MAX chat %s", chat_id)
        if total:
            log.info("Catch-up: forwarded %d missed messages", total)

    async def _seed_seen_marks() -> None:
        """Mark every bound chat as forwarded up to its last message.

        Only ever runs with the table empty, and takes the time from MAX's
        own snapshot (``lastMessage.time``) rather than the clock here:
        message times come from MAX's server, so a container whose clock
        runs fast would otherwise skip messages as "older than the mark".
        ``lastEventTime`` is no good for this — it also moves on reads and
        joins, so it can jump past a message that was never forwarded.
        """
        seeded = 0
        for chat_id, chat in (resolver.chats_raw or {}).items():
            if sender.topic_store.get_topic(chat_id) is None:
                continue
            last = (chat or {}).get("lastMessage") or {}
            stamp = last.get("time") if isinstance(last, dict) else None
            if stamp is None:
                continue
            await client.outbox.mark_seen(chat_id, stamp, last.get("id"))
            seeded += 1
        log.info("Catch-up: starting from now — %d chat(s) marked; messages "
                 "that arrived before this are only in MAX", seeded)

    @client.on_qr
    async def handle_qr(qr_url: str, png_bytes: bytes):
        # Only the default chat gets the QR image (unlike the
        # connect/disconnect/crash notices below, which go to every
        # routed group) — logging into MAX is a one-off admin action,
        # no need to spam every group with a login QR.
        await sender.send_photo(
            png_bytes,
            caption=(
                "🔑 <b>Max:</b> требуется авторизация — отсканируйте QR-код в MAX\n"
                f"Ссылка: {escape(qr_url)}"
            ),
            filename="max_login_qr.png",
        )

    @client.on_disconnect
    async def handle_disconnect():
        nonlocal _last_disconnect_notif_time, _disconnect_notice_pending
        if not _can_notify_disconnect():
            log.info("Disconnect notification suppressed (throttle)")
            return
        _last_disconnect_notif_time = datetime.now()
        _disconnect_notice_pending = True
        await sender.broadcast("⚠️ <b>Max:</b> соединение потеряно, переподключение...")

    @client.on_read
    async def handle_read(event: MaxReadEvent):
        """Mirror a MAX read-marker move as a reaction on the last
        message we forwarded into that chat's topic. Ignored when it's our
        own read marker moving (e.g. you read the chat on your phone) —
        only the *other* side reading is interesting to see in Telegram.

        Every step says what it did in the log: until this was here, a
        read marker that never arrived, one skipped as ours, one with no
        message to pin the reaction to and one Telegram refused all looked
        the same from outside — nothing in the log at all.
        """
        log.info(
            "MAX read event: chat=%s user=%s mark=%s set_as_unread=%s my_id=%s",
            event.chat_id, event.user_id, event.mark,
            event.set_as_unread, client.my_id,
        )
        if event.set_as_unread:
            log.info("MAX read event: chat=%s marked UNREAD — no reaction",
                     event.chat_id)
            return
        # Compared as strings: MAX ids travel as ints in some payloads and
        # as strings in others, and a type mismatch here fails open — the
        # reaction would then be posted for your *own* read marker moving,
        # which reads in Telegram as "they read it" when nobody has.
        if client.my_id is not None and str(event.user_id) == str(client.my_id):
            log.info("MAX read event: chat=%s is our own read marker — no reaction",
                     event.chat_id)
            return
        last = client.last_tg_message.get(event.chat_id)
        if last is None:
            log.info(
                "MAX read event: chat=%s has no forwarded Telegram message to "
                "mark (known: %s) — no reaction",
                event.chat_id, sorted(map(str, client.last_tg_message)) or "нет",
            )
            return
        tg_chat_id, tg_message_id = last
        ok = await sender.set_reaction(tg_chat_id, tg_message_id,
                                       READ_RECEIPT_REACTION)
        log.info("MAX read event: chat=%s → %s on Telegram message %s in %s: %s",
                 event.chat_id, READ_RECEIPT_REACTION, tg_message_id, tg_chat_id,
                 "поставлена" if ok else "НЕ поставлена")

    @client.on_reaction
    async def handle_reaction(event: MaxReactionEvent):
        """Mirror reactions on a MAX message onto its Telegram copy.

        The bot's reaction on the paired Telegram message (message_map)
        shows the most given one, including the shared MAX account's
        reaction; when none are left it is taken off. Telegram lets a bot hold a single
        reaction from its own fixed set, so one outside it shows as the
        neutral 💊. A message with no Telegram copy, or a reaction Telegram
        refuses, still gets the status line.
        """
        thread_id = sender.topic_store.get_topic(event.chat_id)
        if thread_id is None:
            return  # no topic yet — nothing sent to this chat so far
        tg_chat_id = sender.resolve_chat_id(event.chat_id)
        # One account is shared by the MAX app and the bridge. There is no
        # reliable origin marker on the event; show its actual aggregate,
        # including the account owner. Telegram never sends a bot its own
        # reaction updates, so this does not create a forwarding loop.
        others = _reactions_of_others(event.counters, None)
        if not others and event.your_reaction:
            others = [(event.your_reaction, 1)]

        tg_message_id = await client.tg_reply_target(
            event.chat_id, event.message_id, tg_chat_id)
        if tg_message_id is not None:
            if not others:
                await sender.clear_reaction(tg_chat_id, tg_message_id)
                return
            emoji = telegram_reaction(others[0][0]) or NEUTRAL_REACTION
            if await sender.set_reaction(tg_chat_id, tg_message_id, emoji):
                return
        if not others:
            return

        parts = " ".join(f"{reaction}×{count}" for reaction, count in others)
        try:
            await sender.send(f"<i>Реакция на сообщение: {parts}</i>",
                              message_thread_id=thread_id, chat_id=tg_chat_id,
                              **({"reply_to_message_id": tg_message_id}
                                 if tg_message_id is not None else {}))
        except TopicGone:
            # Not worth a new topic on its own — the next message from this
            # chat recreates it (see _deliver_max_message).
            log.warning("Reaction for MAX chat %s not posted: its topic %s is gone",
                        event.chat_id, thread_id)

    @client.on_edit
    async def handle_edit(msg: MaxMessage):
        """A message edited in MAX is edited in its topic too.

        The bot rewrites its own copy, marked «✏️ изменено в MAX». A message
        the bridge itself sent from Telegram is skipped: its Telegram side
        is the user's own message, which a bot may not edit — and the edit
        came from there in the first place. If Telegram won't take the
        edit, the new text goes in as a reply under the old one.
        """
        if await _sent_by_bridge(msg):
            return
        tg_chat_id = sender.resolve_chat_id(msg.chat_id)
        tg_id = await client.tg_reply_target(msg.chat_id, msg.message_id, tg_chat_id)
        if tg_id is None:
            log.info("MAX edit of message %s in chat %s: no Telegram copy on file",
                     msg.message_id, msg.chat_id)
            return
        raw_sender = await resolver.resolve_user(msg.sender_id) if msg.sender_id is not None else ""
        header = _message_header(msg, resolver, _settings, raw_sender,
                                 resolver.chat_name(msg.chat_id), resolver.is_dm(msg.chat_id))
        body = f"\n{render_max_text(msg.text, msg.raw)}" if msg.text else ""
        polls = [a for a in msg.attaches or [] if isinstance(a,dict) and a.get("_type")=="POLL"]
        if len(polls)==1:
            native=await client.outbox.native_poll_record(tc=tg_chat_id,tm=tg_id)
            if isinstance(native,dict):
                # Telegram cannot edit a native poll's options or tally.
                # Close voting if MAX closes it; otherwise refresh on demand.
                if polls[0].get("settings",0)&8:
                    try:
                        await sender.bot.stop_poll(chat_id=tg_chat_id,message_id=tg_id,
                                                   reply_markup=native_poll_refresh_keyboard())
                    except Exception:
                        log.warning("Could not close the native Telegram poll")
                return
            try:
                await sender.bot.edit_message_text(chat_id=tg_chat_id,message_id=tg_id,
                    text=f"{header}{body}\n{render_poll(polls[0])}",parse_mode="HTML",
                    reply_markup=poll_keyboard(polls[0]))
            except Exception:
                log.warning("MAX poll update could not be applied to Telegram")
            return
        log.info("MAX edit of message %s in chat %s → Telegram message %s",
                 msg.message_id, msg.chat_id, tg_id)
        if await sender.edit_text_or_caption(
                tg_chat_id, tg_id, f"{header}{body}\n<i>✏️ изменено в MAX</i>"):
            return
        thread_id = sender.topic_store.get_topic(msg.chat_id)
        try:
            await sender.send(f"<i>✏️ изменено в MAX:</i>{body or ' (без текста)'}",
                              message_thread_id=thread_id, chat_id=tg_chat_id,
                              reply_to_message_id=tg_id)
        except TopicGone:
            log.warning("Edit for MAX chat %s not posted: its topic is gone", msg.chat_id)

    @client.on_delete
    async def handle_delete(chat_id: Any, message_ids: list[str]):
        """Mirror explicit MAX deletions when enabled; otherwise notify."""
        sync = getattr(_settings, "sync_delete_max_to_tg", False) is True
        if sync and len(set(message_ids)) > 100:
            log.warning("MAX bulk deletion exceeds automatic safety limit; retaining copies")
            sync = False
        thread_id = sender.topic_store.get_topic(chat_id)
        if thread_id is None:
            return
        tg_chat_id = sender.resolve_chat_id(chat_id)
        for message_id in message_ids:
            if client.is_own_deletion(chat_id, message_id):
                continue
            if sync:
                # A changed or missing binding must never delete in another group.
                bound = sender.topic_store.chat_for_topic(int(tg_chat_id), thread_id)
                if bound is None or str(bound) != str(chat_id):
                    log.warning("MAX deletion skipped: Telegram topic binding changed")
                    continue
                copies = await client.outbox.tg_messages_for(chat_id,message_id,tg_chat_id)
                if copies:
                    failed = await delete_copies(sender.bot, tg_chat_id, copies)
                    if not failed:
                        # Keep mappings on partial failure; successful repeats are
                        # idempotent and explicit not-found responses are accepted.
                        await client.outbox.forget_message(chat_id,message_id)
                        continue
                    await sender.send("<i>🗑 Удалено в MAX; Telegram не удалил все копии.</i>",
                                      message_thread_id=thread_id,chat_id=tg_chat_id)
                    continue
            tg_id = await client.tg_reply_target(chat_id, message_id, tg_chat_id)
            if tg_id is None:
                continue
            log.info("MAX deletion of message %s in chat %s → marked on Telegram message %s",
                     message_id, chat_id, tg_id)
            try:
                await sender.send("<i>🗑 удалено в MAX</i>", message_thread_id=thread_id,
                                  chat_id=tg_chat_id, reply_to_message_id=tg_id)
            except TopicGone:
                log.warning("Deletion for MAX chat %s not posted: its topic is gone", chat_id)

    def _as_chat_key(chat_id: Any) -> Any:
        """MAX chat ids come back from the database as text; everywhere
        else they are ints. Keep one shape, so a restored entry matches the
        key a live event looks up."""
        try:
            return int(chat_id)
        except (TypeError, ValueError):
            return chat_id

    async def _ingest_max_message(msg: MaxMessage) -> None:
        """Persist a MAX message, then deliver it to Telegram.

        The one path in: a live event, a message pulled in when a topic is
        created, and one picked up after downtime all go through here, so
        each is queued before any delivery is attempted and survives a
        Telegram outage the same way.
        """
        item_id = await client.outbox.add(outbox.MAX_TO_TG, _max_message_to_payload(msg))
        # Claim the item before the background retry sweep can see it as
        # pending (see Outbox.try_start) — held until the row is
        # finalized, so the sweep can't start a duplicate delivery while
        # this one is still in progress.
        client.outbox.try_start(item_id)
        try:
            try:
                await _deliver_max_message(msg)
            except Exception as exc:
                log.exception(
                    "Failed to forward MAX message chat=%s id=%s to Telegram; "
                    "kept in outbox (id=%s) for retry",
                    msg.chat_id, msg.message_id, item_id,
                )
                await client.outbox.mark_failed(item_id, str(exc))
                return
            await client.outbox.remove(item_id)
        finally:
            client.outbox.finish(item_id)
            # Marked even when delivery failed: the message is in the
            # outbox, so the retry loop owns it from here — a catch-up
            # must not queue it a second time.
            await client.outbox.mark_seen(msg.chat_id, msg.timestamp, msg.message_id)
            # What a reply from Telegram marks this chat read up to. The
            # live path records it in app/pymax_client.py as events arrive;
            # a message pulled from history never passed through there.
            if msg.message_id:
                client.last_message_ids[msg.chat_id] = msg.message_id

    @client.on_message
    async def handle_message(msg: MaxMessage):
        # An echo of a message the bridge itself just sent — drop it, or it
        # would loop back into Telegram. Not an outbox-worthy event: it was
        # never meant to be forwarded, so there's nothing to persist/retry.
        if client.is_bridge_echo(msg):
            return

        await _ingest_max_message(msg)

    async def _ingest_history(chat_id: Any, limit: int, *,
                              since: int | None = None, before: int | None = None,
                              what: str = "догрузка") -> int:
        """Pull recent MAX messages into Telegram, oldest first.

        ``since`` keeps a catch-up to what arrived after the last forwarded
        message; without it (a freshly bound topic) the last ``limit``
        messages are taken as they are. ``before`` stops short of a message
        the caller is about to deliver itself (a recreated topic, see
        _deliver_max_message), so it doesn't arrive twice.
        """
        messages = await client.fetch_recent_messages(chat_id, limit)
        if since is not None:
            messages = [m for m in messages if (m.timestamp or 0) > since]
        if before is not None:
            messages = [m for m in messages if (m.timestamp or 0) < before]
        if not messages:
            return 0
        log.info("%s: %d messages from MAX chat %s", what, len(messages), chat_id)
        forwarded = 0
        for msg in messages:
            # A message the bridge itself relayed into MAX comes back in
            # history like any other; forwarding it would put a Telegram
            # message back into its own topic. The seen mark still moves
            # past it — the messages arrive oldest first, so nothing
            # unforwarded is jumped over, and the next catch-up starts
            # after it instead of fetching it again.
            if await _sent_by_bridge(msg):
                log.info("%s: skipped the bridge's own message id=%s in MAX chat %s",
                         what, msg.message_id, chat_id)
                await client.outbox.mark_seen(msg.chat_id, msg.timestamp, msg.message_id)
                continue
            await _ingest_max_message(msg)
            forwarded += 1
        return forwarded

    async def _sent_by_bridge(msg: MaxMessage) -> bool:
        """True if the bridge sent this MAX message itself.

        ``is_bridge_echo`` only knows the live echo of a send made by this
        process; the outbox table also covers a history copy and survives
        a restart.
        """
        if client.is_bridge_echo(msg):
            return True
        if not msg.message_id:
            return False
        try:
            return await client.outbox.was_sent_by_bridge(msg.chat_id, msg.message_id)
        except Exception:
            log.exception("Could not check whether MAX message %s in chat %s "
                          "was sent by the bridge", msg.message_id, msg.chat_id)
            return False

    client.backfill_chat = _ingest_history

    async def _deliver_max_message(msg: MaxMessage):
        """Deliver one MAX message, replacing its topic if it was deleted.

        A topic deleted by hand in Telegram stays on file here, and every
        message for that chat used to be dropped against it without a word
        (see TopicGone). Now the first one to hit it gets a new topic — same
        group, same title — with the profile card and the chat's recent
        history pulled in before it, then is delivered there itself. If the
        new topic fails as well, the error propagates and the outbox keeps
        the message for a later attempt.
        """
        dead_thread = sender.topic_store.get_topic(msg.chat_id)
        try:
            await _deliver_max_message_once(msg)
            return
        except TopicGone:
            if dead_thread is None:
                raise   # General can't be deleted; nothing of ours to replace
        log.warning("Topic %s for MAX chat %s is gone from Telegram; recreating it",
                    dead_thread, msg.chat_id)
        new_thread, created = await sender.recreate_topic(msg.chat_id, dead_thread)
        if new_thread is None:
            raise TopicGone(f"could not recreate the deleted topic for MAX chat {msg.chat_id}")
        # A read receipt must not go looking for a message in the dead topic.
        client.last_tg_message.pop(msg.chat_id, None)
        if created:
            await _fill_recreated_topic(msg, new_thread)
        await _deliver_max_message_once(msg)

    async def _fill_recreated_topic(msg: MaxMessage, thread_id: int) -> None:
        """Profile card and recent history for a topic that replaced a
        deleted one — what a fresh topic gets, so the conversation doesn't
        restart from a single message. History stops short of ``msg``,
        which the caller delivers right after."""
        from app.tg_handler import post_topic_intro

        target_chat_id = sender.resolve_chat_id(msg.chat_id)
        try:
            await post_topic_intro(sender.bot, target_chat_id, client, msg.chat_id, thread_id)
        except Exception:
            log.exception("Could not post the profile card into recreated topic %s", thread_id)
        limit = getattr(_settings, "backfill_limit", 0) or 20
        try:
            await _ingest_history(msg.chat_id, limit, before=msg.timestamp,
                                  what="восстановление топика")
        except Exception:
            # The message itself still goes out; only the context is missing.
            log.exception("Could not pull history into recreated topic %s", thread_id)

    async def _deliver_max_message_once(msg: MaxMessage):
        log.info(
            "New message: chat=%s sender=%s is_self=%s text=%r attaches=%d",
            msg.chat_id,
            msg.sender_id,
            msg.is_self,
            (msg.text[:80] + "…") if len(msg.text) > 80 else msg.text,
            len(msg.attaches),
        )

        # A message YOU typed manually on your own phone/other MAX client is
        # also is_self=True but is NOT a bridge echo — that one gets
        # forwarded, so your own outgoing messages stay visible in the
        # Telegram topic too.
        is_manual_self = msg.is_self

        raw_sender = await resolver.resolve_user(msg.sender_id) if msg.sender_id is not None else ""
        is_dm = resolver.is_dm(msg.chat_id)

        # One forum topic per Max chat, in whichever Telegram group that chat
        # is routed to (see TelegramSender.resolve_chat_id: an existing
        # binding, then MAX_CHAT_ROUTES, then the default group).
        topic_title, force_rename = await _topic_title_for_message(
            msg, resolver, raw_sender, is_dm,
        )
        raw_chat = resolver.chat_name(msg.chat_id)

        existing_thread = sender.topic_store.get_topic(msg.chat_id)
        thread_id = await sender.ensure_topic(msg.chat_id, topic_title, force_rename=force_rename)
        target_chat_id = sender.resolve_chat_id(msg.chat_id)

        # First time we touch this chat → publish a pinned profile card so the
        # topic starts with context (avatar, name, etc.).
        new_topic = existing_thread is None and thread_id is not None
        if new_topic and sender.topic_store.claim_initial_intro(msg.chat_id, target_chat_id, thread_id):
            from app.tg_handler import post_topic_intro
            asyncio.create_task(post_topic_intro(
                sender.bot, target_chat_id, client, msg.chat_id, thread_id,
            ))
        _maybe_add_contact(msg, is_dm, new_topic)

        header_text = _message_header(msg, resolver, _settings, raw_sender, raw_chat, is_dm)

        last_message = None

        link = msg.link
        link_type = link.get("type") if isinstance(link, dict) else None
        meaningful_attaches = _meaningful_attaches(msg.attaches)

        if link_type == "REPLY" and msg.text and not meaningful_attaches:
            # A reply to a message the bridge forwarded (or sent) goes out
            # as a Telegram reply to it — Telegram quotes the original
            # itself, so it isn't repeated as a separate message.
            original = link.get("message") if isinstance(link.get("message"), dict) else {}
            reply_to_tg = await client.tg_reply_target(
                msg.chat_id, original.get("id"), target_chat_id)
            if reply_to_tg is not None:
                last_message = await sender.send(
                    f"{header_text}\n{render_max_text(msg.text, msg.raw)}", message_thread_id=thread_id,
                    chat_id=target_chat_id, reply_to_message_id=reply_to_tg)
                log.info("Forwarded reply → TG as a reply to message %s", reply_to_tg)
                if last_message is None:
                    raise RuntimeError("Telegram did not accept MAX reply")
                await client.remember_tg_anchor(msg.chat_id, target_chat_id,
                                                last_message.message_id,
                                                max_message_id=msg.message_id)
                return

        if link_type in ("FORWARD", "REPLY"):
            last_message = await _handle_linked_message(
                link, link_type, header_text, client, sender, resolver,
                thread_id=thread_id, msg=msg, chat_id=target_chat_id,
            )
            if last_message is None:
                raise RuntimeError("Telegram did not accept quoted/forwarded MAX message")
            # REPLY may carry both a quoted message and its own media.
            # Do not mistake the quote for the entire message.
            if link_type != "REPLY" or not meaningful_attaches:
                if msg.text:
                    last_message = await sender.send(f"{header_text}\n{render_max_text(msg.text, msg.raw)}",
                                                     message_thread_id=thread_id, chat_id=target_chat_id)
                    if last_message is None:
                        raise RuntimeError("Telegram did not accept linked MAX text")
                log.info("Forwarded link type=%s → TG", link_type)
                await client.remember_tg_anchor(msg.chat_id, target_chat_id, last_message.message_id,
                                                max_message_id=msg.message_id)
                return

        if meaningful_attaches:
            group_caption = header_text
            if msg.text:
                group_caption = f"{header_text}\n{render_max_text(msg.text, msg.raw)}"
            try:
                grouped = await _try_send_media_group(
                    meaningful_attaches,
                    client,
                    sender,
                    group_caption,
                    thread_id,
                    msg,
                    target_chat_id,
                )
            except Exception:
                log.exception("Failed to prepare attachment group")
                grouped = None
            if grouped is not None and grouped is not False:
                log.info("Forwarded %d attachments as media group", len(meaningful_attaches))
                await client.remember_tg_anchor(msg.chat_id, target_chat_id, grouped.message_id,
                                                max_message_id=msg.message_id)
                return
            if grouped is False:
                # A failed album must not be acknowledged as a text
                # placeholder; try the individual supported formats.
                log.warning("Telegram album rejected; trying individual attachments")

            text_sent = False
            for i, attach in enumerate(meaningful_attaches):
                if i == 0 and msg.text:
                    cap = f"{header_text}\n{render_max_text(msg.text, msg.raw)}"
                    text_sent = True
                else:
                    cap = header_text
                try:
                    result = await _send_attach(attach, client, sender, cap, thread_id=thread_id, msg=msg, chat_id=target_chat_id)
                except TopicGone:
                    raise
                except Exception:
                    if attach.get("_type") in ("POLL","INLINE_KEYBOARD"):
                        raise
                    log.exception("Failed to forward attach _type=%s", attach.get("_type"))
                    result = await sender.send(f"{cap}\n{_attachment_failure(attach)}",
                                               message_thread_id=thread_id, chat_id=target_chat_id)
                if result is None:
                    # Do not remove the persisted outbox item when even the
                    # attempted representation did not reach Telegram.
                    raise RuntimeError("Telegram did not accept MAX attachment")
                last_message = result
                if attach.get("_type") in ("POLL", "INLINE_KEYBOARD"):
                    await client.remember_tg_anchor(msg.chat_id, target_chat_id,
                                                    result.message_id,
                                                    max_message_id=msg.message_id)
                log.info("Processed attach _type=%s", attach.get("_type"))

            if msg.text and not text_sent:
                last_message = await sender.send(f"{header_text}\n{render_max_text(msg.text, msg.raw)}", message_thread_id=thread_id, chat_id=target_chat_id)
                if last_message is None:
                    raise RuntimeError("Telegram did not accept MAX attachment caption")
        else:
            if msg.text:
                body = render_max_text(msg.text, msg.raw)
            else:
                control = await _control_event_line(msg, resolver)
                body = (f"<i>{control}</i>" if control
                        else "<i>[нетекстовое сообщение]</i>")
            last_message = await sender.send(f"{header_text}\n{body}", message_thread_id=thread_id, chat_id=target_chat_id)
            if last_message is None:
                # send() gives up quietly after its retries. Returning from
                # here as if it had worked took the message out of the
                # outbox — raise instead, so it stays queued for a retry.
                raise RuntimeError(
                    f"Telegram did not accept the message from MAX chat {msg.chat_id}"
                )
            log.info("Forwarded text → TG")

        if last_message is not None:
            await client.remember_tg_anchor(msg.chat_id, target_chat_id, last_message.message_id,
                                            max_message_id=msg.message_id)

    # Exposed for the background retry loop (see app/outbox_retry.py) to
    # re-attempt a MAX→TG message that failed and is still sitting in the
    # outbox — same delivery path a live message goes through, just called
    # again with the payload reloaded from the DB.
    client.redeliver_max_message = _deliver_max_message

    return client
