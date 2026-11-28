from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from .config import settings

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(engine, expire_on_commit=False)


def init_db() -> None:
    from .models import Base

    # shortcut: create_all instead of Alembic migrations; switch to Alembic once the schema must evolve with data in it.
    with engine.begin() as conn:
        conn.execute(text("SELECT pg_advisory_xact_lock(7240)"))  # api and worker may start at the same time
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        Base.metadata.create_all(conn)


def get_db():
    with SessionLocal() as session:
        yield session
