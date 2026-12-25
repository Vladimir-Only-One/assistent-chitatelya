FROM python:3.12-slim-bookworm AS base
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
RUN pip install --no-cache-dir uv==0.13.9
COPY pyproject.toml uv.lock ./

FROM base AS test
RUN uv sync --locked
COPY app app
COPY migrations migrations
COPY tests tests
CMD ["python", "-m", "pytest", "-q"]

FROM base AS runtime
RUN uv sync --locked --no-dev && useradd --system --uid 10001 reader && mkdir /app/books && chown reader /app/books
COPY app app
COPY migrations migrations
USER 10001
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers", "--no-access-log"]
