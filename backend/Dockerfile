FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_PREFERENCE=only-system PYTHONUNBUFFERED=1 PATH="/app/.venv/bin:$PATH"
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src src
COPY seed seed
RUN uv sync --frozen --no-dev --no-editable && useradd -m app && mkdir /state && chown app /state
ENV SEED_DIR=/app/seed
USER app
