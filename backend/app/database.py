from sqlalchemy import create_engine, event, text
from sqlalchemy.orm import declarative_base, sessionmaker

from app.config import settings


connect_args = {"check_same_thread": False} if settings.database_url.startswith("sqlite") else {}

engine = create_engine(settings.database_url, connect_args=connect_args, future=True)

if settings.database_url.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def _enable_sqlite_foreign_keys(dbapi_connection, _connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, future=True)
Base = declarative_base()


def ensure_sqlite_migrations() -> None:
    """Safely add newly introduced columns to existing SQLite tables without data loss."""
    if not settings.database_url.startswith("sqlite"):
        return
    with engine.begin() as conn:
        user_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(users)")).fetchall()}
        if user_cols and "is_admin" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN is_admin BOOLEAN NOT NULL DEFAULT 0"))
        if user_cols and "supabase_uid" not in user_cols:
            conn.execute(text("ALTER TABLE users ADD COLUMN supabase_uid VARCHAR(64)"))
            conn.execute(text("CREATE UNIQUE INDEX IF NOT EXISTS ix_users_supabase_uid ON users (supabase_uid)"))

        ref_info = conn.execute(text("PRAGMA table_info(reference_documents)")).fetchall()
        ref_cols = {row[1]: row for row in ref_info}
        if ref_cols:
            owner_notnull = ref_cols.get("owner_id", (None, None, None, 0))[3]
            if owner_notnull == 1:
                row_count = conn.execute(text("SELECT COUNT(*) FROM reference_documents")).scalar() or 0
                if row_count == 0:
                    conn.execute(text("DROP TABLE reference_documents"))
                    return
            additions = {
                "is_system_reference": "BOOLEAN NOT NULL DEFAULT 0",
                "source_origin": "VARCHAR(80) NOT NULL DEFAULT 'user_upload'",
                "board": "VARCHAR(64)",
                "source_rel_path": "VARCHAR(300)",
                "document_code": "VARCHAR(80)",
                "category_id": "INTEGER",
                "reference_file_path": "VARCHAR(350)",
                "reference_source": "VARCHAR(120) NOT NULL DEFAULT 'user_upload'",
                "reference_type": "VARCHAR(64) NOT NULL DEFAULT 'user_reference'",
                "verification_status": "VARCHAR(80) NOT NULL DEFAULT 'user_supplied'",
            }
            for col_name, col_def in additions.items():
                if col_name not in ref_cols:
                    conn.execute(text(f"ALTER TABLE reference_documents ADD COLUMN {col_name} {col_def}"))

        verif_cols = {row[1] for row in conn.execute(text("PRAGMA table_info(verification_records)")).fetchall()}
        if verif_cols and "board" not in verif_cols:
            conn.execute(text("ALTER TABLE verification_records ADD COLUMN board VARCHAR(64)"))


def get_db():
    """Yield a transactional SQLAlchemy database session."""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
