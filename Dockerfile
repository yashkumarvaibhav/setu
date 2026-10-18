FROM ghcr.io/astral-sh/uv:0.8.22 AS uv
FROM python:3.12-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/setu
RUN apt-get update && apt-get install -y --no-install-recommends iproute2 procps \
    tesseract-ocr=5.3.0-2 tesseract-ocr-eng=1:4.1.0-2 tesseract-ocr-osd=1:4.1.0-2 \
    && rm -rf /var/lib/apt/lists/*
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY src ./src
COPY config ./config
COPY docs ./docs
COPY bin ./bin
ENV PATH="/opt/setu/.venv/bin:$PATH" PYTHONPATH="/opt/setu/src" \
    PYTHONUNBUFFERED=1 UV_NO_SYNC=1
ENTRYPOINT ["python", "-m", "manage.container"]
