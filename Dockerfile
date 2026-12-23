FROM python:3.12-slim-trixie AS python-base
# Keep the installer patched in both build and runtime layers.
RUN apt-get update && apt-get upgrade -y && rm -rf /var/lib/apt/lists/* \
    && python -m pip install --no-cache-dir --upgrade pip==26.3.1

FROM python-base AS builder
ENV MALLOC_ARENA_MAX=2
WORKDIR /app
# Build the official Pillow 13.0.0 source with the upstream security backport.
# The toolchain and isolated build environment never enter the runtime image.
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc g++ patch libjpeg62-turbo-dev zlib1g-dev libwebp-dev libtiff-dev \
    libopenjp2-7-dev libfreetype6-dev liblcms2-dev \
    && rm -rf /var/lib/apt/lists/*
COPY security/patches/pillow-cve-2026-137940.patch /tmp/pillow.patch
RUN set -eu; \
    python -m venv /tmp/pillow-build; \
    /tmp/pillow-build/bin/pip install --no-cache-dir pip==26.3.1 setuptools==84.2.1 pybind11==3.1.0; \
    printf '%s\n' 'Pillow==13.0.0 --hash=sha256:cdcd1ba258178f7356d74170c9a81ba4eab6a5d55748bc402a5a2a6fe6be3510' > /tmp/pillow-source.txt; \
    /tmp/pillow-build/bin/pip download --no-deps --no-binary=:all: --no-build-isolation --require-hashes -r /tmp/pillow-source.txt -d /tmp; \
    tar -xzf /tmp/pillow-13.0.0.tar.gz -C /tmp; \
    cd /tmp/pillow-13.0.0; \
    patch --batch --forward --fuzz=0 -p1 < /tmp/pillow.patch; \
    /tmp/pillow-build/bin/pip wheel --no-deps --no-build-isolation --no-cache-dir -C parallel=2 -w /tmp/pillow-wheel .; \
    python -m pip install --no-cache-dir --no-index --find-links /tmp/pillow-wheel Pillow==13.0.0; \
    rm -rf /tmp/pillow-build /tmp/pillow-wheel /tmp/pillow-13.0.0*
COPY requirements.txt .
RUN pip install --no-cache-dir --progress-bar off -r requirements.txt

FROM python-base AS base
ENV MALLOC_ARENA_MAX=2 PYTHONUNBUFFERED=1
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg librlottie0-1 libjpeg62-turbo zlib1g libwebp7 libwebpdemux2 libwebpmux3 \
    libtiff6 libopenjp2-7 libfreetype6 liblcms2-2 \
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
RUN groupadd --gid 10001 max2tg && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin max2tg \
    && install -d -m 0700 -o 10001 -g 10001 /app/state /app/logs
ENV HOME=/home/max2tg
USER 10001:10001
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import os,sys,urllib.request; port=os.environ.get('HEALTH_PORT'); sys.exit(0) if not port else sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3).status == 200 else 1)"
CMD ["python", "-m", "app.main"]
