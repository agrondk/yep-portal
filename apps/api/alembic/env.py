from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

from alembic import context
from app.core.config import get_settings
from app.core.database import Base
from app.modules.admissions import models as admissions_models  # noqa: F401
from app.modules.catalog import models as catalog_models  # noqa: F401
from app.modules.comms import models as comms_models  # noqa: F401
from app.modules.core import models  # noqa: F401
from app.modules.expenses import models as expense_models  # noqa: F401
from app.modules.finance import models as finance_models  # noqa: F401
from app.modules.finance import transactions  # noqa: F401
from app.modules.franchise import models as franchise_models  # noqa: F401
from app.modules.imports import models as import_models  # noqa: F401
from app.modules.inventory import models as inventory_models  # noqa: F401
from app.modules.learning import models as learning_models  # noqa: F401
from app.modules.loans import models as loan_models  # noqa: F401
from app.modules.partners import models as partners_models  # noqa: F401
from app.modules.scheduling import models as scheduling_models  # noqa: F401
from app.modules.staff import models as staff_models  # noqa: F401
from app.modules.surveys import models as survey_models  # noqa: F401

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

config.set_main_option("sqlalchemy.url", get_settings().database_url)
target_metadata = Base.metadata


def run_migrations_offline() -> None:
    context.configure(
        url=config.get_main_option("sqlalchemy.url"),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
