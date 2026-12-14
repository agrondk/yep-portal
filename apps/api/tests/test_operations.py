from datetime import UTC, date, datetime
from uuid import uuid4

from app.modules.core.models import Location, Role
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course, post


def test_capital_purchase_and_kit(db):
    _, owner = account(db, Role.OWNER_ADMIN)
    _, finance = account(db, Role.FINANCE_OFFICER)
    _, guardian = account(db, Role.GUARDIAN)
    o = course(db)
    location = str(o.location_id)
    org = str(db.get_one(Location, o.location_id).organization_id)
    school = Location(
        organization_id=db.get_one(Location, o.location_id).organization_id,
        name="Test school",
        created_at=datetime.now(UTC),
        type="school",
        active=True,
    )
    db.add(school)
    db.commit()
    q = "?org=" + org
    assert guardian.get(PREFIX + "/inventory/workspace" + q).status_code == 404
    supplier = post(owner, "/suppliers" + q, {"display_name": "Demo supplier"})["id"]
    cat = next(
        c for c in owner.get(PREFIX + "/expense-categories").json() if c["kind"] == "capital"
    )["id"]
    day = str(date.today())
    month = day[:7]
    bill = post(
        finance,
        "/bills" + q,
        {
            "supplier_party_id": supplier,
            "issue_date": day,
            "due_date": day,
            "lines": [{"category_id": cat, "amount": "20", "description": "Parts"}],
        },
    )["id"]
    post(finance, "/bills/" + bill + "/decision/submit")
    assert finance.post(PREFIX + "/bills/" + bill + "/decision/approve").status_code == 409
    post(owner, "/bills/" + bill + "/decision/approve")
    category = post(owner, "/inventory/categories" + q, {"name": "Robotics", "type": "kit"})["id"]

    def item(sku, tracking):
        return post(
            owner,
            "/inventory/items" + q,
            {
                "category_id": category,
                "default_location_id": location,
                "tracking": tracking,
                "name": sku,
                "sku": sku,
            },
        )["id"]

    part = item("DEMO-BAT", "quantity")
    kit = item("DEMO-KIT", "serialized")
    action = {"item_id": part, "location_id": location, "qty": 10}
    post(
        owner,
        "/inventory/receipts" + q,
        {"supplier_party_id": supplier, "supplier_bill_document_id": bill, "lines": [action]},
    )
    asset = post(owner, "/inventory/assets", {"item_id": kit, "asset_tag": uuid4().hex})["id"]
    design = post(
        owner, "/inventory/kits", {"item_id": kit, "version": 1, "components": {part: 5}}
    )["id"]
    base = {"item_id": kit, "asset_id": asset, "location_id": location}
    post(owner, "/inventory/kits/assemble", {**base, "kit_definition_id": design})
    post(owner, "/inventory/transfers", {**base, "destination_id": str(school.id)})
    base["location_id"] = str(school.id)
    from tests.scheduling.test_cohorts import cohort

    group = cohort(owner, o, "Demo kit")
    assign = {**base, "for_type": "cohort", "for_id": group}
    res = post(owner, "/inventory/reservations", {**assign, "start": day, "end": day})["id"]
    check = post(owner, "/inventory/checkouts", {**assign, "reservation_id": res})["id"]
    post(
        owner,
        "/inventory/checkouts/" + check + "/return",
        {"location_id": location, "missing_parts": {part: 2}},
    )
    post(
        owner,
        "/inventory/kits/disassemble",
        {**base, "location_id": location, "kit_definition_id": design},
    )

    def onhand():
        return next(
            i
            for i in owner.get(PREFIX + "/inventory/workspace" + q).json()["items"]
            if i["id"] == part
        )["balances"][location]

    assert onhand() == 8
    assert (
        owner.post(PREFIX + "/inventory/movements", json={**action, "type": "consume"}).status_code
        == 409
    )
    count = post(owner, "/inventory/counts", {"location_id": location, "counts": {part: 7}})["id"]
    post(owner, "/inventory/counts/" + count + "/post?reason=damaged")
    movement = post(owner, "/inventory/movements", {**action, "qty": 1, "type": "consume"})["id"]
    post(owner, "/inventory/movements/" + movement + "/reverse?reason=correction")
    assert onhand() == 7
    assert owner.get(PREFIX + "/inventory/register.pdf" + q).content.startswith(b"%PDF")
    assert owner.get(PREFIX + "/expenses/summary" + q + "&period=" + month).json()["totals"] == {
        "capital": "20.00"
    }
    assert (
        owner.get(PREFIX + "/expenses/summary" + q + "&period=" + month + "&basis=paid").json()[
            "totals"
        ]
        == {}
    )
    a = post(
        owner,
        "/finance/accounts",
        {"name": "Cash", "type": "cash", "opening_date": day, "organization_id": org},
    )["id"]
    body = {"cash_account_id": a, "amount": "20", "reference": "Demo"}
    resp = owner.post(
        PREFIX + "/bills/" + bill + "/pay", json=body, headers={"Idempotency-Key": "capital"}
    )
    assert resp.is_success, resp.text
    assert owner.get(PREFIX + "/expenses/summary" + q + "&period=" + month + "&basis=paid").json()[
        "totals"
    ] == {"capital": "20.00"}


