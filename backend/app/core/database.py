from collections.abc import Generator
from urllib.parse import urlsplit
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from app.core.config import settings

# Declarative base class for all SQLAlchemy ORM models in the CareVoice platform.
class Base(DeclarativeBase):
    pass

_connect_args: dict = {}
if settings.database_url.startswith("postgresql"):
    _db_host = (urlsplit(settings.database_url).hostname or "").lower()
    # Neon PgBouncer (-pooler) rejects startup `options` parameters; apply directly only on unpooled hosts.
    if "-pooler" not in _db_host and "pgbouncer" not in _db_host:
        _connect_args = {"options": "-c statement_timeout=15000"}

engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    pool_recycle=1800,
    connect_args=_connect_args,
)
SessionLocal = sessionmaker(bind=engine, class_=Session, autoflush=False, expire_on_commit=False)

# Yields a transactional database session per request and rolls back on unhandled exceptions.
def get_db() -> Generator[Session, None, None]:
    with SessionLocal() as session:
        try:
            yield session
        except Exception:
            session.rollback()
            raise
