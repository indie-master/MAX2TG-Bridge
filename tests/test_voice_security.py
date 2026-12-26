"""Voice conversion must not accept arbitrary demuxers or resolve URLs."""
import asyncio
import base64
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.pymax_client import _transcode_audio, _VOICE_UPLOAD_FORMATS


@pytest.mark.asyncio
async def test_valid_ogg_opus_still_transcodes():
    body = base64.b64decode((Path(__file__).parent / "fixtures" /
                             "synthetic-opus.ogg.b64").read_bytes(), validate=True)
    assert body.startswith(b"OggS")
    result = await _transcode_audio(body, _VOICE_UPLOAD_FORMATS[0][1])
    assert result and result.startswith(b"OggS")


@pytest.mark.asyncio
async def test_voice_rejects_non_ogg_playlist():
    body = b"#EXTM3U\n#EXTINF:1,\nfile:///tmp/nonexistent\n"
    assert await _transcode_audio(body, _VOICE_UPLOAD_FORMATS[0][1]) is None


@pytest.mark.asyncio
async def test_voice_cancellation_reaps_decoder(monkeypatch):
    started = asyncio.Event()
    proc = MagicMock()
    proc.wait = AsyncMock(return_value=-9)

    async def communicate(_body):
        started.set()
        await asyncio.Event().wait()

    proc.communicate = communicate
    spawn = AsyncMock(return_value=proc)
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr("app.pymax_client._ffmpeg_executable", lambda: "/usr/bin/ffmpeg")
    task = asyncio.create_task(_transcode_audio(b"data", _VOICE_UPLOAD_FORMATS[0][1]))
    await asyncio.wait_for(started.wait(), 3)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    proc.kill.assert_called_once()
    proc.wait.assert_awaited_once()
    argv = spawn.await_args.args
    assert argv[argv.index("-protocol_whitelist") + 1] == "pipe"
    assert argv[argv.index("-f") + 1] == "ogg"
