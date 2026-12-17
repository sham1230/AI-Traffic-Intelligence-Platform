"""Database engine and session factory.

All database access goes through `get_engine()` / `get_session()`.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from app import config


@lru_cache(maxsize=1)
def get_engine() -> Engine:
    # pool_pre_ping checks a pooled connection is alive before handing it out,
    # which avoids errors after Postgres restarts.
    return create_engine(config.database_url(), pool_pre_ping=True)


@lru_cache(maxsize=1)
def _session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


@contextmanager
def get_session() -> Iterator[Session]:
    """Yield a session that commits on success and rolls back on error."""
    session = _session_factory()()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def check_connection() -> str:
    """Run a trivial query and return the server version string."""
    with get_engine().connect() as conn:
        return conn.execute(text("SELECT version()")).scalar_one()
