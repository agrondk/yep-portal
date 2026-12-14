from datetime import UTC, datetime

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.modules.core.models import JobRun, OutboxMessage
from app.worker import celery_app


@celery_app.task(name="app.tasks.dispatch_announcements")  # type: ignore[misc]
def dispatch_announcements() -> int:
    from app.modules.comms.router import scheduled

    with SessionLocal.begin() as db:
        return scheduled(db)


@celery_app.task(name="app.tasks.operations_daily")  # type: ignore[misc]
def operations_daily() -> int:
    from app.modules.expenses.models import Bill, Template
    from app.modules.expenses.router import cycle
    from app.modules.finance.models import FinancialDocument
    from app.modules.inventory.models import Item
    from app.modules.inventory.router import stock

    with SessionLocal.begin() as db:
        now = datetime.now(UTC)
        total = 0
        for t in db.scalars(
            select(Template)
            .where(Template.active, Template.next_run_date <= now.date())
            .order_by(Template.id)
            .with_for_update()
        ):
            total += len(cycle(db, t, now.date()))
        low = sum(
            1 for i in db.scalars(select(Item)) if stock(db, i, i.default_location_id) < i.min_stock
        )
        due = len(
            list(
                db.scalars(
                    select(Bill.id)
                    .join(FinancialDocument, FinancialDocument.id == Bill.document_id)
                    .where(
                        Bill.status == "approved",
                        FinancialDocument.type == "supplier_bill",
                        FinancialDocument.status != "paid",
                        FinancialDocument.due_date <= now.date(),
                    )
                )
            )
        )
        db.add(
            JobRun(
                job_name="operations_daily",
                started_at=now,
                finished_at=datetime.now(UTC),
                outcome="succeeded",
                detail={"generated_bills": total, "low_stock": low, "bills_due": due},
            )
        )
        return total


@celery_app.task(name="app.tasks.refresh_ledger")  # type: ignore[misc]
def refresh_ledger() -> int:
    from app.modules.finance.models import FinancialDocument
    from app.modules.finance.settlement import refresh

    with SessionLocal.begin() as db:
        started = datetime.now(UTC)
        count = 0
        for d in db.scalars(
            select(FinancialDocument)
            .where(
                FinancialDocument.type == "customer_invoice",
                FinancialDocument.status.in_(["issued", "overdue", "partially_paid"]),
            )
            .order_by(FinancialDocument.id)
            .with_for_update()
        ):
            refresh(db, d)
            count += 1
        db.add(
            JobRun(
                job_name="refresh_ledger",
                started_at=started,
                finished_at=datetime.now(UTC),
                outcome="succeeded",
                detail={"checked": count},
            )
        )
        return count


@celery_app.task(name="app.tasks.expire_offers")  # type: ignore[misc]
def expire_offers() -> int:
    from app.modules.admissions.workflow import expire_due, now, recompute_current

    with SessionLocal.begin() as db:
        started = now()
        count = expire_due(db)
        # Scheduled consent publications can become effective without an API write.
        recompute_current(db, None)
        db.add(
            JobRun(
                job_name="expire_offers",
                started_at=started,
                finished_at=now(),
                outcome="succeeded",
                detail={"expired": count},
            )
        )
        return count


@celery_app.task(  # type: ignore[misc]
    name="app.tasks.deliver_outbox", autoretry_for=(OSError,), retry_backoff=True, max_retries=3
)
def deliver_outbox() -> int:
    started = datetime.now(UTC)
    delivered = 0
    with SessionLocal.begin() as db:
        run = JobRun(job_name="deliver_outbox", started_at=started, detail={})
        db.add(run)
        messages = list(
            db.scalars(
                select(OutboxMessage)
                .where(OutboxMessage.status == "queued")
                .with_for_update(skip_locked=True)
                .limit(100)
            )
        )
        settings = get_settings()
        from app.modules.comms.service import SMTPAdapter, deliver

        adapter = (
            SMTPAdapter(settings)
            if settings.app_env != "development"
            and settings.smtp_username
            and settings.smtp_password.get_secret_value()
            else None
        )
        for row in messages:
            deliver(db, row, adapter)
            if row.status == "sent":
                delivered += 1
        run.finished_at = datetime.now(UTC)
        run.outcome = "succeeded"
        run.detail = {"delivered": delivered}
    return delivered
