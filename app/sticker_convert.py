"""Bounded conversion of Telegram sticker assets to a real animated GIF."""
import asyncio
import ctypes as C
import gzip
import hashlib
import io
import json
import math
import os
import resource
import shutil
import signal
import sys
import tempfile
from PIL import Image

SIZE = 256
FPS = 15
MAX_SECONDS = 3.1
MAX_INPUT = 4 * 1024 * 1024
MAX_OUTPUT = 8 * 1024 * 1024


def render_tgs(data):
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as src:
        raw = src.read(1_000_001)
    if len(raw) > 1_000_000:
        raise ValueError("oversized Lottie")
    doc = json.loads(raw)
    if not isinstance(doc, dict) or not isinstance(doc.get("layers"), list):
        raise ValueError("invalid Lottie")
    # Telegram TGS is self-contained. Never resolve external assets.
    if any(not isinstance(a, dict) or a.get("p") or a.get("u")
           for a in doc.get("assets", [])):
        raise ValueError("external Lottie asset")
    w,h,fr,ip,op = (float(doc[k]) for k in ("w","h","fr","ip","op"))
    if not all(math.isfinite(v) for v in (w,h,fr,ip,op)) or not (
        0<w<=1024 and 0<h<=1024 and 1<=fr<=60 and 0<=ip<op and
        (op-ip)/fr<=MAX_SECONDS and op<=1000
    ):
        raise ValueError("invalid animation dimensions or duration")
    # Debian's ABI-renamed runtime package installs librlottie.so.0-1.
    try:
        lib = C.CDLL("librlottie.so.0-1")
    except OSError:
        lib = C.CDLL("librlottie.so.0")
    lib.lottie_animation_from_data.argtypes = [C.c_char_p,C.c_char_p,C.c_char_p]
    lib.lottie_animation_from_data.restype = C.c_void_p
    lib.lottie_animation_destroy.argtypes = [C.c_void_p]
    lib.lottie_animation_get_totalframe.argtypes = [C.c_void_p]
    lib.lottie_animation_get_totalframe.restype = C.c_size_t
    lib.lottie_animation_render.argtypes = [C.c_void_p,C.c_size_t,C.POINTER(C.c_uint32),
                                             C.c_size_t,C.c_size_t,C.c_size_t]
    if hasattr(lib,"lottie_init"):
        lib.lottie_init()
    with tempfile.TemporaryDirectory() as directory:
        handle = lib.lottie_animation_from_data(raw,hashlib.sha256(raw).hexdigest().encode(),
                                               os.fsencode(directory))
        if not handle:
            raise ValueError("Lottie renderer refused asset")
        try:
            total = lib.lottie_animation_get_totalframe(handle)
            if not 1<=total<=190:
                raise ValueError("invalid frame count")
            count = max(2, min(47, math.ceil(total/fr*FPS)))
            frames = []
            for i in range(count):
                buf = (C.c_uint32*(SIZE*SIZE))()
                lib.lottie_animation_render(handle,min(total-1,int(i*total/count)),
                                             buf,SIZE,SIZE,SIZE*4)
                # rlottie produces premultiplied BGRA. Composite against
                # white before quantization; GIF cannot retain partial alpha.
                image = Image.frombytes("RGBa",(SIZE,SIZE),bytes(buf),"raw","BGRa").convert("RGBA")
                bg = Image.new("RGBA",image.size,"white")
                bg.alpha_composite(image)
                frames.append(bg.convert("RGB"))
            out = io.BytesIO()
            frames[0].save(out,format="GIF",save_all=True,append_images=frames[1:],
                           loop=0,duration=round(1000*total/fr/count),disposal=2)
            return out.getvalue()
        finally:
            lib.lottie_animation_destroy(handle)


def render_webp(data):
    """Decode only WebP, in the resource-limited worker."""
    with Image.open(io.BytesIO(data), formats=("WEBP",)) as image:
        if image.width * image.height > 4_000_000:
            raise ValueError("sticker too large")
        out = io.BytesIO()
        image.convert("RGBA").save(out, format="PNG")
        return out.getvalue()


async def _convert(data, mime, limit):
    if not data or len(data)>MAX_INPUT or limit <= 0:
        return None
    cmd = [sys.executable,"-m","app.sticker_convert",mime]
    proc = await asyncio.create_subprocess_exec(*cmd,stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
                start_new_session=True)
    try:
        result,_ = await asyncio.wait_for(proc.communicate(data),30)
    except (TimeoutError, asyncio.CancelledError) as exc:
        # The worker may have started FFmpeg; kill the entire isolated
        # process group, even if the group leader has already exited.
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        await proc.wait()
        if isinstance(exc,asyncio.CancelledError):
            raise
        return None
    if proc.returncode or len(result)>min(limit,MAX_OUTPUT):
        return None
    return result


async def sticker_to_png(data, limit):
    result = await _convert(data, "image/webp", limit)
    if result and result.startswith(b"\x89PNG\r\n\x1a\n"):
        return result
    return None


async def sticker_to_gif(data, mime, limit):
    if mime not in ("application/x-tgsticker","video/webm"):
        return None
    result = await _convert(data, mime, limit)
    if not result or not result.startswith((b"GIF87a", b"GIF89a")):
        return None
    try:
        with Image.open(io.BytesIO(result)) as im:
            if not im.is_animated or im.n_frames<2:
                return None
            im.seek(im.n_frames-1)
            im.load()
    except (OSError,ValueError,EOFError):
        return None
    return result


async def _render_webm_worker():
    """Run FFmpeg with inherited resource limits and the worker's pipes."""
    executable = shutil.which("ffmpeg")
    if not executable:
        return 2
    proc = await asyncio.create_subprocess_exec(
        os.path.realpath(executable), "-nostdin", "-hide_banner", "-loglevel", "error",
        "-threads", "1", "-filter_threads", "1", "-max_alloc", "67108864",
        "-protocol_whitelist", "pipe", "-max_pixels", "4194304", "-f", "webm", "-i", "pipe:0",
        "-t", "3.1", "-map", "0:v:0", "-map_metadata", "-1", "-sn", "-dn",
        "-vf", "fps=15,scale=256:256:force_original_aspect_ratio=decrease:flags=lanczos",
        "-an", "-loop", "0", "-fs", str(MAX_OUTPUT), "-f", "gif", "pipe:1")
    return await proc.wait()


if __name__ == "__main__":
    # Native renderer handles untrusted JSON in a killable subprocess.
    resource.setrlimit(resource.RLIMIT_CPU,(15,15))
    resource.setrlimit(resource.RLIMIT_AS,(512*1024*1024,512*1024*1024))
    if len(sys.argv)==2 and sys.argv[1]=="video/webm":
        raise SystemExit(asyncio.run(_render_webm_worker()))
    data = sys.stdin.buffer.read(MAX_INPUT+1)
    if len(data)>MAX_INPUT:
        raise SystemExit(2)
    if len(sys.argv)!=2:
        raise SystemExit(2)
    if sys.argv[1]=="image/webp":
        result = render_webp(data)
    elif sys.argv[1]=="application/x-tgsticker":
        result = render_tgs(data)
    else:
        raise SystemExit(2)
    if len(result)>MAX_OUTPUT:
        raise SystemExit(2)
    sys.stdout.buffer.write(result)
