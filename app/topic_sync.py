"""Explicit, confirmed creation of missing forum topics from a fresh MAX listing."""
import asyncio
import logging
import secrets
import time
from collections import Counter

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import BadRequest, RetryAfter

from app.resolver import SAVED_MESSAGES_TITLE

log = logging.getLogger(__name__)
KEY = "topic_sync_state"
MENU_KEY = "topic_picker"
LOADING_KEY = "topic_picker_loading"
PAGE_SIZE = 8
MODES = {"all", "private", "groups", "channels"}
TTL = 300
MAX_BATCH = 100
JOB_TIMEOUT = 600


def _authorized(update, context):
    user = update.effective_user
    chat = update.effective_chat
    allowed = context.bot_data.get("allowed_user_ids")
    return bool(user and not user.is_bot and allowed and user.id in allowed
                and chat and chat.id == context.bot_data.get("supergroup_id"))


def _plan(snapshot, client, store, mode):
    # The cumulative PyMax cache also contains departed chats. Never use it
    # without the authoritative ids returned by this specific listing.
    listed = snapshot.get("_listed_ids")
    if not isinstance(listed, list):
        raise ValueError("missing authoritative chat ids")
    ids = {int(cid) for cid in listed}
    rows = {}
    counts = Counter()
    resolver = client.resolver
    for chat in snapshot.get("chats", []):
        if not isinstance(chat, dict) or type(chat.get("id")) is not int:
            continue
        cid = chat["id"]
        if cid not in ids or cid in rows:
            continue
        rows[cid] = chat
    if ids != set(rows):
        raise ValueError("incomplete chat metadata")
    planned = []
    for cid, chat in rows.items():
        kind = chat.get("type")
        saved = cid == 0
        category = "saved" if saved else {"DIALOG": "private", "CHAT": "groups",
                                        "CHANNEL": "channels"}.get(kind)
        if category is None:
            counts["excluded"] += 1
            continue
        if not client._bridged_chat(cid):
            counts["excluded"] += 1
            continue
        if store.get_topic(cid) is not None:
            counts["bound"] += 1
            continue
        if mode != "all" and category != mode:
            counts["excluded"] += 1
            continue
        counts[category] += 1
        title = SAVED_MESSAGES_TITLE if saved else chat.get("title")
        if not title and category == "private":
            peer = next((int(uid) for uid in (chat.get("participants") or {})
                         if str(uid).isdigit() and int(uid) != resolver.my_id), None)
            if peer is not None:
                title = resolver.user_name(peer)
        title = str(title or resolver.chat_name(cid) or cid).strip()[:128] or str(cid)
        settings = client.settings
        target = int(settings.chat_routes.get(str(cid), settings.tg_chat_id))
        planned.append((cid, target, title))
    return sorted(planned), counts


async def _fresh_plan(context, mode):
    client = context.bot_data.get("max_client")
    if client is None or not client.is_connected or client.resolver is None:
        raise ValueError("MAX not connected")
    snapshot, complete = await asyncio.wait_for(client.refresh_chats(strict=True), 40)
    if not complete or not isinstance(snapshot, dict):
        raise ValueError("incomplete MAX list")
    plan, counts = _plan(snapshot, client, context.bot_data["topic_store"], mode)
    # Refresh the card metadata without treating omitted or stale cache entries
    # as candidates. Preserve the known identity if the response omits it.
    listed = set(snapshot["_listed_ids"])
    for chat in snapshot.get("chats", []):
        if isinstance(chat, dict) and chat.get("id") in listed:
            client.resolver.remember_chat(chat)
    return plan, counts


def _keyboard(token, label="Создать топики"):
    return InlineKeyboardMarkup([
        [InlineKeyboardButton(label, callback_data=f"tsync:go:{token}")],
        [InlineKeyboardButton("Отмена", callback_data=f"tsync:cancel:{token}")],
    ])


def _connected(client, state):
    return bool(client and client.is_connected and
                ("session" not in state or getattr(client, "chat_menu_session", None) is state["session"]))


