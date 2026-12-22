import hashlib
import io
import re
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bcrypt
import httpx
import pymupdf as fitz
import jwt
from fastapi import Depends, HTTPException, UploadFile, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from PIL import Image, ImageOps
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.models.entities import User


bearer_scheme = HTTPBearer(auto_error=False)
_SUPABASE_CACHE_LOCK = threading.Lock()
_SUPABASE_TOKEN_CACHE: dict[str, tuple[float, dict]] = {}
_SUPABASE_CACHE_TTL_SECONDS = 30.0

ALLOWED_MIME_BY_EXT: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".jpg": {"image/jpeg", "image/pjpeg"},
    ".jpeg": {"image/jpeg", "image/pjpeg"},
    ".png": {"image/png"},
}


def validate_password_strength(password: str) -> None:
    """Enforce baseline password complexity and bcrypt byte-length rules."""
    if len(password) < 8:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Password must be at least 8 characters long.",
        )
    if len(password.encode("utf-8")) > 72:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Password must not exceed 72 bytes.",
        )
    if not re.search(r"[A-Za-z]", password) or not re.search(r"\d", password):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Password must include at least one letter and one number.",
        )


def hash_password(password: str) -> str:
    salt = bcrypt.gensalt(rounds=12)
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(user_id: int, email: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user_id),
        "email": email,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=settings.access_token_expire_minutes)).timestamp()),
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.algorithm)


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, settings.secret_key, algorithms=[settings.algorithm])
    except jwt.ExpiredSignatureError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        ) from exc
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc


def _verify_supabase_token(token: str) -> dict:
    """
    Validate a Supabase Auth JWT access token without exposing backend secrets.
    Uses local HS256 JWT secret if configured, otherwise validates against Supabase /auth/v1/user.
    """
    if not settings.supabase_url:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Supabase URL is not configured on the backend.",
        )

    try:
        header = jwt.get_unverified_header(token)
        unverified = jwt.decode(token, options={"verify_signature": False})
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
        ) from exc

    exp = unverified.get("exp")
    now = time.time()
    if isinstance(exp, (int, float)) and exp <= now:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
        )

    if settings.supabase_jwt_secret and header.get("alg") == "HS256":
        try:
            claims = jwt.decode(
                token,
                settings.supabase_jwt_secret,
                algorithms=["HS256"],
                audience="authenticated",
            )
            return {
                "id": claims.get("sub"),
                "email": claims.get("email"),
                "user_metadata": claims.get("user_metadata") or {},
            }
        except jwt.ExpiredSignatureError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Session expired. Please sign in again.",
            ) from exc
        except jwt.PyJWTError as exc:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid authentication token.",
            ) from exc

    token_digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _SUPABASE_CACHE_LOCK:
        cached = _SUPABASE_TOKEN_CACHE.get(token_digest)
        if cached and cached[0] > now:
            return cached[1]

    if not settings.supabase_key:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Backend Supabase API key is not configured.",
        )

    try:
        with httpx.Client(timeout=8.0) as client:
            resp = client.get(
                f"{settings.supabase_url}/auth/v1/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "apikey": settings.supabase_key,
                },
            )
    except httpx.HTTPError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to verify session with authentication service.",
        ) from exc

    if resp.status_code in {401, 403}:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication session.",
        )
    if resp.status_code != 200:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication service returned an unexpected response.",
        )

    data = resp.json()
    if not data.get("id") or not data.get("email"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Supabase session is missing user identity details.",
        )

    cache_until = now + _SUPABASE_CACHE_TTL_SECONDS
    if isinstance(exp, (int, float)):
        cache_until = min(cache_until, float(exp))
    with _SUPABASE_CACHE_LOCK:
        if len(_SUPABASE_TOKEN_CACHE) > 500:
            _SUPABASE_TOKEN_CACHE.clear()
        _SUPABASE_TOKEN_CACHE[token_digest] = (cache_until, data)
    return data


