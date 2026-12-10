FROM ghcr.io/astral-sh/uv:0.9.26 AS uv
FROM python:3.11-slim
COPY --from=uv /uv /bin/uv
ENV UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable --no-cache \
    && useradd -r -u 10001 flowguard
USER flowguard
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "flowguard.api:app", "--host", "0.0.0.0", "--port", "8000"]
