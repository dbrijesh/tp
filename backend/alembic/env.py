"""Alembic environment. SQLite needs batch mode so ALTER TABLE works (SPEC 4.2).
Migrations run on a plain synchronous connection with synchronous=OFF for speed (the DB file is rebuilt if a migration fails)."""
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, event

import app.models  # noqa: F401  (register all tables)
from app.core.config import settings
from app.core.db import Base

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)
target_metadata = Base.metadata


def _sync_url() -> str:
    return settings.database_url.replace("sqlite+aiosqlite", "sqlite")


def include_object(obj, name, type_, reflected, compare_to):  # noqa: ANN001
    """FTS5 virtual tables and their shadow tables are created by raw SQL migrations (0002), not by models."""
    return not (type_ == "table" and reflected and "_fts" in (name or ""))


def run_migrations_offline() -> None:
    context.configure(url=_sync_url(), target_metadata=target_metadata, literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_sync_url())

    @event.listens_for(engine, "connect")
    def _pragmas(dbapi, _):  # noqa: ANN001
        cur = dbapi.cursor()
        cur.execute("PRAGMA journal_mode=WAL")
        cur.execute("PRAGMA synchronous=OFF")
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True, compare_type=True, include_object=include_object)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
