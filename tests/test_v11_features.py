from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.topic_sync import _plan, command, callback, KEY
from app.tg_handler import _attribute_sender
from app.max_listener import _message_header
from app.tg_sender import TelegramSender
from app.topics import TopicStore


def make_client():
    resolver = MagicMock()
    resolver.is_saved_messages.side_effect = lambda cid: cid == 0
    resolver.chat_name.side_effect = str
    resolver.my_id = 123
    return SimpleNamespace(
        resolver=resolver, is_connected=True,
        settings=SimpleNamespace(chat_routes={"-2": -100222}, tg_chat_id="-100999"),
        _bridged_chat=lambda cid: cid != -3,
        refresh_chats=AsyncMock(),
    )


def snapshot():
    return {"_listed_ids": [-1, -2, -3, 0],
            "chats": [{"id": -1, "type": "CHAT", "title": "Group"},
                      {"id": -2, "type": "CHANNEL", "title": "Channel"},
                      {"id": -3, "type": "CHAT", "title": "Excluded"},
                      {"id": 0, "type": "DIALOG"},
                      {"id": -99, "type": "CHAT", "title": "Stale cache"}]}


def test_sync_plan_filters_and_preserves_routes(tmp_path):
    store = TopicStore(str(tmp_path / "topics.json"))
    store.set_topic(-1, -100333, 7, "Existing")
    plan, counts = _plan(snapshot(), make_client(), store, "all")
    assert [row[:2] for row in plan] == [(-2, -100222), (0, -100999)]
    assert counts["bound"] == counts["excluded"] == 1
    assert _plan(snapshot(), make_client(), store, "channels")[0] == [(-2, -100222, "Channel")]


def test_empty_authoritative_listing_never_creates_cached_topics(tmp_path):
    store = TopicStore(str(tmp_path / "topics.json"))
    data = snapshot()
    data["_listed_ids"] = []
    assert _plan(data, make_client(), store, "all")[0] == []


def test_incomplete_listing_rejected(tmp_path):
    store = TopicStore(str(tmp_path / "topics.json"))
    data = snapshot()
    data["_listed_ids"].append(-1234)
    with pytest.raises(ValueError):
        _plan(data, make_client(), store, "all")


@pytest.mark.asyncio
async def test_sync_preview_and_acl(tmp_path):
    client = make_client()
    client.refresh_chats.return_value = (snapshot(), True)
    store = TopicStore(str(tmp_path / "topics.json"))
    context = SimpleNamespace(args=[], bot=MagicMock(), bot_data={
        "allowed_user_ids": {7}, "supergroup_id": -100999,
        "max_client": client, "topic_store": store,
    })
    update = SimpleNamespace(effective_user=SimpleNamespace(id=8, is_bot=False),
                             effective_chat=SimpleNamespace(id=-100999),
                             message=SimpleNamespace(reply_text=AsyncMock()))
    await command(update, context)
    client.refresh_chats.assert_not_awaited()
    update.effective_user.id = 7
    await command(update, context)
    assert KEY in context.bot_data
    context.bot.create_forum_topic.assert_not_called()
    update.callback_query = SimpleNamespace(
        data="tsync:cancel:" + context.bot_data[KEY]["token"],
        answer=AsyncMock(), edit_message_text=AsyncMock(),
    )
    await callback(update, context)
    assert KEY not in context.bot_data


@pytest.mark.asyncio
async def test_status_route_is_exclusive(tmp_path):
    store = TopicStore(str(tmp_path / "topics.json"))
    with patch("app.tg_sender.Bot"):
        sender = TelegramSender("dummy", "-100999", store, status_chat_id=123)
    sender.send = AsyncMock(return_value=None)
    await sender.broadcast("status")
    sender.send.assert_awaited_once_with("status", chat_id=123)


def test_prefix_preserves_offsets_and_default():
    msg = SimpleNamespace(from_user=SimpleNamespace(full_name="Анна 😀", is_bot=False))
    client = SimpleNamespace(settings=SimpleNamespace(tg_sender_prefix=True))
    text, elements = _attribute_sender(msg, client, "hello", [{"type":"STRONG","from":0,"length":5}])
    assert text.endswith("hello") and elements[0]["from"] == text.index("hello")
    client.settings.tg_sender_prefix = False
    assert _attribute_sender(msg, client, "hello", []) == ("hello", [])


def test_channel_header_and_profile_link():
    resolver = SimpleNamespace(contacts_raw={7: {"link": "https://max.ru/u/abc"}})
    settings = SimpleNamespace(tg_compact_header=True, tg_sender_profile_links=True)
    msg = SimpleNamespace(sender_id=7, is_self=False)
    assert _message_header(msg,resolver,settings,"<Name>","Group",False) == '💬 <b><a href="https://web.max.ru/u/abc">&lt;Name&gt;</a></b>'
    msg.sender_id = None
    assert _message_header(msg,resolver,settings,"None","Channel",False) == "💬 <b>Channel</b>"

