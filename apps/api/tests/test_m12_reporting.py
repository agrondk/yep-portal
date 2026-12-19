from datetime import date

from app.modules.core.models import Location, Organization, Role
from app.modules.reporting.service import bounds
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course


def test_reporting_year(db):
    org = db.get_one(Location, course(db).location_id).organization_id
    db.get_one(Organization, org).reporting_year_start_month = 9
    _, owner = account(db, Role.OWNER_ADMIN)
    _, guardian = account(db)
    path = f"{PREFIX}/reports/enrollment-delivery?org={org}&period=YTD&end=2026-04-30"
    result = owner.get(path)
    assert result.status_code == 200, result.text
    assert result.json()["start"] == "2025-09-01"
    assert result.json()["metrics"] == {
        "confirmed_children": 0,
        "new_enrollments": 0,
        "delivered_sessions": 0,
    }
    assert guardian.get(path).status_code == 404
    assert bounds("MTD", date(2026, 4, 30), None, 9)[0] == date(2026, 4, 1)