def _page(menu):
    start = menu["offset"]
    choices = menu["choices"]

    def button(label, action):
        return InlineKeyboardButton(label, callback_data=f"tpick:{action}:{menu['token']}")

    rows = [[button(f"{' '.join(title.split())[:32]} · {cid}", str(i))]
            for i, (cid, _, title) in enumerate(choices[start:start + PAGE_SIZE])]
    nav = []
    if start:
        nav.append(button("Назад", "prev"))
    if start + PAGE_SIZE < len(choices):
        nav.append(button("Дальше", "next"))
    if nav:
        rows.append(nav)
    rows.append([button("Отмена", "cancel")])
    end = min(start + PAGE_SIZE, len(choices))
    return (f"Чаты MAX без топика · {start + 1}–{end} из {len(choices)}\n"
            "Выбери один чат. Создание нужно будет подтвердить в течение 5 минут.",
            InlineKeyboardMarkup(rows))


async def chats(update, context):
    """Choose one missing topic. Browsing never reserves the shared sync job."""
    if not _authorized(update, context) or update.message is None:
        return
    if context.user_data.get(LOADING_KEY):
        await update.message.reply_text("Список чатов уже загружается.")
        return
    context.user_data.pop(MENU_KEY, None)
    client = context.bot_data.get("max_client")
    current = context.bot_data.get(KEY)
    if (current and "session" in current and not current["running"]
            and (current["owner"] == update.effective_user.id or not _connected(client, current))):
        context.bot_data.pop(KEY, None)
    session = getattr(client, "chat_menu_session", None)
    if session is None or not client.is_connected:
        await update.message.reply_text("Нет подключения к MAX.")
        return
    # A full MAX listing can take seconds. Keep the update loop available
    # for incoming album items, cancellation and other operators.
    context.user_data[LOADING_KEY] = True
    context.application.create_task(_load_menu(update, context, session), update=update)


async def _load_menu(update, context, session):
    try:
        await _publish_menu(update, context, session)
    finally:
        context.user_data.pop(LOADING_KEY, None)


async def _publish_menu(update, context, session):
    menu = {"session": session, "owner": update.effective_user.id,
            "token": secrets.token_hex(8), "offset": 0}
    try:
        plan, _ = await _fresh_plan(context, "all")
    except Exception:
        log.warning("Cannot prepare topic picker", exc_info=True)
        await update.message.reply_text("Не удалось получить полный список MAX. Повтори /chats позже.")
        return
    if not _authorized(update, context):
        return
    if not _connected(context.bot_data.get("max_client"), menu):
        await update.message.reply_text("Соединение MAX изменилось. Повтори /chats.")
        return
    search = " ".join(context.args or []).strip().casefold()
    choices = [row for row in plan if search in row[2].casefold() or search in str(row[0])]
    if not choices:
        await update.message.reply_text("Подходящих чатов без топика нет. Все известные чаты доступны в /list.")
        return
    menu["choices"] = sorted(choices, key=lambda row: (row[2].casefold(), row[0]))
    text, markup = _page(menu)
    sent = await update.message.reply_text(text, reply_markup=markup)
    menu.update(message_id=sent.message_id, until=time.monotonic() + TTL)
    context.user_data[MENU_KEY] = menu


async def choose(update, context):
    query = update.callback_query
    if not query:
        return
    menu = context.user_data.get(MENU_KEY) if _authorized(update, context) else None
    data = (query.data or "").split(":")
    if (not menu or len(data) != 3 or data[0] != "tpick" or data[2] != menu["token"]
            or update.effective_user.id != menu["owner"]
            or getattr(query.message, "message_id", None) != menu["message_id"]
            or time.monotonic() >= menu["until"]
            or not _connected(context.bot_data.get("max_client"), menu)):
        await query.answer("Меню недоступно. Повтори /chats.", show_alert=True)
        return
    action = data[1]
    start = menu["offset"]
    choices = menu["choices"]
    if action == "cancel":
        context.user_data.pop(MENU_KEY, None)
        await query.answer()
        await query.edit_message_text("Выбор отменён.")
        return
    if action in ("prev", "next"):
        offset = start + (PAGE_SIZE if action == "next" else -PAGE_SIZE)
        if not 0 <= offset < len(choices):
            await query.answer("Страница недоступна.")
            return
        page = dict(menu, offset=offset, token=secrets.token_hex(8))
        text, markup = _page(page)
        await query.answer()
        await query.edit_message_text(text, reply_markup=markup)
        context.user_data[MENU_KEY] = page
        return
    visible = choices[start:start + PAGE_SIZE]
    if action not in (str(i) for i in range(len(visible))):
        await query.answer("Выбери чат на текущей странице.")
        return
    current = context.bot_data.get(KEY)
    if current and (current["running"] or time.monotonic() < current["until"]):
        await query.answer("Уже есть запрос на создание топиков. Заверши его или отмени.", show_alert=True)
        return
    # A separate, freshly issued confirmation is required even for one chat.
    cid, target, title = visible[int(action)]
    token = secrets.token_hex(8)
    context.user_data.pop(MENU_KEY, None)
    await query.answer()
    await query.edit_message_text(
        f"Создать один топик «{' '.join(title.split())}»?\n"
        f"Чат MAX · {cid}\nГруппа Telegram · {target}\nИстория не загружается.",
        reply_markup=_keyboard(token, "Создать топик"), disable_web_page_preview=True,
    )
    context.bot_data[KEY] = {
        "owner": menu["owner"], "token": token, "until": menu["until"], "mode": "all",
        "session": menu["session"], "message_id": menu["message_id"],
        "plan": [(cid, target, title)], "running": False, "cancel": asyncio.Event(),
    }


