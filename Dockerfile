FROM python:3.12-slim AS python-base
# Keep the installer patched in both build and runtime layers.
RUN python -m pip install --no-cache-dir --upgrade pip==26.3.1

FROM python-base AS builder
ENV MALLOC_ARENA_MAX=2
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --progress-bar off -r requirements.txt

FROM python-base AS base
ENV MALLOC_ARENA_MAX=2 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg librlottie0-1 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=builder /usr/local/lib/python3.12/site-packages/ /usr/local/lib/python3.12/site-packages/
COPY app /app/app
COPY VERSION /app/VERSION
RUN python -m pip check && python -c "from importlib.metadata import version; assert version('pip') == '26.3.1'; import pydantic_core._pydantic_core, pymax; from app.pymax_client import PyMaxClient"

FROM base AS test
COPY tests /app/tests
COPY conftest.py pytest.ini /app/
RUN pip install --no-cache-dir pytest pytest-asyncio pytest-timeout
# pytest can finish while upstream tests leave an aiosqlite worker alive.
# Preserve the actual pytest return code, bypass only interpreter shutdown,
# and bound the whole suite in case pytest itself fails to return.
RUN --network=none timeout -k 5s 90s python -c "import os, sys, pytest; rc = pytest.main(['-q', '--timeout=45']); sys.stdout.flush(); sys.stderr.flush(); os._exit(int(rc))"

FROM base AS runtime
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os,sys,urllib.request; port=os.environ.get('HEALTH_PORT'); sys.exit(0) if not port else sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3).status == 200 else 1)"
CMD ["python", "-m", "app.main"]
