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

# Build exactly the Debian security source, including downstream patches.
# Use genuine dpkg metadata so the custom build remains visible to OS scanners.
FROM python-base AS ffmpeg-builder
ARG FFMPEG_DEBIAN_VERSION=7:7.1.6-0+deb13u1
RUN set -eu; \
    sed -i 's/^Types: deb$/Types: deb deb-src/' /etc/apt/sources.list.d/debian.sources; \
    grep -q '^Types: deb deb-srcENV MALLOC_ARENA_MAX=2 PYTHONUNBUFFERED=1
COPY --from=ffmpeg-builder /tmp/max2tg-ffmpeg-minimal.deb /tmp/max2tg-ffmpeg-minimal.deb
RUN apt-get update && apt-get install -y --no-install-recommends /tmp/max2tg-ffmpeg-minimal.deb librlottie0-1 libjpeg62-turbo zlib1g libwebp7 libwebpdemux2 libwebpmux3 \
    libtiff6 libopenjp2-7 libfreetype6 liblcms2-2 \
    && rm -rf /var/lib/apt/lists/* /tmp/max2tg-ffmpeg-minimal.deb \
    && ffmpeg -version && ldd /usr/local/bin/ffmpeg \
    && ! dpkg-query -W libmbedcrypto16 libxml2 2>/dev/null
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
 /etc/apt/sources.list.d/debian.sources; \
    apt-get update; \
    apt-get install -y --no-install-recommends gcc g++ make nasm pkg-config dpkg-dev xz-utils libopus-dev libvpx-dev; \
    mkdir /tmp/ffmpeg-src; \
    cd /tmp/ffmpeg-src; \
    apt-get source "ffmpeg=${FFMPEG_DEBIAN_VERSION}"; \
    src="$(find . -maxdepth 1 -type d -name 'ffmpeg-*' -print -quit)"; \
    test -n "$src"; cd "$src"; \
    test "$(dpkg-parsechangelog -S Version)" = "$FFMPEG_DEBIAN_VERSION"; \
    ./configure --prefix=/usr/local --disable-autodetect --disable-everything \
      --disable-network --disable-shared --enable-static --disable-doc --disable-debug \
      --disable-ffplay --disable-ffprobe --enable-ffmpeg \
      --enable-avdevice --enable-indev=lavfi \
      --enable-protocol=pipe --enable-demuxer=ogg,matroska --enable-muxer=ogg,gif,webm \
      --enable-decoder=opus,vp8,vp9 --enable-parser=opus,vp8,vp9 \
      --enable-encoder=libopus,gif,libvpx_vp9 --enable-libopus --enable-libvpx \
      --enable-filter=scale,fps,format,aformat,aresample,anull,null,trim,atrim,sine,testsrc2; \
    make -j2 ffmpeg; \
    install -D -m 0755 ffmpeg /tmp/ffmpeg-pkg/usr/local/bin/ffmpeg; \
    install -D -m 0644 debian/copyright /tmp/ffmpeg-pkg/usr/share/doc/max2tg-ffmpeg-minimal/copyright; \
    mkdir -p /tmp/ffmpeg-pkg/DEBIAN; \
    printf '%s\n' 'Package: max2tg-ffmpeg-minimal' "Version: ${FFMPEG_DEBIAN_VERSION}+max2tg1" \
      "Source: ffmpeg (${FFMPEG_DEBIAN_VERSION})" "Architecture: $(dpkg --print-architecture)" \
      'Maintainer: MAX2TG Bridge maintainers' 'Depends: libc6, libopus0, libvpx9' \
      'Description: Minimal FFmpeg build for MAX2TG voice and sticker media' \
      > /tmp/ffmpeg-pkg/DEBIAN/control; \
    dpkg-deb --root-owner-group --build /tmp/ffmpeg-pkg /tmp/max2tg-ffmpeg-minimal.deb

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
