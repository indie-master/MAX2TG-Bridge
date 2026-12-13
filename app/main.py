import asyncio
import concurrent.futures
import contextlib
import logging
import os
import signal
import threading
from concurrent.futures import ThreadPoolExecutor
from logging.handlers import RotatingFileHandler

from telegram import Update

from app.config import load_settings
from app.health import start_health_server
from app.max_listener import create_pymax_client
from app.outbox_retry import run_outbox_retry_loop
from app.poll_watch import run_poll_watch
from app.pymax_auth import ManualAuthRequired, manual_auth_allowed, require_saved_session
from app.tg_handler import build_tg_app
from app.tg_sender import TelegramSender, retry_until_reachable
from app.topics import TopicStore

threading.stack_size(524288)

log = logging.getLogger("max2tg")


class _SyncExecutor(ThreadPoolExecutor):
    """ThreadPoolExecutor that runs callables synchronously without spawning threads.

    Python 3.12 requires set_default_executor() to receive a ThreadPoolExecutor,
    so we subclass it and override submit() to bypass _adjust_thread_count().
    Used on low-resource servers where the OS cannot create new threads.
    DNS resolution (getaddrinfo) will block the event loop for a few ms,
    which is acceptable for a single-user forwarding bot.
    """

    def submit(self, fn, /, *args, **kwargs):
        f: concurrent.futures.Future = concurrent.futures.Future()
        try:
            f.set_result(fn(*args, **kwargs))
        except Exception as exc:
            f.set_exception(exc)
        return f


async def bring_up_telegram(sender, start_polling) -> None:
    """Connect to Telegram, however long it takes, off the startup path.

    Waiting for Telegram inline used to hold up the MAX listener, so an
    unreachable proxy meant MAX was never connected either: messages sent
    to MAX during the outage weren't received, weren't queued in the
    outbox, and were simply missed. The two sides are independent — MAX
    runs from the start, and whatever it delivers waits in the outbox
    until Telegram answers again.
    """
    await retry_until_reachable("bot startup", sender.connect)
    if start_polling is not None:
        await retry_until_reachable("polling startup", start_polling)
        log.info("Telegram polling started (reply → Max enabled)")


