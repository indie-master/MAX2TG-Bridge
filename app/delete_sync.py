"""Delete only known Telegram copies; do not infer missing messages."""
import asyncio
import logging
from telegram.error import BadRequest

log = logging.getLogger(__name__)


async def delete_copies(bot, chat_id, message_ids):
    """Return failed IDs. Explicit 'not found' is already deleted."""
    failures = []
    for mid in sorted(set(message_ids)):
        try:
            ok = await asyncio.wait_for(bot.delete_message(
                chat_id=chat_id, message_id=mid), timeout=15)
            if ok is not True:
                failures.append(mid)
        except BadRequest as exc:
            if "message to delete not found" not in str(exc).lower():
                failures.append(mid)
        except Exception:
            failures.append(mid)
    if failures:
        log.warning("Telegram deletion incomplete: %d copies remain",len(failures))
    return failures
