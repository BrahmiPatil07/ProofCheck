import asyncio
import concurrent.futures
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pymupdf as fitz
from realitydefender import RealityDefender, RealityDefenderError
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import AiAnalysisCache, ExternalApiUsage


PROVIDER_NAME = "reality_defender"

AI_STATUS_MANIPULATED = "Possible AI-Generated or Manipulated Content Detected – Manual Review Required"
AI_STATUS_CLEAN = "No AI Manipulation Detected"
AI_STATUS_INCONCLUSIVE = "Analysis Inconclusive"
AI_STATUS_UNAVAILABLE = "Analysis Unavailable"
AI_STATUS_REFERENCE_CONFIRMED = "Reference Match Confirmed"

SUPPORTED_IMAGE_MIMES = {"image/jpeg", "image/pjpeg", "image/png"}
SUPPORTED_PDF_MIME = "application/pdf"
MAX_PDF_PAGES_TO_SCAN = 3


def _current_year_month() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m")


def _get_or_create_usage_row(db: Session, year_month: str | None = None) -> ExternalApiUsage:
    ym = year_month or _current_year_month()
    row = (
        db.query(ExternalApiUsage)
        .filter(
            ExternalApiUsage.provider == PROVIDER_NAME,
            ExternalApiUsage.year_month == ym,
        )
        .first()
    )
    if row is None:
        row = ExternalApiUsage(
            provider=PROVIDER_NAME,
            year_month=ym,
            scans_used=0,
            monthly_limit=settings.reality_defender_monthly_limit,
        )
        db.add(row)
        db.commit()
        db.refresh(row)
    return row


def get_ai_quota_status(db: Session) -> dict[str, Any]:
    """Return non-sensitive AI capability configuration and remaining monthly quota."""
    configured = bool(settings.reality_defender_api_key)
    row = _get_or_create_usage_row(db)
    limit = max(0, int(settings.reality_defender_monthly_limit))
    used = max(0, int(row.scans_used or 0))
    return {
        "configured": configured,
        "provider": "Reality Defender",
        "monthly_limit": limit,
        "scans_used": used,
        "scans_remaining": max(0, limit - used),
    }


def _increment_usage(db: Session, count: int = 1) -> None:
    if count <= 0:
        return
    row = _get_or_create_usage_row(db)
    row.scans_used = int(row.scans_used or 0) + count
    row.updated_at = datetime.now(timezone.utc)
    db.commit()


async def _scan_single_image_async(file_path: str, api_key: str, base_url: str) -> dict[str, Any]:
    rd = RealityDefender(api_key=api_key, base_url=base_url)
    try:
        upload_res = await rd.upload(file_path=file_path)
        request_id = upload_res["request_id"]
        result = await rd.get_result(request_id, max_attempts=20, polling_interval=1500)
        return dict(result)
    finally:
        await rd.cleanup()


def _scan_image_file_with_sdk(image_path: Path) -> dict[str, Any]:
    """Run Reality Defender image upload + polling safely from sync or async FastAPI contexts."""
    api_key = settings.reality_defender_api_key
    base_url = settings.reality_defender_base_url or None

    async def _runner() -> dict[str, Any]:
        return await _scan_single_image_async(str(image_path), api_key, base_url)

    try:
        asyncio.get_running_loop()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(lambda: asyncio.run(_runner())).result(timeout=60)
    except RuntimeError:
        return asyncio.run(_runner())


def _map_provider_status(raw_status: str | None) -> tuple[str, str, str]:
    """Map Reality Defender status string to ProofCheck's 4 allowed AI Content Analysis outcomes."""
    normalized = (raw_status or "").strip().upper()
    if normalized in {"MANIPULATED", "FAKE", "AI_GENERATED", "SYNTHETIC"}:
        return (
            AI_STATUS_MANIPULATED,
            AI_STATUS_MANIPULATED,
            (
                "Possible AI-Generated or Manipulated Content Detected – Manual Review Required. "
                "This automated indicator does not by itself prove the document is fake and must be reviewed alongside structural document checks."
            ),
        )
    if normalized in {"AUTHENTIC", "REAL", "NOT_MANIPULATED"}:
        return (
            AI_STATUS_CLEAN,
            AI_STATUS_CLEAN,
            (
                "Automated image analysis found no indicators of AI-generated or manipulated visual content. "
                "Preliminary checks do not replace official institutional verification."
            ),
        )
    if normalized:
        return (
            AI_STATUS_INCONCLUSIVE,
            AI_STATUS_INCONCLUSIVE,
            (
                "AI Content Analysis could not determine with certainty whether AI manipulation is present. "
                "Please rely on structural document checks and manual review."
            ),
        )
    return (
        AI_STATUS_INCONCLUSIVE,
        AI_STATUS_INCONCLUSIVE,
        "AI Content Analysis did not return a clear determination.",
    )


def _build_unavailable(reason_summary: str) -> dict[str, Any]:
    return {
        "performed": False,
        "cached": False,
        "status": AI_STATUS_UNAVAILABLE,
        "headline": AI_STATUS_UNAVAILABLE,
        "summary": reason_summary,
        "pages_analyzed": 0,
    }


