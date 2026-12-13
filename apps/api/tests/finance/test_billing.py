import os
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from pathlib import Path
from uuid import UUID, uuid4

from pypdf import PdfReader
from sqlalchemy import func, select

from app.modules.admissions.models import Enrollment
from app.modules.catalog.models import FeeModel
from app.modules.core.models import Location, Role, RoleAssignment, ScopeType
from app.modules.finance.billing_hooks import is_payment_requirement_satisfied
from app.modules.finance.models import FinancialDocument
from app.modules.finance.transactions import Payment
from app.modules.partners.models import SessionConfirmation
from app.modules.scheduling.models import ClassSession, Cohort
from tests.admissions.test_families import PREFIX, account, household
from tests.admissions.test_workflow import application, course, create_offer, post
from tests.finance.test_ledger import BASE, invoice, setup
from tests.partners.test_institutions import prepare


def cash(c, org):
    return c.post(
        BASE + "/accounts",
        json={
            "organization_id": str(org),
            "type": "cash",
            "name": "Demo till",
            "opening_date": str(date.today()),
        },
    ).json()["id"]


def send(c, path, data=None, key=None):
    return c.post(BASE + path, json=data, headers={"Idempotency-Key": key or uuid4().hex})


def test_partial_split_credit_reverse_refund_and_receipts(db):
    c, org, p = setup(db)
    aid = cash(c, org)
    ids = []
    for _ in range(2):
        d = c.post(BASE + "/documents", json=invoice(p)).json()["id"]
        assert c.post(BASE + "/documents/" + d + "/issue").is_success
        ids.append(d)
    pay = {
        "party_id": p,
        "cash_account_id": aid,
        "method": "cash",
        "amount": "2.50",
        "allocations": [
            {"amount": "0.50", "document_id": ids[0]},
            {"amount": "1.00", "document_id": ids[1]},
        ],
    }
    result = send(c, "/payments", pay, "first")
    assert result.is_success, result.text
    pid = result.json()["id"]
    assert result.json()["unallocated"] == "1.00"
    assert send(c, "/payments", pay, "first").json() == result.json()
    assert send(c, "/payments", {**pay, "amount": "3.00"}, "first").status_code == 409
    assert db.scalar(select(func.count()).select_from(Payment)) == 1
    assert (
        send(
            c,
            "/payments/" + pid + "/allocate",
            {"allocations": [{"amount": ".51", "document_id": ids[0]}]},
        ).status_code
        == 409
    )
    assert (
        send(
            c,
            "/payments/" + pid + "/allocate",
            {"allocations": [{"amount": ".50", "document_id": ids[0]}]},
        ).json()["unallocated"]
        == "0.50"
    )
    credit = send(c, "/documents/" + ids[0] + "/credit-note", {"reason": "Cancelled workshop"})
    assert credit.json()["type"] == "credit_note"
    assert c.get(BASE + "/payments").json()[0]["unallocated"] == "1.50"
    refund = send(
        c, "/payments/" + pid + "/refunds", {"amount": "1.25", "reason": "Requested by payer"}
    ).json()["id"]
    _, admin = account(db, Role.OWNER_ADMIN)
    assert send(admin, "/refunds/" + refund + "/approve").status_code == 409
    assert send(c, "/refunds/" + refund + "/approve", key="approved").json()["amount"] == "1.25"
    assert send(c, "/refunds/" + refund + "/approve", key="approved").json()["direction"] == "out"
    assert send(c, "/payments/" + pid + "/reverse", {"reason": "Duplicate"}).status_code == 409
    p2 = send(c, "/payments", {**pay, "allocations": []}).json()["id"]
    assert (
        send(c, "/payments/" + p2 + "/reverse", {"reason": "Duplicate"}).json()["direction"]
        == "out"
    )
    for lang in ("sq", "en"):
        for kind, route in [
            ("invoice", "/documents/" + ids[1] + "/pdf"),
            ("receipt", "/payments/" + pid + "/pdf"),
        ]:
            pdf = c.get(BASE + route, params={"lang": lang})
            assert (
                pdf.is_success and "EUR" in PdfReader(BytesIO(pdf.content)).pages[0].extract_text()
            )
            if root := os.getenv("YEP_FINANCE_PDF_SAMPLES"):
                (Path(root) / f"{kind}-{lang}.pdf").write_bytes(pdf.content)
    assert c.post(BASE + "/payments", json=pay).status_code == 422


