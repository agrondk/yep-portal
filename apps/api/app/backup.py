"""One immutable off-site recovery set. Run via the dedicated backup service."""

import hashlib
import json
import os
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import boto3
from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.database import SessionLocal
from app.core.files import client
from app.modules.core.models import FileObject, JobRun


def backup() -> None:
    settings = get_settings()
    dest = os.environ["BACKUP_BUCKET"]
    endpoint = os.environ["BACKUP_ENDPOINT"]
    if not endpoint.startswith("https://") or dest == settings.s3_private_bucket:
        raise ValueError("Use a separate HTTPS off-site bucket.")
    remote = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=os.environ["BACKUP_ACCESS_KEY"],
        aws_secret_access_key=os.environ["BACKUP_SECRET_KEY"],
        region_name=os.environ.get("BACKUP_REGION", "us-east-1"),
    )
    storage = client()
    now = datetime.now(UTC)
    run_id = uuid4()
    prefix = f"recovery/{now:%Y/%m/%d}/{run_id}/"
    with SessionLocal.begin() as session:
        session.add(JobRun(id=run_id, job_name="nightly_backup", started_at=now, detail={}))
    count = 0
    try:
        with TemporaryDirectory() as tmp, SessionLocal.begin() as db:
            db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            snap = str(db.scalar(text("SELECT pg_export_snapshot()")))
            archive = Path(tmp) / "database.dump"
            # libpq credentials stay in the process environment, never in command arguments.
            with archive.open("wb") as out:
                subprocess.run(
                    ["pg_dump", "--snapshot", snap, "--format=custom", "--no-owner", "--no-acl"],
                    stdout=out,
                    check=True,
                )
            with archive.open("rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
            remote.upload_file(str(archive), dest, prefix + "database.dump")
            for obj in db.scalars(select(FileObject).where(FileObject.deleted_at.is_(None))):
                blob = Path(tmp) / "object"
                storage.download_file(obj.bucket, obj.object_key, str(blob))
                with blob.open("rb") as f:
                    if hashlib.file_digest(f, "sha256").hexdigest() != obj.sha256:
                        raise ValueError("Object checksum mismatch")
                remote.upload_file(str(blob), dest, prefix + "objects/" + obj.object_key)
                count += 1
            # An interrupted set has no completion marker and must never be restored.
            remote.put_object(
                Bucket=dest,
                Key=prefix + "complete.json",
                Body=json.dumps(
                    {"database_sha256": digest, "objects": count, "started_at": now.isoformat()}
                ).encode(),
                ContentType="application/json",
            )
    except Exception as exc:
        with SessionLocal.begin() as session:
            row = session.get_one(JobRun, run_id)
            row.outcome = "failed"
            row.finished_at = datetime.now(UTC)
            row.detail = {"error_type": type(exc).__name__}
        raise
    with SessionLocal.begin() as session:
        row = session.get_one(JobRun, run_id)
        row.outcome = "succeeded"
        row.finished_at = datetime.now(UTC)
        row.detail = {"objects": count, "recovery_set": prefix}


if __name__ == "__main__":
    backup()
