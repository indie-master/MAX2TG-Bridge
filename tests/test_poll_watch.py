from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, MagicMock
import pytest
from app.outbox import Outbox
from app.poll_watch import snapshot, describe_change, check_poll


def poll(anonymous=False, count=1):
    return {"title":"Which?","settings":int(anonymous),"answers":[{"answerId":1,"text":"Yes"}],
            "state":{"total":count,"result":[{"answerId":1,"voteCount":count,
                        "votes":[{"userId":88}] if count else []}]}}


@pytest.mark.asyncio
async def test_named_and_anonymous_vote():
    resolver=NS(resolve_user=AsyncMock(return_value="Alice <B>"))
    old=snapshot(poll(count=0))
    new=snapshot(poll())
    message=await describe_change(old,new,resolver)
    assert "Alice &lt;B&gt;: Yes" in message
    resolver.resolve_user.reset_mock()
    message=await describe_change({},snapshot(poll(True)),resolver)
    assert "Анонимный" in message and "88" not in message
    resolver.resolve_user.assert_not_awaited()
    assert await describe_change(new,new,resolver) is None


@pytest.mark.asyncio
async def test_persistent_watcher_only_updates_after_delivery(tmp_path):
    path=str(tmp_path/"outbox.db")
    box=Outbox(path)
    await box.map_message(-100,7,0,123)
    await box.watch_poll(0,123,-100,7)
    watch=(await box.due_poll_watches())[0]
    store=NS(get_topic=lambda _:2,get_chat_id=lambda _:-100)
    sender=NS(topic_store=store,send=AsyncMock(return_value=None))
    client=NS(outbox=box,fetch_poll_updates=AsyncMock(return_value=poll()),
              resolver=NS(resolve_user=AsyncMock(return_value="Alice")))
    await check_poll(client,sender,watch)
    assert sender.send.await_args.kwargs["reply_to_message_id"]==7
    sender.send.return_value=NS(message_id=9)
    await check_poll(client,sender,watch)
    await box.close()
    box=Outbox(path)
    try:
        conn=await box._poll_watch_conn()
        await conn.execute("UPDATE poll_watch SET checked_at=0")
        await conn.commit()
        watch=(await box.due_poll_watches())[0]
        client.outbox=box
        sender.send.reset_mock()
        await check_poll(client,sender,watch)
        sender.send.assert_not_awaited()
        assert watch[-1]["voters"]=={"88":["1"]}
        store.get_chat_id=lambda _:-101
        client.fetch_poll_updates.reset_mock()
        await check_poll(client,sender,watch)
        client.fetch_poll_updates.assert_not_awaited()
    finally:
        await box.close()


@pytest.mark.asyncio
async def test_hidden_poll_results_still_report_total():
    resolver=NS(resolve_user=AsyncMock())
    original=poll(True,0)
    changed=poll(True,3)
    changed["state"]["result"]=None
    new=snapshot(changed)
    assert new["total"]==3 and new["counts"]=={"1":None}
    result=await describe_change(snapshot(original),new,resolver)
    assert "Всего голосов: 3" in result and "скрыто MAX" in result
    resolver.resolve_user.assert_not_awaited()


@pytest.mark.asyncio
async def test_fresh_poll_query_uses_read_only_opcode_and_strips_anonymous_ids():
    from app.pymax_client import PyMaxClient
    from pymax.protocol import Opcode
    client=PyMaxClient.__new__(PyMaxClient)
    base={**poll(True,0),"pollId":99}
    client.fetch_poll=AsyncMock(return_value=base)
    fresh={**poll(False,2),"pollId":99}
    fresh["state"]["voterPreviewIds"]=[88]
    app=NS(invoke=AsyncMock(return_value=NS(payload={"polls":[fresh]})))
    client._client=NS(_app=app)
    result=await client.fetch_poll_updates(0,123)
    app.invoke.assert_awaited_once_with(Opcode.GET_POLL_UPDATES,
        {"chatId":0,"polls":[{"messageId":123,"pollId":99}]})
    assert result["settings"] & 1
    assert result["state"]["total"]==2
    assert "voterPreviewIds" not in result["state"]
    assert "votes" not in result["state"]["result"][0]
    app.invoke.return_value=NS(payload={"polls":[{**fresh,"pollId":100}]})
    assert await client.fetch_poll_updates(0,123) is None


@pytest.mark.asyncio
async def test_real_photo_model_supports_gif():
    from app.pymax_client import PyMaxClient
    from pymax import Photo
    c=PyMaxClient.__new__(PyMaxClient)
    p=await c.upload_photo(b"GIF89a",filename="sticker.gif",mimetype="image/gif")
    assert isinstance(p,Photo)
    assert p.validate_photo()==("gif","image/gif")
    assert await p.read()==b"GIF89a"
