FROM ghcr.io/astral-sh/uv:0.13.5 AS uv
FROM python:3.12-slim-trixie AS runtime
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /srv/api
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY alembic ./alembic
COPY alembic.ini ./
RUN useradd --create-home --uid 10001 portal
ENV PATH="/srv/api/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
USER portal
CMD ["uvicorn","app.main:app","--host","0.0.0.0","--port","8000"]

FROM runtime AS backup
USER root
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -r /var/lib/apt/lists/*
USER portal
CMD ["python","-m","app.backup"]

FROM runtime AS service
