# PROGRESS.md — YEP Portal build log

## Current position
- M16-A: survey administration, bilingual editable starters and immutable template versions,
  offering/family and school campaigns, invitation preparation and consent-aware M10 queueing.
  Response collection, reminders, analytics, moderation and follow-ups remain pending.
- M14-A: scoped loan register, versioned schedules, split shared-ledger payments and reversals.
  Lender reconciliation/reminders and bank statement matching remain pending.
- M15-A: separate production Compose configuration, HTTPS proxy, role-separated database,
  private storage configuration, readiness checks, log rotation and TOTP first-admin enrollment.
  Hosted verification, off-site backups/restore, security review and acceptance remain release gates.
- M13 import framework increment: bounded multi-format intake, column/value mapping, explicit review,
  commit and rollback with a historical-location adapter. Summary history, reconciliation, locks,
  saved mapping templates, retention automation and remaining profiles are not yet implemented.
- M11 franchise reporting is on main; only the four approved programs are in scope.
- M12 is in progress: enrollment/delivery reporting and the live operations queue are implemented.
- The finance dashboard, other role dashboards, sponsor workspace and owner summary are not complete.

## Module status
| Module | Status | Sub-steps done | Tests passing | Notes |
| --- | --- | --- | --- | --- |
| M00 Foundation | done | A, B, C, D, E | API health, migrations, Ruff, TypeScript and Next build passing | MinIO registry pull remains external blocker |
| M01 Catalog & public site | done | A, B, C | 20 API tests, 2 Playwright tests, Ruff, mypy, TypeScript and Next build passing | Public catalog and staff workflows complete |
| M02 Families and enrollment | done | A–E | 28 API tests; 3 Playwright tests; production web build | Two-connection seat contention, household isolation, waitlist promotion, consent, staff scope, and browser enrollment journey verified. Paid places await M06. |
| M03 Scheduling | done | A, B, C | PostgreSQL scheduling tests and staff-to-family browser journey | Cohorts, rosters, recurring sessions, holidays, conflicts, exceptions, scoped calendars and change notifications. |
| M04 Learning | implemented locally | A–D | PostgreSQL, rendered PDFs and instructor-to-guardian browser journey | Includes certificates, monthly reports and role-specific screens. Live project uploads depend on private S3/MinIO. |
| M05 Schools and partners | applied locally | A–D | 49 API tests, 5 Chrome tests, production web build | Partner CRM, bilingual proposals, agreements, cohort activation, roster import and school confirmation. See [operator guide](docs/m05-partners.md). |
| M06 Billing and payments | applied locally | A–E | 56 API tests, 6 Chrome tests, strict mypy, production web build and visually checked SQ/EN PDFs | [Finance guide](docs/m06-ledger.md). Development and test databases show no migration drift. Synthetic billing tests run only on postgres-test. |
| M07 Staff | implemented | A–C | PostgreSQL staff, substitution, statement approval, payout and isolation tests | [Staff and payroll guide](docs/m07-staff.md). Revision `20261213_0022`. |
| M08 Inventory | implemented | A–C | Stock reconciliation, kit shortages, reversal and register export | [Guide](docs/m08-m09.md) |
| M09 Expenses | implemented | A–C | Approval, recurring retries, partial payments, capital separation, budgets and claims isolation | [Guide](docs/m08-m09.md); migration `20261214_0023` |
| M10 Communications | implemented | A–B | Consent, localization, scheduling, deduplication, delivery failures and conversation isolation | [Guide](docs/m10-communications.md); migration `20261214_0024` |
| M11–M21 | todo | | | See `YEP_Portal_Prompts/00_README_HOW_TO_USE.md` |

## Key files
- Models: `apps/api/app/modules/core/models.py`
- Migration: `apps/api/alembic/versions/20261025_0001_m00_foundation.py`
- Permission matrix: `docs/permission-matrix.md`
- Audit actions: `docs/audit-actions.md`

## Decisions
- 2026-12-08: Curriculum changes require an organization-wide or matching program staff grant; assigned instructors and local staff can read their cohorts' curriculum. Only published feedback and guardian-visible projects are returned to the child's family. Project file links recheck visibility before issuing a short-lived private URL. Tests use simulated object storage; the configured MinIO registry returned HTTP 401.
- 2026-12-06: Cohorts inherit location and partner from their offering. Capacity cannot exceed the offering or room limit. Only confirmed/active enrollments may join, with one current cohort per enrollment. Same-offering transfers and departures retain history; closing an enrollment releases its seat. Teaching assignments are date-bounded and require an existing instructor role covering the cohort.
- M03-A verification: from `apps/api`, run `uv run alembic upgrade head` and `uv run pytest tests/scheduling` (migrate the separate postgres-test database first). Endpoints are under the scheduling tag in `/docs`.
- 2026-12-05: A guardian account belongs to one household for the singular `/me/household` API. A household can contain multiple guardians and children. Archiving retains the child row. Invitation redemption requires a matching verified email. Scoped staff can access care notes separately from guardian profiles.
- 2026-10-25: Used the master defaults: one EU VPS, portal subdomain, manual launch payments, configurable SMTP, Europe/Belgrade timezone, Albanian default locale.
- 2026-10-25: Added a separate ephemeral PostgreSQL service on port 5433 for integration tests.
- 2026-10-25: Verification and password-reset tokens are returned only in development until M00-D supplies the outbox mail adapter.
- 2026-10-25: Added a process-local application rate limiter; production must also enforce limits at the reverse proxy because multi-process counters are not shared.
- 2026-10-26: User explicitly approved proceeding through M00-D, M00-E and into M01.
- 2026-10-26: M00 permissions are declared in code and the documentation is generated from that declaration.
- 2026-10-31: M01 catalog records are seeded as drafts with all confirmation flags false; Web Development is explicitly proposed.
- 2026-11-01: Public inquiry/trial submissions use honeypot and per-IP rate limits; staff workflows use explicit one-way state machines and audit every assignment, schedule and transition.
- 2026-11-01: M01 public pages are bilingual and only consume publication-gated offerings; staff screens include catalog registers, a bilingual program editor, confirmation checklist, inquiry board and trial board.

