import smtplib
from datetime import UTC, datetime
from email.message import EmailMessage

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.modules.core.models import JobRun, OutboxMessage
from app.worker import celery_app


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
        for row in messages:
            row.attempts += 1
            try:
                if settings.app_env == "development":
                    row.status = "dev_captured"
                elif row.channel == "email" and row.recipient_email:
                    message = EmailMessage()
                    message["From"] = settings.smtp_from
                    message["To"] = row.recipient_email
                    if row.template_key.startswith("schedule.") and "message" in row.payload:
                        message["Subject"] = row.payload["subject"]
                        message.set_content(row.payload["message"])
                    else:
                        message["Subject"] = row.template_key
                        message.set_content(str(row.payload))
                    with smtplib.SMTP(settings.smtp_host, settings.smtp_port) as smtp:
                        smtp.send_message(message)
                    row.status = "sent"
                else:
                    row.status = "failed"
                    row.last_error = "Unsupported channel or missing recipient"
                row.sent_at = datetime.now(UTC)
                delivered += 1
            except Exception as exc:
                row.last_error = str(exc)[:1000]
                row.status = "failed" if row.attempts >= 3 else "queued"
                raise
        run.finished_at = datetime.now(UTC)
        run.outcome = "succeeded"
        run.detail = {"delivered": delivered}
    return delivered
