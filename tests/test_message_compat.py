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
    poll=Poll(id="p",question="Q",options=[PollOption("A",0,persistent_id="a"),PollOption("B",0,persistent_id="b")],
              total_voter_count=0,is_closed=False,is_anonymous=True,type="regular",
              allows_multiple_answers=True,allows_revoting=False,members_only=False)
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


@pytest.mark.asyncio
async def test_poll_callback_acl_and_chat_binding():
    from types import SimpleNamespace as NS
    from app.tg_handler import _on_poll_callback
    msg=NS(chat_id=-100,message_id=77,message_thread_id=2,is_topic_message=True)
    query=NS(message=msg,data="mp:v:12",answer=AsyncMock())
    update=NS(callback_query=query,effective_user=NS(id=33,is_bot=False))
    store=MagicMock()
    store.chat_for_topic.return_value=42
    client=MagicMock()
    client.max_message_pair=AsyncMock(return_value=(99,5))
    client.outbox.native_poll_record=AsyncMock(return_value=None)
    client.fetch_poll=AsyncMock(return_value=POLL)
    client.vote_on_poll=AsyncMock(return_value=POLL)
    ctx=NS(bot_data={"allowed_user_ids":{11,22},"topic_store":store,"max_client":client},
           bot=NS(send_message=AsyncMock(),edit_message_text=AsyncMock()))
    await _on_poll_callback(update,ctx)
    query.answer.assert_awaited_once()
    client.fetch_poll.assert_not_awaited()
    update.effective_user.id=22
    await _on_poll_callback(update,ctx)
    client.fetch_poll.assert_not_awaited()
    client.max_message_pair.return_value=(42,5)
    await _on_poll_callback(update,ctx)
    client.vote_on_poll.assert_awaited_once_with(42,5,POLL,[12])
    ctx.bot.edit_message_text.assert_awaited_once()
    query.data="mp:r"
    await _on_poll_callback(update,ctx)
    assert client.vote_on_poll.await_count==1
    assert ctx.bot.edit_message_text.await_count==2


@pytest.mark.asyncio
async def test_gif_and_note_route_without_flattening():
    from types import SimpleNamespace as NS
    c=NS(download_file=AsyncMock(return_value=b"GIF89a!"),
         download_video_url=AsyncMock(return_value="https://i.oneme.ru/video"))
    s=NS(send_animation=AsyncMock(return_value=NS(message_id=7)),
         send_video_note=AsyncMock(return_value=NS(message_id=8)),
         send=AsyncMock(),send_photo=AsyncMock(),send_video=AsyncMock())
    await _send_attach({"_type":"PHOTO","baseUrl":"https://i.oneme.ru/gif"},c,s,"H",thread_id=2)
    s.send_animation.assert_awaited_once()
    s.send_photo.assert_not_awaited()
    c.download_file.return_value=b"mp4"
    await _send_attach({"_type":"VIDEO","videoId":12,"videoType":1},c,s,"H",thread_id=2,
                       msg=NS(chat_id=42,message_id="5"))
    s.send_video_note.assert_awaited_once()
    s.send_video.assert_not_awaited()
    s.send.assert_awaited_once()


@pytest.mark.asyncio
async def test_sticker_preserves_bytes_and_animation_upload(monkeypatch):
    from app import tg_handler
    from PIL import Image
    import io
    buf=io.BytesIO()
    Image.new("RGBA",(8,8),(255,0,0,255)).save(buf,format="WEBP")
    download=AsyncMock(return_value=buf.getvalue())
    monkeypatch.setattr(tg_handler,"_download_tg_file_by_id",download)
    c=MagicMock(upload_photo=AsyncMock(),upload_file=AsyncMock(),upload_video=AsyncMock())
    await _upload_media_by_spec(MagicMock(),{"kind":"sticker","file_id":"x","mimetype":"image/webp"},c,42,100000)
    assert c.upload_photo.await_args.args[0].startswith(b"\x89PNG")
    assert c.upload_photo.await_args.kwargs["filename"]=="sticker.png"
    download.return_value=b"animated"
    converter=AsyncMock(return_value=b"GIF89a-test")
    monkeypatch.setattr("app.sticker_convert.sticker_to_gif",converter)
    await _upload_media_by_spec(MagicMock(),{"kind":"sticker","file_id":"y","filename":"sticker.tgs",
                                             "mimetype":"application/x-tgsticker"},c,42,100000)
    c.upload_file.assert_not_awaited()
    assert c.upload_photo.await_args.args[0]==b"GIF89a-test"
    assert c.upload_photo.await_args.kwargs["filename"]=="sticker.gif"
    converter.assert_awaited_once()
    await _upload_media_by_spec(MagicMock(),{"kind":"animation","file_id":"z","mimetype":"video/mp4"},c,42,100000)
    c.upload_video.assert_awaited_once()


