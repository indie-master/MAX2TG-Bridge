import sqlite3
from pathlib import Path
import pytest
from app.config import Settings
from app.pymax_auth import SavedSessionOnly, ManualAuthRequired, require_saved_session


@pytest.mark.asyncio
async def test_auth_guard_never_requests_sms_or_qr():
    with pytest.raises(ManualAuthRequired):
        await SavedSessionOnly().authenticate(None)


def test_session_guard(tmp_path):
    settings = Settings(tg_bot_token="tg", tg_chat_id="-100",
                        max_pymax_work_dir=str(tmp_path), max_pymax_session_name="session.db")
    with pytest.raises(ManualAuthRequired):
        require_saved_session(settings)
    with sqlite3.connect(tmp_path / "session.db") as db:
        db.execute("CREATE TABLE sessions (token TEXT)")
    with pytest.raises(ManualAuthRequired):
        require_saved_session(settings)
    with sqlite3.connect(tmp_path / "session.db") as db:
        db.execute("INSERT INTO sessions VALUES ('test-only')")
    require_saved_session(settings)

def test_destructive_handlers_are_not_registered():
    from unittest.mock import MagicMock
    from app.tg_handler import build_tg_app, _cmd_rm, _cmd_del_max, _on_del_max_callback, _on_topic_edit

    app = build_tg_app("123:abc", MagicMock(), "-100", MagicMock(),
                       allowed_user_ids={111, 222})
    callbacks = {handler.callback for handlers in app.handlers.values() for handler in handlers}
    assert {_cmd_rm, _cmd_del_max, _on_del_max_callback, _on_topic_edit}.isdisjoint(callbacks)
    assert app.bot_data["allowed_user_ids"] == frozenset({111, 222})
