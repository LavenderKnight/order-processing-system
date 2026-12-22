FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
# Reuse completed downloads after interrupted builds without shipping the cache.
RUN --mount=type=cache,target=/root/.cache/uv \
    UV_LINK_MODE=copy UV_HTTP_TIMEOUT=120 UV_CONCURRENT_DOWNLOADS=4 \
    uv sync --locked --no-dev --no-install-project
RUN useradd --create-home orders
COPY alembic.ini .
COPY migrations migrations
COPY src src
USER orders
ENV API_HOST=0.0.0.0
CMD ["python","-m","order_processing"]