def test_flags_from_environment(monkeypatch):
    from app.config import load_settings
    monkeypatch.setenv("TG_BOT_TOKEN","123:abc")
    monkeypatch.setenv("TG_CHAT_ID","-100")
    monkeypatch.setenv("MAX_PYMAX_AUTH","qr")
    for key in ("MAX_ALLOW_MESSAGE_DELETE","MAX_ALLOW_CHAT_DELETE","MAX_ALLOW_MESSAGE_EDIT"):
        monkeypatch.delenv(key,raising=False)
    s=load_settings()
    assert not (s.allow_message_delete or s.allow_chat_delete or s.allow_message_edit)
    monkeypatch.setenv("MAX_ALLOW_MESSAGE_EDIT","true")
    s=load_settings()
    assert s.allow_message_edit and not s.allow_message_delete and not s.allow_chat_delete


def test_outgoing_entities_use_utf16_and_keep_literal_text():
    from app.message_compat import literal_max_elements
    assert literal_max_elements("😀abc",[{"type":"STRONG","from":1,"length":3}])==[
        {"type":"STRONG","from":2,"length":3}]
    assert literal_max_elements("x",[{"type":"LINK","from":0,"length":1,
                                       "attributes":{"url":"javascript:alert(1)"}}])==[]


@pytest.mark.asyncio
async def test_literal_max_wire_payload_with_real_pymax_service():
    from types import SimpleNamespace as NS
    from pymax.api.messages.service import MessageService
    from pymax.protocol import Opcode
    from app.message_compat import send_literal_max_message
    app=NS(invoke=AsyncMock(return_value=NS(payload={"id":123,"time":1,"type":"USER",
                                                    "chatId":42,"text":"😀**literal**"})))
    service=MessageService(app)
    app.api=NS(messages=service)
    msg=await send_literal_max_message(service,42,"😀**literal**",
                [{"type":"STRONG","from":3,"length":7}],None,reply_to=8)
    assert msg.id==123
    opcode,wire=app.invoke.await_args.args
    assert opcode==Opcode.MSG_SEND
    assert wire["message"]["text"]=="😀**literal**"
    assert wire["message"]["elements"]==[{"type":"STRONG","from":4,"length":7}]
    assert wire["message"]["link"]["messageId"]==8


@pytest.mark.asyncio
async def test_audio_url_fallback_and_call_notification():
    from types import SimpleNamespace as NS
    c=NS(download_audio_url=AsyncMock(return_value="https://i.oneme.ru/audio"),
         download_file=AsyncMock(return_value=b"OggS-test"))
    s=NS(send_voice=AsyncMock(return_value=NS(message_id=7)),send=AsyncMock())
    await _send_attach({"_type":"AUDIO","audioId":12},c,s,"H",thread_id=2,
                       msg=NS(chat_id=42,message_id="5"))
    c.download_audio_url.assert_awaited_once_with(12,42,"5",token=None)
    s.send_voice.assert_awaited_once()
    await _send_attach({"_type":"CALL","callType":"VIDEO","hangupType":"MISSED"},c,s,"H",thread_id=2)
    assert "Видеозвонок — пропущен" in s.send.await_args.args[0]


