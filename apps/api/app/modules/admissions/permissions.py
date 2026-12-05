from app.modules.core.models import Role

ADMISSIONS_PERMISSIONS = {
    Role.GUARDIAN: frozenset({"admissions.family.manage"}),
    Role.OPERATIONS_COORDINATOR: frozenset(
        {"admissions.household.invite", "admissions.care.manage", "admissions.review"}
    ),
    Role.OWNER_ADMIN: frozenset(
        {
            "admissions.household.invite",
            "admissions.care.manage",
            "admissions.review",
            "admissions.export",
            "admissions.policy",
        }
    ),
}
