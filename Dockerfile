# Stock Sage: website + 24x7 monitor + Telegram bot in one container.
#   docker compose up -d --build        (or let Render build it: render.yaml)
# Works on x86-64 and ARM64 (e.g. Oracle Cloud's free Ampere VM).

FROM python:3.13-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Asia/Kolkata \
    HOST=0.0.0.0 \
    PORT=8000 \
    DATA_DIR=/data

WORKDIR /app

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY stocksage ./stocksage
COPY web ./web

RUN useradd --system --uid 10001 --home-dir /app stocksage \
 && mkdir -p /data && chown stocksage /data
USER stocksage

VOLUME ["/data"]
EXPOSE 8000

HEALTHCHECK --interval=60s --timeout=5s --start-period=30s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/health' % os.environ.get('PORT', '8000'), timeout=4)" || exit 1

CMD ["python", "-m", "stocksage"]
