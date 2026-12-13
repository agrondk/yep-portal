from pathlib import Path

from app.modules.admissions.permissions import ADMISSIONS_PERMISSIONS
from app.modules.catalog.permissions import CATALOG_PERMISSIONS
from app.modules.core.permissions import CORE_PERMISSIONS, role_allows
from app.modules.finance.permissions import FINANCE_PERMISSIONS
from app.modules.learning.permissions import LEARNING_PERMISSIONS
from app.modules.partners.permissions import PARTNER_PERMISSIONS
from app.modules.scheduling.permissions import SCHEDULING_PERMISSIONS


def main() -> None:
    rows = ["# Permission matrix", "", "Generated from module permission declarations.", ""]
    rows.extend(
        [
            "| Role | M00 Foundation | M01 Catalog | M02 Families "
            "| M03 Scheduling | M04 Learning | M05 Partners | M06 Ledger | M07 Staff |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for role, permissions in CORE_PERMISSIONS.items():
        value = ", ".join(f"`{item}`" for item in sorted(permissions)) or "—"
        value = ", ".join(f"`{item}`" for item in sorted(permissions)) if permissions else "—"
        catalog_value = (
            ", ".join(f"`{item}`" for item in sorted(CATALOG_PERMISSIONS.get(role, frozenset())))
            or "—"
        )
        family_value = (
            ", ".join(f"`{item}`" for item in sorted(ADMISSIONS_PERMISSIONS.get(role, ()))) or "—"
        )
        scheduling = (
            ", ".join(f"`{p}`" for p in sorted(SCHEDULING_PERMISSIONS.get(role, ()))) or "—"
        )
        learning = ", ".join(f"`{p}`" for p in sorted(LEARNING_PERMISSIONS.get(role, ()))) or "—"
        partners = ", ".join(f"`{p}`" for p in sorted(PARTNER_PERMISSIONS.get(role, ()))) or "—"
        finance = ", ".join(f"`{p}`" for p in sorted(FINANCE_PERMISSIONS.get(role, ()))) or "—"
        staff = ", ".join(p for p in ("staff.manage","staff.rates") if role_allows(role,p)) or "—"
        rows.append(
            f"| `{role.value}` | {value} | {catalog_value} | {family_value} "
            f"| {scheduling} | {learning} | {partners} | {finance} | {staff} |"
        )
    path = Path(__file__).parents[3] / "docs" / "permission-matrix.md"
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