async def command(update, context):
    if not _authorized(update, context) or update.message is None:
        return
    args = context.args or []
    mode = args[0].lower() if args else "all"
    if len(args) > 1 or mode not in MODES:
        await update.message.reply_text("Использование: /sync [all|private|groups|channels]")
        return
    state = context.bot_data.get(KEY)
    if state and state.get("running"):
        await update.message.reply_text("Синхронизация уже выполняется.")
        return
    # Invalidate the previous preview before any await.
    context.bot_data.pop(KEY, None)
    try:
        plan, counts = await _fresh_plan(context, mode)
    except Exception:
        log.warning("Cannot prepare topic sync", exc_info=True)
        await update.message.reply_text("Не удалось получить полный актуальный список MAX. Топики не изменены.")
        return
    if not plan:
        await update.message.reply_text("Нет недостающих топиков для выбранной категории.")
        return
    batch = plan[:MAX_BATCH]
    token = secrets.token_hex(8)
    context.bot_data[KEY] = {
        "token": token, "owner": update.effective_user.id,
        "until": time.monotonic() + TTL, "mode": mode, "plan": batch,
        "running": False, "cancel": asyncio.Event(),
    }
    await update.message.reply_text(
        f"Недостающие топики: {len(plan)}\n"
        f"Личные: {counts['private']}; группы: {counts['groups']}; "
        f"каналы: {counts['channels']}; избранное: {counts['saved']}\n"
        f"Уже привязано: {counts['bound']}; исключено: {counts['excluded']}\n"
        f"За один запуск: {len(batch)}. Групп Telegram: {len({x[1] for x in batch})}.\n"
        "Существующие привязки и история не изменятся. Подтверждение действует 5 минут.",
        reply_markup=_keyboard(token),
    )


async def callback(update, context):
    query = update.callback_query
    if not query:
        return
    state = context.bot_data.get(KEY)
    data = (query.data or "").split(":")
    if (not _authorized(update, context) or not state or len(data) != 3 or data[0] != "tsync"
            or data[2] != state["token"] or state["owner"] != update.effective_user.id
            or ("message_id" in state and getattr(query.message, "message_id", None) != state["message_id"])
            or (not state["running"] and time.monotonic() >= state["until"])):
        await query.answer("Подтверждение недоступно.", show_alert=True)
        return
    action = data[1]
    if action == "cancel":
        state["cancel"].set()
        if not state["running"]:
            context.bot_data.pop(KEY, None)
        await query.answer("Отмена принята.")
        if not state["running"]:
            await query.edit_message_text("Синхронизация отменена.")
        return
    if action != "go" or state["running"]:
        await query.answer("Синхронизация уже выполняется.")
        return
    if "session" in state and not _connected(context.bot_data.get("max_client"), state):
        context.bot_data.pop(KEY, None)
        await query.answer("Соединение MAX изменилось. Повтори /chats.", show_alert=True)
        return
    state["running"] = True
    try:
        await query.answer()
    except Exception:
        log.warning("Topic sync confirmation could not be acknowledged")
    context.application.create_task(_run(query, context, state), update=update)


