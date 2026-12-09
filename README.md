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

## M04-A: attendance and lesson delivery (API)

See also the [M03 class scheduling guide](docs/class-scheduling.md) for the shared session calendar.

Use the **learning** section of the [local API documentation](http://127.0.0.1:8001/docs).
Staff can create a one-off session for an existing cohort. Assigned instructors can list today's
classes, open the roster, mark attendance in bulk, and finalize delivery. Delivery is separate
from attendance: recording marks does not make a session delivered. The teaching record may
reference a lesson plan from the same program. Staff can review and append reasoned attendance
corrections within their scheduling scope. Original marks and delivered lesson records are immutable.

Membership includes the joining date and excludes the leaving date. A child's attendance rate
is **(present + late) / delivered sessions during membership**; an unmarked delivered session
counts in the denominator, cancelled or moved sessions do not. Excused sessions are excluded
unless `ATTENDANCE_EXCLUDE_EXCUSED=false`. A zero denominator returns no percentage.
Guardians can read only their own household's child summaries, never teaching observations or
correction reasons. The default instructor revision window is 48 hours after session end
(`ATTENDANCE_LOCK_HOURS`); later changes to an existing mark require a staff correction.
Initial marks may be entered late by an assigned instructor and retain their actual recording time.

## M04-B: curriculum and learner records (API)

Open the **learning** section of the [local API documentation](http://127.0.0.1:8001/docs#/learning).
Staff manage program objectives and sequenced bilingual lesson plans. Assigned instructors and
scoped staff can record progress, keep private notes, publish or withdraw bilingual feedback,
raise and resolve follow-ups, and attach private files to projects. Guardians can read published
feedback and shared projects only for their own children. Project visibility defaults to staff.
Protected uploads use the configured private S3-compatible bucket. A visibility change blocks
new guardian URLs immediately; previously signed URLs expire after `FILE_URL_TTL_SECONDS`.

Migration: from `apps/api`, run `uv run alembic upgrade head`. On the separate migrated
test database, run `uv run pytest tests/learning`.

## M04-C/D: certificates, reports and the learning workspace

Open **Learning workspace** from the dashboard ([Shqip](http://127.0.0.1:3000/sq/learning)
or [English](http://127.0.0.1:3000/en/learning)). Instructors can mark their roster, finalize a
lesson, record progress and publish feedback. Families see attendance, published feedback,
shared projects and certificates only for their own children.

Staff choose a class to manage curriculum, correct marks or download its Albanian monthly
report. To issue a certificate, save the offering's bilingual wording, attendance threshold
and required objectives, complete the enrollment in Admissions, then issue it in Learning.
Certificates retain the wording used at issuance. Public verification returns only status,
initials, program and issue date. Revocation disables further PDF downloads; check previously
saved copies against the verifier. These PDFs do not depend on MinIO.