def test_family_free_sponsor_paid_and_scope(db):
    _, staff = account(db, Role.OWNER_ADMIN)
    _, family = account(db)
    household(family)
    _, outsider = account(db)
    household(outsider)
    for fee in [FeeModel.FREE, FeeModel.SPONSORED, FeeModel.PER_CHILD_TERM]:
        o = course(db, fee)
        o.list_price = Decimal(48)
        _, appid = application(family, staff, o)
        offered = create_offer(staff, appid)
        eid = post(family, "/me/offers/" + offered["id"] + "/accept")["id"]
        body = {"enrollment_id": eid, "issue_date": str(date.today())}
        org = db.get_one(Location, o.location_id).organization_id
        if fee == FeeModel.SPONSORED:
            assert send(staff, "/family-invoices", body).status_code == 409
            partner = post(
                staff,
                "/partners",
                {"organization_id": str(org), "type": "sponsor", "name": "Test sponsor"},
            )
            sp = post(
                staff,
                "/finance/parties",
                {
                    "organization_id": str(org),
                    "display_name": "Test sponsor",
                    "type": "partner",
                    "ref_id": partner["id"],
                },
            )
            funding = post(
                staff,
                "/finance/funding-commitments",
                {
                    "sponsor_party_id": sp["id"],
                    "amount": "50",
                    "valid_from": str(date.today()),
                    "valid_to": str(date.today()),
                },
            )
            body["commitment_id"] = funding["id"]
        result = send(staff, "/family-invoices", body)
        assert result.is_success, result.text
        if fee != FeeModel.PER_CHILD_TERM:
            assert (
                result.json()["guardian_debt"] == "0.00"
                and family.get(PREFIX + "/me/invoices").json() == []
            )
            continue
        did = result.json()["document_id"]
        assert send(staff, "/family-invoices", body).json()["document_id"] == did
        assert not is_payment_requirement_satisfied(db, UUID(eid))
        assert family.get(PREFIX + "/me/invoices").json()[0]["balance"] == "48.00"
        assert outsider.get(PREFIX + "/me/invoices/" + did + "/pdf").status_code == 404
        aid = cash(staff, org)
        res = send(
            staff,
            "/payments",
            {
                "party_id": db.get_one(FinancialDocument, UUID(did)).party_id.hex,
                "amount": "48",
                "method": "cash",
                "cash_account_id": aid,
                "allocations": [{"amount": "48", "document_id": did}],
            },
        )
        assert res.is_success, res.text
        assert is_payment_requirement_satisfied(db, UUID(eid))
        assert "payment" not in db.get_one(Enrollment, UUID(eid)).pending_reasons
        assert family.get(PREFIX + "/me/payments/" + res.json()["id"] + "/pdf").is_success
        assert outsider.get(PREFIX + "/me/payments/" + res.json()["id"] + "/pdf").status_code == 404
        send(staff, "/payments/" + res.json()["id"] + "/reverse", {"reason": "Wrong entry"})
        assert not is_payment_requirement_satisfied(db, UUID(eid))


