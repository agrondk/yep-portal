from app.modules.core.models import Role

VIEW = "scheduling.cohort.view"
MANAGE = "scheduling.cohort.edit"
CALENDAR = "scheduling.calendar.view"
SCHEDULING_PERMISSIONS = {
    Role.OWNER_ADMIN: frozenset({VIEW, MANAGE, CALENDAR}),
    Role.OPERATIONS_COORDINATOR: frozenset({VIEW, MANAGE, CALENDAR}),
    Role.INSTRUCTOR: frozenset({VIEW, CALENDAR}),
    Role.GUARDIAN: frozenset({CALENDAR}),
    Role.SCHOOL_COORDINATOR: frozenset({CALENDAR}),
}
