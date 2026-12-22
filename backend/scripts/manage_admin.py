"""Grant or revoke ProofCheck administrator privileges for an existing user account."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.database import SessionLocal, ensure_sqlite_migrations  # noqa: E402
from app.models.entities import User  # noqa: E402


def main() -> int:
    if len(sys.argv) != 3 or sys.argv[1] not in {"grant", "revoke"}:
        print("Usage: python scripts/manage_admin.py <grant|revoke> <email>")
        return 1

    action, email = sys.argv[1], sys.argv[2].strip().lower()
    ensure_sqlite_migrations()
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.email == email).first()
        if user is None:
            print(f"User not found: {email}")
            return 2
        user.is_admin = action == "grant"
        db.commit()
        print(f"Updated {email}: is_admin={user.is_admin}")
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
