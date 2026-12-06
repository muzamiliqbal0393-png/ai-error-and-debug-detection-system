from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.core.config import get_settings
from app.core.registry import DATASETS, MODELS
from app.database.models import Base, DatasetInformation, ModelInformation

settings = get_settings()


def normalize_database_url(url: str) -> str:
    """Ensure postgres:// and postgresql:// URLs use the installed psycopg v3 driver."""
    if url.startswith("postgres://"):
        return "postgresql+psycopg://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        return "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


database_url = normalize_database_url(settings.database_url)
connect_args = {"check_same_thread": False} if database_url.startswith("sqlite") else {}
engine = create_engine(database_url, connect_args=connect_args, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Columns added after the first release. `create_all` never alters an existing table, so without
# these the deployed database keeps working but silently lacks the new data -- losing accounts.
_ADDED_COLUMNS = {
    "users": {"password_hash": "TEXT"},
    "code_analyses": {"owner_id": "VARCHAR(36)"},
}


def ensure_user_columns() -> list[str]:
    """Add the newer columns to existing tables. Idempotent: a second call returns [].

    Returns the list of ``"<table>.<column>"`` names it actually created, so the caller (and the
    tests) can tell a migration from a no-op.
    """
    created: list[str] = []
    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())
    with engine.begin() as connection:
        for table, columns in _ADDED_COLUMNS.items():
            if table not in existing_tables:
                continue
            present = {column["name"] for column in inspector.get_columns(table)}
            for name, ddl_type in columns.items():
                if name in present:
                    continue
                connection.execute(text(f'ALTER TABLE {table} ADD COLUMN {name} {ddl_type}'))
                created.append(f"{table}.{name}")
    return created


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    ensure_user_columns()
    with SessionLocal() as db:
        for item in DATASETS:
            if not db.scalar(select(DatasetInformation).where(DatasetInformation.slug == item["slug"])):
                payload = {key: value for key, value in item.items() if key != "adapter"}
                db.add(DatasetInformation(**payload))
        for item in MODELS:
            if not db.scalar(select(ModelInformation).where(ModelInformation.name == item["name"])):
                db.add(ModelInformation(
                    name=item["name"], provider_id=item["provider_id"], task=item["task"],
                    status="not_configured", metadata_json={"fallback": item["fallback"]},
                ))
        db.commit()
