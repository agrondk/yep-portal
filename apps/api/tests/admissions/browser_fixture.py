"""Loopback-only browser fixture: real HTTP, one rollback-only PostgreSQL transaction."""

import json
import os
import socket
import sys
import threading
from collections.abc import Iterator
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import uvicorn
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from test_families import account
from test_workflow import course

from app.core.database import get_db
from app.main import app
from app.modules.core.models import Role


def main() -> None:
    url = make_url(
        os.getenv(
            "YEP_TEST_DATABASE_URL",
            "postgresql+psycopg://yep:yep_test_password@127.0.0.1:5433/yep_test",
        )
    )
    if url.database != "yep_test" or url.host not in {"localhost", "127.0.0.1"}:
        raise RuntimeError("A local yep_test database is required.")
    engine = create_engine(url)
    with engine.connect() as conn, conn.begin() as outer, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        with Session(bind=conn, join_transaction_mode="create_savepoint") as setup:
            _, guardian = account(setup)
            _, staff = account(setup, Role.OWNER_ADMIN)
            offering = course(setup)
            offering.start_date = date.today() - timedelta(days=14)
            offering.end_date = date.today() + timedelta(days=30)
            key = str(offering.id)
            extra: dict[str, str] = {}
            if "--comms" in sys.argv:
                from tests.admissions.test_families import household

                app.dependency_overrides[get_db] = lambda: setup
                try:
                    household(guardian)
                finally:
                    app.dependency_overrides.pop(get_db)
            if "--staff" in sys.argv:
                teacher, _ = account(setup, Role.INSTRUCTOR)
                extra["teacherId"] = str(teacher.id)
            if "--learning" in sys.argv:
                from tests.admissions.test_workflow import post
                from tests.learning.test_attendance import classroom

                app.dependency_overrides[get_db] = lambda: setup
                try:
                    staff, instructor, guardian, group, _, today = classroom.__wrapped__(setup)
                    start = datetime.combine(today, time(0, 0), ZoneInfo("Europe/Belgrade"))
                    post(
                        staff,
                        f"/cohorts/{group}/sessions",
                        {
                            "start_at": start.isoformat(),
                            "end_at": (start + timedelta(minutes=45)).isoformat(),
                        },
                    )
                    extra = {"instructor": instructor.cookies["yep_session"]}
                finally:
                    app.dependency_overrides.pop(get_db)
            setup.commit()
        guard = threading.Lock()

        def session() -> Iterator[Session]:
            with (
                guard,
                Session(
                    bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
                ) as tx,
            ):
                yield tx

        app.dependency_overrides[get_db] = session
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", access_log=False))

        def stop() -> None:
            sys.stdin.readline()
            server.should_exit = True

        threading.Thread(target=stop, daemon=True).start()
        print(
            json.dumps(
                {
                    "port": sock.getsockname()[1],
                    "guardian": guardian.cookies["yep_session"],
                    "staff": staff.cookies["yep_session"],
                    "offering": key,
                    **extra,
                }
            ),
            flush=True,
        )
        try:
            server.run(sockets=[sock])
        finally:
            app.dependency_overrides.pop(get_db)
            outer.rollback()
    engine.dispose()


if __name__ == "__main__":
    main()
