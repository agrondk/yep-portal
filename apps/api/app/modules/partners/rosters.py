import csv
from datetime import date, timedelta
from io import BytesIO, StringIO
from typing import Any
from uuid import UUID
from zipfile import BadZipFile, ZipFile

from fastapi import APIRouter, Request, UploadFile
from openpyxl import load_workbook  # type: ignore[import-untyped]
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.modules.admissions.models import Child, Enrollment
from app.modules.catalog.models import Offering
from app.modules.partners.common import Db, Staff, conflict, event, missing, now, parent, write
from app.modules.partners.models import InstitutionalIdentity, RosterImport
from app.modules.scheduling.models import Cohort, CohortEnrollment

router = APIRouter(tags=["institutional rosters"])
HEAD = ("external_id", "first_name", "last_name", "date_of_birth", "grade")
LIMIT = 500


def parse(data: bytes, filename: str) -> list[dict[str, str]]:
    if not data or len(data) > 2_000_000:
        raise conflict("Upload a non-empty file smaller than 2 MB.")
    raw: list[list[str]] = []
    if filename.lower().endswith(".csv"):
        try:
            for cells in csv.reader(StringIO(data.decode("utf-8-sig")), strict=True):
                if len(raw) > LIMIT:
                    raise conflict("Maximum 500 rows.")
                raw.append(cells)
        except (UnicodeError, csv.Error) as exc:
            raise conflict("Invalid UTF-8 CSV.") from exc
    elif filename.lower().endswith(".xlsx"):
        try:
            with ZipFile(BytesIO(data)) as zipped:
                if (
                    len(zipped.infolist()) > 150
                    or sum(z.file_size for z in zipped.infolist()) > 8_000_000
                ):
                    raise conflict("Workbook exceeds import limits.")
            book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
            try:
                if len(book.worksheets) != 1:
                    raise conflict("Use one roster worksheet.")
                sheet = book.worksheets[0]
                sheet.reset_dimensions()
                for cells_x in sheet.iter_rows():
                    if len(raw) > LIMIT or len(cells_x) > len(HEAD):
                        raise conflict("Workbook exceeds roster dimensions.")
                    vals: list[str] = []
                    for cell in cells_x:
                        val = cell.value
                        if cell.data_type in {"f", "e"}:
                            raise conflict("Formula and error cells are not accepted.")
                        if (
                            len(raw) > 0
                            and len(vals) == 0
                            and val is not None
                            and not isinstance(val, str)
                        ):
                            raise conflict("Store external IDs as text to preserve leading zeroes.")
                        vals.append(
                            val.strftime("%Y-%m-%d")
                            if isinstance(val, date)
                            else ""
                            if val is None
                            else str(val)
                        )
                    raw.append(vals)
            finally:
                book.close()
        except (BadZipFile, ValueError, KeyError, OSError, SyntaxError) as exc:
            raise conflict("Invalid XLSX workbook.") from exc
    else:
        raise conflict("Use CSV or XLSX.")
    if not raw or tuple(x.strip().lower() for x in raw[0]) != HEAD:
        raise conflict("Expected columns: " + ", ".join(HEAD))
    rows = []
    for cells in raw[1:]:
        if not any(v.strip() for v in cells):
            continue
        row = dict(zip(HEAD, (v.strip() for v in cells), strict=False))
        if len(cells) != len(HEAD):
            row["_error"] = "Incorrect column count."
        rows.append(row)
    if not rows:
        raise conflict("No learner rows.")
    return rows