def test_school_monthly_run_preview_dedupe_and_cutoff(db):
    c, p, body, _, loc = prepare(db)
    start = date(2026, 5, 1)
    opt = {
        **body["options"][0],
        "start_date": str(start),
        "promo_valid_until": "2026-05-31",
        "promo_sessions_limit": None,
        "weeks_planned": 10,
    }
    a = post(c, "/agreements", {"partner_id": p["id"], "title": "Test", "option": opt})
    post(c, "/agreements/" + a["id"] + "/sign")
    oid = post(
        c, "/agreements/" + a["id"] + "/activate", {"location_id": loc, "age_min": 6, "age_max": 12}
    )["offering_id"]
    groups = list(db.scalars(select(Cohort).where(Cohort.offering_id == UUID(oid))))
    actor = db.scalar(select(RoleAssignment.user_id).where(RoleAssignment.role == Role.OWNER_ADMIN))
    for i in range(55):
        day = start + timedelta(days=i // 13 * 7) if i < 52 else date(2026, 6, 1)
        dt = datetime(day.year, day.month, day.day, i % 3 + 8, tzinfo=UTC)
        session = ClassSession(
            cohort_id=groups[i % 13].id,
            session_date=day,
            start_at=dt,
            end_at=dt + timedelta(minutes=60),
            status="delivered" if i != 54 else "scheduled",
        )
        db.add(session)
        db.flush()
        db.add(
            SessionConfirmation(
                session_id=session.id,
                partner_id=UUID(p["id"]),
                status="disputed" if i == 53 else "confirmed",
                confirmed_by=actor,
                confirmed_at=dt,
            )
        )
    db.commit()
    path = BASE + "/institutional-invoices/run?month=2026-05"
    planned = c.post(path).json()["agreements"][0]
    assert planned["sessions"] == 52 and planned["total"] == "2080.00"
    assert db.scalar(select(func.count()).select_from(FinancialDocument)) == 0
    did = c.post(path + "&commit=true").json()["agreements"][0]["document_id"]
    assert c.post(path + "&commit=true").json()["agreements"] == []
    june = c.post(path.replace("05", "06")).json()["agreements"][0]
    assert june["sessions"] == 1 and june["total"] == "60.00"
    u, school = account(db, Role.SCHOOL_COORDINATOR)
    grant = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == u.id)).one()
    grant.scope_type, grant.scope_id = ScopeType.PARTNER, UUID(p["id"])
    db.commit()
    assert school.get(PREFIX + "/school/me/invoices").json()["items"][0]["id"] == did
    assert school.get(PREFIX + "/school/me/invoices/" + did + "/pdf").is_success
    grant.scope_id = uuid4()
    db.commit()
    assert school.get(PREFIX + "/school/me/invoices/" + did + "/pdf").status_code == 404


def test_configured_tax_installments_discount_and_balance(db):
    c, org, party = setup(db)
    first = cash(c, org)
    second = post(
        c,
        "/finance/accounts",
        {
            "organization_id": str(org),
            "name": "Test bank",
            "type": "bank",
            "opening_date": str(date.today()),
        },
    )["id"]
    move = {
        "from_account_id": first,
        "to_account_id": second,
        "amount": "1.25",
        "day": str(date.today()),
        "reference": "Test deposit",
    }
    assert (
        send(c, "/transfers", move, "transfer").json()
        == send(c, "/transfers", move, "transfer").json()
    )
    assert {a["id"]: a["balance"] for a in c.get(BASE + "/account-balances").json()} == {
        first: "-1.25",
        second: "1.25",
    }
    tax = {"organization_id": str(org), "name": "Synthetic rate", "rate": "10", "active": True}
    assert send(c, "/tax-settings", tax).status_code == 409
    assert send(c, "/tax-settings", {**tax, "confirmed_by_finance": True}).is_success
    draft = invoice(party)
    draft["installments"] = []
    doc = send(c, "/documents", draft).json()
    assert doc["total"] == "1.10" and doc["lines"][0]["tax_amount"] == "0.10"
    _, admin = account(db, Role.OWNER_ADMIN)
    _, family = account(db)
    household(family)
    o = course(db, FeeModel.PER_CHILD_TERM)
    _, appid = application(family, admin, o)
    eid = post(family, "/me/offers/" + create_offer(admin, appid)["id"] + "/accept")["id"]
    day = str(date.today())
    assert send(
        c,
        "/fee-schedules",
        {"offering_id": str(o.id), "amount": "100", "valid_from": day, "days": [0, 30]},
    ).is_success
    org2 = str(db.get_one(Location, o.location_id).organization_id)
    rule = send(
        c,
        "/discounts",
        {
            "organization_id": org2,
            "code": "TEST",
            "value": "20",
            "type": "percent",
            "valid_from": day,
        },
    ).json()["id"]
    body = {"discount_id": rule, "enrollment_id": eid, "issue_date": day}
    assert send(c, "/family-invoices", body).status_code == 409
    assert send(c, "/discounts/" + rule + "/approve").is_success
    did = send(c, "/family-invoices", body).json()["document_id"]
    result = c.get(BASE + "/documents/" + did).json()
    assert result["total"] == "80.00" and [x["amount"] for x in result["installments"]] == [
        "40.00",
        "40.00",
    ]
    assert send(
        c,
        "/payments",
        {
            "party_id": result["party_id"],
            "cash_account_id": cash(c, org2),
            "method": "cash",
            "amount": "40.00",
            "allocations": [{"document_id": did, "amount": "40.00"}],
        },
    ).is_success
    assert is_payment_requirement_satisfied(db, UUID(eid))
