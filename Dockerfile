FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project && useradd --create-home orders
COPY alembic.ini .
COPY migrations migrations
COPY src src
USER orders
CMD ["uvicorn","order_processing.main:create_app","--factory","--host","0.0.0.0","--port","8000","--no-access-log"]
