FROM node:22-bookworm-slim AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/index.html frontend/tsconfig.json frontend/vite.config.ts ./
COPY frontend/src ./src
COPY frontend/public ./public
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH" ACCESS_MODE=cloud AI_EXTERNAL_ENABLED=false \
    CLOUD_STORAGE_ROOT=/data BOOK_STORAGE_DIR=/data/books \
    PRIVACY_JOURNAL_DIR=/data/privacy-journal
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl nginx \
    && curl -fsSL https://www.postgresql.org/media/keys/ACCC4CF8.asc -o /usr/share/keyrings/postgresql.asc \
    && echo 'deb [signed-by=/usr/share/keyrings/postgresql.asc] https://apt.postgresql.org/pub/repos/apt bookworm-pgdg main' > /etc/apt/sources.list.d/pgdg.list \
    && apt-get update && apt-get install -y --no-install-recommends postgresql-client-17 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 --create-home reader \
    && mkdir -p /app /data && chown reader /data
WORKDIR /app
RUN pip install --no-cache-dir uv==0.13.9
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --locked --no-dev
COPY backend/app ./app
COPY backend/migrations ./migrations
COPY deploy/nginx.conf ./deploy/nginx.conf
COPY --from=web /web/dist /app/web
USER 10001
EXPOSE 8080
ENTRYPOINT ["python", "-m", "app.container_runtime"]
CMD ["serve"]
