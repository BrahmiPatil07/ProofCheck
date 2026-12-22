import os
import re
import sys
import threading
from pathlib import Path

from dotenv import load_dotenv
from supabase import Client, create_client

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_PATH = BASE_DIR / ".env"

if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

load_dotenv(ENV_PATH)

BUCKET_REFERENCE_DOCUMENTS = "reference-documents"
BUCKET_UPLOADED_DOCUMENTS = "uploaded-documents"
BUCKET_TEST_DOCUMENTS = "test-documents"

ALLOWED_BUCKETS = frozenset(
    {
        BUCKET_REFERENCE_DOCUMENTS,
        BUCKET_UPLOADED_DOCUMENTS,
        BUCKET_TEST_DOCUMENTS,
    }
)


class SupabaseStorageError(RuntimeError):
    """Raised when Supabase Storage configuration or an object operation fails."""


_CLIENT_LOCK = threading.Lock()
_SUPABASE_CLIENT: Client | None = None


def _resolve_credentials() -> tuple[str, str]:
    try:
        from app.config import settings

        url = (settings.supabase_url or "").strip().rstrip("/")
        secret_key = (settings.supabase_secret_key or "").strip()
    except Exception:
        url = (os.getenv("SUPABASE_URL") or "").strip().rstrip("/")
        secret_key = (os.getenv("SUPABASE_SECRET_KEY") or "").strip()

    if not url or not secret_key:
        raise SupabaseStorageError(
            "Supabase backend storage credentials (SUPABASE_URL / SUPABASE_SECRET_KEY) are not configured."
        )
    return url, secret_key


def get_supabase_client() -> Client:
    """Return a lazily initialized Supabase client authenticated with SUPABASE_SECRET_KEY."""
    global _SUPABASE_CLIENT
    with _CLIENT_LOCK:
        if _SUPABASE_CLIENT is None:
            url, secret_key = _resolve_credentials()
            _SUPABASE_CLIENT = create_client(url, secret_key)
        return _SUPABASE_CLIENT


def _validate_bucket(bucket: str) -> str:
    clean_bucket = (bucket or "").strip()
    if clean_bucket not in ALLOWED_BUCKETS:
        raise SupabaseStorageError(f"Unsupported storage bucket '{bucket}'.")
    return clean_bucket


def _sanitize_object_path(object_path: str) -> str:
    clean = (object_path or "").strip().lstrip("/")
    if not clean or "\\" in clean or ".." in clean.split("/") or "\x00" in clean:
        raise SupabaseStorageError("Invalid storage object path.")
    if not re.match(r"^[A-Za-z0-9._/\-]+$", clean):
        raise SupabaseStorageError("Storage object path contains disallowed characters.")
    return clean


def build_user_storage_path(
    supabase_uid: str | None,
    user_id: int,
    filename: str,
    subfolder: str | None = None,
) -> str:
    """Build a user-scoped object path using the authenticated Supabase user ID."""
    safe_owner = (supabase_uid or "").strip() or f"local-{user_id}"
    safe_owner = re.sub(r"[^A-Za-z0-9._\-]", "_", safe_owner)
    safe_filename = Path(filename).name
    parts = [safe_owner]
    if subfolder:
        clean_sub = re.sub(r"[^A-Za-z0-9._\-]", "_", subfolder.strip("/"))
        if clean_sub:
            parts.append(clean_sub)
    parts.append(safe_filename)
    return _sanitize_object_path("/".join(parts))


def parse_bucket_and_path(stored_path: str | None) -> tuple[str, str] | None:
    """Extract (bucket, object_path) from '<bucket>/<object_path>' if it targets an allowed bucket."""
    if not stored_path:
        return None
    normalized = stored_path.strip().lstrip("/")
    if "/" not in normalized:
        return None
    bucket, object_path = normalized.split("/", 1)
    if bucket not in ALLOWED_BUCKETS or not object_path:
        return None
    return bucket, object_path


def upload_file_to_bucket(
    bucket: str,
    object_path: str,
    data: bytes,
    content_type: str = "application/octet-stream",
) -> str:
    """Upload raw file bytes into a private Supabase Storage bucket and return '<bucket>/<path>'."""
    clean_bucket = _validate_bucket(bucket)
    clean_path = _sanitize_object_path(object_path)
    if not data:
        raise SupabaseStorageError("Cannot upload empty file bytes to storage.")

    client = get_supabase_client()
    try:
        client.storage.from_(clean_bucket).upload(
            path=clean_path,
            file=data,
            file_options={
                "content-type": content_type or "application/octet-stream",
                "upsert": "true",
            },
        )
    except Exception as exc:
        raise SupabaseStorageError(
            f"Failed to upload object to bucket '{clean_bucket}'."
        ) from exc
    return f"{clean_bucket}/{clean_path}"


def download_file_from_bucket(bucket: str, object_path: str) -> bytes:
    """Download file bytes from a private Supabase Storage bucket."""
    clean_bucket = _validate_bucket(bucket)
    clean_path = _sanitize_object_path(object_path)

    client = get_supabase_client()
    try:
        payload = client.storage.from_(clean_bucket).download(clean_path)
    except Exception as exc:
        raise SupabaseStorageError(
            f"Failed to download object from bucket '{clean_bucket}'."
        ) from exc
    if not isinstance(payload, (bytes, bytearray)) or len(payload) == 0:
        raise SupabaseStorageError(
            f"Downloaded object from bucket '{clean_bucket}' was empty or invalid."
        )
    return bytes(payload)


def file_exists_in_bucket(bucket: str, object_path: str) -> bool:
    """Return True if the object exists and is accessible in a private Supabase Storage bucket."""
    try:
        clean_bucket = _validate_bucket(bucket)
        clean_path = _sanitize_object_path(object_path)
    except SupabaseStorageError:
        return False

    try:
        client = get_supabase_client()
        return bool(client.storage.from_(clean_bucket).exists(clean_path))
    except Exception:
        return False


def delete_file_from_bucket(
    bucket: str,
    object_path: str,
    ignore_missing: bool = True,
) -> bool:
    """Delete an object from a private Supabase Storage bucket."""
    clean_bucket = _validate_bucket(bucket)
    clean_path = _sanitize_object_path(object_path)

    client = get_supabase_client()
    try:
        client.storage.from_(clean_bucket).remove([clean_path])
        return True
    except Exception as exc:
        if ignore_missing and "not found" in str(exc).lower():
            return False
        raise SupabaseStorageError(
            f"Failed to delete object from bucket '{clean_bucket}'."
        ) from exc


# Optional eager reference when invoked directly or when backend env is present
try:
    supabase: Client | None = get_supabase_client()
except SupabaseStorageError:
    supabase = None


if __name__ == "__main__":
    client = get_supabase_client()
    buckets = [b.name for b in client.storage.list_buckets()]
    print("Supabase Storage client initialized successfully. Buckets:", buckets)
