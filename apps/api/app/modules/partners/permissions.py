from app.modules.core.models import Role

PARTNER_PERMISSIONS = {
    Role.OWNER_ADMIN: frozenset({"partners.crm"}),
    Role.OPERATIONS_COORDINATOR: frozenset({"partners.crm"}),
    Role.SCHOOL_COORDINATOR: frozenset({"partners.school"}),
}
