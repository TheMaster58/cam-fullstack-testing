# Two images: `api` is small, `worker` brings browsers, Git, Node and Copilot.

FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim AS api-deps
RUN apt-get update -qq && apt-get install -qqy --no-install-recommends git ca-certificates
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_HTTP_TIMEOUT=180
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache

FROM python:3.12-slim-bookworm AS api
RUN apt-get update -qq && apt-get install -qqy --no-install-recommends git && rm -rf /var/lib/apt/lists/*
RUN useradd --uid 10001 app && install -d -o app -g app /data && install -d -g app -m 2750 /artifacts
COPY --from=api-deps /opt/venv /opt/venv
WORKDIR /app
COPY . .
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 DATA_DIR=/data ARTIFACTS_DIR=/artifacts
USER app
EXPOSE 8000
CMD ["uvicorn", "app.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000"]

# The Playwright version must match the one in the test repository's package.json.
FROM mcr.microsoft.com/playwright:v1.66.1-noble AS worker
COPY --from=ghcr.io/astral-sh/uv:0.9-bookworm-slim /usr/local/bin/uv /usr/local/bin/uv
RUN apt-get update -qq && apt-get install -qqy --no-install-recommends git && rm -rf /var/lib/apt/lists/* \
    && npm install -g --silent @playwright/mcp@0.0.88 \
    && ln -s "$(ls -d /ms-playwright/chromium-*/chrome-linux*/chrome)" /usr/local/bin/agent-chromium
ENV UV_PROJECT_ENVIRONMENT=/opt/venv UV_PYTHON_INSTALL_DIR=/opt/python UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-cache --python 3.12
# 250 MB, which would otherwise be downloaded by the first agent
RUN /opt/venv/bin/python -m copilot download-runtime
# The npm packages of the test template. Other versions are installed when a run needs them (app/node_modules.py).
COPY artifacts_template/package.json artifacts_template/package-lock.json /tmp/packages/
RUN cd /tmp/packages && folder=/opt/node_modules/$(tr -d '\r' < package-lock.json | sha256sum | cut -c1-16) \
    && mkdir -p $folder && mv package.json package-lock.json $folder && cd $folder \
    && npm ci --no-audit --no-fund --loglevel=error && npm cache clean --force && touch done
# The API reads the reports as user 10001. Tests, which run as pwuser, must not see those of other runs.
RUN install -d -m 711 /data && install -d -g 10001 -m 2750 /artifacts
COPY . .
RUN chmod 755 app/mcp_wrapper.py && ln -s /app/app/mcp_wrapper.py /usr/local/bin/mcp-wrapper
ENV PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1 \
    DATA_DIR=/data ARTIFACTS_DIR=/artifacts NODE_MODULES_DIR=/opt/node_modules
# Runs as root, because it starts tests and MCP servers as the less privileged user `pwuser`.
ENTRYPOINT ["python", "-m", "app.worker"]
CMD ["execute"]