def analyze_document_ai(
    db: Session,
    raw_bytes: bytes,
    mime_type: str,
    file_sha256: str,
    ai_consent: bool = False,
    is_exact_reference_match: bool = False,
) -> dict[str, Any]:
    """
    Run optional Reality Defender AI image analysis on JPG/JPEG/PNG or PyMuPDF-rendered PDF pages.
    Strictly preserves user consent, 50/month quota, exact-reference bypass, and privacy (no secret or PII logging).
    """
    if not ai_consent:
        return _build_unavailable(
            "AI Content Analysis was not run because user consent for external image analysis was not selected."
        )

    if is_exact_reference_match:
        return {
            "performed": False,
            "cached": False,
            "status": AI_STATUS_REFERENCE_CONFIRMED,
            "headline": AI_STATUS_REFERENCE_CONFIRMED,
            "summary": (
                "The uploaded document matches the verified reference copy. "
                "No differences were identified during document comparison."
            ),
            "pages_analyzed": 0,
        }

    if not settings.reality_defender_api_key:
        return _build_unavailable(
            "AI Content Analysis is unavailable because the Reality Defender API key is not configured."
        )

    clean_mime = (mime_type or "").split(";")[0].strip().lower()
    if clean_mime not in SUPPORTED_IMAGE_MIMES and clean_mime != SUPPORTED_PDF_MIME:
        return _build_unavailable(
            "Unsupported file format for AI image analysis. Only JPG, JPEG, PNG, and PDF files are supported."
        )

    if len(raw_bytes) == 0 or len(raw_bytes) > settings.reality_defender_max_image_bytes:
        return _build_unavailable(
            "Document exceeds the 50 MB size limit for external AI image analysis."
        )

    # Reuse cached verdict for identical file SHA-256 to avoid wasting monthly free scans
    cached = (
        db.query(AiAnalysisCache)
        .filter(
            AiAnalysisCache.sha256_hash == file_sha256,
            AiAnalysisCache.provider == PROVIDER_NAME,
        )
        .first()
    )
    if cached is not None and cached.status != AI_STATUS_UNAVAILABLE:
        return {
            "performed": True,
            "cached": True,
            "status": cached.status,
            "headline": cached.headline,
            "summary": cached.summary,
            "pages_analyzed": 1,
        }

    quota = get_ai_quota_status(db)
    if quota["scans_remaining"] <= 0:
        return _build_unavailable(
            f"Monthly free AI scan limit ({quota['monthly_limit']} scans/month) has been reached. Local verification checks remain active."
        )

    try:
        with tempfile.TemporaryDirectory(prefix="proofcheck_ai_") as tmp_dir:
            tmp_root = Path(tmp_dir)
            image_paths: list[Path] = []

            if clean_mime == SUPPORTED_PDF_MIME:
                with fitz.open(stream=raw_bytes, filetype="pdf") as pdf_doc:
                    if pdf_doc.page_count < 1:
                        return _build_unavailable("PDF contains no renderable pages for AI image analysis.")
                    max_pages = min(pdf_doc.page_count, MAX_PDF_PAGES_TO_SCAN, quota["scans_remaining"])
                    for page_idx in range(max_pages):
                        pix = pdf_doc[page_idx].get_pixmap(dpi=200, alpha=False)
                        img_path = tmp_root / f"page_{page_idx + 1}.png"
                        img_path.write_bytes(pix.tobytes("png"))
                        if img_path.stat().st_size <= settings.reality_defender_max_image_bytes:
                            image_paths.append(img_path)
            else:
                ext = ".png" if clean_mime == "image/png" else ".jpg"
                img_path = tmp_root / f"document{ext}"
                img_path.write_bytes(raw_bytes)
                image_paths.append(img_path)

            if not image_paths:
                return _build_unavailable("No rendered image pages fit within AI scan limits.")

            raw_statuses: list[str] = []
            scans_done = 0
            for img_path in image_paths:
                result = _scan_image_file_with_sdk(img_path)
                scans_done += 1
                raw_statuses.append(str(result.get("status") or "").strip().upper())

            _increment_usage(db, scans_done)

            # Determine combined status across scanned pages (manipulation on any page takes precedence)
            mapped = [_map_provider_status(s) for s in raw_statuses]
            chosen = next((m for m in mapped if m[0] == AI_STATUS_MANIPULATED), None)
            if chosen is None:
                if all(m[0] == AI_STATUS_CLEAN for m in mapped):
                    chosen = mapped[0]
                else:
                    chosen = _map_provider_status("UNKNOWN")

            status_label, headline, summary = chosen

            # Persist SHA-256 cache cleanly
            cache_row = AiAnalysisCache(
                sha256_hash=file_sha256,
                provider=PROVIDER_NAME,
                status=status_label,
                headline=headline,
                summary=summary,
                raw_provider_status=",".join(raw_statuses)[:64],
            )
            db.add(cache_row)
            try:
                db.commit()
            except Exception:
                db.rollback()

            return {
                "performed": True,
                "cached": False,
                "status": status_label,
                "headline": headline,
                "summary": summary,
                "pages_analyzed": scans_done,
            }
    except RealityDefenderError:
        return _build_unavailable(
            "AI Content Analysis could not be completed because the external analysis service returned an error. Normal document verification proceeded without interruption."
        )
    except Exception:
        return _build_unavailable(
            "AI Content Analysis could not be completed right now. Normal document verification proceeded without interruption."
        )
