"""Offline, deterministic, same-runner bridge microbenchmark (not live throughput)."""
import asyncio
import io
import json
import os
import resource
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from PIL import Image
from app.pymax_client import _transcode_audio, _VOICE_UPLOAD_FORMATS
from app.sticker_convert import sticker_to_png, sticker_to_gif


def measure(action, repeats=7):
    elapsed, cpu = [], []
    for _ in range(repeats):
        start = time.perf_counter()
        before = resource.getrusage(resource.RUSAGE_SELF)
        children = resource.getrusage(resource.RUSAGE_CHILDREN)
        action()
        after = resource.getrusage(resource.RUSAGE_SELF)
        child_after = resource.getrusage(resource.RUSAGE_CHILDREN)
        elapsed.append((time.perf_counter() - start) * 1000)
        cpu.append((after.ru_utime + after.ru_stime - before.ru_utime - before.ru_stime
                    + child_after.ru_utime + child_after.ru_stime
                    - children.ru_utime - children.ru_stime) * 1000)
    return {"wall_ms": elapsed, "cpu_ms": cpu,
            "median_wall_ms": statistics.median(elapsed), "median_cpu_ms": statistics.median(cpu)}


def checked_run(*args):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=30).stdout


def sqlite_workload():
    with tempfile.TemporaryDirectory() as tmp:
        with sqlite3.connect(Path(tmp) / "probe.db") as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE probe (id INTEGER PRIMARY KEY, payload TEXT)")
            for i in range(500):
                db.execute("INSERT INTO probe VALUES (?,?)", (i, "x" * 128))
                if i % 25 == 24:
                    db.commit()
            assert db.execute("SELECT COUNT(*) FROM probe").fetchone()[0] == 500
            assert db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        db.close()


async def webp_workload(data):
    result = await sticker_to_png(data, 1_000_000)
    assert result and result.startswith(b"\x89PNG\r\n\x1a\n")


async def webm_workload(data):
    result = await sticker_to_gif(data, "video/webm", 1_000_000)
    assert result and result.startswith(b"GIF")


async def opus_workload(data):
    result = await _transcode_audio(data, _VOICE_UPLOAD_FORMATS[0][1])
    assert result and result.startswith(b"OggS")


def main():
    assert os.getuid() == 10001
    webp = io.BytesIO()
    Image.new("RGBA", (256, 256), (220, 30, 60, 128)).save(webp, format="WEBP")
    webm = checked_run("ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                       "-f", "lavfi", "-i", "testsrc2=size=128x128:rate=15",
                       "-t", "1", "-threads", "1", "-c:v", "libvpx-vp9", "-f", "webm", "pipe:1")
    ogg = checked_run("ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
                      "-f", "lavfi", "-i", "sine=frequency=440:duration=1",
                      "-c:a", "libopus", "-f", "ogg", "pipe:1")
    actions = {
        "import_startup": lambda: checked_run(sys.executable, "-c", "import app.main"),
        "sqlite_500_rows": sqlite_workload,
        "webp_to_png": lambda: asyncio.run(webp_workload(webp.getvalue())),
        "webm_to_gif": lambda: asyncio.run(webm_workload(webm)),
        "opus_transcode": lambda: asyncio.run(opus_workload(ogg)),
    }
    # One unmeasured warmup, then seven samples for each case.
    result = {}
    for name, action in actions.items():
        action()
        result[name] = measure(action)
    result["max_rss_self_kib"] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    result["max_rss_child_kib"] = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    peak = Path("/sys/fs/cgroup/memory.peak")
    result["cgroup_peak_bytes"] = int(peak.read_text()) if peak.is_file() else None
    result["sqlite_version"] = sqlite3.sqlite_version
    result["python_version"] = sys.version
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
