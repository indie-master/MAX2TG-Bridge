import asyncio
import gzip
import io
import json
from PIL import Image
import pytest
from app.sticker_convert import sticker_to_gif


@pytest.mark.asyncio
async def test_real_webm_to_animated_gif():
    p=await asyncio.create_subprocess_exec("ffmpeg","-hide_banner","-loglevel","error",
        "-f","lavfi","-i","testsrc2=size=64x64:rate=15","-t","0.5","-c:v","libvpx-vp9",
        "-threads","1","-f","webm","pipe:1",stdout=asyncio.subprocess.PIPE)
    data,_=await p.communicate()
    assert p.returncode==0
    gif=await sticker_to_gif(data,"video/webm",1000000)
    assert gif
    with Image.open(io.BytesIO(gif)) as im:
        assert im.is_animated and im.n_frames>=2


@pytest.mark.asyncio
async def test_bad_animation_is_not_sent_as_gif():
    assert await sticker_to_gif(b"bad","application/x-tgsticker",100000) is None
