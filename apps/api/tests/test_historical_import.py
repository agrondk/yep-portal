from io import BytesIO
from zipfile import ZipFile

from openpyxl import Workbook
from sqlalchemy import select

from app.modules.core.models import Location, Role
from app.modules.imports.readers import parsed
from tests.admissions.test_families import PREFIX, account
from tests.admissions.test_families import db as db
from tests.admissions.test_workflow import course

SAMPLE = "source_key;name;type\nL1;Qendër ç;center\n"


def test_encodings_formats_and_zip():
    expected = parsed(SAMPLE.encode(), "test.csv")[1]
    assert parsed(SAMPLE.encode("cp1250"), "test.csv", encoding="cp1250")[1] == expected
    assert parsed(SAMPLE.replace(";", "\t").encode(), "test.txt")[1] == expected
    wb = Workbook()
    wb.active.append(["source_key", "name", "type"])
    wb.active.append(["L1", "Qendër ç", "center"])
    data = BytesIO()
    wb.save(data)
    assert parsed(data.getvalue(), "test.xlsx")[1] == expected
    assert (
        parsed(
            b'{"rows":[{"source_key":"L1","name":"Qend\\u00ebr \\u00e7","type":"center"}]}',
            "test.json",
            path="rows",
        )[1]
        == expected
    )
    assert (
        parsed(
            (
                "<root><row><source_key>L1</source_key><name>Qendër ç</name>"
                "<type>center</type></row></root>"
            ).encode(),
            "test.xml",
        )[1]
        == expected
    )


def test_review_commit_correct_and_undo(db):
    org = db.get_one(Location, course(db).location_id).organization_id
    _, client = account(db, Role.OWNER_ADMIN)
    _, denied = account(db)
    base = PREFIX + "/imports"

    def upload(content, name="test.csv"):
        res = client.post(base + "/upload?org=" + str(org), files={"files": (name, content)})
        assert res.is_success, res.text
        return res.json()[0]["id"]

    def run(path):
        res = client.post(base + "/" + path)
        assert res.is_success, res.text
        return res.json()

    buf = BytesIO()
    with ZipFile(buf, "w") as z:
        z.writestr("locations.csv", SAMPLE.encode())
    job = upload(buf.getvalue(), "example.zip")
    assert denied.get(base + "/" + job + "/rows").status_code == 404
    assert client.post(base + "/" + job + "/commit?confirm=true").status_code == 409
    assert run(job + "/preview")[0]["status"] == "valid"
    assert not db.scalar(select(Location.id).where(Location.name == "Qendër ç"))
    run(job + "/commit?confirm=true")
    loc = db.scalars(select(Location).where(Location.name == "Qendër ç")).one()
    assert not loc.active
    assert upload(SAMPLE.encode()) == job
    fix = upload(SAMPLE.replace("Qendër ç", "Updated test").encode())
    assert run(fix + "/preview")[0]["prior"]["name"] == "Qendër ç"
    assert client.post(base + "/" + fix + "/commit?confirm=true").status_code == 409
    run(fix + "/rows/2/resolve?action=accept")
    run(fix + "/commit?confirm=true")
    db.refresh(loc)
    assert loc.name == "Updated test"
    assert client.post(base + "/" + job + "/rollback").status_code == 409
    run(fix + "/rollback")
    db.refresh(loc)
    assert loc.name == "Qendër ç"
    from datetime import UTC, datetime

    from app.modules.catalog.models import Room

    room = Room(location_id=loc.id, name="Synthetic room", capacity=1, created_at=datetime.now(UTC))
    db.add(room)
    db.commit()
    assert client.post(base + "/" + job + "/rollback").status_code == 409
    db.delete(room)
    db.commit()
    key = loc.id
    run(job + "/rollback")
    assert db.get(Location, key) is None


def test_pdf_requires_review(db):
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

    data = BytesIO()
    table = Table([["source_key", "name", "type"], ["pdf-test", "Synthetic site", "center"]])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)]))
    SimpleDocTemplate(data).build([table])
    org = db.get_one(Location, course(db).location_id).organization_id
    _, client = account(db, Role.OPERATIONS_COORDINATOR)
    base = PREFIX + "/imports"
    uploaded = client.post(
        base + "/upload?org=" + str(org), files={"files": ("example.pdf", data.getvalue())}
    )
    assert uploaded.is_success, uploaded.text
    job = base + "/" + uploaded.json()[0]["id"]
    assert client.post(job + "/preview").json()[0]["status"] == "needs_review"
    assert client.post(job + "/commit?confirm=true").status_code == 409
    assert client.post(job + "/rows/2/resolve?action=accept").is_success
    assert client.post(job + "/commit?confirm=true").is_success