## Incomplete / known gaps
- Official MinIO images currently return a registry `401`; private-file unit behavior is verified, but the MinIO container is not running.
- Full authorization journeys still need dedicated PostgreSQL integration coverage beyond the current unit/smoke checks.

## Verification evidence
- 2026-12-09: Local PostgreSQL reached `20261209_0015` with no schema drift. All 46 API tests and all 4 browser tests passed. Tested certificate eligibility, access scope, wording snapshots, verification and revocation; rendered and inspected both Albanian PDFs. The production web build passed. The instructor/guardian browser journey confirmed drafts and private notes are not shown to families.
- 2026-12-08: Applied M04-B revision `20261208_0014` to the local `yep` database; Alembic reported no schema drift. All 44 API tests passed against separate PostgreSQL, including household isolation, feedback withdrawal and project file visibility. Ruff, strict mypy and web typechecking passed. Local API readiness and learning OpenAPI routes were verified.
- 2026-12-06: M03 complete on local PostgreSQL at revision `20261206_0013` with no schema drift. 41 API tests and 3 browser tests passed, including generation, role-scoped calendars, deduplicated change notices and a staff-to-family scheduling journey. Production web build passed.
- 2026-12-05: Migrated a clean Compose test database through `20261205_0007` and upgraded the existing local development database from `20261101_0006`. Limited the foundation revision to its original tables so a fresh install can run the later catalog migrations. API pytest (22 tests), Ruff lint and formatting, strict mypy, OpenAPI client generation and frontend type checking passed. To repeat, start `postgres-test`, migrate its `yep_test` database on port 5433 with Alembic, and run `uv run pytest` from `apps/api`.
- 2026-10-25: `python -m compileall -q apps/api/app apps/api/tests apps/api/alembic` passed.
- 2026-10-25: Re-ran the compile check after M00-B; all auth source, tests and migrations passed syntax compilation.
- 2026-10-26: M00-C source, tests and scripts passed Python syntax compilation; runtime authorization tests remain blocked by the missing toolchain.
- 2026-10-31: Python 3.12 environment resolved with `uv`; all 11 collected unit tests reached 100% and Ruff passed. The pytest process did not return its final exit summary before the runner timeout; PostgreSQL integration checks remain pending Docker health.
- 2026-10-31: Docker/WSL healthy; PostgreSQL 16, test PostgreSQL, Redis and Mailpit started; Alembic reached `20261031_0003 (head)`; `/health/live` and `/health/ready` returned `ok`.
- 2026-10-31: M00-E generated the OpenAPI TypeScript contract, passed strict TypeScript checking, produced a successful Next.js 15 production build, and served `/sq/login` with HTTP 200.
- 2026-10-31: M01-A passed Ruff and strict mypy; three catalog rule tests passed; Alembic reached `20261031_0004 (head)`; seven draft programs were verified in PostgreSQL; the regenerated TypeScript contract contains the catalog routes; the public endpoint returned zero offerings, confirming drafts are hidden.
- 2026-11-01: M01-B passed all 20 API tests, Ruff and strict mypy; Alembic reached `20261031_0005 (head)`; eight inquiry/trial routes were verified in OpenAPI; the TypeScript contract was regenerated and the Next.js production build passed.
- 2026-11-01: M01-C added migration `20261101_0006`, FAQ and filtered public offering APIs, bilingual public and staff pages, inquiry/trial forms and workflow boards. Next production build passed and both Playwright tests passed in system Chrome, including published-visible/draft-hidden catalog behavior.

## Blockers needing the owner
- None for M01. Resolve the external MinIO registry access before exercising live file uploads.

## Commands
- Start infra: `docker compose up -d`
- API setup: `cd apps/api && uv sync --all-groups`
- Migrate: `cd apps/api && uv run alembic upgrade head`
- API: `cd apps/api && uv run uvicorn app.main:app --reload`
- Test: `cd apps/api && uv run pytest`
- Quality: `cd apps/api && uv run ruff format --check . && uv run ruff check . && uv run mypy app`
