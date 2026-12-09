# Multi-stage Dockerfile for FastAPI Control Plane
FROM python:3.12-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Install system dependencies
RUN apt-get update && apt-get upgrade -y && apt-get install -y --no-install-recommends \
    curl \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

# Stage 1: Dependencies builder
FROM base AS builder
WORKDIR /app

COPY requirements.lock requirements-build.lock pyproject.toml README.md ./
COPY app ./app
RUN python -m pip install --only-binary=:all: -r requirements-build.lock -r requirements.lock && \
    python -m pip install --no-build-isolation --no-deps .

# Stage 2: Final runner
FROM base AS runner
WORKDIR /app

COPY --from=builder /usr/local/lib/python3.12/site-packages /usr/local/lib/python3.12/site-packages
COPY --from=builder /usr/local/bin /usr/local/bin
COPY app ./app
COPY models ./models
COPY alembic ./alembic
COPY alembic.ini ./alembic.ini

# Run as non-root user with shared frame & enrollment storage permissions
RUN mkdir -p /data/frames /data/enrollments /app/models && \
    useradd -m -u 1000 appuser && \
    chown -R appuser:appuser /app /data/frames /data/enrollments /app/models
USER appuser

EXPOSE 8000

ENV FORWARDED_ALLOW_IPS="127.0.0.1,172.16.0.0/12,10.0.0.0/8"

CMD ["sh", "-c", "uvicorn app.main:create_application --factory --host 0.0.0.0 --port 8000 --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS}\""]

