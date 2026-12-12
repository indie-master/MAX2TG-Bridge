from unittest.mock import AsyncMock, MagicMock
from datetime import datetime, timezone
import pytest
from telegram import Poll, PollOption, Chat, Message
from app.message_compat import (render_max_text, render_poll, poll_selection,
                                poll_keyboard, coordinates, contact_details,
                                inline_keyboard_text)
from app.max_listener import _send_attach
from app.tg_handler import (_media_spec_from_message, _upload_media_by_spec,
                            build_tg_app, _cmd_rm, _cmd_del_max, _on_topic_edit)
from app.pymax_client import PyMaxClient

POLL={"_type":"POLL","title":"<Q>","pollId":9,"settings":0,
      "answers":[{"answerId":12,"text":"A"},{"answerId":13,"text":"B"}],
      "state":{"total":3,"result":[{"answerId":12,"voteCount":2}]}}


def test_poll_render_and_keyboard():
    text=render_poll(POLL)
    assert "&lt;Q&gt;" in text and "1. A — 2" in text and "Всего голосов: 3" in text
    assert poll_keyboard(POLL).inline_keyboard[0][0].callback_data=="mp:v:12"
    assert len(poll_keyboard({**POLL,"settings":2}).inline_keyboard)==1
    assert len(poll_keyboard({**POLL,"settings":8}).inline_keyboard)==1


@pytest.mark.parametrize("numbers,flags",[([],0),([0],0),([3],0),([1,2],0),([1,1],2),([1],8)])
def test_bad_votes(numbers,flags):
    with pytest.raises(ValueError):
        poll_selection({**POLL,"settings":flags},numbers)


def test_multiple_vote_ids():
    assert poll_selection({**POLL,"settings":2},[1,2])==[12,13]


def test_unicode_formatting():
    assert render_max_text("😀 & x",{"elements":[{"type":"STRONG","from":3,"length":1}]})=="😀 <b>&amp;</b> x"
    assert render_max_text("😀x",{"elements":[{"type":"STRONG","from":1,"length":1}]})=="😀x"
    assert render_max_text("x",{"elements":[{"type":"LINK","from":0,"length":1,"attributes":{"url":"javascript:alert(1)"}}]})=="x"


def test_structured_metadata():
    assert coordinates({"lat":0,"lon":0})==(0,0)
    assert coordinates({"lat":91,"lon":0}) is None
    assert coordinates({"lat":float("nan"),"lon":0}) is None
    assert contact_details({"firstName":"A","lastName":"B","phone":"+123"})==("A B","+123")
    assert "действие только в MAX" in inline_keyboard_text({"keyboard":{"buttons":[[{"text":"x","type":"CALLBACK"}]]}})


@pytest.mark.asyncio
async def test_poll_incoming_real_renderer():
    sender=MagicMock()
    sender.send=AsyncMock(return_value=MagicMock())
    await _send_attach(POLL,MagicMock(),sender,"Header",thread_id=2,chat_id=-100)
    kwargs=sender.send.await_args.kwargs
    assert kwargs["message_thread_id"]==2
    assert kwargs["reply_markup"].inline_keyboard[0][0].callback_data=="mp:v:12"


@pytest.mark.asyncio
async def test_native_location_and_contact():
    sender=MagicMock()
    sender.send_location=AsyncMock(return_value=MagicMock())
    sender.send_contact=AsyncMock(return_value=MagicMock())
    await _send_attach({"_type":"LOCATION","lat":0,"lon":0},MagicMock(),sender,"H",thread_id=2)
    sender.send_location.assert_awaited_once()
    await _send_attach({"_type":"CONTACT","name":"A","phone":"+123"},MagicMock(),sender,"H",thread_id=2)
    sender.send_contact.assert_awaited_once()


@pytest.mark.asyncio
async def test_tg_poll_to_real_pymax_model():
    poll=Poll(id="p",question="Q",options=[PollOption("A",0),PollOption("B",0)],
              total_voter_count=0,is_closed=False,is_anonymous=True,type="regular",
              allows_multiple_answers=True)
    message=Message(1,datetime.now(timezone.utc),Chat(-100,"supergroup"),poll=poll)
    spec=_media_spec_from_message(message)
    assert spec["settings"]==3
    result=await _upload_media_by_spec(MagicMock(),spec,MagicMock(),42,1024)
    assert result.title=="Q" and int(result.settings)==3 and result.answers[1].text=="B"


@pytest.mark.asyncio
async def test_vote_uses_actual_max_ids():
    client=PyMaxClient.__new__(PyMaxClient)
    client._client=MagicMock()
    client._client.vote_poll=AsyncMock(return_value={"total":4})
    result=await client.vote_on_poll(42,99,POLL,[12])
    client._client.vote_poll.assert_awaited_once_with(42,99,9,[12])
    assert result["state"]["total"]==4


def test_destructive_opt_in_with_acl():
    app=build_tg_app("123:abc",MagicMock(),"-100",MagicMock(),allowed_user_ids={11,22},
                     allow_message_delete=True,allow_chat_delete=True,allow_message_edit=True)
    handlers={h.callback for hs in app.handlers.values() for h in hs}
    assert {_cmd_rm,_cmd_del_max,_on_topic_edit}<=handlers
    app=build_tg_app("123:abc",MagicMock(),"-100",MagicMock(),allow_message_delete=True)
    assert _cmd_rm not in {h.callback for hs in app.handlers.values() for h in hs}