def _get_or_provision_supabase_user(db: Session, supa_user: dict) -> User:
    supabase_uid = str(supa_user.get("id") or "").strip()
    email = str(supa_user.get("email") or "").strip().lower()
    if not supabase_uid or not email:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Supabase user identity.",
        )

    meta = supa_user.get("user_metadata") or {}
    full_name = str(meta.get("full_name") or meta.get("name") or email.split("@")[0]).strip()
    if len(full_name) < 2:
        full_name = email.split("@")[0] or "ProofCheck User"
    full_name = full_name[:120]

    user = db.query(User).filter(User.supabase_uid == supabase_uid).first()
    if user is not None:
        return user

    user = db.query(User).filter(User.email == email).first()
    if user is not None:
        user.supabase_uid = supabase_uid
        db.commit()
        db.refresh(user)
        return user

    new_user = User(
        supabase_uid=supabase_uid,
        full_name=full_name,
        email=email,
        password_hash=f"!supabase:{uuid.uuid4().hex}",
    )
    db.add(new_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        existing = (
            db.query(User)
            .filter((User.supabase_uid == supabase_uid) | (User.email == email))
            .first()
        )
        if existing is not None:
            return existing
        raise
    db.refresh(new_user)
    return new_user


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
    db: Session = Depends(get_db),
) -> User:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    token = credentials.credentials
    is_supabase_token = False
    try:
        unverified_claims = jwt.decode(token, options={"verify_signature": False})
        iss = str(unverified_claims.get("iss") or "")
        aud = unverified_claims.get("aud")
        if settings.supabase_url and (
            iss.startswith(settings.supabase_url) or aud == "authenticated"
        ):
            is_supabase_token = True
    except jwt.PyJWTError:
        pass

    if is_supabase_token:
        supa_user = _verify_supabase_token(token)
        return _get_or_provision_supabase_user(db, supa_user)

    payload = decode_access_token(token)
    user_id_raw = payload.get("sub")
    if not user_id_raw or not str(user_id_raw).isdigit():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user session.",
        )
    user = db.query(User).filter(User.id == int(user_id_raw)).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Account not found.",
        )
    return user


def _detect_magic_format(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return ".pdf"
    if data.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    return None


async def validate_and_read_upload(upload: UploadFile) -> tuple[bytes, str, str, str]:
    """
    Validate file extension, max size (10 MB), magic bytes, and structural integrity.
    Returns (raw_bytes, sanitized_original_name, extension, canonical_mime).
    """
    if not upload.filename:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A file name is required.",
        )

    safe_name = Path(upload.filename).name
    ext = Path(safe_name).suffix.lower()
    if ext not in settings.allowed_extensions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported file type. Allowed formats: PDF, JPG, JPEG, PNG.",
        )

    chunks: list[bytes] = []
    total_bytes = 0
    chunk_size = 256 * 1024
    while True:
        chunk = await upload.read(chunk_size)
        if not chunk:
            break
        total_bytes += len(chunk)
        if total_bytes > settings.max_upload_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail="File exceeds the 10 MB maximum upload limit.",
            )
        chunks.append(chunk)

    raw_bytes = b"".join(chunks)
    if total_bytes == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty.",
        )

    detected_ext = _detect_magic_format(raw_bytes)
    if detected_ext is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File content does not match a valid PDF, JPEG, or PNG signature.",
        )

    if ext == ".pdf" and detected_ext != ".pdf":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File extension is .pdf, but file header is not a valid PDF document.",
        )
    if ext in {".jpg", ".jpeg"} and detected_ext != ".jpg":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File extension is JPEG, but file header does not match JPEG data.",
        )
    if ext == ".png" and detected_ext != ".png":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="File extension is PNG, but file header does not match PNG data.",
        )

    if upload.content_type:
        ct = upload.content_type.split(";")[0].strip().lower()
        if ct != "application/octet-stream" and ct not in ALLOWED_MIME_BY_EXT[ext]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"MIME type '{ct}' does not match '{ext}'.",
            )

    if detected_ext == ".pdf":
        try:
            with fitz.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
                if pdf_doc.page_count < 1:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="PDF document contains no pages.",
                    )
                if pdf_doc.is_encrypted:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Encrypted or password-protected PDFs are not supported.",
                    )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="PDF file appears corrupted or unreadable.",
            ) from exc
        canonical_mime = "application/pdf"
    else:
        try:
            with Image.open(io.BytesIO(raw_bytes)) as img:
                img.verify()
            with Image.open(io.BytesIO(raw_bytes)) as img2:
                img2 = ImageOps.exif_transpose(img2)
                w, h = img2.size
                if w < 50 or h < 50:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Image dimensions are too small for document analysis (minimum 50x50 px).",
                    )
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Image file appears corrupted or invalid.",
            ) from exc
        canonical_mime = "image/png" if detected_ext == ".png" else "image/jpeg"

    return raw_bytes, safe_name, ext, canonical_mime


def generate_storage_identity(ext: str, raw_bytes: bytes) -> tuple[str, str]:
    """Generate a UUID stored filename and SHA-256 hex digest for validated bytes."""
    stored_filename = f"{uuid.uuid4().hex}{ext.lower()}"
    digest = hashlib.sha256(raw_bytes).hexdigest()
    return stored_filename, digest


def save_secure_bytes(directory: Path, ext: str, raw_bytes: bytes) -> tuple[str, str]:
    """Persist bytes under a UUID filename and return (stored_filename, sha256_hex)."""
    stored_filename, digest = generate_storage_identity(ext, raw_bytes)
    target = (directory / stored_filename).resolve()
    if directory.resolve() not in target.parents:
        raise ValueError("Invalid storage path.")
    target.write_bytes(raw_bytes)
    return stored_filename, digest


def safe_delete_file(directory: Path, filename: str | None) -> None:
    if not filename:
        return
    target = (directory / filename).resolve()
    if directory.resolve() in target.parents and target.is_file():
        target.unlink(missing_ok=True)