@pytest.mark.asyncio
async def test_album_is_not_acknowledged_if_one_upload_failed(monkeypatch):
    from app import tg_handler
    upload=AsyncMock(side_effect=[object(),None])
    monkeypatch.setattr(tg_handler,"_upload_media_by_spec",upload)
    c=MagicMock(send_message=AsyncMock())
    result=await tg_handler._deliver_tg_media(MagicMock(),c,42,1000,"",[],[{},{}],
            notify=AsyncMock(),tg_chat_id=-100,tg_message_id=8)
    assert result is False
    c.send_message.assert_not_awaited()


def test_lottie_tgs_and_native_video_sticker():
    from app.message_compat import sticker_asset
    import gzip,json
    raw=json.dumps({"v":"5.5","w":512,"h":512,"fr":60,"ip":0,"op":60,"layers":[]}).encode()
    data,name,kind=sticker_asset(raw)
    assert (name,kind)==("sticker.tgs","sticker")
    assert gzip.decompress(data)==raw
    assert sticker_asset(b"\x1a\x45\xdf\xa3webm")[1:]==("sticker.webm","sticker")
    assert sticker_asset(b"GIF89a")[1:]==("sticker.gif","animation")
    assert sticker_asset(b'{"bad":1}')[1:]==("sticker.json","document")


def test_keyboard_payloads_resolved_from_live_message_not_from_callback():
    from app.message_compat import max_keyboard_markup,find_max_callback
    attach={"_type":"INLINE_KEYBOARD","callbackId":"id","keyboard":{"buttons":[[
        {"type":"LINK","text":"site","url":"https://example.org"},
        {"type":"CALLBACK","text":"Action","payload":"server-value","intent":"default"},
        {"type":"REQUEST_CONTACT","text":"Private"},
        {"type":"LINK","text":"Unsafe","url":"javascript:alert(1)"}]]}}
    buttons=max_keyboard_markup(attach).inline_keyboard[0]
    assert len(buttons)==2 and buttons[0].url=="https://example.org"
    token=buttons[1].callback_data[3:]
    assert "server-value" not in token
    assert find_max_callback([attach],token)==("id","server-value")
    assert find_max_callback([attach],"0"*32) is None
    assert len(max_keyboard_markup(attach,interactive=False).inline_keyboard[0])==1


@pytest.mark.asyncio
async def test_keyboard_callback_revalidates_acl_and_topic():
    from types import SimpleNamespace as NS
    from app.tg_handler import _on_max_keyboard_callback
    query=NS(message=NS(chat_id=-100,message_id=77,message_thread_id=2,is_topic_message=True),
             data="mk:"+"a"*32,answer=AsyncMock())
    u=NS(callback_query=query,effective_user=NS(id=99,is_bot=False))
    store=MagicMock()
    store.chat_for_topic.return_value=42
    client=MagicMock(max_message_pair=AsyncMock(return_value=(88,7)),
                     invoke_max_keyboard_button=AsyncMock(return_value=True))
    ctx=NS(bot_data={"allowed_user_ids":{11,22},"topic_store":store,"max_client":client},
           bot=NS(send_message=AsyncMock()))
    await _on_max_keyboard_callback(u,ctx)
    client.max_message_pair.assert_not_awaited()
    u.effective_user.id=22
    await _on_max_keyboard_callback(u,ctx)
    client.invoke_max_keyboard_button.assert_not_awaited()
    client.max_message_pair.return_value=(42,7)
    await _on_max_keyboard_callback(u,ctx)
    client.invoke_max_keyboard_button.assert_awaited_once_with(42,7,"a"*32)


def test_standalone_custom_emoji_detection():
    from telegram import MessageEntity
    from app.message_compat import standalone_custom_emoji
    entity=MessageEntity("custom_emoji",0,2,custom_emoji_id="123456")
    assert standalone_custom_emoji("😀",[entity])=="123456"
    assert standalone_custom_emoji("😀 text",[entity]) is None


