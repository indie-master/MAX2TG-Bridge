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


@pytest.mark.asyncio
async def test_real_tgs_renders_moving_shape():
    # A self-contained synthetic Lottie: a red circle moves horizontally.
    pos={"a":1,"k":[{"t":0,"s":[32,128,0],"e":[220,128,0],
        "i":{"x":0.667,"y":1},"o":{"x":0.333,"y":0}},
        {"t":30,"s":[220,128,0]}]}
    doc={"v":"5.5.0","fr":30,"ip":0,"op":30,"w":256,"h":256,"assets":[],
        "layers":[{"ddd":0,"ind":1,"ty":4,"nm":"moving circle","sr":1,
            "ks":{"o":{"a":0,"k":100},"r":{"a":0,"k":0},"p":pos,
                  "a":{"a":0,"k":[0,0,0]},"s":{"a":0,"k":[100,100,100]}},
            "shapes":[{"ty":"el","p":{"a":0,"k":[0,0]},"s":{"a":0,"k":[40,40]},"d":1},
                      {"ty":"fl","c":{"a":0,"k":[1,0,0,1]},"o":{"a":0,"k":100},"r":1}],
            "ip":0,"op":30,"st":0,"bm":0}]}
    data=gzip.compress(json.dumps(doc).encode())
    gif=await sticker_to_gif(data,"application/x-tgsticker",1000000)
    assert gif
    with Image.open(io.BytesIO(gif)) as im:
        assert im.is_animated and im.n_frames>=2
        first=im.convert("RGB").tobytes()
        im.seek(im.n_frames-1)
        assert first!=im.convert("RGB").tobytes()


@pytest.mark.asyncio
async def test_tgs_external_assets_are_rejected():
    data=gzip.compress(json.dumps({"layers":[],"assets":[{"p":"external.png","u":"/"}]}).encode())
    assert await sticker_to_gif(data,"application/x-tgsticker",1000000) is None


@pytest.mark.asyncio
async def test_static_webp_isolated_conversion():
    from app.sticker_convert import sticker_to_png
    data = io.BytesIO()
    Image.new("RGBA", (16, 16), (255, 0, 0, 128)).save(data, format="WEBP")
    png = await sticker_to_png(data.getvalue(), 100000)
    assert png
    with Image.open(io.BytesIO(png)) as image:
        assert image.format == "PNG"
        assert image.size == (16, 16)
    assert await sticker_to_png(data.getvalue(), 1) is None


@pytest.mark.asyncio
async def test_static_sticker_rejects_wrong_format_and_size():
    from app.sticker_convert import sticker_to_png
    data = io.BytesIO()
    Image.new("RGB", (1, 1)).save(data, format="TIFF")
    assert await sticker_to_png(data.getvalue(), 100000) is None
    assert await sticker_to_png(b"x" * (4 * 1024 * 1024 + 1), 100000) is None
    assert await sticker_to_png(b"not a webp", 100000) is None