def test_recurring_part_payments_and_claim_privacy(db):
    _, owner = account(db, Role.OWNER_ADMIN)
    _, finance = account(db, Role.FINANCE_OFFICER)
    _, teacher = account(db, Role.INSTRUCTOR)
    _, other = account(db, Role.INSTRUCTOR)
    org = str(db.get_one(Location, course(db).location_id).organization_id)
    q = "?org=" + org
    day = str(date.today())
    month = day[:7]
    s = post(owner, "/suppliers" + q, {"display_name": "Utility"})["id"]
    cat = next(
        c for c in owner.get(PREFIX + "/expense-categories").json() if c["name_en"] == "Electricity"
    )["id"]
    post(
        owner,
        "/recurring-bills" + q,
        {
            "supplier_party_id": s,
            "category_id": cat,
            "amount": "30",
            "frequency": "monthly",
            "day_of_month": 1,
            "next_run_date": month + "-01",
        },
    )
    path = "/recurring-bills/run" + q + "&period=" + month
    key = post(owner, path)[0]
    assert post(owner, path) == []
    post(owner, "/approval-policies" + q, {"min_amount": 0, "approver_role": "finance_officer"})
    post(owner, "/bills/" + key + "/decision/submit")
    post(finance, "/bills/" + key + "/decision/approve")
    a = post(
        owner,
        "/finance/accounts",
        {"name": "Demo", "type": "cash", "opening_date": day, "organization_id": org},
    )["id"]
    for idx, amount in enumerate(["12", "18"]):
        body = {"cash_account_id": a, "amount": amount, "reference": "Receipt"}
        for _ in range(2):
            r = finance.post(
                PREFIX + "/bills/" + key + "/pay", json=body, headers={"Idempotency-Key": str(idx)}
            )
            assert r.is_success, r.text
        assert r.json()["status"] == ["partially_paid", "paid"][idx]
    assert float(owner.get(PREFIX + "/suppliers/" + s + "/balance" + q).json()["balance"]) == 0
    for basis in ["incurred", "paid"]:
        assert (
            float(
                owner.get(
                    PREFIX + "/expenses/summary" + q + "&period=" + month + "&basis=" + basis
                ).json()["totals"]["operating"]
            )
            == 30
        )
    post(owner, "/budgets" + q, {"year": date.today().year, "category_id": cat, "amount": "40"})
    assert (
        float(owner.get(PREFIX + "/budgets" + q + "&year=" + day[:4]).json()[0]["remaining"]) == 10
    )
    post(owner, "/expenses/claims-setting" + q + "&enabled=true")
    claim = post(
        teacher,
        "/bills" + q,
        {
            "supplier_party_id": s,
            "issue_date": day,
            "due_date": day,
            "lines": [{"category_id": cat, "amount": "1", "description": "Claim"}],
        },
    )
    assert other.get(PREFIX + "/my/expense-claims" + q).json() == []
    assert other.post(PREFIX + "/bills/" + claim["id"] + "/decision/submit").status_code == 404
