# Two images: `api` is small, `worker` brings browsers, Git, Node and Copilot.

FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim AS api-deps
RUN apt-get update -qq && apt-get install -qqy --no-install-recommends git ca-certificates
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache

FROM python:3.12-slim-bookworm AS api
RUN apt-get update -qq && apt-get install -qqy --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 app
COPY --from=api-deps /opt/venv /opt/venv
WORKDIR /app
COPY . .
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

# The Playwright version must match the one in the test repository's package.json.
FROM mcr.microsoft.com/playwright:v1.66.1-noble AS worker
COPY --from=ghcr.io/astral-sh/uv:0.9-bookworm-slim /usr/local/bin/uv /usr/local/bin/uv
RUN apt-get update -qq && apt-get install -qqy --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && npm install -g --silent @playwright/mcp@0.0.88
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_INSTALL_DIR=/opt/python UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache --python 3.12
# 250 MB, which would otherwise be downloaded by the first agent
RUN /opt/venv/bin/python -m copilot download-runtime
COPY . .
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
# Runs as root, because it starts tests and MCP servers as the less privileged user `pwuser`.
ENTRYPOINT ["python", "-m", "app.worker"]
CMD ["execute"]
