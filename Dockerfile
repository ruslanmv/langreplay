# syntax=docker/dockerfile:1
# LangReplay's local web app in a container. Built and run by `make start` (compose.yaml); usable alone:
#   docker build -t langreplay:dev .
#   docker run --rm -p 127.0.0.1:7340:7340 -v "$PWD/my-project:/work" langreplay:dev
# Publish the port on 127.0.0.1 only: the app is for this machine.

ARG PYTHON_IMAGE=python:3.12-slim-bookworm

# ---- build: a wheel, with the docs copied in by setup.py ---------------------------------------------------------
FROM ${PYTHON_IMAGE} AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /src
COPY pyproject.toml setup.py MANIFEST.in README.md LICENSE ./
COPY docs ./docs
COPY src ./src
RUN pip wheel --no-deps --wheel-dir /wheels .

# ---- run: the installed package, a non-root user, nothing else ---------------------------------------------------
FROM ${PYTHON_IMAGE}
ARG VERSION=0.1.0
LABEL org.opencontainers.image.title="LangReplay" \
      org.opencontainers.image.description="Replay a real AI agent failure against a new build and see whether the fix worked." \
      org.opencontainers.image.version="${VERSION}" \
      org.opencontainers.image.licenses="Apache-2.0"
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    LANGREPLAY_CONTAINER=1 \
    HOME=/tmp
# git: repair verification extracts the agent's pinned commit (git archive) and applies the patch (git apply).
RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/* \
 && git config --system --add safe.directory '*'
COPY --from=build /wheels /wheels
RUN pip install /wheels/*.whl && rm -rf /wheels \
 && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin langreplay \
 && mkdir -p /work && chown langreplay /work
USER 10001
WORKDIR /work
EXPOSE 7340
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:7340/api/health', timeout=4)"]
ENTRYPOINT ["langreplay"]
CMD ["-C", "/work", "ui", "--host", "0.0.0.0", "--port", "7340"]
