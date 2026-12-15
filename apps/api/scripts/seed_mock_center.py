"""Run from apps/api: .venv/Scripts/python -m scripts.seed_mock_center --apply"""

import argparse
from datetime import UTC, date, datetime, time, timedelta
from uuid import NAMESPACE_URL, uuid5
from zoneinfo import ZoneInfo

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import engine
from app.main import app  # noqa: F401 - register all related models
from app.modules.admissions.models import Child, Enrollment, Guardian, Household
from app.modules.catalog.models import Offering, Program, ProgramConfirmation, Room
from app.modules.core.models import (
    Location,
    Organization,
    Role,
    RoleAssignment,
    ScopeType,
    User,
    UserStatus,
)
from app.modules.finance.models import CashAccount, DocumentLine, FinancialDocument, Party
from app.modules.finance.transactions import Payment, PaymentAllocation
from app.modules.scheduling.models import ClassSession, Cohort, CohortEnrollment, CohortInstructor
from app.modules.staff.models import StaffProfile

LABEL = "MOCK - Prishtina learning center"
# Names/ages for coding tracks supplied by the owner. Durations, fees and dates are fixtures.
TRACKS = [("Young Coder", 8, 10), ("Junior Coder", 10, 12), ("Future Coder", 12, 15)]
PEOPLE = [
    ("Era", "Arta"),
    ("Luan", "Dren"),
    ("Bora", "Rina"),
    ("Drin", "Lira"),
    ("Ana", "Ilir"),
    ("Ardi", "Vesa"),
]


def key(name):
    return uuid5(NAMESPACE_URL, "urn:yep:mock-center:v1:" + name)