@pytest.mark.asyncio
async def test_sync_creates_only_confirmed_missing_topics(tmp_path):
    from app.topic_sync import _run
    import asyncio

    client = make_client()
    client.refresh_chats.return_value = (snapshot(), True)
    store = TopicStore(str(tmp_path / "topics.json"))
    store.set_topic(-1, -100333, 7, "Existing")
    context = SimpleNamespace(bot=MagicMock(), bot_data={
        "max_client": client, "topic_store": store,
    })
    context.bot.create_forum_topic = AsyncMock(side_effect=[
        SimpleNamespace(message_thread_id=8), SimpleNamespace(message_thread_id=9)])
    query = SimpleNamespace(edit_message_text=AsyncMock())
    state = {"mode": "all", "plan": _plan(snapshot(), client, store, "all")[0],
             "token": "test", "cancel": asyncio.Event()}
    context.bot_data[KEY] = state
    with patch("app.tg_handler.post_topic_intro", new=AsyncMock(return_value=True)) as intro:
        await _run(query, context, state)
    assert store.get_chat_id(-1) == -100333
    assert store.get_chat_id(-2) == -100222
    assert store.get_chat_id(0) == -100999
    assert store.get_topic(-3) is None
    assert intro.await_count == 2
    assert KEY not in context.bot_data
    assert TopicStore(str(tmp_path / "topics.json")).get_topic(-2) == 8


@pytest.mark.asyncio
async def test_sync_partial_refresh_does_not_create_topics(tmp_path):
    from app.topic_sync import _run
    import asyncio
    client = make_client()
    client.refresh_chats.return_value = (snapshot(), False)
    store = TopicStore(str(tmp_path / "topics.json"))
    context = SimpleNamespace(bot=MagicMock(), bot_data={"max_client": client, "topic_store": store})
    context.bot.create_forum_topic = AsyncMock()
    query = SimpleNamespace(edit_message_text=AsyncMock())
    state = {"mode":"all","plan":[(-2,-100222,"Channel")],"token":"x","cancel":asyncio.Event()}
    await _run(query, context, state)
    context.bot.create_forum_topic.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_stops_after_ambiguous_creation(tmp_path):
    from app.topic_sync import _run
    import asyncio
    client = make_client()
    client.refresh_chats.return_value = (snapshot(), True)
    store = TopicStore(str(tmp_path / "topics.json"))
    context = SimpleNamespace(bot=MagicMock(), bot_data={"max_client": client, "topic_store": store})
    context.bot.create_forum_topic = AsyncMock(side_effect=TimeoutError)
    query = SimpleNamespace(edit_message_text=AsyncMock())
    state = {"mode":"all","plan":_plan(snapshot(),client,store,"all")[0],
             "token":"x","cancel":asyncio.Event()}
    await _run(query,context,state)
    context.bot.create_forum_topic.assert_awaited_once()
    assert "Неопределённый результат" in query.edit_message_text.await_args.args[0]


@pytest.mark.asyncio
async def test_sync_stops_after_failed_persistence(tmp_path):
    from app.topic_sync import _run
    import asyncio
    client = make_client()
    client.refresh_chats.return_value = (snapshot(), True)
    store = TopicStore(str(tmp_path / "topics.json"))
    context = SimpleNamespace(bot=MagicMock(), bot_data={"max_client":client,"topic_store":store})
    context.bot.create_forum_topic = AsyncMock(return_value=SimpleNamespace(message_thread_id=9))
    query = SimpleNamespace(edit_message_text=AsyncMock())
    state = {"mode":"all","plan":_plan(snapshot(),client,store,"all")[0],
             "token":"x","cancel":asyncio.Event()}
    with patch.object(store,"_save",return_value=False):
        await _run(query,context,state)
    context.bot.create_forum_topic.assert_awaited_once()
    assert store.get_topic(-2) == 9  # preserve in-memory binding for operator recovery


@pytest.mark.asyncio
async def test_shared_creation_lock_and_intro_claim(tmp_path):
    import asyncio
    store = TopicStore(str(tmp_path / "topics.json"))
    with patch("app.tg_sender.Bot"):
        sender = TelegramSender("dummy", "-100999", store)
    sender._bot.create_forum_topic = AsyncMock(return_value=SimpleNamespace(message_thread_id=42))
    async with store.creation_lock:
        live = asyncio.create_task(sender.ensure_topic(-1, "Group"))
        await asyncio.sleep(0)
        sender._bot.create_forum_topic.assert_not_awaited()
        store.set_topic(-1, -100999, 7, "Group")
        assert store.claim_initial_intro(-1, -100999, 7)
    assert await live == 7
    sender._bot.create_forum_topic.assert_not_awaited()
    assert not store.claim_initial_intro(-1, -100999, 7)


