import json
import uuid

from fastapi import APIRouter, Depends, File, Form, Request, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import audit
from app.core.authorization import PermissionContext, require_permission
from app.core.config import get_settings
from app.core.database import get_db
from app.core.errors import AppError
from app.core.files import presigned_url, upload
from app.modules.admissions.models import Child, Guardian, Household
from app.modules.core.auth_dependencies import require_csrf
from app.modules.core.models import AuditEvent, FileObject, JobRun, Role, ScopeType
from app.modules.core.operations_schemas import (
    AuditResponse,
    FileResponse,
    FileUrlResponse,
    JobResponse,
)

router = APIRouter(tags=["operations"])


def family_file_scope(
    db: Session, permission: PermissionContext, kind: str, entity_id: uuid.UUID
) -> dict[str, str]:
    family = (
        entity_id
        if kind == "household"
        else db.scalar(
            select(Child.household_id).where(Child.id == entity_id, Child.archived_at.is_(None))
        )
    )
    if family is None or db.get(Household, family) is None:
        raise AppError("FILE_OWNER_NOT_FOUND", "File owner not found.", 404)
    membership = db.get(Guardian, permission.auth.user.id)
    for assignment in permission.assignments:
        if assignment.role == Role.GUARDIAN and membership and membership.household_id == family:
            return {"household": str(family)}
        if assignment.role in {Role.OWNER_ADMIN, Role.OPERATIONS_COORDINATOR} and (
            (assignment.scope_type == ScopeType.ORGANIZATION and assignment.scope_id is None)
            or (assignment.scope_type == ScopeType.HOUSEHOLD and assignment.scope_id == family)
        ):
            return {"household": str(family)}
    raise AppError("SCOPE_DENIED", "File owner outside assigned scope.", 403)


def _can_access_file(permission: PermissionContext, row: FileObject) -> bool:
    for assignment in permission.assignments:
        if (
            assignment.role is Role.OWNER_ADMIN
            and assignment.scope_type is ScopeType.ORGANIZATION
            and assignment.scope_id is None
        ):
            return True
        value = row.scope_refs.get(assignment.scope_type.value)
        if assignment.scope_id is not None and value == str(assignment.scope_id):
            return True
    return False


@router.post(
    "/files", response_model=FileResponse, status_code=201, dependencies=[Depends(require_csrf)]
)
def upload_file(
    request: Request,
    file: UploadFile = File(...),
    owner_entity_type: str = Form(...),
    owner_entity_id: uuid.UUID = Form(...),
    scope_refs_json: str = Form("{}"),
    permission: PermissionContext = Depends(require_permission("core.file.create")),
    db: Session = Depends(get_db),
) -> FileResponse:
    try:
        scope_refs = json.loads(scope_refs_json)
    except json.JSONDecodeError as exc:
        raise AppError("SCOPE_REFS_INVALID", "Scope references must be valid JSON.", 400) from exc
    if not isinstance(scope_refs, dict):
        raise AppError("SCOPE_REFS_INVALID", "Expected a scope object.", 400)
    if owner_entity_type == "learning_project":
        raise AppError("FILE_OWNER_INVALID", "Upload through the project endpoint.", 400)
    if owner_entity_type == "conversation":
        from app.modules.comms.router import access

        chat = access(db, owner_entity_id, permission.auth.user.id)
        if chat.status != "open":
            raise AppError("CHAT_CLOSED", "Conversation closed.", 409)
        scope_refs = {"conversation": str(chat.id)}
    elif owner_entity_type == "expense_bill":
        from app.modules.expenses.router import get, own

        bill = get(db, owner_entity_id)
        own(db, permission.auth, bill)
        if bill.status not in ("draft", "rejected"):
            raise AppError("FILE_OWNER_INVALID", "Only draft bills accept attachments.", 409)
        scope_refs = {"organization": str(bill.organization_id)}
    elif owner_entity_type in {"household", "child"}:
        scope_refs = family_file_scope(db, permission, owner_entity_type, owner_entity_id)
    elif "household" in scope_refs:
        raise AppError("FILE_OWNER_INVALID", "Use a family record for household files.", 400)
    row = upload(
        db,
        stream=file.file,
        filename=file.filename or "upload",
        mime=file.content_type or "application/octet-stream",
        uploaded_by=permission.auth.user.id,
        owner_entity_type=owner_entity_type,
        owner_entity_id=owner_entity_id,
        scope_refs=scope_refs,
    )
    audit.record(
        db,
        audit.AuditInput(
            action="file.uploaded",
            actor_id=permission.auth.user.id,
            entity_type="file_object",
            entity_id=row.id,
            correlation_id=uuid.UUID(request.state.request_id),
        ),
    )
    db.commit()
    db.refresh(row)
    return FileResponse.model_validate(row, from_attributes=True)


@router.get("/files/{file_id}/url", response_model=FileUrlResponse)
def file_url(
    file_id: uuid.UUID,
    request: Request,
    permission: PermissionContext = Depends(require_permission("core.file.view")),
    db: Session = Depends(get_db),
) -> FileUrlResponse:
    row = db.get(FileObject, file_id)
    if row is None or row.deleted_at is not None or row.owner_entity_type == "learning_project":
        raise AppError("FILE_NOT_FOUND", "File not found.", 404)
    if row.owner_entity_type == "conversation":
        from app.modules.comms.router import access

        access(db, row.owner_entity_id, permission.auth.user.id)
    elif row.owner_entity_type == "expense_bill":
        from app.modules.expenses.router import authorized, get, own

        bill = get(db, row.owner_entity_id)
        if bill.status != "submitted" or not authorized(permission, bill):
            own(db, permission.auth, bill)
    elif row.owner_entity_type in {"household", "child"}:
        family_file_scope(db, permission, row.owner_entity_type, row.owner_entity_id)
    elif not _can_access_file(permission, row):
        audit.record_failure(
            audit.AuditInput(
                action="file.downloaded",
                actor_id=permission.auth.user.id,
                outcome="denied",
                reason="scope_denied",
                entity_type="file_object",
                entity_id=row.id,
                correlation_id=uuid.UUID(request.state.request_id),
            )
        )
        raise AppError("SCOPE_DENIED", "This file is outside your assigned scope.", 403)
    audit.record(
        db,
        audit.AuditInput(
            action="file.downloaded",
            actor_id=permission.auth.user.id,
            entity_type="file_object",
            entity_id=row.id,
            correlation_id=uuid.UUID(request.state.request_id),
        ),
    )
    db.commit()
    return FileUrlResponse(url=presigned_url(row), expires_in=get_settings().file_url_ttl_seconds)


@router.get("/admin/audit-events", response_model=list[AuditResponse])
def audit_events(
    page: int = 1,
    page_size: int = 50,
    _permission: PermissionContext = Depends(require_permission("core.audit.view")),
    db: Session = Depends(get_db),
) -> list[AuditResponse]:
    size = min(max(page_size, 1), 100)
    rows = db.scalars(
        select(AuditEvent)
        .order_by(AuditEvent.occurred_at.desc())
        .offset((max(page, 1) - 1) * size)
        .limit(size)
    )
    return [AuditResponse.model_validate(row, from_attributes=True) for row in rows]


@router.get("/admin/jobs", response_model=list[JobResponse])
def jobs(
    _permission: PermissionContext = Depends(require_permission("core.job.view")),
    db: Session = Depends(get_db),
) -> list[JobResponse]:
    rows = db.scalars(select(JobRun).order_by(JobRun.started_at.desc()).limit(100))
    return [JobResponse.model_validate(row, from_attributes=True) for row in rows]
