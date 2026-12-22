import os
from pathlib import Path

TEST_DB_PATH = Path(__file__).resolve().parent / "test_proofcheck.db"
os.environ["PROOFCHECK_DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"

from app.database import engine  # noqa: E402

assert "test_proofcheck.db" in str(engine.url), (
    f"Refusing to run tests against non-test database: {engine.url}"
)