async def _run(query, context, state):
    store = context.bot_data["topic_store"]
    client = context.bot_data["max_client"]
    cancel = state["cancel"]
    counts = Counter()
    total = len(state["plan"])
    markup = InlineKeyboardMarkup([[InlineKeyboardButton(
        "Остановить", callback_data=f"tsync:cancel:{state['token']}")]])
    reason = ""
    deadline = time.monotonic() + JOB_TIMEOUT
    async def progress(text, keyboard=None):
        try:
            await query.edit_message_text(text, reply_markup=keyboard)
        except Exception:
            log.warning("Topic sync progress could not be updated")
    try:
        await progress("Повторная проверка списка MAX…", markup)
        fresh, _ = await _fresh_plan(context, state["mode"])
        fresh_routes = {(cid, tg): title for cid, tg, title in fresh}
        from app.tg_handler import post_topic_intro
        for index, (cid, target, title) in enumerate(state["plan"], 1):
            if cancel.is_set() or not _connected(client, state) or time.monotonic() >= deadline:
                reason = "Остановлено (отмена, отключение или лимит времени)."
                break
            if ((cid, target) not in fresh_routes
                    or ("session" in state and fresh_routes[cid, target] != title)):
                counts["skipped"] += 1
                continue
            title = fresh_routes[(cid, target)]
            thread = None
            intro = False
            try:
                async with store.creation_lock:
                    if store.get_topic(cid) is not None:
                        counts["skipped"] += 1
                        continue
                    if cancel.is_set() or not _connected(client, state):
                        reason = "Остановлено."
                        break
                    try:
                        topic = await context.bot.create_forum_topic(
                            chat_id=target, name=title, read_timeout=20,
                            write_timeout=20, connect_timeout=10, pool_timeout=10,
                        )
                    except RetryAfter as exc:
                        delay = exc.retry_after
                        delay = delay.total_seconds() if hasattr(delay, "total_seconds") else float(delay)
                        if delay > 30:
                            reason = "Остановлено из-за ограничения Telegram; повторите позже."
                            break
                        try:
                            await asyncio.wait_for(cancel.wait(), timeout=max(0.1, delay))
                            reason = "Остановлено."
                            break
                        except asyncio.TimeoutError:
                            pass
                        if cancel.is_set() or not _connected(client, state):
                            reason = "Остановлено."
                            break
                        topic = await context.bot.create_forum_topic(
                            chat_id=target, name=title, read_timeout=20,
                            write_timeout=20, connect_timeout=10, pool_timeout=10,
                        )
                    thread = topic.message_thread_id
                    if not store.set_topic(cid, target, thread, title):
                        raise OSError("Topic mapping could not be persisted")
                    intro = store.claim_initial_intro(cid, target, thread)
                    counts["created"] += 1
            except RetryAfter:
                reason = "Остановлено из-за повторного ограничения Telegram; повторите позже."
                break
            except BadRequest:
                counts["failed"] += 1
                log.warning("Telegram rejected sync topic creation for chat %s", cid)
                continue
            except Exception:
                # A timeout may mean Telegram created the topic but the reply
                # was lost. Never repeat an ambiguous create in this batch.
                counts["failed"] += 1
                reason = "Неопределённый результат создания топика; проверьте группу перед повтором."
                log.exception("Topic sync creation stopped")
                break
            if thread is not None and intro:
                try:
                    if not await asyncio.wait_for(post_topic_intro(context.bot, target, client, cid, thread, strict_peer=True), 30):
                        counts["card_failed"] += 1
                except Exception:
                    counts["card_failed"] += 1
                    log.warning("Topic created but profile card did not complete", exc_info=True)
            if index % 5 == 0:
                await progress(f"Обработано {index}/{total}. Создано: {counts['created']}.", markup)
            await asyncio.sleep(0.3)
    except Exception:
        reason = "Не удалось подтвердить актуальный список MAX."
        log.exception("Topic sync stopped")
    finally:
        if context.bot_data.get(KEY) is state:
            context.bot_data.pop(KEY, None)
        await progress(
            f"Синхронизация завершена. Создано: {counts['created']}; "
            f"пропущено: {counts['skipped']}; ошибок: {counts['failed']}; "
            f"ошибок карточек: {counts['card_failed']}.\n"
            f"Не обработано: {total - counts['created'] - counts['skipped'] - counts['failed']}. {reason}"
        )
