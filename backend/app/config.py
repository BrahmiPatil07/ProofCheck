import os
import shutil
from pathlib import Path
from dotenv import load_dotenv
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def discover_tesseract_cmd() -> str | None:
    """Locate the Tesseract OCR executable if installed on the host."""
    env_cmd = os.getenv("TESSERACT_CMD")
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd

    which_cmd = shutil.which("tesseract")
    if which_cmd:
        return which_cmd

    candidates = [
        Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
        Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
        BASE_DIR / "tools" / "tesseract" / "tesseract.exe",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(extra="ignore")

    app_name: str = "ProofCheck"
    secret_key: str = os.getenv(
        "PROOFCHECK_SECRET_KEY",
        "proofcheck-dev-secret-change-in-production-9f8a7b6c5d4e3f2a1b",
    )
    algorithm: str = "HS256"
    access_token_expire_minutes: int = 60 * 24

    supabase_url: str = os.getenv("SUPABASE_URL", "").strip().rstrip("/")
    supabase_key: str = os.getenv("SUPABASE_KEY", "").strip()
    supabase_secret_key: str = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    supabase_jwt_secret: str = os.getenv("SUPABASE_JWT_SECRET", "").strip()

    reality_defender_api_key: str = os.getenv("REALITY_DEFENDER_API_KEY", "").strip()
    reality_defender_base_url: str = os.getenv(
        "REALITY_DEFENDER_BASE_URL", "https://api.prd.realitydefender.xyz"
    ).strip().rstrip("/")
    reality_defender_monthly_limit: int = 50
    reality_defender_max_image_bytes: int = 50 * 1024 * 1024  # 50 MB per Reality Defender docs

    database_url: str = os.getenv(
        "PROOFCHECK_DATABASE_URL",
        f"sqlite:///{(BASE_DIR / 'proofcheck.db').as_posix()}",
    )

    max_upload_bytes: int = 10 * 1024 * 1024  # 10 MB
    allowed_extensions: set[str] = {".pdf", ".jpg", ".jpeg", ".png"}

    storage_dir: Path = BASE_DIR / "storage"
    uploads_dir: Path = BASE_DIR / "storage" / "uploads"
    references_dir: Path = BASE_DIR / "storage" / "references"
    artifacts_dir: Path = BASE_DIR / "storage" / "artifacts"
    reference_library_dir: Path = BASE_DIR / "reference_library"
    fabricated_tests_dir: Path = BASE_DIR / "fabricated_test_documents"

    cors_origins: list[str] = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:4173",
        "http://127.0.0.1:4173",
    ]


settings = Settings()

for _directory in (
    settings.storage_dir,
    settings.uploads_dir,
    settings.references_dir,
    settings.artifacts_dir,
    settings.reference_library_dir,
    settings.fabricated_tests_dir,
):
    _directory.mkdir(parents=True, exist_ok=True)
