from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.modules.scheduling.models import CohortEnrollment


def close_enrollment_membership(db: Session, enrollment_id: UUID, actor_id: UUID) -> None:
    """Called while admissions holds the enrollment lock; release its cohort seat atomically."""
    link = db.scalar(
        select(CohortEnrollment)
        .where(CohortEnrollment.enrollment_id == enrollment_id, CohortEnrollment.left_on.is_(None))
        .with_for_update()
    )
    if link is not None:
        link.left_on = date.today()
        audit.record(
            db,
            audit.AuditInput(
                action="learner.left",
                actor_id=actor_id,
                entity_type="cohort",
                entity_id=link.cohort_id,
                scope_refs={"cohort": str(link.cohort_id)},
                subject_refs={"enrollment": str(enrollment_id)},
                reason="Enrollment closed",
            ),
        )