@pytest.mark.asyncio
async def test_custom_emoji_lookup_and_permanent_text_fallback(monkeypatch):
    from app import tg_handler
    from telegram import Sticker
    from types import SimpleNamespace as NS
    sticker=Sticker(file_id="file",file_unique_id="unique",width=512,height=512,
                    is_animated=False,is_video=False,type="custom_emoji",custom_emoji_id="123")
    bot=NS(get_custom_emoji_stickers=AsyncMock(return_value=[sticker]))
    download=AsyncMock(return_value=b"not-webp")
    monkeypatch.setattr(tg_handler,"_download_tg_file_by_id",download)
    c=MagicMock(upload_file=AsyncMock(return_value=object()))
    await _upload_media_by_spec(bot,{"kind":"custom_emoji","custom_emoji_id":"123"},c,42,10000)
    bot.get_custom_emoji_stickers.assert_awaited_once_with(["123"])
    c.upload_file.assert_awaited_once()
    bot.get_custom_emoji_stickers.return_value=[]
    with pytest.raises(tg_handler.TgFileUnavailable):
        await _upload_media_by_spec(bot,{"kind":"custom_emoji","custom_emoji_id":"123"},c,42,10000)


@pytest.mark.asyncio
async def test_reply_own_media_not_discarded():
    from dataclasses import replace
    from tests.test_replies import TestMaxReplyArrivesAsATelegramReply, _max_reply
    client,sender=TestMaxReplyArrivesAsATelegramReply()._setup()
    try:
        # Keep the actual incoming-message/outbox pipeline, mock only I/O.
        client.download_file=AsyncMock(return_value=b"image")
        sender.send_photo=AsyncMock(return_value=MagicMock(message_id=92))
        msg=replace(_max_reply("117000000000000001"),
                    attaches=[{"_type":"PHOTO","baseUrl":"https://i.oneme.ru/photo"}])
        await client._on_message_cb(msg)
        sender.send_photo.assert_awaited_once()
        assert await client.outbox.count()==0
    finally:
        await client.outbox.close()


@pytest.mark.asyncio
async def test_failed_poll_delivery_stays_in_durable_outbox():
    from dataclasses import replace
    from tests.test_replies import TestMaxReplyArrivesAsATelegramReply, _max_reply
    client,sender=TestMaxReplyArrivesAsATelegramReply()._setup()
    try:
        sender.send=AsyncMock(return_value=None)
        sender.send_native_max_poll=AsyncMock(return_value=None)
        msg=replace(_max_reply("117000000000000001"),link={},text="",attaches=[POLL])
        await client._on_message_cb(msg)
        sender.send_native_max_poll.assert_awaited_once()
        assert await client.outbox.count()==1
        pending=await client.outbox.pending()
        assert pending[0].payload["attaches"][0]["pollId"]==9
    finally:
        await client.outbox.close()


def test_keyboard_is_not_filtered_before_delivery():
    from app.max_listener import _meaningful_attaches
    a={"_type":"INLINE_KEYBOARD","keyboard":{"buttons":[]}}
    assert _meaningful_attaches([a,{"_type":"CONTROL"}])==[a]


@pytest.mark.asyncio
async def test_expired_document_url_is_refreshed_once():
    from types import SimpleNamespace as NS
    c=NS(download_file=AsyncMock(side_effect=[None,b"pdf"]),
         resolve_file_url=AsyncMock(return_value="https://i.oneme.ru/new"))
    s=NS(send_document=AsyncMock(return_value=NS(message_id=7)),send=AsyncMock())
    await _send_attach({"_type":"FILE","fileId":12,"name":"a.pdf","url":"https://i.oneme.ru/old"},
                       c,s,"H",thread_id=2,msg=NS(chat_id=42,message_id="5"))
    c.resolve_file_url.assert_awaited_once_with(42,"5",12)
    s.send_document.assert_awaited_once()
    assert s.send_document.await_args.args[0]==b"pdf"


