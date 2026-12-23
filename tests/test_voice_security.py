"""Voice conversion must not accept arbitrary demuxers or resolve URLs."""
import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.pymax_client import _transcode_audio, _VOICE_UPLOAD_FORMATS


@pytest.mark.asyncio
async def test_valid_ogg_opus_still_transcodes():
    proc = await asyncio.create_subprocess_exec(
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=0.2",
        "-c:a", "libopus", "-f", "ogg", "pipe:1",
        stdout=asyncio.subprocess.PIPE,
    )
    body, _ = await asyncio.wait_for(proc.communicate(), 15)
    assert proc.returncode == 0 and body.startswith(b"OggS")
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
