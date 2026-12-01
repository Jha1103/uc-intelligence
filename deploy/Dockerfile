# Build ONLY the generated allowlisted package, never the private workspace.
FROM node:24.21.0-bookworm-slim AS n8n
WORKDIR /opt/n8n
COPY n8n/package.json n8n/package-lock.json ./
RUN npm ci --omit=dev --no-audit --no-fund

FROM python:3.14.7-slim-bookworm AS base
COPY --from=ghcr.io/astral-sh/uv:0.9.18 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend ./backend
COPY frontend ./frontend
COPY scripts ./scripts
COPY resources ./resources
COPY workflows ./workflows
COPY deploy ./deploy
COPY release ./release
RUN useradd --uid 10001 --create-home app && mkdir /state && chown app:app /state
ENV UC_PUBLIC_MODE=1 UC_API_HOST=0.0.0.0 PORT=8080 UC_BUDGET_FILE=/state/budget.json UC_RELEASE_ROOT=/state/public UC_DEMO_STATE=/state/evaluator
USER app
EXPOSE 8080
CMD ["/app/.venv/bin/python","deploy/serve.py"]

FROM base AS research
ENV UC_SERVICE_ROLE=research

FROM base AS evaluator
USER root
COPY --from=n8n /usr/local/bin/node /usr/local/bin/node
COPY --from=n8n /opt/n8n /opt/n8n
USER app
ENV UC_SERVICE_ROLE=evaluator N8N_BIN=/opt/n8n/node_modules/.bin/n8n
