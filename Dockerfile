# Codetta: self-hosted music metadata editor.
#
#   docker compose up -d          (see docker-compose.yml)
#
# Two stages: "build" installs Codetta into a virtual environment; the final
# image only copies that environment, so no build leftovers ship.

# ---- Build -----------------------------------------------------------------------
FROM python:3.15-alpine AS build

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_ROOT_USER_ACTION=ignore
# The app's environment has no pip of its own: it's installed into from outside.
RUN python -m venv --without-pip /opt/venv
WORKDIR /src

# Install dependencies first (cached until pyproject.toml or uv.lock changes), at exactly the
# versions in uv.lock, the ones Codetta's tests ran against...
COPY pyproject.toml uv.lock ./
COPY tools/lockpins.py ./tools/
RUN mkdir -p src/codetta && touch src/codetta/__init__.py README.md \
    && python tools/lockpins.py uv.lock > /tmp/pins.txt \
    && pip --python /opt/venv/bin/python install -c /tmp/pins.txt . \
    && pip --python /opt/venv/bin/python uninstall -y codetta

# ...then Codetta itself (src/codetta/CHANGELOG.md links to the CHANGELOG.md beside the README).
COPY README.md CHANGELOG.md ./
COPY src ./src
RUN pip --python /opt/venv/bin/python install --no-deps . \
    && find /opt/venv -name "*.dist-info" -prune -o -type d -name tests -prune -exec rm -rf {} + \
    && /opt/venv/bin/python -m compileall -q -j 0 /opt/venv

# Chromaprint's fpcalc for "Identify by sound": the official static build
# (a few MB, instead of Alpine's package, which pulls in all of ffmpeg),
# checked against the SHA-256 GitHub publishes for it.
ARG TARGETARCH
ARG FPCALC_VERSION=1.6.2
RUN case "${TARGETARCH:-$(uname -m)}" in \
      amd64|x86_64) arch=x86_64; sum=c968ad4a0821592a79b158fb2e1f46cbe0a22a0a1dbc0743c67d68e75d15d2bb ;; \
      arm64|aarch64) arch=arm64; sum=3aa1498126ed272d805bc9d081c77965c9e1e1a0891bb112c13b56ef2ad47bad ;; \
      *) echo "No fpcalc build for this CPU (${TARGETARCH:-$(uname -m)})" >&2; exit 1 ;; \
    esac \
    && name="chromaprint-fpcalc-${FPCALC_VERSION}-linux-${arch}" \
    && python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], '/tmp/fpcalc.tgz')" \
         "https://github.com/acoustid/chromaprint/releases/download/v${FPCALC_VERSION}/${name}.tar.gz" \
    && echo "${sum}  /tmp/fpcalc.tgz" | sha256sum -c - \
    && tar -xzf /tmp/fpcalc.tgz -C /tmp \
    && install -m 755 "/tmp/${name}/fpcalc" /usr/local/bin/fpcalc

# ---- ffmpeg, for ReplayGain ----------------------------------------------------------
# A tiny build from ffmpeg's own source (checked against its SHA-256): only the audio
# decoders Codetta needs and the loudness meter (see docker/ffmpeg-configure.sh). A few MB
# instead of Alpine's package, which pulls in every video codec.
FROM python:3.15-alpine AS ffmpeg
ARG FFMPEG_VERSION=9.1
ARG FFMPEG_SHA256=1a4d394ae63d190a526cd052eb4415c156b5c5e2df37efab41a7de0b8fde2433
RUN apk add --no-cache build-base xz lame-dev opus-dev
COPY docker/ffmpeg-configure.sh /tmp/ffmpeg-configure.sh
RUN python -c "import sys, urllib.request; urllib.request.urlretrieve(sys.argv[1], '/tmp/ffmpeg.tar.xz')" \
         "https://ffmpeg.org/releases/ffmpeg-${FFMPEG_VERSION}.tar.xz" \
    && echo "${FFMPEG_SHA256}  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
    && tar -xJf /tmp/ffmpeg.tar.xz -C /tmp \
    && cd "/tmp/ffmpeg-${FFMPEG_VERSION}" \
    && sh /tmp/ffmpeg-configure.sh \
    && make -j"$(nproc)" ffmpeg \
    && strip ffmpeg \
    && install -m 755 ffmpeg /usr/local/bin/ffmpeg

# ---- Runtime -----------------------------------------------------------------------
# Alpine keeps the image small (fits starter hardware); everything Codetta needs
# is pure Python or has musl wheels.
FROM python:3.15-alpine

LABEL org.opencontainers.image.title="Codetta" \
      org.opencontainers.image.description="Self-hosted music library manager and music server: fix tags, match albums on MusicBrainz, organize files, bring in new music, and play it in Subsonic apps" \
      org.opencontainers.image.licenses="AGPL-3.0-or-later" \
      org.opencontainers.image.source="https://github.com/gavndev/codetta"

ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    CODETTA_MUSIC_DIR=/music \
    CODETTA_CONFIG_DIR=/config \
    CODETTA_INBOX_DIR=/inbox \
    CODETTA_PORT=8111 \
    PUID=1000 \
    PGID=1000

# setpriv drops root to PUID:PGID. Then remove what a running app never uses:
# pip and the interpreter's developer tools.
# lame-libs and opus: the encoders ffmpeg uses to convert songs for music apps.
# (python3.* rather than a fixed version: the clean-up silently did nothing after the move to 3.15.)
RUN apk add --no-cache setpriv lame-libs opus \
    && rm -rf /usr/local/lib/python3.*/site-packages/pip* /usr/local/lib/python3.*/ensurepip \
              /usr/local/lib/python3.*/idlelib /usr/local/lib/python3.*/turtledemo \
              /usr/local/lib/python3.*/tkinter /usr/local/lib/python3.*/pydoc_data \
              /usr/local/bin/pip* /usr/local/bin/idle* /usr/local/bin/pydoc*

COPY --from=build /opt/venv /opt/venv
COPY --from=build /usr/local/bin/fpcalc /usr/local/bin/fpcalc
COPY --from=ffmpeg /usr/local/bin/ffmpeg /usr/local/bin/ffmpeg
COPY docker/entrypoint.sh /usr/local/bin/codetta-entrypoint
COPY CHANGELOG.md /opt/codetta/CHANGELOG.md
COPY docker/codetta-admin.sh /usr/local/bin/codetta-admin
RUN chmod 755 /usr/local/bin/codetta-entrypoint /usr/local/bin/codetta-admin \
    && mkdir -p /music /config

# Set only for a build made from unreleased code (--build-arg CODETTA_PREVIEW="preview 1a2b3c4"):
# the app then says it's a preview, so it can't be mistaken for a release. Official builds leave it empty.
# Last, so changing it never rebuilds anything above.
ARG CODETTA_PREVIEW=""
ENV CODETTA_PREVIEW=$CODETTA_PREVIEW

EXPOSE 8111
# busybox wget: far lighter than starting Python every 30 seconds.
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD wget -q -O /dev/null "http://127.0.0.1:${CODETTA_PORT:-8111}/api/health" || exit 1

ENTRYPOINT ["codetta-entrypoint"]