@pytest.mark.asyncio
async def test_strict_chat_pagination_rejects_stalled_marker():
    from app.pymax_client import PyMaxClient
    page = [SimpleNamespace(id=1, last_event_time=100)]
    raw = SimpleNamespace(chats=[], fetch_chats=AsyncMock(return_value=page))
    client = SimpleNamespace(MAX_CHAT_LIST_PAGES=3)
    complete, ids = await PyMaxClient._fetch_all_chats(client, raw, strict=True)
    assert not complete and ids == {1}

@pytest.mark.asyncio
async def test_sync_preview_rejected_in_other_group(tmp_path):
    client = make_client()
    store = TopicStore(str(tmp_path / "topics.json"))
    context = SimpleNamespace(args=[], bot=MagicMock(), bot_data={
        "allowed_user_ids": {7}, "supergroup_id": -100999,
        "max_client": client, "topic_store": store,
    })
    update = SimpleNamespace(effective_user=SimpleNamespace(id=7, is_bot=False),
                             effective_chat=SimpleNamespace(id=-100888),
                             message=SimpleNamespace(reply_text=AsyncMock()))
    await command(update, context)
    client.refresh_chats.assert_not_awaited()


@pytest.mark.asyncio
async def test_sync_callback_cannot_be_confirmed_by_another_allowed_user(tmp_path):
    client = make_client()
    client.refresh_chats.return_value = (snapshot(), True)
    store = TopicStore(str(tmp_path / "topics.json"))
    context = SimpleNamespace(args=[], bot=MagicMock(), application=MagicMock(), bot_data={
        "allowed_user_ids": {7, 8}, "supergroup_id": -100999,
        "max_client": client, "topic_store": store,
    })
    update = SimpleNamespace(effective_user=SimpleNamespace(id=7, is_bot=False),
                             effective_chat=SimpleNamespace(id=-100999),
                             message=SimpleNamespace(reply_text=AsyncMock()))
    await command(update, context)
    update.callback_query = SimpleNamespace(
        data="tsync:go:" + context.bot_data[KEY]["token"],
        answer=AsyncMock(), edit_message_text=AsyncMock())
    update.effective_user.id = 8
    await callback(update, context)
    context.application.create_task.assert_not_called()
    assert not context.bot_data[KEY]["running"]


@pytest.mark.asyncio
async def test_sync_cancellation_keeps_completed_binding(tmp_path):
    from app.topic_sync import _run
    import asyncio
    client = make_client()
    client.refresh_chats.return_value = (snapshot(), True)
    store = TopicStore(str(tmp_path / "topics.json"))
    cancel = asyncio.Event()
    context = SimpleNamespace(bot=MagicMock(), bot_data={"max_client":client,"topic_store":store})
    context.bot.create_forum_topic = AsyncMock(return_value=SimpleNamespace(message_thread_id=9))
    query = SimpleNamespace(edit_message_text=AsyncMock())
    state = {"mode":"all","plan":_plan(snapshot(),client,store,"all")[0],
             "token":"x","cancel":cancel}
    async def card(*args, *, strict_peer=False):
        cancel.set()
        return True
    with patch("app.tg_handler.post_topic_intro", side_effect=card):
        await _run(query,context,state)
    context.bot.create_forum_topic.assert_awaited_once()
    assert store.get_topic(-2) == 9
    assert store.get_topic(-1) is None


def test_replacing_topic_removes_old_reverse_mapping(tmp_path):
    store = TopicStore(str(tmp_path / "topics.json"))
    assert store.set_topic(12, -100999, 7, "Old")
    assert store.claim_initial_intro(12, -100999, 7)
    assert store.set_topic(12, -100999, 8, "New")
    assert store.chat_for_topic(-100999, 7) is None
    assert store.chat_for_topic(-100999, 8) == 12
    assert store.claim_initial_intro(12, -100999, 8)
    reloaded = TopicStore(str(tmp_path / "topics.json"))
    assert reloaded.chat_for_topic(-100999, 7) is None
    assert reloaded.chat_for_topic(-100999, 8) == 12


@pytest.mark.asyncio
async def test_bulk_intro_does_not_guess_unknown_peer():
    from app.tg_handler import post_topic_intro
    resolver = SimpleNamespace(
        is_dm=lambda cid: True, is_saved_messages=lambda cid: False,
        chats_raw={22: {}}, my_id=123, contacts_raw={},
    )
    client = SimpleNamespace(resolver=resolver, fetch_contacts=AsyncMock())
    bot = SimpleNamespace(send_message=AsyncMock(return_value=SimpleNamespace(message_id=7)),
                          pin_chat_message=AsyncMock())
    assert await post_topic_intro(bot, -100999, client, 22, 8, strict_peer=True)
    client.fetch_contacts.assert_not_awaited()
    assert "Данные собеседника пока недоступны" in bot.send_message.await_args.kwargs["text"]
    bot.pin_chat_message.assert_awaited_once()
