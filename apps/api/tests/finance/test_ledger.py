from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from threading import Barrier
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.core.models import AuditEvent, Organization, Role, RoleAssignment, ScopeType
from app.modules.finance.models import NumberingSequence
from app.modules.finance.router import reserve_number
from tests.admissions.test_families import PREFIX, account

BASE = PREFIX + "/finance"


def test_number_reservations_are_transactional_across_connections(db):
    engine = db.get_bind().engine
    assert engine.url.database == "yep_test"
    kind = "synthetic-" + uuid4().hex
    barrier = Barrier(2)

    def reserve(_):
        with Session(engine) as session, session.begin():
            barrier.wait(timeout=10)
            return reserve_number(session, kind, 2026, "TEST")

    try:
        with Session(engine) as tx:
            assert reserve_number(tx, kind, 2026, "TEST") == "TEST-2026-000001"
            tx.flush()
            tx.rollback()
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert sorted(pool.map(reserve, range(2))) == ["TEST-2026-000001", "TEST-2026-000002"]
    finally:
        with engine.begin() as conn:
            conn.execute(delete(NumberingSequence).where(NumberingSequence.doc_type == kind))


def setup(db):
    _, staff = account(db, Role.FINANCE_OFFICER)
    org = Organization(name="Synthetic Finance School", created_at=datetime.now(UTC))
    db.add(org)
    db.commit()
    party = staff.post(
        BASE + "/parties",
        json={"organization_id": str(org.id), "type": "lender", "display_name": "Demo party"},
    )
    assert party.status_code == 201, party.text
    return staff, org.id, party.json()["id"]


def invoice(party):
    return {
        "party_id": party,
        "issue_date": "2026-12-01",
        "due_date": "2026-12-30",
        "lines": [
            {
                "quantity": "1.005",
                "unit_price": "1.00",
                "discount_amount": "0.01",
                "description": "Workshop",
            }
        ],
        "installments": [
            {"due_date": "2026-12-10", "amount": "0.30"},
            {"due_date": "2026-12-30", "amount": "0.70"},
        ],
    }


def test_drafts_numbering_installments_and_immutability(db):
    staff, _, party = setup(db)
    body = invoice(party)
    path = BASE + "/documents"
    bad = {**body, "installments": [{"amount": "0.99", "due_date": body["due_date"]}]}
    assert staff.post(path, json=bad).status_code == 409
    draft = staff.post(path, json=body)
    assert draft.status_code == 201, draft.text
    key = draft.json()["id"]
    assert draft.json()["number"] is None and draft.json()["total"] == "1.00"
    assert draft.json()["lines"][0]["tax_amount"] == "0.00"
    edited = staff.put(path + "/" + key, json={**body, "notes": "Approved terms"})
    assert edited.status_code == 200 and edited.json()["notes"] == "Approved terms"
    for _ in range(2):
        issued = staff.post(path + "/" + key + "/issue")
        assert issued.is_success, issued.text
        assert issued.json()["number"] == "INV-2026-000001"
    assert staff.put(path + "/" + key, json=body).status_code == 409
    for sql in [
        "UPDATE document_line SET unit_price=20 WHERE document_id=:key",
        "DELETE FROM installment WHERE document_id=:key",
        "UPDATE financial_document SET total=10 WHERE id=:key",
        "UPDATE financial_document SET status='draft', number=NULL WHERE id=:key",
    ]:
        with pytest.raises(IntegrityError), db.begin_nested():
            db.execute(text(sql), {"key": UUID(key)})
    second = staff.post(path, json=body).json()["id"]
    assert staff.post(path + "/" + second + "/issue").json()["number"] == "INV-2026-000002"
    assert (
        len(db.scalars(select(AuditEvent).where(AuditEvent.action == "numbering.reserved")).all())
        == 2
    )
    assert staff.get(path, params={"status": "draft"}).json() == []


def test_scoped_accounts_parties_and_nested_documents(db):
    staff, org, party = setup(db)
    cash = {
        "name": "Demo till",
        "organization_id": str(org),
        "type": "cash",
        "opening_date": "2026-12-01",
    }
    assert staff.post(BASE + "/accounts", json=cash).status_code == 201
    assert staff.post(BASE + "/accounts", json=cash).status_code == 409
    assert (
        staff.post(BASE + "/accounts", json={**cash, "iban": "DE12000000000000000000"}).status_code
        == 422
    )
    path = BASE + "/documents"
    body = invoice(party)
    key = staff.post(path, json=body).json()["id"]
    actor, other = account(db, Role.FINANCE_OFFICER)
    second = Organization(name="Other organization", created_at=datetime.now(UTC))
    db.add(second)
    db.flush()
    assignment = db.scalars(select(RoleAssignment).where(RoleAssignment.user_id == actor.id)).one()
    assignment.scope_id = second.id
    db.commit()
    for url in ("/documents", "/accounts", "/parties"):
        assert other.get(BASE + url).json() == []
    assert other.get(path + "/" + key).status_code == 404
    assert other.post(path + "/" + key + "/issue").status_code == 404
    assert other.post(path, json=body).status_code == 404
    assert other.post(BASE + "/accounts", json=cash).status_code == 404
    assignment.scope_type = ScopeType.PARTNER
    assignment.scope_id = None
    db.commit()
    assert other.get(BASE + "/parties").json() == []
    for role in (Role.SCHOOL_COORDINATOR, Role.GUARDIAN, Role.OPERATIONS_COORDINATOR):
        _, client = account(db, role)
        assert client.get(path).status_code == 403
        assert client.post(path, json=body).status_code == 403
