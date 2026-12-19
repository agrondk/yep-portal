import csv
import hashlib
import json
from datetime import UTC, datetime
from io import StringIO
from pathlib import PurePosixPath
from typing import Any, Literal
from uuid import UUID

from fastapi import APIRouter, Request, Response, UploadFile
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.modules.core.models import Location, Organization
from app.modules.finance.router import Db, log, missing, problem, write
from app.modules.finance.schemas import Data
from app.modules.imports.models import ImportJob, ImportRow, LocationSource
from app.modules.imports.readers import MAX_BYTES, archive, parsed
from app.modules.inventory.router import OPS, Auth, scope, view

router = APIRouter(prefix="/imports", tags=["historical imports"])
PROFILE = "branches_locations"
FIELDS = ("source_key", "name", "type", "address")
TYPES = {"center", "school", "kindergarten", "other"}


def authorized(db: Db, auth: Auth, key: UUID) -> ImportJob:
    j = db.get(ImportJob, key, with_for_update=True)
    if not j:
        raise missing()
    scope(db, auth, j.organization_id, OPS)
    db.get_one(Organization, j.organization_id, with_for_update=True)
    return j


def audit(db: Db, auth: Auth, req: Request, j: ImportJob, action: str) -> None:
    log(
        db,
        scope(db, auth, j.organization_id, OPS),
        req,
        "import." + action,
        j.id,
        j.organization_id,
    )


def rows(db: Db, j: ImportJob) -> list[ImportRow]:
    return list(
        db.scalars(select(ImportRow).where(ImportRow.job_id == j.id).order_by(ImportRow.row_no))
    )


@router.get("/profiles")
def profiles(org: UUID, auth: Auth, db: Db) -> dict[str, Any]:
    scope(db, auth, org, OPS)
    return {PROFILE: {"fields": FIELDS, "required": FIELDS[:3], "types": sorted(TYPES)}}


