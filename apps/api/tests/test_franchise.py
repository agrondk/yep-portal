from decimal import Decimal
from uuid import uuid4

from sqlalchemy import select

from app.modules.catalog.models import Program
from app.modules.core.models import Location, Role
from app.modules.finance.models import FinancialDocument, Party
from app.modules.franchise.service import PROGRAMS, summarize
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course, post


def test_exact_scope_and_deduplication():
    child = uuid4()
    codes = (*PROGRAMS, "YOUNG_CODERS", "ALGO_PLAY_EXTRA")
    events = [
        (c, "center", metric, key, Decimal(12))
        for c in codes
        for metric, key in (("children", child), ("enrollments", uuid4()), ("invoiced", uuid4()))
    ]
    result = summarize(events)
    assert result["total"]["children"] == 1
    assert result["total"]["enrollments"] == 4
    assert result["total"]["invoiced"] == "48.00"
    assert all(result[c]["children"] == 1 for c in PROGRAMS)
    assert not set(codes[4:]).intersection(result)


def test_report_lifecycle(db):
    offering = course(db)
    org = db.get_one(Location, offering.location_id).organization_id
    offering.program_id = db.scalars(select(Program.id).where(Program.code == PROGRAMS[0])).one()
    supplier = Party(organization_id=org, type="supplier", display_name="Test franchisor")
    db.add(supplier)
    db.flush()
    _, owner = account(db, Role.OWNER_ADMIN)
    _, guardian = account(db)
    base = "/franchise"
    a = post(
        owner,
        f"{base}/agreements?org={org}",
        {"franchisor_party_id": str(supplier.id), "start_date": "2026-01-01"},
    )
    path = f"{base}/reports/generate?agreement_id={a['id']}&from=2026-10-01&to=2026-10-31"
    assert guardian.post(PREFIX + path).status_code == 404
    first = post(owner, path)
    assert not first["snapshot"]["fees"]
    post(
        owner,
        base + "/rules",
        dict(
            agreement_id=a["id"],
            type="fixed_periodic",
            basis="period",
            basis_definition="Contract periodic fee",
            period="monthly",
            rate_or_amount="25",
            valid_from="2026-01-01",
        ),
    )
    second = post(owner, path)
    assert second["version"] == 2
    assert second["snapshot"]["fees"][0]["amount"] == "25.00"
    rec = f"{base}/reports/{second['id']}"
    assert owner.post(PREFIX + rec + "/create-fee-bill").status_code == 409
    post(owner, rec + "/finalize")
    post(owner, rec + "/submit")
    for fmt, signature in [("pdf", b"%PDF"), ("csv", b"\xef\xbb\xbf"), ("xlsx", b"PK")]:
        response = owner.get(PREFIX + rec + "/export?format=" + fmt)
        assert response.is_success and response.content.startswith(signature)
    bill = post(owner, rec + "/create-fee-bill")
    assert post(owner, rec + "/create-fee-bill") == bill
    doc = db.scalar(select(FinancialDocument).where(FinancialDocument.id == bill["document_id"]))
    assert doc.status == "draft" and doc.total == Decimal(25)
    third = post(owner, path)
    path3 = f"{base}/reports/{third['id']}"
    post(owner, path3 + "/finalize")
    assert owner.post(PREFIX + path3 + "/create-fee-bill").status_code == 409
    assert (
        first["snapshot"]
        == owner.get(PREFIX + base + "/reports?agreement_id=" + a["id"]).json()[-1]["snapshot"]
    )
