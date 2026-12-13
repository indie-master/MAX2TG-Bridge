from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock, patch
import pytest
from app.outbox import Outbox
from app.message_compat import native_poll_spec,native_poll_vote_ids
from app.max_listener import _send_attach
from app.tg_handler import _on_native_poll_answer,_on_poll_callback,build_tg_app
from app.tg_sender import TelegramSender
from app.topics import TopicStore
from telegram.ext import PollAnswerHandler

POLL={"_type":"POLL","pollId":9,"title":"Q","settings":3,
      "answers":[{"answerId":12,"text":"A"},{"answerId":13,"text":"B"}],
      "state":{"total":1,"result":[{"answerId":12,"voteCount":1}]}}


def test_native_spec_and_stable_answer_ids():
    spec=native_poll_spec(POLL)
    assert spec["anonymous"] and spec["multiple"]
    record={"max_poll_id":9,"ids":spec["ids"],"texts":spec["texts"]}
    assert native_poll_vote_ids(record,{**POLL,"answers":POLL["answers"][::-1]},[0,1])==[12,13]
    with pytest.raises(ValueError):
        native_poll_vote_ids(record,{**POLL,"answers":[{"answerId":12,"text":"Changed"},POLL["answers"][1]]},[0])
    assert native_poll_spec({**POLL,"settings":16}) is None


async def test_real_native_sender_arguments(tmp_path):
    with patch("app.tg_sender.Bot"):
        sender=TelegramSender("t","-100",TopicStore(str(tmp_path/"topics.json")))
    sender._bot=NS(send_poll=AsyncMock(return_value=NS(message_id=7)))
    await sender.send_native_max_poll(native_poll_spec(POLL),"Header",2,-100)
    kw=sender._bot.send_poll.await_args.kwargs
    assert kw["is_anonymous"] is False
    assert kw["allows_multiple_answers"] is True
    assert kw["options"]==["A","B"] and kw["message_thread_id"]==2
    assert "виден" in kw["description"]
    assert kw["reply_markup"].inline_keyboard[0][0].callback_data=="mp:r"


async def test_native_incoming_persisted_vote_refresh_and_acl(tmp_path):
    path=str(tmp_path/"outbox.db")
    box=Outbox(path)
    client=NS(outbox=box,fetch_poll=AsyncMock(return_value=POLL),
              fetch_poll_updates=AsyncMock(return_value=POLL),
              vote_on_poll=AsyncMock(return_value=POLL),
              max_message_pair=AsyncMock(return_value=(0,123)))
    sender=NS(send_native_max_poll=AsyncMock(return_value=NS(message_id=7,poll=NS(id="tg-poll"))))
    msg=NS(chat_id=0,message_id=123)
    await _send_attach(POLL,client,sender,"Header",thread_id=2,chat_id=-100,msg=msg)
    await _send_attach(POLL,client,sender,"Header",thread_id=2,chat_id=-100,msg=msg)
    sender.send_native_max_poll.assert_awaited_once()
    await box.close()
    box=Outbox(path)
    client.outbox=box
    try:
        store=NS(chat_for_topic=MagicMock(return_value=0))
        bot=NS(send_message=AsyncMock(),stop_poll=AsyncMock())
        ctx=NS(bot_data={"allowed_user_ids":{11,22},"topic_store":store,"max_client":client},bot=bot)
        event=NS(poll_id="tg-poll",user=NS(id=99,is_bot=False),option_ids=[0,1])
        update=NS(poll_answer=event)
        await _on_native_poll_answer(update,ctx)
        client.vote_on_poll.assert_not_awaited()
        event.user.id=11
        store.chat_for_topic.return_value=999
        await _on_native_poll_answer(update,ctx)
        client.vote_on_poll.assert_not_awaited()
        store.chat_for_topic.return_value=0
        await _on_native_poll_answer(update,ctx)
        client.vote_on_poll.assert_awaited_once_with("0","123",POLL,[12,13])
        bot.stop_poll.assert_awaited_once()
        event.user.id=22
        await _on_native_poll_answer(update,ctx)
        assert client.vote_on_poll.await_count==1
        callback=NS(data="mp:r",answer=AsyncMock(),message=NS(chat_id=-100,message_id=7,
                    message_thread_id=2,is_topic_message=True))
        await _on_poll_callback(NS(callback_query=callback,effective_user=event.user),ctx)
        client.fetch_poll_updates.assert_awaited_once_with(0,123)
        assert "Актуальные результаты MAX" in bot.send_message.await_args.kwargs["text"]
        assert bot.send_message.await_args.kwargs["reply_to_message_id"]==7
    finally:
        await box.close()


async def test_ambiguous_attempt_is_not_replayed_after_restart(tmp_path):
    path=str(tmp_path/"outbox.db")
    box=Outbox(path)
    spec=native_poll_spec(POLL)
    await box.register_native_poll("id",0,123,-100,7,2,spec)
    assert await box.claim_native_vote("id")
    await box.close()
    box=Outbox(path)
    try:
        assert not await box.claim_native_vote("id")
    finally:
        await box.close()


def test_poll_answer_handler_registered():
    app=build_tg_app("123:abc",MagicMock(),"-100",MagicMock(),allowed_user_ids={11})
    assert any(isinstance(h,PollAnswerHandler) for hs in app.handlers.values() for h in hs)
