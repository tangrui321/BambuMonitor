# Bambu Deck v3 — LAN-only monitor, control desk and HLS live output.
# 注意：刻意不声明外部 syntax 前端，避免 BuildKit 先去 docker.io 拉取 docker/dockerfile 镜像。
# 国内网络容易卡在 resolve image config；本 Dockerfile 只用内置标准语法。
# 默认沿用旧版已验证可拉取的 DaoCloud 镜像引用；仍可用 --build-arg BASE_IMAGE=... 覆盖。
ARG BASE_IMAGE=docker.m.daocloud.io/library/python:3.13-slim-bookworm
FROM ${BASE_IMAGE}

LABEL org.opencontainers.image.title="Bambu Deck" \
      org.opencontainers.image.version="3.12.2" \
      org.opencontainers.image.description="LAN-only Bambu Lab print cockpit with HLS live output"

ARG APT_MIRROR=https://mirrors.aliyun.com/debian
ARG APT_SECURITY_MIRROR=https://mirrors.aliyun.com/debian-security
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TZ=Asia/Shanghai \
    BAMBU_HOST=0.0.0.0 \
    BAMBU_PORT=8770 \
    BAMBU_CONFIG=/config/config.json \
    BAMBU_LOG=/config/bambu-monitor.log \
    BAMBU_LIVE_DIR=/tmp/bambu-deck-live \
    BAMBU_HWACCEL=none
WORKDIR /app
# Debian ffmpeg includes libx264 (required for HLS/RTMP/SRT) and RTSPS support.
# A failed ffmpeg install does not break telemetry/control; the UI reports media unavailable.
RUN set -eu; \
    rm -f /etc/apt/sources.list.d/debian.sources; \
    if [ -n "$APT_MIRROR" ]; then \
        printf 'deb %s bookworm main\ndeb %s bookworm-updates main\ndeb %s bookworm-security main\n' \
            "$APT_MIRROR" "$APT_MIRROR" "$APT_SECURITY_MIRROR" > /etc/apt/sources.list; \
    fi; \
    if ! apt-get update -o Acquire::Retries=3 -o Acquire::http::Timeout=25 -o Acquire::https::Timeout=25; then \
        echo "当前 apt 源不可用，改用 Debian 官方源重试"; \
        printf 'deb https://deb.debian.org/debian bookworm main\ndeb https://deb.debian.org/debian bookworm-updates main\ndeb https://deb.debian.org/debian-security bookworm-security main\n' \
            > /etc/apt/sources.list; \
        apt-get update -o Acquire::Retries=3 -o Acquire::http::Timeout=25 -o Acquire::https::Timeout=25 \
            || echo "官方源同样不可用"; \
    fi; \
    apt-get install -y --no-install-recommends ffmpeg ca-certificates \
        || echo "警告：ffmpeg 安装失败，相机/HLS 不可用（状态与温控仍可用）"; \
    apt-get install -y --no-install-recommends i965-va-driver libva-utils \
        || echo "提示：未安装可选 VAAPI 驱动（默认软解，不受影响）"; \
    rm -rf /var/lib/apt/lists/*; \
    mkdir -p /config /tmp/bambu-deck-live; \
    if ffmpeg -version >/dev/null 2>&1; then \
        echo "ffmpeg: $(ffmpeg -version | head -1)"; \
        ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx264 && echo "H.264 encoder libx264: OK" || echo "警告：ffmpeg 缺少 libx264，HLS/推流不可用"; \
    else \
        echo "!! 容器内没有 ffmpeg：相机与 HLS 不可用，请检查 apt 输出"; \
    fi
COPY bambu_monitor.py ./
COPY bambu_deck ./bambu_deck
COPY web ./web
EXPOSE 8770
HEALTHCHECK --interval=30s --timeout=5s --start-period=12s --retries=3 \
  CMD python -c "import json,os,urllib.request; p=os.environ.get('BAMBU_PORT','8770'); d=json.load(urllib.request.urlopen('http://127.0.0.1:'+p+'/api/health',timeout=4)); raise SystemExit(0 if d.get('ok') else 1)"
CMD ["python", "bambu_monitor.py", "--no-browser"]