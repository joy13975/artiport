FROM ghcr.io/astral-sh/uv:0.9.4 AS uv
FROM python:3.12-slim
COPY --from=uv /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy ARTIPORT_DATA=/data PYTHONDONTWRITEBYTECODE=1 PLAYWRIGHT_BROWSERS_PATH=/opt/browsers
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project \
    && .venv/bin/playwright install --with-deps --only-shell chromium \
    && useradd --uid 10001 --create-home artiport \
    && mkdir /data && chown artiport:artiport /data
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev
USER artiport
EXPOSE 8765
CMD ["/app/.venv/bin/artiport", "serve", "--host", "0.0.0.0", "--port", "8765"]