def validate(db: Session, c: Cohort, pid: UUID, rows: list[dict[str, str]]) -> list[dict[str, Any]]:
    existing = set(
        db.scalars(
            select(InstitutionalIdentity.external_id).where(
                InstitutionalIdentity.partner_id == pid,
                InstitutionalIdentity.external_id.in_([r.get("external_id", "") for r in rows]),
            )
        )
    )
    names = {
        (first.casefold(), last.casefold(), str(d))
        for first, last, d in db.execute(
            select(Child.first_name, Child.last_name, Child.date_of_birth)
            .join(InstitutionalIdentity, InstitutionalIdentity.child_id == Child.id)
            .where(InstitutionalIdentity.partner_id == pid)
        )
    }
    seen: set[str] = set()
    out = []
    count = (
        db.scalar(
            select(func.count())
            .select_from(CohortEnrollment)
            .where(CohortEnrollment.cohort_id == c.id, CohortEnrollment.left_on.is_(None))
        )
        or 0
    )
    for idx, r in enumerate(rows, 2):
        errors = []
        warnings = []
        if r.get("_error"):
            errors.append(r["_error"])
        if any(not r.get(k) or len(r[k]) > 120 for k in HEAD[:-1]) or len(r.get("grade", "")) > 50:
            errors.append("Missing or oversized required field.")
        external = r.get("external_id", "")
        if external in seen or external in existing:
            errors.append("Duplicate partner external ID.")
        seen.add(external)
        try:
            if date.fromisoformat(r.get("date_of_birth", "")) > date.today():
                raise ValueError()
        except ValueError:
            errors.append("Invalid birth date; use YYYY-MM-DD.")
        name = (
            r.get("first_name", "").casefold(),
            r.get("last_name", "").casefold(),
            r.get("date_of_birth", ""),
        )
        if name in names:
            warnings.append(
                "Matching name and birth date; confirm only if this is a distinct learner."
            )
        names.add(name)
        if idx - 1 + count > c.capacity:
            errors.append("Cohort capacity exceeded.")
        out.append(
            {
                "row": idx,
                "values": {k: r.get(k, "") for k in HEAD},
                "errors": errors,
                "warnings": warnings,
            }
        )
    return out


def scoped(db: Session, ctx: Staff, key: UUID) -> tuple[Cohort, UUID]:
    c = db.scalar(select(Cohort).where(Cohort.id == key).with_for_update())
    if not c or not c.partner_id:
        raise missing()
    parent(db, ctx, c.partner_id, True)
    if c.status not in {"planned", "running"}:
        raise conflict("Cohort closed.")
    return c, c.partner_id


@router.post("/cohorts/{key}/roster-import", dependencies=write)
def preview(
    key: UUID, file: UploadFile, context: Staff, db: Db, request: Request
) -> dict[str, Any]:
    c, pid = scoped(db, context, key)
    rows = parse(file.file.read(2_000_001), file.filename or "")
    checked = validate(db, c, pid, rows)
    db.execute(delete(RosterImport).where(RosterImport.expires_at < now(), ~RosterImport.committed))
    batch = RosterImport(
        cohort_id=key,
        partner_id=pid,
        prepared_by=context.auth.user.id,
        expires_at=now() + timedelta(hours=1),
        rows=rows,
    )
    db.add(batch)
    db.flush()
    event(db, context, request, "roster.import_previewed", batch.id, pid)
    db.commit()
    return {"id": batch.id, "rows": checked, "can_confirm": not any(r["errors"] for r in checked)}


@router.post("/cohorts/{key}/roster-import/{batch_id}/confirm", dependencies=write)
def confirm(key: UUID, batch_id: UUID, context: Staff, db: Db, request: Request) -> dict[str, int]:
    c, pid = scoped(db, context, key)
    b = db.get(RosterImport, batch_id, with_for_update=True)
    if not b or b.cohort_id != key or b.partner_id != pid or b.prepared_by != context.auth.user.id:
        raise missing()
    if b.committed:
        return {"imported": b.imported}
    if b.expires_at < now():
        raise conflict("Preview expired.")
    if any(r["errors"] for r in validate(db, c, pid, b.rows)):
        raise conflict("Roster validation failed; preview again.")
    o = db.get_one(Offering, c.offering_id)
    joined = max(o.start_date, date.today())
    if joined > o.end_date:
        raise conflict("Offering already ended.")
    for r in b.rows:
        ch = Child(
            first_name=r["first_name"],
            last_name=r["last_name"],
            date_of_birth=date.fromisoformat(r["date_of_birth"]),
            grade=r.get("grade") or None,
            created_at=now(),
        )
        db.add(ch)
        db.flush()
        db.add(InstitutionalIdentity(child_id=ch.id, partner_id=pid, external_id=r["external_id"]))
        e = Enrollment(
            child_id=ch.id,
            offering_id=o.id,
            status="active",
            pending_reasons=[],
            documents_received=[],
            funding="institution",
            confirmed_at=now(),
            created_at=now(),
        )
        db.add(e)
        db.flush()
        db.add(
            CohortEnrollment(cohort_id=c.id, enrollment_id=e.id, joined_on=joined, created_at=now())
        )
    b.imported = len(b.rows)
    b.rows = []
    b.committed = True
    event(db, context, request, "roster.import_committed", b.id, pid)
    db.commit()
    return {"imported": b.imported}
