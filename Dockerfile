FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    FLUXER_MONITORS_FILE=/app/config/monitors.toml \
    FLUXER_STATE_FILE=/app/data/state.json

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY fluxer_notifier ./fluxer_notifier

HEALTHCHECK --interval=60s --timeout=10s --retries=3 --start-period=10m \
    CMD ["python3", "-m", "fluxer_notifier", "--healthcheck"]

CMD ["python3", "-m", "fluxer_notifier", "--loop"]
