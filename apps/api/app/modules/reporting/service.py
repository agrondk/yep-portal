"""Shared metric definitions and calculations for M12's first reporting slice."""

from datetime import UTC, date, datetime
from typing import Any, Literal
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.modules.admissions.models import Enrollment
from app.modules.catalog.models import Offering
from app.modules.core.models import Location, Organization
from app.modules.finance.router import problem
from app.modules.scheduling.models import ClassSession, Cohort

Period = Literal["MTD", "YTD", "custom"]
DEFINITIONS = {
    "confirmed_children": "Distinct children confirmed in the period; not an active-seat census.",
    "new_enrollments": "Enrollments confirmed in the period, even if later completed or cancelled.",
    "delivered_sessions": "Sessions marked delivered, by local session date.",
}

OPERATIONS_DEFINITIONS = {
    "applications_to_review": "Applications currently submitted or under review.",
    "pending_enrollments": "Enrollments awaiting requirements; one seat can have several reasons.",
    "expiring_offers": "Open offers expiring in the next 24 hours.",
    "school_confirmations": "Delivered partner-cohort sessions without a confirmation or dispute.",
    "renewals": "Signed, non-ended agreements expiring today or within the next 30 local days.",
    "low_stock": "Items below minimum on-hand quantity at their default location.",
    "over_capacity": "Offerings where pending, confirmed or active seats plus open seat "
    "reservations exceed capacity.",
    "room_conflicts": "Pairs of overlapping scheduled sessions in the same room, still upcoming "
    "or in progress. Back-to-back sessions do not conflict.",
}

# One statement gives the live queue a consistent PostgreSQL snapshot.
_OPERATIONS = """
WITH offerings AS (
 SELECT o.id,o.capacity FROM offering o JOIN location l ON l.id=o.location_id
 WHERE l.organization_id=:org
), applications AS (
 SELECT a.id,a.status,a.offering_id FROM application a JOIN offerings o ON o.id=a.offering_id
), seats AS (
 SELECT e.status,e.pending_reasons,e.offering_id FROM enrollment e
 JOIN offerings o ON o.id=e.offering_id
), pending AS (SELECT * FROM seats WHERE status='pending_requirements'),
reasons AS (
 SELECT why,count(*) n FROM pending
 CROSS JOIN LATERAL (SELECT DISTINCT unnest(pending_reasons) AS why) r GROUP BY why
), offers AS (
 SELECT a.offering_id,f.expires_at,f.reserves_seat FROM offer f
 JOIN applications a ON a.id=f.application_id WHERE f.status='open' AND f.expires_at>:now
), sessions AS (
 SELECT s.*, c.partner_id FROM session s JOIN cohort c ON c.id=s.cohort_id
 JOIN location l ON l.id=c.location_id WHERE l.organization_id=:org
), demand AS (
 SELECT offering_id FROM seats WHERE status IN ('pending_requirements','confirmed','active')
 UNION ALL SELECT offering_id FROM offers WHERE reserves_seat
), inventory AS (
 SELECT i.id FROM stock_item i LEFT JOIN stock_movement m
 ON m.item_id=i.id AND m.location_id=i.default_location_id WHERE i.organization_id=:org
 GROUP BY i.id HAVING coalesce(sum(m.qty),0)<i.min_stock
)
SELECT (SELECT count(*) FROM applications WHERE status IN ('submitted','under_review'))
 AS applications_to_review,
 (SELECT count(*) FROM pending) AS pending_enrollments,
 (SELECT count(*) FROM offers WHERE expires_at<=:now + interval '24 hours') AS expiring_offers,
 (SELECT count(*) FROM sessions s JOIN partner p ON p.id=s.partner_id AND p.organization_id=:org
 WHERE NOT p.archived AND s.status='delivered' AND NOT EXISTS
 (SELECT 1 FROM session_confirmation sc WHERE sc.session_id=s.id)) AS school_confirmations,
 (SELECT count(*) FROM agreement a JOIN partner p ON p.id=a.partner_id
 WHERE p.organization_id=:org AND a.signed_at IS NOT NULL AND a.status!='ended'
 AND a.end_date BETWEEN cast(:today AS date) AND cast(:today AS date)+30) AS renewals,
 (SELECT count(*) FROM inventory) AS low_stock,
 (SELECT count(*) FROM (SELECT d.offering_id FROM demand d JOIN offerings o ON o.id=d.offering_id
 GROUP BY d.offering_id,o.capacity HAVING count(*)>o.capacity) full_offerings) AS over_capacity,
 (SELECT count(*) FROM sessions a JOIN sessions b ON a.id<b.id AND a.room_id=b.room_id
 WHERE a.status='scheduled' AND b.status='scheduled' AND a.end_at>:now AND b.end_at>:now
 AND a.start_at<b.end_at AND b.start_at<a.end_at) AS room_conflicts,
 (SELECT coalesce(jsonb_object_agg(why,n),'{}'::jsonb) FROM reasons) AS pending_reasons
"""


def operations(db: Session, org: Organization) -> dict[str, Any]:
    from zoneinfo import ZoneInfo

    instant = datetime.now(UTC)
    today = instant.astimezone(ZoneInfo(org.timezone)).date()
    row = dict(
        db.execute(
            text(_OPERATIONS),
            {
                "org": org.id,
                "now": instant,
                "today": today,
            },
        )
        .mappings()
        .one()
    )
    reasons = row.pop("pending_reasons")
    return dict(
        as_of=instant,
        day=today,
        timezone=org.timezone,
        metrics=row,
        pending_reasons=reasons,
        definitions=OPERATIONS_DEFINITIONS,
    )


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
