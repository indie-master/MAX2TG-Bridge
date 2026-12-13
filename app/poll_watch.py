"""Monitor MAX copies of Telegram polls using the confirmed message pair."""
import asyncio
import logging
from html import escape

log = logging.getLogger(__name__)


def snapshot(poll):
    from app.message_compat import poll_flags, poll_answers, answer_id
    labels = {str(answer_id(a)): str(a.get("text") or "—")[:180]
              for a in poll_answers(poll) if type(answer_id(a)) is int}
    state = poll.get("state")
    if not isinstance(state,dict) or type(state.get("total")) is not int:
        return None
    rows = state.get("result")
    visible = isinstance(rows,list)
    if not visible:
        rows=[]
    anonymous=bool(poll_flags(poll)&1)
    counts={k: (0 if state["total"]==0 else None) for k in labels}
    voters={}
    for row in rows:
        if not isinstance(row,dict):
            continue
        key=str(answer_id(row))
        n=row.get("voteCount",row.get("vote_count"))
        if key not in labels or type(n) is not int or n<0:
            continue
        counts[key]=n
        if anonymous:
            continue
        votes = row.get("votes")
        for vote in votes if isinstance(votes,list) else []:
            if isinstance(vote,dict):
                user=vote.get("userId",vote.get("user_id"))
                if type(user) is int:
                    voters.setdefault(str(user),[]).append(key)
    return {"title":str(poll.get("title") or "Опрос")[:180],"anonymous":anonymous,
            "closed":bool(poll_flags(poll)&8),"labels":labels,"counts":counts,
            "total":state["total"],"voters":{u:sorted(set(a)) for u,a in voters.items()}}


async def describe_change(old,new,resolver):
    if old==new:
        return None
    lines=["📊 <b>Голосование в MAX</b>",escape(new["title"])]
    if new["anonymous"]:
        lines.append("Анонимный опрос.")
    else:
        previous=old.get("voters",{})
        changed=[(u,answers) for u,answers in new["voters"].items()
                 if previous.get(u)!=answers]
        for user,answers in changed[:12]:
            try:
                name=await asyncio.wait_for(resolver.resolve_user(int(user)),3)
            except Exception:
                name=user
            choices=", ".join(new["labels"][a] for a in answers if a in new["labels"])
            lines.append(escape(str(name)[:100])+": "+escape(choices[:300]))
        if len(changed)>12:
            lines.append(f"Других изменившихся голосов: {len(changed)-12}")
        # Never infer identities or removed votes from truncated voter lists.
        if not changed and old.get("counts")!=new["counts"]:
            lines.append("Результаты изменились. Имена новых участников не предоставлены MAX.")
    for key,label in list(new["labels"].items())[:12]:
        count=new["counts"].get(key)
        lines.append(escape(label[:100])+": "+(str(count) if count is not None else "скрыто MAX"))
    lines.append("Всего голосов: "+str(new["total"]))
    if new["closed"]:
        lines.append("Опрос закрыт.")
    # Bound HTML without cutting a tag or escaping sequence.
    final=[]
    size=0
    for line in lines:
        if size+len(line)+1>3600:
            final.append("…")
            break
        final.append(line)
        size+=len(line)+1
    return "\n".join(final)


async def check_poll(client,sender,watch):
    mc,mid,tc,tm,old=watch
    # Do not publish results into a reassigned/deleted forum topic.
    thread=sender.topic_store.get_topic(mc)
    target=sender.topic_store.get_chat_id(mc)
    if thread is None or target is None or int(target)!=int(tc):
        return
    pair=await client.outbox.max_pair_for(tc,tm)
    if pair is None or tuple(map(str,pair))!=(str(mc),str(mid)):
        return
    poll=await client.fetch_poll_updates(mc,mid)
    new=snapshot(poll) if poll else None
    if new is None:
        return
    # Empty baseline for a newly created poll, including zero counts.
    if not old and not new["total"] and not new["closed"]:
        await client.outbox.update_poll_watch(mc,mid,tc,tm,new)
        return
    message=await describe_change(old,new,client.resolver)
    if message is not None:
        sent=await sender.send(message,chat_id=tc,message_thread_id=thread,
                               reply_to_message_id=tm)
        if sent is None:
            return
    await client.outbox.update_poll_watch(mc,mid,tc,tm,new)


async def run_poll_watch(client,sender):
    while True:
        await asyncio.sleep(20)
        if not client.is_connected:
            continue
        try:
            for watch in await client.outbox.due_poll_watches():
                try:
                    await asyncio.wait_for(check_poll(client,sender,watch),30)
                except Exception as exc:
                    log.warning("MAX poll refresh failed: %s",type(exc).__name__)
        except Exception as exc:
            log.warning("Poll watcher sweep failed: %s",type(exc).__name__)
