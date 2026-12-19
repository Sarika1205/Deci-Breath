# syntax=docker/dockerfile:1.7
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app
RUN useradd --create-home --uid 10001 maunam

FROM base AS deps
COPY pyproject.toml ./
RUN mkdir maunam && touch maunam/__init__.py \
 && pip install ".[dev]" && pip uninstall -y maunam && rm -rf maunam

FROM deps AS dev
COPY . .
RUN pip install --no-deps -e .
USER maunam
CMD ["uvicorn", "maunam.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]

FROM base AS prod
COPY pyproject.toml ./
COPY maunam ./maunam
COPY alembic ./alembic
COPY alembic.ini ./
RUN pip install . && mkdir -p /data/uploads && chown -R maunam /data
USER maunam
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn maunam.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-*}\" --no-access-log"]