def seed(db):
    db.execute(text("SELECT pg_advisory_xact_lock(hashtext('yep_mock_center_v1'))"))
    existing = db.get(Organization, key("center"))
    if existing:
        if existing.name != LABEL:
            raise RuntimeError("Unexpected organization marker")
        return False
    now = datetime.now(UTC)
    today = date.today()
    start = today - timedelta(days=today.weekday())

    def put(cls, **kw):
        obj = cls(**kw)
        db.add(obj)
        db.flush()
        return obj

    org = put(Organization, id=key("center"), name=LABEL, created_at=now)
    loc = put(
        Location,
        organization_id=org.id,
        name="MOCK Prishtina STEM Center",
        type="center",
        active=True,
        created_at=now,
    )

    def user(name):
        return put(
            User,
            email=name.lower() + "@example.invalid",
            locale="sq",
            status=UserStatus.ACTIVE,
            password_hash=None,
            created_at=now,
        )

    def grant(u, role, scope, scope_id):
        return put(
            RoleAssignment,
            user_id=u.id,
            role=role,
            scope_type=scope,
            scope_id=scope_id,
            granted_by=operator.id,
            valid_from=start,
            created_at=now,
        )

    operator = user("mock.finance")
    grant(operator, Role.FINANCE_OFFICER, ScopeType.ORGANIZATION, org.id)
    cash = put(
        CashAccount,
        organization_id=org.id,
        name="MOCK tuition cash",
        type="cash",
        currency="EUR",
        opening_balance=0,
        opening_date=start,
    )
    for idx, (name, lo, hi) in enumerate(TRACKS):
        slug = name.lower().replace(" ", "-")
        # Do not rename or publish the pre-existing general "Young Coders" draft.
        program = put(
            Program,
            code="MOCK_" + slug.replace("-", "_").upper(),
            slug="mock-" + slug,
            name_en=name,
            name_sq=name,
            category="course",
            delivery="screen_based",
            status="draft",
            is_proposed=True,
            description_en=f"Coding for ages {lo}-{hi}. Demo offering.",
            description_sq=f"Programim për moshat {lo}-{hi}. Ofertë shembull.",
            created_at=now,
        )
        put(ProgramConfirmation, program_id=program.id)
        room = put(
            Room,
            location_id=loc.id,
            name=["MOCK Pixel Lab", "MOCK Logic Lab", "MOCK Studio Lab"][idx],
            capacity=12,
            created_at=now,
        )
        offering = put(
            Offering,
            slug="mock-class-" + slug,
            program_id=program.id,
            location_id=loc.id,
            title_en="MOCK " + name,
            title_sq="MOCK " + name,
            language="mixed",
            age_min=lo,
            age_max=hi,
            age_reference_date=start,
            start_date=start,
            end_date=start + timedelta(days=27),
            session_minutes=60,
            sessions_planned=4,
            capacity=12,
            fee_model="per_child_term",
            list_price=60,
            currency="EUR",
            visibility="internal",
            registration_open=False,
            created_at=now,
        )
        group = put(
            Cohort,
            offering_id=offering.id,
            code="MOCK-" + slug.upper(),
            room_id=room.id,
            location_id=loc.id,
            capacity=12,
            status="running",
            created_at=now,
        )
        teacher = user("mock.teacher." + ["arta", "besa", "leon"][idx])
        put(
            StaffProfile,
            user_id=teacher.id,
            organization_id=org.id,
            employment_type="employee",
            start_date=start,
        )
        grant(teacher, Role.INSTRUCTOR, ScopeType.ORGANIZATION, org.id)
        assignment = grant(teacher, Role.INSTRUCTOR, ScopeType.COHORT, group.id)
        put(
            CohortInstructor,
            user_id=teacher.id,
            cohort_id=group.id,
            role_assignment_id=assignment.id,
            role="lead",
            valid_from=start,
            created_at=now,
        )
        for week in range(4):
            day = start + timedelta(weeks=week, days=idx)
            begins = datetime.combine(day, time(16), tzinfo=ZoneInfo("Europe/Belgrade"))
            put(
                ClassSession,
                cohort_id=group.id,
                room_id=room.id,
                start_at=begins,
                end_at=begins + timedelta(hours=1),
                session_date=day,
                status="scheduled",
            )
        for j, (kid, parent) in enumerate(PEOPLE[idx * 2 : idx * 2 + 2]):
            guardian = user("mock.parent." + parent)
            family = put(
                Household,
                name="MOCK " + parent + " family",
                primary_contact_user_id=guardian.id,
                created_at=now,
            )
            grant(guardian, Role.GUARDIAN, ScopeType.HOUSEHOLD, family.id)
            put(
                Guardian,
                user_id=guardian.id,
                household_id=family.id,
                relationship="parent",
                is_billing_contact=True,
                is_emergency_contact=True,
                created_at=now,
            )
            child = put(
                Child,
                household_id=family.id,
                first_name=kid,
                last_name="Mock",
                date_of_birth=date(start.year - lo - j, 1, 1),
                is_demo=True,
                created_at=now,
            )
            en = put(
                Enrollment,
                child_id=child.id,
                offering_id=offering.id,
                status="confirmed",
                pending_reasons=[],
                documents_received=[],
                confirmed_at=now,
                funding="family",
                created_at=now,
            )
            put(
                CohortEnrollment,
                enrollment_id=en.id,
                cohort_id=group.id,
                joined_on=start,
                created_at=now,
            )
            party = put(
                Party,
                organization_id=org.id,
                type="household",
                ref_id=family.id,
                display_name=family.name,
            )
            paid = [60, 25, 0][(idx * 2 + j) % 3]
            doc = put(
                FinancialDocument,
                id=key("invoice-" + kid),
                party_id=party.id,
                type="customer_invoice",
                number=None,
                year=today.year,
                issue_date=today,
                due_date=today + timedelta(days=14),
                currency="EUR",
                status="draft",
                total=60,
                notes="Fictional demonstration only",
                source_type="mock_center",
                party_snapshot={"name": party.display_name},
                issued_by=operator.id,
                issued_at=now,
            )
            put(
                DocumentLine,
                document_id=doc.id,
                position=1,
                description="MOCK " + name,
                quantity=1,
                unit_price=60,
                discount_amount=0,
                tax_rate=0,
                tax_amount=0,
                line_total=60,
                account_category="tuition",
                program_id=program.id,
                enrollment_id=en.id,
                cohort_id=group.id,
                location_id=loc.id,
                price_snapshot={"demo": True},
            )
            doc.number = f"MOCK-CODER-{idx * 2 + j + 1:03}"
            doc.status = "paid" if paid == 60 else "partially_paid" if paid else "issued"
            db.flush()
            if paid:
                payment = put(
                    Payment,
                    party_id=party.id,
                    cash_account_id=cash.id,
                    direction="in",
                    amount=paid,
                    currency="EUR",
                    method="cash",
                    paid_at=now,
                    reference="MOCK-" + kid,
                    recorded_by=operator.id,
                )
                put(PaymentAllocation, payment_id=payment.id, document_id=doc.id, amount=paid)
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    if (
        get_settings().app_env != "development"
        or engine.url.host not in ("localhost", "127.0.0.1")
        or (engine.url.database, engine.url.port) not in {("yep", 5432), ("yep_test", 5433)}
    ):
        raise SystemExit("Only the local development or test database is allowed.")
    with Session(engine) as db:
        changed = seed(db)
        if args.apply:
            db.commit()
        else:
            db.rollback()
    print(
        "Created."
        if args.apply and changed
        else "Preview rolled back."
        if changed
        else "Already seeded; no changes."
    )