async def main():
    loop = asyncio.get_running_loop()
    loop.set_default_executor(_SyncExecutor())

    settings = load_settings()

    level = logging.DEBUG if settings.debug else logging.INFO
    fmt = logging.Formatter("%(asctime)s [%(name)s] %(levelname)s: %(message)s")

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(fmt)

    log_dir = os.environ.get("LOG_DIR", "logs")
    os.makedirs(log_dir, exist_ok=True)
    file_handler = RotatingFileHandler(
        filename=os.path.join(log_dir, "max2tg.log"),
        maxBytes=10 * 1024 * 1024,  # 10 MB
        backupCount=5,
        encoding="utf-8",
    )
    file_handler.setFormatter(fmt)

    logging.basicConfig(level=level, handlers=[console_handler, file_handler], force=True)
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.WARNING if not settings.debug else logging.DEBUG)

    _version_path = os.path.join(os.path.dirname(__file__), "..", "VERSION")
    try:
        with open(_version_path, encoding="utf-8") as f:
            _version = f.read().strip()
    except OSError:
        _version = "unknown"
    log.info("MAX2TG-Bridge v%s", _version)
    log.info("Debug mode: %s", "ON" if settings.debug else "OFF")

    if settings.tg_proxy:
        log.info("Using Telegram proxy: %s", settings.tg_proxy.split("@")[-1])

    if settings.reply_enabled and not settings.tg_allowed_user_ids:
        log.error("TG_ALLOWED_USER_IDS must be set when replies are enabled; stopping safely")
        await asyncio.Event().wait()
        return

    if not manual_auth_allowed():
        try:
            require_saved_session(settings)
        except ManualAuthRequired as exc:
            log.error("%s", exc)
            await asyncio.Event().wait()
            return

    os.makedirs(settings.state_dir, exist_ok=True)
    topic_store = TopicStore(os.path.join(settings.state_dir, "topics.json"))

    sender = TelegramSender(settings.tg_bot_token, settings.tg_chat_id, topic_store,
                            proxy_url=settings.tg_proxy, chat_routes=settings.chat_routes,
                            max_upload_bytes=settings.tg_upload_mb * 1024 * 1024,
                            status_chat_id=settings.tg_status_chat_id)

    client = create_pymax_client(settings, sender)
    log.info(
        "Using PyMax (auth=%s, session=%s/%s)",
        settings.max_pymax_auth,
        settings.max_pymax_work_dir,
        settings.max_pymax_session_name,
    )

    health_runner = None
    if settings.health_port:
        health_runner = await start_health_server(client, settings.health_port)

    tg_app = None
    if settings.reply_enabled:
        tg_app = build_tg_app(settings.tg_bot_token, client, settings.tg_chat_id,
                              topic_store, allowed_user_ids=settings.tg_allowed_user_ids,
                              proxy_url=settings.tg_proxy,
                              max_upload_bytes=settings.max_download_mb * 1024 * 1024,
                              allow_message_delete=settings.allow_message_delete,
                              allow_chat_delete=settings.allow_chat_delete,
                              allow_message_edit=settings.allow_message_edit)

        async def _start_polling() -> None:
            # Each step guarded: a retry runs this again, and starting an
            # Application (or an Updater) that is already running raises.
            await tg_app.initialize()
            if not tg_app.running:
                await tg_app.start()
            if tg_app.updater.running:
                return
            await tg_app.updater.start_polling(
                # Never drop what Telegram held for us: messages sent while
                # the bridge was down (it keeps them ~24h) are exactly the
                # ones that must still reach MAX.
                drop_pending_updates=False,
                allowed_updates=Update.ALL_TYPES,
                # Keep retrying the initial getUpdates too: the proxy can
                # still be coming up while we get this far.
                bootstrap_retries=-1,
            )
    else:
        log.info("Reply to Max disabled (REPLY_ENABLED=false)")

    telegram_task = asyncio.create_task(
        bring_up_telegram(sender, None if tg_app is None else _start_polling)
    )

    log.info("Starting Max listener...")
    max_upload_bytes = settings.max_download_mb * 1024 * 1024
    outbox_retry_task = asyncio.create_task(
        run_outbox_retry_loop(client, sender, max_upload_bytes)
    )
    poll_task = asyncio.create_task(run_poll_watch(client,sender))
    fatal = False
    try:
        while True:
            await client.run()
            log.warning("MAX connection closed; reconnecting in 10 seconds")
            await asyncio.sleep(10)
    except Exception:
        fatal = True
        log.exception("MAX stopped; automatic reauthentication is disabled")
        try:
            await asyncio.wait_for(sender.broadcast(
                "❌ <b>Max:</b> подключение остановлено. Требуется проверка оператором."
            ), timeout=10)
        except Exception:
            log.warning("Could not notify Telegram about MAX failure")
    finally:
        log.info("Shutting down...")
        for task in (telegram_task, outbox_retry_task, poll_task):
            task.cancel()
        await asyncio.gather(telegram_task, outbox_retry_task, poll_task, return_exceptions=True)
        with contextlib.suppress(Exception):
            await client.close()
        if tg_app:
            if tg_app.updater and tg_app.updater.running:
                with contextlib.suppress(Exception):
                    await tg_app.updater.stop()
            if tg_app.running:
                with contextlib.suppress(Exception):
                    await tg_app.stop()
            with contextlib.suppress(Exception):
                await tg_app.shutdown()
        if health_runner:
            with contextlib.suppress(Exception):
                await health_runner.cleanup()
        with contextlib.suppress(Exception):
            await sender.stop()
        with contextlib.suppress(Exception):
            await client.outbox.close()

    if fatal:
        if manual_auth_allowed():
            raise SystemExit(1)
        # Keep the container unhealthy but alive. Docker must not retry an
        # authentication error indefinitely; a deliberate restart is required.
        await asyncio.Event().wait()


async def _run():
    task = asyncio.current_task()
    loop = asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM, task.cancel)
    try:
        await main()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)


if __name__ == "__main__":
    try:
        asyncio.run(_run())
    except (KeyboardInterrupt, asyncio.CancelledError):
        log.info("Stopped.")
