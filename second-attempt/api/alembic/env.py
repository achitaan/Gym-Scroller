"""Migrations run against SA_DATABASE_URL, or against `alembic -x url=...`."""
import asyncio
from logging.config import fileConfig

from sqlalchemy.engine import Connection

from alembic import context
from second_attempt.config import Settings
from second_attempt.storage import make_engine
from second_attempt.storage.models import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name, disable_existing_loggers=False)
override = context.get_x_argument(as_dictionary=True).get("url")
url = Settings(database_url=override).database_url if override else Settings().database_url


def _run(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata,
                      render_as_batch=connection.dialect.name == "sqlite")
    with context.begin_transaction():
        context.run_migrations()


async def _online() -> None:
    engine = make_engine(url)
    async with engine.connect() as connection:
        await connection.run_sync(_run)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=url, target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_online())
