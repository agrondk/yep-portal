"""One scoped event stream feeds all breakdowns, totals and fee bases."""

from datetime import date
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

PROGRAMS = ("BIG_BUILDERS", "BRICKS_CHALLENGE", "ALGO_PLAY", "GALILEO_TECHNIC")
COUNTS = ("children", "enrollments", "groups", "sessions", "kits")
MONEY = ("invoiced", "paid")

EVENTS = """
WITH offerings AS (
 SELECT o.*,p.code,coalesce(k.type,'center') partner_type FROM offering o
 JOIN program p ON p.id=o.program_id JOIN location l ON l.id=o.location_id
 LEFT JOIN partner k ON k.id=o.partner_id AND k.organization_id=l.organization_id
 WHERE l.organization_id=:org AND p.code=ANY(:codes)
), cohorts AS (
 SELECT c.id,o.code,coalesce(k.type,o.partner_type) partner_type FROM cohort c
 JOIN offerings o ON o.id=c.offering_id JOIN location l ON l.id=c.location_id
 LEFT JOIN partner k ON k.id=c.partner_id AND k.organization_id=l.organization_id
 WHERE l.organization_id=:org
), members AS (
 SELECT o.code,case when e.funding='sponsored' then 'sponsor' else o.partner_type end partner_type,
 e.id,e.child_id FROM enrollment e JOIN offerings o ON o.id=e.offering_id
 WHERE e.confirmed_at IS NOT NULL AND cast(e.confirmed_at AS date)<=:last
 AND o.start_date<=:last AND o.end_date>=:first
 AND (e.completed_at IS NULL OR cast(e.completed_at AS date)>=:first)
 AND (e.status NOT IN ('cancelled','transferred') OR EXISTS (
 SELECT 1 FROM cohort_enrollment h WHERE h.enrollment_id=e.id AND h.joined_on<=:last
 AND h.left_on>=:first))
), attendance_groups AS (
 SELECT c.*,s.id session_id FROM cohorts c JOIN session s ON s.cohort_id=c.id
 WHERE s.date BETWEEN :first AND :last AND s.status='delivered'
), invoices AS (
 SELECT d.* FROM financial_document d JOIN party p ON p.id=d.party_id
 WHERE p.organization_id=:org AND d.type='customer_invoice' AND d.status NOT IN ('draft','void')
 AND d.currency=:currency
), payments AS (
 SELECT a.document_id,sum(a.amount) paid FROM payment_allocation a
 JOIN payment p ON p.id=a.payment_id
 WHERE p.direction='in' AND p.reversed_by_payment_id IS NULL AND p.currency=:currency
 AND cast(p.paid_at AT TIME ZONE 'Europe/Belgrade' AS date) BETWEEN :first AND :last
 GROUP BY a.document_id
), portions AS (
 SELECT d.id,d.issue_date,d.total,l.line_total,p.code,
 coalesce(k.type,'center') partner_type,1::numeric fraction
 FROM invoices d JOIN document_line l ON l.document_id=d.id JOIN program p ON p.id=l.program_id
 LEFT JOIN partner k ON k.id=l.partner_id AND k.organization_id=:org
 WHERE p.code=ANY(:codes) AND cardinality(l.session_ids)=0
 UNION ALL
 SELECT d.id,d.issue_date,d.total,l.line_total,c.code,c.partner_type,
 1::numeric/nullif(cardinality(l.session_ids),0)
 FROM invoices d JOIN document_line l ON l.document_id=d.id
 JOIN session s ON s.id=ANY(l.session_ids) JOIN cohorts c ON c.id=s.cohort_id
)
SELECT code,partner_type,'children' metric,child_id key,0 amount FROM members
UNION ALL SELECT code,partner_type,'enrollments',id,0 FROM members
UNION ALL SELECT code,partner_type,'groups',id,0 FROM attendance_groups
UNION ALL SELECT c.code,c.partner_type,'groups',c.id,0 FROM cohorts c
 JOIN cohort_enrollment ce ON ce.cohort_id=c.id JOIN members m ON m.id=ce.enrollment_id
 WHERE ce.joined_on<=:last AND (ce.left_on IS NULL OR ce.left_on>=:first)
UNION ALL SELECT code,partner_type,'sessions',session_id,0 FROM attendance_groups
UNION ALL SELECT c.code,c.partner_type,'kits',i.id,0 FROM cohorts c
 JOIN inventory_checkout x ON x.for_type='cohort' AND x.for_id=c.id
 JOIN kit_instance i ON i.asset_id=x.asset_id JOIN stock_movement m ON m.ref_id=x.id
 WHERE m.type='issue' AND cast(m.posted_at AS date) BETWEEN :first AND :last
 AND NOT EXISTS(SELECT 1 FROM stock_movement r WHERE r.reverses_movement_id=m.id)
UNION ALL SELECT code,partner_type,'invoiced',id,line_total*fraction FROM portions
 WHERE issue_date BETWEEN :first AND :last
UNION ALL SELECT code,partner_type,'paid',id,line_total*fraction*a.paid/nullif(total,0)
 FROM portions JOIN payments a ON a.document_id=portions.id WHERE total>0
"""


def summarize(events: Any) -> dict[str, Any]:
    buckets: dict[str, dict[str, Any]] = {}

    def bucket(key: str) -> dict[str, Any]:
        return buckets.setdefault(
            key, {**{k: set() for k in COUNTS}, **dict.fromkeys(MONEY, Decimal(0))}
        )

    bucket("total")
    for code in PROGRAMS:
        bucket(code)
    for code, partner, metric, key, amount in events:
        if code not in PROGRAMS:
            continue
        for group in ("total", code, "partner:" + partner):
            b = bucket(group)
            if metric in COUNTS:
                b[metric].add(key)
            else:
                b[metric] += amount
    return {
        key: {
            **{k: len(b[k]) for k in COUNTS},
            **{k: str(b[k].quantize(Decimal(".01"))) for k in MONEY},
        }
        for key, b in buckets.items()
    }


def snapshot(db: Session, org: UUID, first: date, last: date, currency: str) -> dict[str, Any]:
    return summarize(
        db.execute(
            text(EVENTS),
            dict(org=org, first=first, last=last, currency=currency, codes=list(PROGRAMS)),
        )
    )
