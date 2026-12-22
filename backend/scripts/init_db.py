"""
Idempotent database initialization and seeding script for ProofCheck (Phase 1).

Creates all SQLAlchemy tables, seeds the 6 academic document categories,
registers reference documents / template fallbacks in reference_documents,
and generates & registers controlled fabricated test documents in
fabricated_test_documents without duplicating records on repeated runs.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import Base, SessionLocal, engine, ensure_sqlite_migrations  # noqa: E402
from app.models.entities import (  # noqa: E402
    DocumentCategory,
    FabricatedTestDocument,
    ReferenceDocument,
)
from app.services.fabricated_tests import seed_fabricated_test_documents  # noqa: E402
from app.services.reference_library import seed_document_categories, sync_preloaded_library  # noqa: E402


def initialize_database() -> dict[str, int]:
    ensure_sqlite_migrations()
    Base.metadata.create_all(bind=engine)

    db = SessionLocal()
    try:
        categories = seed_document_categories(db)
        sync_preloaded_library(db)
        seed_fabricated_test_documents(db, categories)

        return {
            "document_categories": db.query(DocumentCategory).count(),
            "reference_documents": db.query(ReferenceDocument).count(),
            "fabricated_test_documents": db.query(FabricatedTestDocument).count(),
        }
    finally:
        db.close()


if __name__ == "__main__":
    counts = initialize_database()
    print("ProofCheck database initialization complete:")
    for table_name, total in counts.items():
        print(f"  - {table_name}: {total} record(s)")
