from app.modules.core.models import Role

VIEW = "scheduling.cohort.view"
MANAGE = "scheduling.cohort.edit"
SCHEDULING_PERMISSIONS = {
    Role.OWNER_ADMIN: frozenset({VIEW, MANAGE}),
    Role.OPERATIONS_COORDINATOR: frozenset({VIEW, MANAGE}),
    Role.INSTRUCTOR: frozenset({VIEW}),
}
