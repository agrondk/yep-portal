from app.modules.core.models import Role

RECORD = "learning.session.record"
CORRECT = "learning.attendance.correct"
LEARNING_PERMISSIONS = {
    Role.INSTRUCTOR: frozenset({RECORD}),
    Role.OWNER_ADMIN: frozenset({CORRECT}),
    Role.OPERATIONS_COORDINATOR: frozenset({CORRECT}),
}
