import pytesseract
from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.config import discover_tesseract_cmd, settings
from app.constants import DOCUMENT_TYPE_META
from app.database import get_db
from app.schemas.dto import DocumentTypeInfo, SystemCapabilitiesResponse
from app.services.ai_detector import get_ai_quota_status


router = APIRouter(prefix="/api/system", tags=["System"])


@router.get("/document-types", response_model=list[DocumentTypeInfo])
def list_document_types():
    return [DocumentTypeInfo(**meta) for meta in DOCUMENT_TYPE_META.values()]


@router.get("/capabilities", response_model=SystemCapabilitiesResponse)
def get_capabilities(db: Session = Depends(get_db)):
    cmd = discover_tesseract_cmd()
    tesseract_ok = False
    tesseract_ver: str | None = None
    if cmd:
        try:
            pytesseract.pytesseract.tesseract_cmd = cmd
            tesseract_ver = str(pytesseract.get_tesseract_version())
            tesseract_ok = True
        except Exception:
            tesseract_ok = False

    ai_quota = get_ai_quota_status(db)
    return SystemCapabilitiesResponse(
        tesseract_available=tesseract_ok,
        tesseract_version=tesseract_ver,
        opencv_available=True,
        qr_decoder_available=True,
        pdf_renderer_available=True,
        external_registry_connected=False,
        external_registry_message=(
            "External university, board, or government verification APIs are not connected. "
            "ProofCheck performs local preliminary screening only."
        ),
        ai_detector_configured=ai_quota["configured"],
        ai_monthly_limit=ai_quota["monthly_limit"],
        ai_scans_used=ai_quota["scans_used"],
        ai_scans_remaining=ai_quota["scans_remaining"],
        max_upload_bytes=settings.max_upload_bytes,
        allowed_extensions=sorted(settings.allowed_extensions),
    )
