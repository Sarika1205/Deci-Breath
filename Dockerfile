# syntax=docker/dockerfile:1.7
# Production image: one process serves the API and the built web app (first-party cookies).
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS prod
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 \
    ENV=prod DATA_DIR=/data OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
WORKDIR /app
RUN useradd --create-home --uid 10001 decibreath
COPY backend/pyproject.toml ./
COPY backend/decibreath ./decibreath
COPY backend/alembic ./alembic
COPY backend/alembic.ini ./
RUN pip install . && mkdir -p /data/uploads /data/raw
COPY --from=web /web/dist ./web
COPY data/snapshots /data/snapshots
# v2 data read at runtime: data/air (air sampling points; decibreath.air finds $DATA_DIR/air) and
# data/india (India-wide noise artifacts; places finds <root>/data/india = /data/india here).
# Copied only if present, so the image also builds from branches that predate them.
RUN --mount=type=bind,source=data,target=/tmp/repo-data \
    for d in air india; do \
      if [ -d "/tmp/repo-data/$d" ]; then cp -r "/tmp/repo-data/$d" "/data/$d"; fi; \
    done
ENV DECIBREATH_INDIA_DATA=/data/india
RUN chown -R decibreath /data
USER decibreath
EXPOSE 8000
# Web server tuning (one worker fits 512 MB; see docs/operations.md). Overridable at deploy time.
ENV BOOTSTRAP_ON_START=true WEB_CONCURRENCY=1 UVICORN_LIMIT_CONCURRENCY=100 UVICORN_KEEPALIVE=5 \
    FORWARDED_ALLOW_IPS=*
# Proxy trust: "*" because Render's proxy has no fixed address. uvicorn then takes the leftmost
# X-Forwarded-For entry, which clients can forge; set TRUSTED_PROXIES to pick the client IP from
# the right instead (docs/operations.md). uvicorn's access log is off: it would record query
# strings (coordinates, addresses); the app logs route templates instead.
# Bootstrap (data load + pipeline when the DB is empty) runs in the background, niced, so the port
# opens at once and requests keep priority. It no-ops when BOOTSTRAP_ON_START=false and takes a
# Postgres advisory lock, so overlapping instances during a deploy never run it twice.
# Managed Postgres hands out postgresql://…; SQLAlchemy needs the psycopg driver named.
CMD ["sh", "-c", "export DATABASE_URL=$(echo \"$DATABASE_URL\" | sed 's#^postgres\\(ql\\)\\?://#postgresql+psycopg://#') && alembic upgrade head && (nice -n 10 decibreath bootstrap --if-enabled &) && exec uvicorn decibreath.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips=\"${FORWARDED_ALLOW_IPS:-*}\" --workers ${WEB_CONCURRENCY:-1} --limit-concurrency ${UVICORN_LIMIT_CONCURRENCY:-100} --timeout-keep-alive ${UVICORN_KEEPALIVE:-5} --no-access-log"]
