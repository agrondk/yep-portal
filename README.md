# YEP Portal

Integrated management portal for Young Engineers Prishtina.

## Requirements

- Python 3.12 and [uv](https://docs.astral.sh/uv/)
- Node.js 22 LTS and pnpm
- Docker with Compose

## Start the foundation

1. Copy `.env.example` to `.env` and replace development secrets.
2. Run `docker compose up -d`.
3. Run `cd apps/api && uv sync --all-groups`.
4. Run `uv run alembic upgrade head`.
5. Run `uv run uvicorn app.main:app --reload --port 8001`.

The health endpoints are `GET /health/live` and `GET /health/ready`.

## M02: local admissions portal

Use the same hostname for the web app and API, e.g. `127.0.0.1` for both.
Start PostgreSQL and Redis from the repository root with `docker compose up -d postgres redis`.
From `apps/api`, run `uv run alembic upgrade head`, then
`uv run uvicorn app.main:app --host 127.0.0.1 --port 8001`.
In two additional terminals in that directory start the background processes:

```text
uv run celery -A app.worker:celery_app worker --pool=solo --loglevel=INFO
uv run celery -A app.worker:celery_app beat --loglevel=INFO
```

From `apps/web` in PowerShell:

```powershell
$env:NEXT_PUBLIC_API_URL = "http://127.0.0.1:8001/api/v1"
pnpm install --frozen-lockfile
pnpm dev
```

Sign in at [the local portal](http://127.0.0.1:3000/en/login). Guardians use **My family**;
owners and operations coordinators use **Admissions**. Albanian equivalents are under `/sq/`.
Only published offerings with open registration and confirmed eligibility and price appear.
The interactive demo is separate and does not write to the admissions database.

Before launch, review the seeded consent text and publish your organization's approved versions.
Keep one scheduler and at least one worker running for offer expiry, waitlist promotion and outbox
delivery. Development captures email locally; configure SMTP for production. Paid enrollments
remain pending until M06 supplies payment confirmation; free and sponsored places create no debt.

For the acceptance suite, start `docker compose up -d postgres-test` and migrate the **test**
database using the `DATABASE_URL` for the Compose service on port 5433. Run `uv run pytest`
from `apps/api` and `pnpm e2e` from `apps/web` with Chrome installed. Browser fixtures use
a loopback API on a temporary port and roll back the synthetic family after each run.

## Quality checks

From `apps/api`:

```text
uv run ruff format --check .
uv run ruff check .
uv run mypy app
uv run pytest
```