@pytest.mark.asyncio
async def test_incoming_voice_uses_actual_ogg_conversion(monkeypatch):
    from types import SimpleNamespace as NS
    from app import pymax_client
    conv=AsyncMock(return_value=b"OggS-converted")
    monkeypatch.setattr(pymax_client,"_transcode_audio",conv)
    c=NS(download_file=AsyncMock(return_value=b"webm"))
    s=NS(send_voice=AsyncMock(return_value=NS(message_id=7)),send=AsyncMock())
    await _send_attach({"_type":"AUDIO","url":"https://i.oneme.ru/audio"},c,s,"H",thread_id=2)
    conv.assert_awaited_once()
    assert s.send_voice.await_args.args[0]==b"OggS-converted"


def test_real_pymax_media_wire_payloads():
    from pymax.api.messages.payloads import SendMessagePayload, SendMessagePayloadMessage
    from pymax.api.uploads.payloads import VoiceAttachPayload, VideoNoteAttachPayload, AttachFilePayload
    attaches=[VoiceAttachPayload(video_id=12,token="",duration=1000,wave=b"123"),
              VideoNoteAttachPayload(video_id=13,token="test-token",duration=1000),
              AttachFilePayload(file_id=14)]
    frame=SendMessagePayload(chat_id=42,message=SendMessagePayloadMessage(cid=5,elements=[],attaches=attaches))
    items=frame.to_payload()["message"]["attaches"]
    assert items[0]["_type"]=="AUDIO" and items[0]["audioId"]==12
    assert items[1]["_type"]=="VIDEO" and items[1]["videoType"]==1
    assert items[2]["_type"]=="FILE" and items[2]["fileId"]==14


@pytest.mark.parametrize("kind,expected", [("voice","voice_native"),("voice_native",None),("video_note","video"),("video",None),("document",None)])
def test_native_media_fallback_only_for_explicit_rejection(kind,expected):
    from app.tg_handler import _rejected_native_media_fallback
    spec={"kind":kind,"file_id":"original"}
    result=_rejected_native_media_fallback([spec],{"_max_error":{"code":"video.not.found"}})
    assert (result["kind"] if result else None)==expected
    if result:
        assert result["file_id"]=="original"
    assert _rejected_native_media_fallback([spec],{"_max_error":{"message":"timeout"}}) is None
    assert _rejected_native_media_fallback([spec,spec],{"_max_error":{"code":"video.not.found"}}) is None


@pytest.mark.asyncio
async def test_native_note_rejection_delivers_regular_video_once(monkeypatch):
    from app import tg_handler
    client=MagicMock(send_message=AsyncMock(side_effect=[
        {"_max_error":{"code":"video.not.found"}},{"id":123}]))
    upload=AsyncMock(side_effect=["note","video"])
    surface=AsyncMock(return_value=True)
    monkeypatch.setattr(tg_handler,"_upload_media_by_spec",upload)
    monkeypatch.setattr(tg_handler,"_surface_send_result",surface)
    ok=await tg_handler._deliver_tg_media(MagicMock(),client,42,10000,"",[],
        [{"kind":"video_note","file_id":"original"}],notify=AsyncMock(),
        tg_chat_id=-100,tg_message_id=7)
    assert ok
    assert [call.args[1]["kind"] for call in upload.await_args_list]==["video_note","video"]
    assert client.send_message.await_count==2
    surface.assert_awaited_once()


@pytest.mark.asyncio
async def test_image_sent_as_document_keeps_file_format():
    from types import SimpleNamespace as NS
    c=NS(download_file=AsyncMock(return_value=b"png"))
    s=NS(send_document=AsyncMock(return_value=NS(message_id=7)),send_photo=AsyncMock())
    await _send_attach({"_type":"FILE","name":"image.png","url":"https://fd2.oneme.ru/file"},
                       c,s,"H",thread_id=2)
    assert s.send_document.await_args.kwargs["filename"]=="image.png"
    s.send_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_legacy_audio_uses_native_audio_pipeline():
    from types import SimpleNamespace as NS
    c=NS(download_file=AsyncMock(return_value=b"OggS-test"),
         download_audio_url=AsyncMock(return_value="https://v2.oneme.ru/audio"))
    s=NS(send_voice=AsyncMock(return_value=NS(message_id=7)),send=AsyncMock())
    await _send_attach({"_type":"UNSUPPORTED","audioId":12,"token":"test"},c,s,"H",thread_id=2,
                       msg=NS(chat_id=42,message_id="5"))
    c.download_audio_url.assert_awaited_once_with(12,42,"5",token="test")
    s.send_voice.assert_awaited_once()