@router.get("/jobs")
def jobs(org: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    scope(db, auth, org, OPS)
    return [
        view(j)
        for j in db.scalars(
            select(ImportJob)
            .where(ImportJob.organization_id == org)
            .order_by(ImportJob.created_at.desc())
            .limit(100)
        )
    ]


@router.post("/upload", dependencies=write)
def upload(
    org: UUID,
    files: list[UploadFile],
    auth: Auth,
    db: Db,
    request: Request,
    profile: Literal["branches_locations"] = "branches_locations",
    sheet: str = "",
    header: int = 1,
    delimiter: str = "",
    encoding: str = "",
    path: str = "",
    widths: str = "",
) -> list[dict[str, Any]]:
    scope(db, auth, org, OPS)
    if len(files) > 10:
        raise problem("Maximum ten files.")
    opts = dict(
        sheet=sheet, header=header, delimiter=delimiter, encoding=encoding, path=path, widths=widths
    )
    sources = []
    for f in files:
        data = f.file.read(MAX_BYTES + 1)
        name = f.filename or ""
        if len(data) > MAX_BYTES:
            raise problem("File exceeds 2 MB.")
        try:
            batch = archive(data, 10) if name.lower().endswith(".zip") else [(name, data)]
        except Exception as exc:
            raise problem("Invalid ZIP.") from exc
        sources.extend(batch)
        if len(sources) > 10 or sum(len(v) for _, v in sources) > 8_000_000:
            raise problem("Upload exceeds limits.")
    if not sources:
        raise problem("Upload contains no files.")
    db.get_one(Organization, org, with_for_update=True)
    result = []
    for name, data in sources:
        optkey = hashlib.sha256(
            json.dumps(
                {**opts, "format": PurePosixPath(name.lower()).suffix}, sort_keys=True
            ).encode()
        ).hexdigest()
        digest = hashlib.sha256(data).hexdigest()
        old = db.scalar(
            select(ImportJob).where(
                ImportJob.organization_id == org,
                ImportJob.digest == digest,
                ImportJob.profile_key == profile,
                ImportJob.options_key == optkey,
            )
        )
        if old:
            result.append(view(old))
            continue
        try:
            headers, records = parsed(
                data,
                name,
                sheet=sheet,
                header=header,
                delimiter=delimiter,
                encoding=encoding,
                path=path,
                widths=widths,
            )
        except Exception as exc:
            raise problem(
                "Cannot read file. Check format, encoding, sheet, header and limits."
            ) from exc
        j = ImportJob(
            organization_id=org,
            uploaded_by=auth.user.id,
            created_at=datetime.now(UTC),
            profile_key=profile,
            filename=PurePosixPath(name.replace(chr(92), "/")).name,
            digest=digest,
            options_key=optkey,
            headers=headers,
            mapping={k: k for k in FIELDS if k in headers},
            values={},
            status="uploaded",
        )
        db.add(j)
        db.flush()
        db.add_all(
            [
                ImportRow(
                    job_id=j.id,
                    row_no=i,
                    raw=r,
                    normalized={},
                    status="unmapped",
                    message="",
                    reviewed=False,
                )
                for i, r in enumerate(records, header + 1)
            ]
        )
        audit(db, auth, request, j, "uploaded")
        result.append(view(j))
    db.commit()
    return result


class MapIn(Data):
    mapping: dict[str, str]
    values: dict[str, dict[str, str]] = Field(default_factory=dict)


def editable(j: ImportJob) -> None:
    if j.status in {"committed", "rolled_back"}:
        raise problem("Job is closed.")


@router.put("/{key}/mapping", dependencies=write)
def mapping(key: UUID, b: MapIn, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    j = authorized(db, auth, key)
    editable(j)
    if (
        not set(FIELDS[:3]) <= b.mapping.keys()
        or not b.mapping.keys() <= set(FIELDS)
        or not set(b.mapping.values()) <= set(j.headers)
        or not b.values.keys() <= set(FIELDS)
    ):
        raise problem("Map each required field to a file header.")
    j.mapping = b.mapping
    j.values = b.values
    j.status = "mapped"
    for r in rows(db, j):
        r.status = "unmapped"
        r.reviewed = False
    audit(db, auth, request, j, "mapped")
    db.commit()
    return view(j)


def source(db: Db, j: ImportJob, key: str) -> LocationSource | None:
    return db.scalar(
        select(LocationSource).where(
            LocationSource.organization_id == j.organization_id, LocationSource.source_key == key
        )
    )


def current(loc: Location) -> dict[str, str]:
    return {"name": loc.name, "type": loc.type, "address": loc.address or ""}


def assess(db: Db, j: ImportJob) -> list[ImportRow]:
    seen = set()
    data = rows(db, j)
    for r in data:
        v = {k: r.raw.get(j.mapping.get(k, ""), "").strip() for k in FIELDS}
        v = {k: j.values.get(k, {}).get(x, x) for k, x in v.items()}
        code = v.pop("source_key")
        r.normalized = {"source_key": code, **v}
        r.message = ""
        r.prior = None
        r.target_id = None
        if (
            not code
            or len(code) > 180
            or not v["name"]
            or len(v["name"]) > 200
            or v["type"] not in TYPES
            or code in seen
        ):
            r.status = "error"
            r.message = "Check source key, unique rows, name and location type."
        else:
            link = source(db, j, code)
            if link:
                loc = db.get_one(Location, link.location_id, with_for_update=True)
                r.prior = {**current(loc), "job": str(link.job_id)}
                r.target_id = loc.id
                r.status = "duplicate" if current(loc) == v else "needs_review"
                if r.status == "needs_review":
                    r.message = "Existing source key: compare before updating."
            elif db.scalar(
                select(Location.id).where(
                    Location.organization_id == j.organization_id,
                    func.lower(Location.name) == v["name"].lower(),
                )
            ):
                r.status = "error"
                r.message = (
                    "Name matches an existing location without this key. No automatic merge."
                )
            else:
                r.status = "valid"
            if j.filename.lower().endswith(".pdf") and r.status == "valid":
                r.status = "needs_review"
                r.message = "Verify extracted PDF row against the original."
        seen.add(code)
    return data


@router.post("/{key}/preview", dependencies=write)
def preview(key: UUID, auth: Auth, db: Db, request: Request) -> list[dict[str, Any]]:
    j = authorized(db, auth, key)
    editable(j)
    data = assess(db, j)
    for r in data:
        r.reviewed = False
    j.status = "previewed"
    audit(db, auth, request, j, "previewed")
    db.commit()
    return [view(r) for r in data]


@router.get("/{key}/rows")
def list_rows(key: UUID, auth: Auth, db: Db) -> list[dict[str, Any]]:
    return [view(r) for r in rows(db, authorized(db, auth, key))]


@router.post("/{key}/rows/{number}/resolve", dependencies=write)
def resolve(
    key: UUID, number: int, action: Literal["accept", "skip"], auth: Auth, db: Db, request: Request
) -> dict[str, Any]:
    j = authorized(db, auth, key)
    if j.status != "previewed":
        raise problem("Preview first.")
    r = db.scalar(select(ImportRow).where(ImportRow.job_id == key, ImportRow.row_no == number))
    if not r:
        raise missing()
    if action == "skip":
        r.status = "skipped"
    elif r.status != "needs_review":
        raise problem("Only reviewable rows may be accepted.")
    r.reviewed = True
    audit(db, auth, request, j, "duplicate_resolved")
    db.commit()
    return view(r)


@router.post("/{key}/commit", dependencies=write)
def commit(key: UUID, confirm: bool, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    j = authorized(db, auth, key)
    if j.status == "committed":
        return view(j)
    if not confirm or j.status != "previewed":
        raise problem("Preview and explicitly confirm first.")
    before = {r.id: (r.status, r.prior, r.reviewed, r.target_id) for r in rows(db, j)}
    names = set()
    for r in assess(db, j):
        status, prior, reviewed, target = before[r.id]
        if status == "skipped":
            r.status = "skipped"
            continue
        if (
            status != r.status
            or prior != r.prior
            or target != r.target_id
            or status == "error"
            or (status == "needs_review" and not reviewed)
        ):
            raise problem("Resolve errors or changed rows and preview again.")
        if status == "duplicate":
            continue
        v = dict(r.normalized)
        code = v.pop("source_key")
        if v["name"].casefold() in names:
            raise problem("Conflicting names in batch.")
        names.add(v["name"].casefold())
        if target:
            loc = db.get_one(Location, target)
            loc.name, loc.type, loc.address = v["name"], v["type"], v["address"]
            link = source(db, j, code)
            assert link
            link.job_id = j.id
        else:
            loc = Location(
                organization_id=j.organization_id, created_at=datetime.now(UTC), active=False, **v
            )
            db.add(loc)
            db.flush()
            db.add(
                LocationSource(
                    organization_id=j.organization_id,
                    source_key=code,
                    location_id=loc.id,
                    job_id=j.id,
                )
            )
        r.target_id = loc.id
        r.status = "committed"
    j.status = "committed"
    j.committed_at = datetime.now(UTC)
    audit(db, auth, request, j, "committed")
    db.commit()
    return view(j)


@router.post("/{key}/rollback", dependencies=write)
def rollback(key: UUID, auth: Auth, db: Db, request: Request) -> dict[str, Any]:
    j = authorized(db, auth, key)
    if j.status == "rolled_back":
        return view(j)
    for r in rows(db, j):
        if r.status != "committed" or not r.target_id:
            continue
        loc = db.get_one(Location, r.target_id, with_for_update=True)
        link = source(db, j, r.normalized["source_key"])
        if (
            not link
            or link.job_id != j.id
            or loc.active
            or current(loc) != {k: r.normalized[k] for k in ("name", "type", "address")}
        ):
            raise problem("Location changed since import; use a correction.")
        if r.prior:
            loc.name, loc.type, loc.address = r.prior["name"], r.prior["type"], r.prior["address"]
            link.job_id = UUID(r.prior["job"])
        else:
            db.delete(link)
            db.flush()
            db.delete(loc)
            try:
                db.flush()
            except IntegrityError as exc:
                db.rollback()
                raise problem("Referenced location cannot be removed.") from exc
        r.status = "rolled_back"
    j.status = "rolled_back"
    audit(db, auth, request, j, "rolled_back")
    db.commit()
    return view(j)


@router.get("/{key}/errors.csv")
def errors(key: UUID, auth: Auth, db: Db) -> Response:
    j = authorized(db, auth, key)
    out = StringIO()
    writer = csv.writer(out)

    def safe(x: str) -> str:
        return "'" + x if x.lstrip().startswith(("=", "+", "-", "@")) else x

    writer.writerow([*[safe(k) for k in j.headers], "error"])
    for r in rows(db, j):
        if r.status in ("error", "needs_review"):
            writer.writerow([*[safe(r.raw[k]) for k in j.headers], r.message])
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=errors.csv"},
    )
