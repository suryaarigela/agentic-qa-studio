# Backend API + agents + the stdio MCP servers it launches (Playwright with Chromium, Filesystem).
# Node is needed for the MCP servers, Python (via uv) for the app.
FROM node:22-bookworm-slim

COPY --from=ghcr.io/astral-sh/uv:0.7.13 /uv /uvx /bin/

ENV UV_PYTHON_INSTALL_DIR=/opt/python \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PLAYWRIGHT_BROWSERS_PATH=/opt/ms-playwright \
    NPM_CONFIG_CACHE=/opt/npm-cache \
    NPM_CONFIG_UPDATE_NOTIFIER=false \
    PYTHONUNBUFFERED=1

WORKDIR /app/backend

# Python dependencies first (cached unless the lock file changes).
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --python 3.12

# Pre-fetch the pinned MCP servers into the npx cache and install the Chromium build that this
# Playwright MCP version expects, with its system libraries. Runs then start without downloads.
RUN npx -y @playwright/mcp@0.0.87 --help > /dev/null \
 && (timeout 30 npx -y @modelcontextprotocol/server-filesystem@2.4.3 /tmp < /dev/null > /dev/null 2>&1 || true) \
 && PW_CLI="$(find /opt/npm-cache/_npx -path '*/node_modules/playwright/cli.js' | head -n 1)" \
 && node "$PW_CLI" install --with-deps chromium \
 && rm -rf /var/lib/apt/lists/*

COPY app ./app
COPY config ./config
COPY evals ./evals

# Run as an unprivileged user; it owns only the data folder and the npx cache.
RUN useradd --create-home --uid 10001 qa \
 && mkdir -p /app/backend/data \
 && chown -R qa /app/backend/data /opt/npm-cache
USER qa

ENV QA_BROWSER=chromium
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=5s --start-period=40s --retries=5 \
  CMD ["/app/backend/.venv/bin/python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
CMD ["/app/backend/.venv/bin/uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
