from app.modules.core.models import Role

RECORD = "learning.session.record"
CORRECT = "learning.attendance.correct"
LEARNING_PERMISSIONS = {
    Role.INSTRUCTOR: frozenset({RECORD, "learning.work"}),
    Role.OWNER_ADMIN: frozenset(
        {CORRECT, "learning.work", "learning.curriculum", "learning.certify"}
    ),
    Role.OPERATIONS_COORDINATOR: frozenset(
        {CORRECT, "learning.work", "learning.curriculum", "learning.certify"}
    ),
}
