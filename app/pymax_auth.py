from contextlib import closing
import io
import logging
import os
import sqlite3
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import qrcode

from app.config import Settings

if TYPE_CHECKING:
    from app.pymax_client import PyMaxClient

log = logging.getLogger(__name__)


def _qr_fill_char() -> str:
    """'#' has visible gaps inside the glyph itself (it's a hash, not a
    fill), which hurts contrast enough that some cameras fail to scan
    it. A real solid block ('█', U+2588) scans far more reliably — use
    it whenever the log stream can actually encode it, since under
    systemd without PYTHONUTF8=1/a UTF-8 locale, stderr may still be
    stuck on ASCII and raising here would break the whole QR log."""
    encoding = getattr(sys.stderr, "encoding", None) or "ascii"
    try:
        "█".encode(encoding)
        return "█"
    except (LookupError, UnicodeEncodeError):
        return "#"


class ManualAuthRequired(RuntimeError):
    """No usable saved MAX session; operator action is required."""


def manual_auth_allowed() -> bool:
    return os.environ.get("MAX_ALLOW_INTERACTIVE_AUTH") == "1" and sys.stdin.isatty()


class SavedSessionOnly:
    async def authenticate(self, app):
        raise ManualAuthRequired("MAX saved session unavailable; automatic authentication is disabled")


def require_saved_session(settings: Settings) -> None:
    """Check only presence, never log or return the credential."""
    path = Path(settings.max_pymax_work_dir) / settings.max_pymax_session_name
    try:
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            present = db.execute(
                "SELECT 1 FROM sessions WHERE token IS NOT NULL AND length(token) > 0 LIMIT 1"
            ).fetchone()
    except sqlite3.Error:
        present = None
    if not present:
        raise ManualAuthRequired("MAX saved session unavailable; use explicit interactive authentication")


class EnvPasswordProvider:
    def __init__(self, password: str):
        self._password = password

    async def get_password(self, hint: str | None = None) -> str:
        return self._password


class LogQrHandler:
    """Shows the login QR code as a real PNG broadcast to Telegram (via
    ``bridge_client.notify_qr``, see app/pymax_client.py) — much more
    reliably scannable than terminal ASCII art — and also logs it
    through the app's own logger as a fallback for when Telegram isn't
    reachable yet.

    The ASCII fallback deliberately avoids pymax's own
    ``ConsoleQrHandler``, which writes cp437 half-block chars straight
    to stdout and can throw ``UnicodeEncodeError`` under systemd's
    default (non-UTF-8) locale. This picks the most solid character the
    log stream can actually encode (see ``_qr_fill_char``) instead.
    """

    def __init__(self, bridge_client: "PyMaxClient | None" = None):
        self._bridge_client = bridge_client

    async def show_qr(self, qr_url: str) -> None:
        qr = qrcode.QRCode(border=2)
        qr.add_data(qr_url)
        qr.make(fit=True)

        fill = _qr_fill_char() * 2
        empty = "  "

        log.warning("PyMax QR authorization URL: %s", qr_url)
        for row in qr.modules:
            # 2 chars wide, 1 line tall per module: a monospace glyph is
            # roughly twice as tall as it is wide, so this (not doubling
            # the line too) is what keeps modules square instead of
            # rendering as tall rectangles that break scanning.
            log.warning("".join(fill if cell else empty for cell in row))

        if self._bridge_client is None:
            return
        try:
            img = qr.make_image()
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            await self._bridge_client.notify_qr(qr_url, buf.getvalue())
        except Exception:
            log.exception("Failed to render/send QR PNG; ASCII log above is the fallback")


def build_pymax_client(settings: Settings, bridge_client: "PyMaxClient | None" = None):
    """Build a PyMax client for the configured primary auth flow.

    Imports stay local so configuration errors remain easy to diagnose.
    ``bridge_client`` (optional) lets the QR handler broadcast the code
    via ``bridge_client.notify_qr`` instead of only logging it.
    """
    try:
        from pymax import Client, ExtraConfig, SyncOverrides, WebClient
    except ImportError as exc:
        raise RuntimeError(
            "PyMax requires maxapi-python to be installed."
        ) from exc

    extra_config = ExtraConfig(
        relogin=False,
        reconnect_delay=10.0,
        password_max_attempts=1,
        proxy=settings.tg_proxy,
        log_level="DEBUG" if settings.debug else "INFO",
        # A login normally asks MAX only for what changed since the
        # previous one (pymax keeps the markers in the session file), so
        # the chats and contacts it returns are a partial list. A marker
        # is a point in time, and 0 — everything since the start — asks
        # for both in full on every login; the bridge stores them
        # (app/outbox.py). Not -1: that is "send none", the marker pymax
        # itself sends with contacts switched off, and MAX answered it
        # with an empty contact list.
        sync=SyncOverrides(chats_sync=0, contacts_sync=0),
    )

    auth_flow = None if manual_auth_allowed() else SavedSessionOnly()

    if settings.max_pymax_auth == "qr":
        return WebClient(
            work_dir=settings.max_pymax_work_dir,
            session_name=settings.max_pymax_session_name,
            extra_config=extra_config,
            qr_provider=LogQrHandler(bridge_client),
            auth_flow=auth_flow,
        )

    if not settings.max_phone:
        raise RuntimeError("MAX_PYMAX_AUTH=sms requires MAX_PHONE.")

    password_provider = (
        EnvPasswordProvider(settings.max_2fa_password)
        if settings.max_2fa_password
        else None
    )
    return Client(
        phone=settings.max_phone,
        work_dir=settings.max_pymax_work_dir,
        session_name=settings.max_pymax_session_name,
        extra_config=extra_config,
        password_provider=password_provider,
        auth_flow=auth_flow,
    )
