FROM python:3.12-slim-bookworm

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/packages:/app/apps \
    TESSERACT_CMD=/usr/bin/tesseract

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        ca-certificates \
        tesseract-ocr \
        tesseract-ocr-eng \
        fonts-dejavu-core \
        libglib2.0-0 \
        libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install third-party dependencies in a cached layer before copying source.
COPY pyproject.toml README.md ./
RUN python -c "import tomllib; p=tomllib.load(open('pyproject.toml','rb')); print('\n'.join(p['build-system']['requires'] + p['project']['dependencies'] + p['project']['optional-dependencies']['dev']))" > /tmp/requirements.txt \
    && pip install --no-cache-dir --retries 15 --timeout 120 -r /tmp/requirements.txt

COPY packages ./packages
COPY apps ./apps
COPY tests ./tests
COPY vendor ./vendor
COPY alembic.ini ./
COPY migrations ./migrations

RUN pip install --no-cache-dir --no-build-isolation --no-deps -e . \
    && useradd --create-home --uid 10001 appuser \
    && mkdir -p /data/storage \
    && chown -R appuser:appuser /app /data

USER appuser

CMD ["python", "-m", "worker.main"]
