from app.modules.core.models import Role

FINANCE_PERMISSIONS = {
    Role.OWNER_ADMIN: frozenset({"finance.ledger.manage"}),
    Role.FINANCE_OFFICER: frozenset({"finance.ledger.manage"}),
}
