"""Create all tables registered on Base.metadata (idempotent)."""

from app.database import models  # noqa: F401  (import registers the models)
from app.database.connection import get_engine
from app.database.models import Base


def create_tables() -> None:
    Base.metadata.create_all(get_engine())

