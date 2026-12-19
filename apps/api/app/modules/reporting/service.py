"""Shared metric definitions and calculations for M12's first reporting slice."""

from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.modules.admissions.models import Enrollment
from app.modules.catalog.models import Offering
from app.modules.core.models import Location, Organization
from app.modules.finance.router import problem
from app.modules.scheduling.models import ClassSession, Cohort

Period = Literal["MTD", "YTD", "custom"]
DEFINITIONS = {
    "confirmed_children": "Distinct children whose enrollment was confirmed in the period. Not an active-seat census.",
    "new_enrollments": "Enrollment records confirmed in the period, including later completions or cancellations.",
    "delivered_sessions": "Sessions marked delivered, by local session date.",
}


def bounds(mode: Period, end: date, start: date | None, month: int) -> tuple[date, str]:
    if mode == "custom":
        if not start or start > end or start < date(2022, 6, 1):
            raise problem("Select a valid range starting June 1, 2022 or later.")
        return start, "Custom"
    if mode == "MTD":
        return end.replace(day=1), "Month to date"
    return date(
        end.year - int(end.month < month), month, 1
    ), f"Year to date (starts {date(2000, month, 1):%B})"


def delivery(
    db: Session,
    org: Organization,
    mode: Period,
    end: date,
    start: date | None,
    location: UUID | None,
    program: UUID | None,
    partner: UUID | None,
) -> dict[str, Any]:
    first, label = bounds(mode, end, start, org.reporting_year_start_month)
    if end < date(2022, 6, 1):
        raise problem("Reporting starts June 1, 2022.")
    confirmed = func.date(func.timezone(org.timezone, Enrollment.confirmed_at))
    enroll = (
        select(func.count(func.distinct(Enrollment.child_id)), func.count(Enrollment.id))
        .select_from(Enrollment)
        .join(Offering, Offering.id == Enrollment.offering_id)
        .join(Location, Location.id == Offering.location_id)
        .where(Location.organization_id == org.id, confirmed.between(first, end))
    )
    sessions = (
        select(func.count(ClassSession.id))
        .select_from(ClassSession)
        .join(Cohort, Cohort.id == ClassSession.cohort_id)
        .join(Offering, Offering.id == Cohort.offering_id)
        .join(Location, Location.id == Cohort.location_id)
        .where(
            Location.organization_id == org.id,
            ClassSession.session_date.between(first, end),
            ClassSession.status == "delivered",
        )
    )
    if location:
        enroll = enroll.where(Offering.location_id == location)
        sessions = sessions.where(Cohort.location_id == location)
    if program:
        enroll = enroll.where(Offering.program_id == program)
        sessions = sessions.where(Offering.program_id == program)
    if partner:
        enroll = enroll.where(Offering.partner_id == partner)
        sessions = sessions.where(func.coalesce(Cohort.partner_id, Offering.partner_id) == partner)
    children, seats = db.execute(enroll).one()
    return dict(
        start=first,
        end=end,
        period=label,
        timezone=org.timezone,
        as_of=datetime.now(UTC),
        population="Detailed portal records; historical summaries not included",
        definitions=DEFINITIONS,
        metrics=dict(
            confirmed_children=children,
            new_enrollments=seats,
            delivered_sessions=db.scalar(sessions),
        ),
    )
