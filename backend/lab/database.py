from collections.abc import Iterator
import logging

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .settings import DB_URL

logger = logging.getLogger("ropeway.db")


class Base(DeclarativeBase):
    pass


engine = create_engine(DB_URL, pool_pre_ping=True)

if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def _sqlite_pragmas(dbapi_connection, _record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA busy_timeout=5000")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

open_session = sessionmaker(bind=engine, expire_on_commit=False)


def session_dependency() -> Iterator[Session]:
    with open_session() as db:
        yield db


def _patch_existing_tables():
    """create_all 不会改旧表；为早期快照的库补可空结论列和面板列。"""
    inspector = inspect(engine)
    if "watch_runs" not in inspector.get_table_names():
        return
    columns = {col["name"] for col in inspector.get_columns("watch_runs")}
    statements = []
    if "panel_id" not in columns and engine.dialect.name == "postgresql":
        statements.append("ALTER TABLE watch_runs ADD COLUMN panel_id INTEGER REFERENCES panels(id)")
    if "camera_review" in columns and engine.dialect.name == "postgresql":
        statements.append("ALTER TABLE watch_runs ALTER COLUMN camera_review DROP NOT NULL")
    if not statements:
        return
    with engine.begin() as connection:
        for statement in statements:
            connection.execute(text(statement))


def initialize():
    from . import (catalog_models, identity_models, panel_models, review_models,
                   run_models, trial_models)

    Base.metadata.create_all(engine)
    try:
        _patch_existing_tables()
    except Exception:
        logger.exception("Lightweight compatibility migration skipped")
