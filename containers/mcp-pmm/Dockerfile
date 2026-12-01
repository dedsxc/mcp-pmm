FROM python:3.15-alpine3.23@sha256:32f06114a111c2467804d06194c5584f16804a78cfaf427fb1fcbb0b3391d0f1

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    MCP_HOST=0.0.0.0 \
    MCP_PORT=8000

COPY pyproject.toml README.md ./
COPY src/ ./src/

# Non-editable install, then drop the sources.
RUN pip install --no-cache-dir . \
    && rm -rf /app/src \
    && addgroup -S -g 10001 app \
    && adduser -S -D -H -u 10001 -G app app

USER 10001:10001

EXPOSE 8000

CMD ["mcp-pmm-http"]