@pytest.mark.asyncio
async def test_cdn_download_keeps_verified_context_and_signed_url(monkeypatch):
    from types import SimpleNamespace as NS
    from app import pymax_client
    import ssl
    context=ssl.create_default_context()
    raw=NS(_app=NS(api=NS(uploads=NS(ssl_ctx=context))))
    c=PyMaxClient.__new__(PyMaxClient)
    c._client=raw
    c.max_download_bytes=100
    async def chunks(n):
        yield b"file"
    response=NS(status=200,headers={},content=NS(iter_chunked=chunks))
    cm=MagicMock()
    cm.__aenter__=AsyncMock(return_value=response)
    cm.__aexit__=AsyncMock(return_value=False)
    session=NS(get=MagicMock(return_value=cm),close=AsyncMock())
    monkeypatch.setattr(pymax_client.aiohttp,"ClientSession",lambda **kw:session)
    url="https://fd2.oneme.ru/file?r=%2B%2F%3D"
    assert await c.download_file(url)==b"file"
    args,kw=session.get.call_args
    assert str(args[0])==url and kw["ssl"] is context and kw["allow_redirects"] is False
    assert context.check_hostname and context.verify_mode==ssl.CERT_REQUIRED


@pytest.mark.asyncio
async def test_animation_asset_is_preferred_over_thumbnail():
    from types import SimpleNamespace as NS
    import json
    data=json.dumps({"v":"5.5","w":512,"h":512,"fr":60,"ip":0,"op":60,"layers":[]}).encode()
    c=NS(download_file=AsyncMock(return_value=data))
    s=NS(send_sticker=AsyncMock(return_value=NS(message_id=7)),send=AsyncMock(),send_document=AsyncMock())
    await _send_attach({"_type":"STICKER","lottieUrl":"https://v2.oneme.ru/animation",
                        "url":"https://i.oneme.ru/preview"},c,s,"H",thread_id=2)
    c.download_file.assert_awaited_once_with("https://v2.oneme.ru/animation")
    assert s.send_sticker.await_args.kwargs["filename"]=="sticker.tgs"
    s.send_document.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_voice_second_attempt_never_creates_a_document(monkeypatch):
    from app import tg_handler
    client=MagicMock(send_message=AsyncMock(side_effect=[
        {"_max_error":{"code":"video.not.found"}},{"id":123}]))
    upload=AsyncMock(side_effect=["legacy-voice","native-voice"])
    surface=AsyncMock(return_value=True)
    monkeypatch.setattr(tg_handler,"_upload_media_by_spec",upload)
    monkeypatch.setattr(tg_handler,"_surface_send_result",surface)
    notify=AsyncMock()
    ok=await tg_handler._deliver_tg_media(MagicMock(),client,42,10000,"",[],
        [{"kind":"voice","file_id":"original"}],notify=notify,tg_chat_id=-100,tg_message_id=7)
    assert ok
    assert [call.args[1]["kind"] for call in upload.await_args_list]==["voice","voice_native"]
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_native_voice_wrapper_transcodes_and_marks_upstream_route(monkeypatch):
    from app import pymax_client
    from pymax import Voice
    transcode=AsyncMock(return_value=b"OggS-encoded")
    monkeypatch.setattr(pymax_client,"_transcode_audio",transcode)
    client=PyMaxClient.__new__(PyMaxClient)
    voice=await client.upload_audio(b"input",duration=1234,native_protocol=True)
    assert isinstance(voice,Voice)
    assert voice._indie_native_protocol is True
    assert await voice.read()==b"OggS-encoded"
    assert await voice.get_duration()==1234
    transcode.assert_awaited_once()


@pytest.mark.asyncio
async def test_new_poll_registration_does_not_resend_confirmed_poll(monkeypatch):
    from app import tg_handler
    box=MagicMock(watch_poll=AsyncMock(side_effect=RuntimeError("disk error")))
    client=MagicMock(outbox=box,send_message=AsyncMock(return_value={"id":123}))
    monkeypatch.setattr(tg_handler,"_upload_media_by_spec",AsyncMock(return_value=object()))
    monkeypatch.setattr(tg_handler,"_surface_send_result",AsyncMock(return_value=True))
    result=await tg_handler._deliver_tg_media(MagicMock(),client,0,10000,"",[],
        [{"kind":"poll","title":"Q"}],notify=AsyncMock(),tg_chat_id=-100,tg_message_id=7)
    assert result
    box.watch_poll.assert_awaited_once_with(0,123,-100,7)
    client.send_message.assert_awaited_once()


@pytest.mark.asyncio
async def test_max_gif_wire_photo_uses_mp4_not_poster():
    from types import SimpleNamespace as NS
    from pymax.types.domain.attachments import PhotoAttachment
    from app.pymax_client import _attachment_to_dict
    attach = PhotoAttachment.model_validate({
        "_type":"PHOTO","photoId":12,"photoToken":"synthetic","width":256,"height":256,
        "baseUrl":"https://i.oneme.ru/poster.jpg","gif":True,
        "mp4Url":"https://v2.oneme.ru/animation.mp4",
    })
    wire = _attachment_to_dict(attach)
    assert wire["gif"] is True and wire["mp4Url"].endswith(".mp4")
    data = b"\x00\x00\x00\x18ftypmp42" + bytes(16)
    client = NS(download_file=AsyncMock(return_value=data))
    sender = NS(send_animation=AsyncMock(return_value=NS(message_id=7)),
                send_photo=AsyncMock(),send=AsyncMock())
    sent = await _send_attach(wire,client,sender,"H",thread_id=2,chat_id=-100)
    assert sent.message_id==7
    client.download_file.assert_awaited_once_with("https://v2.oneme.ru/animation.mp4")
    sender.send_animation.assert_awaited_once_with(data,caption="H",filename="animation.mp4",
                                                    message_thread_id=2,chat_id=-100)
    sender.send_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_max_gif_uses_original_gif_if_mp4_unavailable():
    from types import SimpleNamespace as NS
    client=NS(download_file=AsyncMock(side_effect=[None,b"GIF89a-content"]))
    sender=NS(send_animation=AsyncMock(return_value=NS(message_id=7)),send_photo=AsyncMock())
    await _send_attach({"_type":"PHOTO","gif":True,
        "mp4Url":"https://v2.oneme.ru/animation","baseUrl":"https://i.oneme.ru/original"},
        client,sender,"H")
    assert sender.send_animation.await_args.kwargs["filename"]=="animation.gif"
    sender.send_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_max_gif_preview_only_is_not_acknowledged_as_photo():
    from types import SimpleNamespace as NS
    client=NS(download_file=AsyncMock(return_value=b"\xff\xd8\xffposter"))
    sender=NS(send_animation=AsyncMock(),send_photo=AsyncMock(),send=AsyncMock())
    result=await _send_attach({"_type":"PHOTO","gif":True,"baseUrl":"https://i.oneme.ru/poster"},
                              client,sender,"H")
    assert result is None
    sender.send_photo.assert_not_awaited()
    sender.send_animation.assert_not_awaited()


@pytest.mark.asyncio
async def test_animated_photo_cannot_be_flattened_in_album():
    from types import SimpleNamespace as NS
    from app.max_listener import _try_send_media_group
    client=NS(download_file=AsyncMock())
    sender=NS(send_media_group=AsyncMock())
    result=await _try_send_media_group(
        [{"_type":"PHOTO","gif":True,"mp4Url":"https://v2.oneme.ru/animation"},
         {"_type":"PHOTO","baseUrl":"https://i.oneme.ru/photo"}],
        client,sender,"H",2,NS(chat_id=42,message_id="5"),-100)
    assert result is None
    client.download_file.assert_not_awaited()
    sender.send_media_group.assert_not_awaited()
