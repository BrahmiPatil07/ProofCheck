import json
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.constants import (
    BOARD_META,
    DOCUMENT_TYPE_META,
    BoardType,
    DocumentType,
    normalize_doc_type_and_board,
    resolve_category_code,
)
from app.database import get_db
from app.models.entities import (
    DocumentCategory,
    ExtractedDocumentInfo,
    ReferenceDocument,
    UploadedDocument,
    User,
    VerificationHistory,
    VerificationRecord,
    VerificationResult,
)
from app.schemas.dto import (
    UploadedDocumentResponse,
    VerificationDetailResponse,
    VerificationHistoryResponse,
    VerificationSummaryResponse,
)
from app.services.ai_detector import analyze_document_ai
from app.services.image_pipeline import analyze_document_bytes, analyze_document_file
from app.services.reference_comparator import evaluate_against_reference
from app.services.reference_library import is_reference_accessible, query_accessible_references
from app.services.security import (
    generate_storage_identity,
    get_current_user,
    safe_delete_file,
    validate_and_read_upload,
)
from storage.supabase_client import (
    BUCKET_UPLOADED_DOCUMENTS,
    SupabaseStorageError,
    build_user_storage_path,
    delete_file_from_bucket,
    download_file_from_bucket,
    parse_bucket_and_path,
    upload_file_to_bucket,
)


router = APIRouter(prefix="/api/verifications", tags=["Document Verification"])


def _to_summary(rec: VerificationRecord) -> VerificationSummaryResponse:
    label = DOCUMENT_TYPE_META.get(rec.document_type, {}).get("label", rec.document_type)
    board_label = BOARD_META[rec.board]["label"] if rec.board and rec.board in BOARD_META else None
    inconsistencies = json.loads(rec.inconsistencies_json or "[]")
    return VerificationSummaryResponse(
        id=rec.id,
        document_type=DocumentType(rec.document_type),
        document_type_label=label,
        board=rec.board,
        board_label=board_label,
        original_filename=rec.original_filename,
        file_size=rec.file_size,
        status=rec.status,
        status_label=rec.status_label,
        reference_id=rec.reference_id,
        inconsistency_count=len(inconsistencies),
        created_at=rec.created_at,
    )


def _to_detail(
    rec: VerificationRecord,
    uploaded_document_id: int | None = None,
    verification_result_id: int | None = None,
) -> VerificationDetailResponse:
    label = DOCUMENT_TYPE_META.get(rec.document_type, {}).get("label", rec.document_type)
    board_label = BOARD_META[rec.board]["label"] if rec.board and rec.board in BOARD_META else None
    return VerificationDetailResponse(
        id=rec.id,
        uploaded_document_id=uploaded_document_id,
        verification_result_id=verification_result_id,
        document_type=DocumentType(rec.document_type),
        document_type_label=label,
        board=rec.board,
        board_label=board_label,
        original_filename=rec.original_filename,
        mime_type=rec.mime_type,
        file_size=rec.file_size,
        sha256_hash=rec.sha256_hash,
        status=rec.status,
        status_label=rec.status_label,
        reference_id=rec.reference_id,
        extracted_info=json.loads(rec.extracted_info_json or "{}"),
        qr_results=json.loads(rec.qr_results_json or "{}"),
        reference_comparison=json.loads(rec.reference_comparison_json or "{}"),
        inconsistencies=json.loads(rec.inconsistencies_json or "[]"),
        suspicious_regions=json.loads(rec.suspicious_regions_json or "[]"),
        visual_analysis=json.loads(rec.visual_analysis_json or "{}"),
        explanation=rec.explanation,
        ocr_engine_status=rec.ocr_engine_status,
        external_registry_status=rec.external_registry_status,
        preview_url=f"/api/verifications/{rec.id}/artifact/preview" if rec.preview_image_filename else None,
        annotated_url=f"/api/verifications/{rec.id}/artifact/annotated" if rec.annotated_image_filename else None,
        created_at=rec.created_at,
    )


def _run_analysis_and_persist(
    db: Session,
    current_user: User,
    uploaded_doc: UploadedDocument,
    norm_type: str,
    norm_board: str | None,
    reference_id: int | None,
    raw_bytes: bytes | None = None,
    ai_consent: bool = False,
) -> VerificationDetailResponse:
    same_type_refs = query_accessible_references(
        db=db,
        current_user=current_user,
        document_type=norm_type,
        board=norm_board,
        include_fallbacks=True,
        match_board_strictly=True,
    )

    if reference_id is not None:
        target_ref = (
            db.query(ReferenceDocument)
            .filter(
                ReferenceDocument.id == reference_id,
                or_(
                    ReferenceDocument.is_system_reference.is_(True),
                    ReferenceDocument.owner_id == current_user.id,
                ),
            )
            .first()
        )
        if target_ref is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected reference document was not found.",
            )
        if target_ref.document_type != norm_type or (target_ref.board or None) != norm_board:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot compare an uploaded document against a reference of a different document type or board.",
            )
        if not is_reference_accessible(target_ref):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Selected reference document file is no longer accessible in storage.",
            )

    doc_bytes: bytes
    if raw_bytes is not None:
        doc_bytes = raw_bytes
        analysis = analyze_document_bytes(
            raw_bytes, uploaded_doc.stored_filename, uploaded_doc.mime_type, norm_type
        )
    else:
        bucket_location = parse_bucket_and_path(uploaded_doc.file_path)
        if bucket_location is not None:
            bucket_name, object_path = bucket_location
            try:
                cloud_bytes = download_file_from_bucket(bucket_name, object_path)
            except SupabaseStorageError as exc:
                raise HTTPException(
                    status_code=status.HTTP_502_BAD_GATEWAY,
                    detail="Unable to retrieve uploaded document from secure storage.",
                ) from exc
            doc_bytes = cloud_bytes
            analysis = analyze_document_bytes(
                cloud_bytes, uploaded_doc.stored_filename, uploaded_doc.mime_type, norm_type
            )
        else:
            stored_path = settings.uploads_dir / uploaded_doc.stored_filename
            if not stored_path.is_file():
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Uploaded document file is no longer available.",
                )
            doc_bytes = stored_path.read_bytes()
            analysis = analyze_document_file(stored_path, uploaded_doc.mime_type, norm_type)

    non_fallback_refs = [r for r in same_type_refs if getattr(r, "reference_type", "") != "template_fallback"]
    if reference_id is not None:
        is_exact_ref_match = any(
            r.id == reference_id and r.sha256_hash == uploaded_doc.sha256_hash
            for r in non_fallback_refs
        )
    else:
        is_exact_ref_match = any(
            r.sha256_hash == uploaded_doc.sha256_hash
            for r in non_fallback_refs
        )

    ai_analysis = analyze_document_ai(
        db=db,
        raw_bytes=doc_bytes,
        mime_type=uploaded_doc.mime_type,
        file_sha256=uploaded_doc.sha256_hash,
        ai_consent=ai_consent,
        is_exact_reference_match=is_exact_ref_match,
    )

    comparison = evaluate_against_reference(
        document_type=norm_type,
        board=norm_board,
        analysis=analysis,
        matching_references=same_type_refs,
        explicit_reference_id=reference_id,
        ai_analysis=ai_analysis,
    )

    uploaded_doc.preview_image_filename = analysis.get("preview_image_filename")
    uploaded_doc.annotated_image_filename = analysis.get("annotated_image_filename")
    uploaded_doc.upload_status = "analyzed"

    extracted_payload = {
        **analysis["extracted_info"],
        "ocr": {
            "available": analysis["ocr_result"]["available"],
            "status": analysis["ocr_result"]["status"],
            "version": analysis["ocr_result"]["version"],
            "mean_confidence": analysis["ocr_result"]["mean_confidence"],
            "word_count": analysis["ocr_result"]["word_count"],
            "error": analysis["ocr_result"]["error"],
        },
        "pdf_diagnostics": analysis["pdf_diagnostics"],
    }

    extracted_row = ExtractedDocumentInfo(
        uploaded_document_id=uploaded_doc.id,
        ocr_engine_status=analysis["ocr_result"]["status"],
        ocr_version=analysis["ocr_result"]["version"],
        ocr_confidence=analysis["ocr_result"]["mean_confidence"],
        word_count=analysis["ocr_result"]["word_count"] or 0,
        raw_ocr_text=analysis["ocr_result"].get("raw_text_excerpt", ""),
        embedded_pdf_text=analysis["pdf_diagnostics"].get("embedded_text_excerpt", ""),
        text_layer_mismatch=bool(analysis["pdf_diagnostics"].get("text_layer_mismatch")),
        structured_fields_json=json.dumps(extracted_payload),
        qr_barcodes_json=json.dumps(analysis["qr_results"]),
        visual_features_json=json.dumps(analysis["visual_analysis"]),
        layout_metrics_json=json.dumps(analysis["layout_metrics"]),
    )
    db.add(extracted_row)
    db.flush()

    matched_ref_id = comparison["reference_comparison"].get("reference_id")

    result_row = VerificationResult(
        uploaded_document_id=uploaded_doc.id,
        reference_document_id=matched_ref_id,
        status=comparison["status"],
        status_label=comparison["status_label"],
        reference_comparison_json=json.dumps(comparison["reference_comparison"]),
        inconsistencies_json=json.dumps(comparison["inconsistencies"]),
        suspicious_regions_json=json.dumps(analysis["suspicious_regions"]),
        explanation=comparison["explanation"],
        external_registry_status="not_connected",
    )
    db.add(result_row)
    db.flush()

    record = VerificationRecord(
        user_id=current_user.id,
        reference_id=matched_ref_id,
        document_type=norm_type,
        board=norm_board,
        original_filename=uploaded_doc.original_filename,
        stored_filename=uploaded_doc.stored_filename,
        preview_image_filename=uploaded_doc.preview_image_filename,
        annotated_image_filename=uploaded_doc.annotated_image_filename,
        mime_type=uploaded_doc.mime_type,
        file_size=uploaded_doc.file_size,
        sha256_hash=uploaded_doc.sha256_hash,
        status=comparison["status"],
        status_label=comparison["status_label"],
        extracted_info_json=json.dumps(extracted_payload),
        qr_results_json=json.dumps(analysis["qr_results"]),
        reference_comparison_json=json.dumps(comparison["reference_comparison"]),
        inconsistencies_json=json.dumps(comparison["inconsistencies"]),
        suspicious_regions_json=json.dumps(analysis["suspicious_regions"]),
        visual_analysis_json=json.dumps(analysis["visual_analysis"]),
        explanation=comparison["explanation"],
        ocr_engine_status=analysis["ocr_result"]["status"],
        external_registry_status="not_connected",
    )
    db.add(record)
    db.flush()

    cat_code = resolve_category_code(norm_type, norm_board)
    history_row = VerificationHistory(
        user_id=current_user.id,
        uploaded_document_id=uploaded_doc.id,
        verification_result_id=result_row.id,
        legacy_record_id=record.id,
        category_code=cat_code,
        original_filename=uploaded_doc.original_filename,
        status=comparison["status"],
        status_label=comparison["status_label"],
        summary=comparison["reference_comparison"].get("message", ""),
    )
    db.add(history_row)
    db.commit()
    db.refresh(record)

    return _to_detail(record, uploaded_document_id=uploaded_doc.id, verification_result_id=result_row.id)


@router.get("", response_model=list[VerificationSummaryResponse])
def list_verifications(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    records = (
        db.query(VerificationRecord)
        .filter(VerificationRecord.user_id == current_user.id)
        .order_by(VerificationRecord.created_at.desc())
        .all()
    )
    return [_to_summary(rec) for rec in records]


@router.get("/history", response_model=list[VerificationHistoryResponse])
def list_verification_history_entries(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    entries = (
        db.query(VerificationHistory)
        .filter(VerificationHistory.user_id == current_user.id)
        .order_by(VerificationHistory.created_at.desc())
        .all()
    )
    return [
        VerificationHistoryResponse(
            id=item.id,
            uploaded_document_id=item.uploaded_document_id,
            verification_result_id=item.verification_result_id,
            legacy_record_id=item.legacy_record_id,
            category_code=item.category_code,
            original_filename=item.original_filename,
            status=item.status,
            status_label=item.status_label,
            summary=item.summary,
            created_at=item.created_at,
        )
        for item in entries
    ]


@router.post("/upload", response_model=UploadedDocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_document_only(
    document_type: DocumentType = Form(...),
    board: str | None = Form(default=None),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload and validate a document prior to running OCR & comparison analysis."""
    norm_type, norm_board = normalize_doc_type_and_board(document_type.value, board)
    if norm_type == DocumentType.TENTH_MARKS_CARD.value:
        if norm_board not in {BoardType.KARNATAKA_STATE_BOARD.value, BoardType.CBSE.value}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please select a board before uploading a 10th Marks Card (Karnataka State Board or CBSE).",
            )

    raw_bytes, safe_name, ext, canonical_mime = await validate_and_read_upload(file)
    stored_filename, sha256_hex = generate_storage_identity(ext, raw_bytes)
    object_path = build_user_storage_path(
        current_user.supabase_uid, current_user.id, stored_filename
    )
    try:
        storage_ref = upload_file_to_bucket(
            BUCKET_UPLOADED_DOCUMENTS, object_path, raw_bytes, canonical_mime
        )
    except SupabaseStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to store uploaded document in Supabase Storage.",
        ) from exc

    cat_code = resolve_category_code(norm_type, norm_board)
    cat = db.query(DocumentCategory).filter(DocumentCategory.category_code == cat_code).first()

    uploaded_doc = UploadedDocument(
        user_id=current_user.id,
        category_id=cat.id if cat else None,
        document_type=norm_type,
        board=norm_board,
        original_filename=safe_name,
        stored_filename=stored_filename,
        file_path=storage_ref,
        mime_type=canonical_mime,
        file_size=len(raw_bytes),
        sha256_hash=sha256_hex,
        upload_status="uploaded",
    )
    db.add(uploaded_doc)
    try:
        db.commit()
    except Exception:
        db.rollback()
        try:
            delete_file_from_bucket(BUCKET_UPLOADED_DOCUMENTS, object_path, ignore_missing=True)
        except SupabaseStorageError:
            pass
        raise
    db.refresh(uploaded_doc)
    return UploadedDocumentResponse(
        id=uploaded_doc.id,
        category_id=uploaded_doc.category_id,
        document_type=uploaded_doc.document_type,
        board=uploaded_doc.board,
        original_filename=uploaded_doc.original_filename,
        file_path=uploaded_doc.file_path,
        mime_type=uploaded_doc.mime_type,
        file_size=uploaded_doc.file_size,
        sha256_hash=uploaded_doc.sha256_hash,
        upload_status=uploaded_doc.upload_status,
        created_at=uploaded_doc.created_at,
    )


@router.post("/analyze/{uploaded_document_id}", response_model=VerificationDetailResponse, status_code=status.HTTP_201_CREATED)
def analyze_uploaded_document(
    uploaded_document_id: int,
    reference_id: int | None = Form(default=None),
    ai_consent: bool = Form(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    uploaded_doc = (
        db.query(UploadedDocument)
        .filter(
            UploadedDocument.id == uploaded_document_id,
            UploadedDocument.user_id == current_user.id,
        )
        .first()
    )
    if uploaded_doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Uploaded document not found.")
    if uploaded_doc.verification_result is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This document has already been analyzed.")

    try:
        return _run_analysis_and_persist(
            db=db,
            current_user=current_user,
            uploaded_doc=uploaded_doc,
            norm_type=uploaded_doc.document_type,
            norm_board=uploaded_doc.board,
            reference_id=reference_id,
            ai_consent=ai_consent,
        )
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Document processing failed: {exc}",
        ) from exc


@router.post("", response_model=VerificationDetailResponse, status_code=status.HTTP_201_CREATED)
async def verify_document(
    document_type: DocumentType = Form(...),
    board: str | None = Form(default=None),
    reference_id: int | None = Form(default=None),
    ai_consent: bool = Form(default=False),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    norm_type, norm_board = normalize_doc_type_and_board(document_type.value, board)

    if norm_type == DocumentType.TENTH_MARKS_CARD.value:
        if norm_board not in {BoardType.KARNATAKA_STATE_BOARD.value, BoardType.CBSE.value}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please select a board before verifying a 10th Marks Card (Karnataka State Board or CBSE).",
            )

    raw_bytes, safe_name, ext, canonical_mime = await validate_and_read_upload(file)
    stored_filename, sha256_hex = generate_storage_identity(ext, raw_bytes)
    object_path = build_user_storage_path(
        current_user.supabase_uid, current_user.id, stored_filename
    )
    try:
        storage_ref = upload_file_to_bucket(
            BUCKET_UPLOADED_DOCUMENTS, object_path, raw_bytes, canonical_mime
        )
    except SupabaseStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to store uploaded document in Supabase Storage.",
        ) from exc

    cat_code = resolve_category_code(norm_type, norm_board)
    cat = db.query(DocumentCategory).filter(DocumentCategory.category_code == cat_code).first()

    uploaded_doc = UploadedDocument(
        user_id=current_user.id,
        category_id=cat.id if cat else None,
        document_type=norm_type,
        board=norm_board,
        original_filename=safe_name,
        stored_filename=stored_filename,
        file_path=storage_ref,
        mime_type=canonical_mime,
        file_size=len(raw_bytes),
        sha256_hash=sha256_hex,
        upload_status="uploaded",
    )
    db.add(uploaded_doc)
    db.flush()

    try:
        return _run_analysis_and_persist(
            db=db,
            current_user=current_user,
            uploaded_doc=uploaded_doc,
            norm_type=norm_type,
            norm_board=norm_board,
            reference_id=reference_id,
            raw_bytes=raw_bytes,
            ai_consent=ai_consent,
        )
    except HTTPException:
        db.rollback()
        try:
            delete_file_from_bucket(BUCKET_UPLOADED_DOCUMENTS, object_path, ignore_missing=True)
        except SupabaseStorageError:
            pass
        raise
    except Exception as exc:
        db.rollback()
        try:
            delete_file_from_bucket(BUCKET_UPLOADED_DOCUMENTS, object_path, ignore_missing=True)
        except SupabaseStorageError:
            pass
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Document processing failed: {exc}",
        ) from exc


@router.get("/{verification_id}", response_model=VerificationDetailResponse)
def get_verification_detail(
    verification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(VerificationRecord)
        .filter(
            VerificationRecord.id == verification_id,
            VerificationRecord.user_id == current_user.id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Verification record not found.")
    hist = db.query(VerificationHistory).filter(VerificationHistory.legacy_record_id == rec.id).first()
    return _to_detail(
        rec,
        uploaded_document_id=hist.uploaded_document_id if hist else None,
        verification_result_id=hist.verification_result_id if hist else None,
    )


@router.get("/{verification_id}/artifact/{kind}")
def get_verification_artifact(
    verification_id: int,
    kind: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if kind not in {"preview", "annotated"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid artifact kind.")
    rec = (
        db.query(VerificationRecord)
        .filter(
            VerificationRecord.id == verification_id,
            VerificationRecord.user_id == current_user.id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Verification record not found.")

    filename = rec.preview_image_filename if kind == "preview" else rec.annotated_image_filename
    if not filename:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact not available.")

    target = (settings.artifacts_dir / filename).resolve()
    if settings.artifacts_dir.resolve() not in target.parents or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Artifact file missing.")
    return FileResponse(path=target, media_type="image/png")


@router.delete("/{verification_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_verification_record(
    verification_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = (
        db.query(VerificationRecord)
        .filter(
            VerificationRecord.id == verification_id,
            VerificationRecord.user_id == current_user.id,
        )
        .first()
    )
    if rec is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Verification record not found.")

    hist = db.query(VerificationHistory).filter(VerificationHistory.legacy_record_id == rec.id).first()
    uploaded = (
        db.query(UploadedDocument).filter(UploadedDocument.id == hist.uploaded_document_id).first()
        if hist is not None
        else None
    )
    bucket_location = parse_bucket_and_path(uploaded.file_path) if uploaded is not None else None
    if bucket_location is not None:
        try:
            delete_file_from_bucket(bucket_location[0], bucket_location[1], ignore_missing=True)
        except SupabaseStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unable to delete uploaded document from Supabase Storage.",
            ) from exc

    if uploaded is not None:
        db.delete(uploaded)

    safe_delete_file(settings.uploads_dir, rec.stored_filename)
    safe_delete_file(settings.artifacts_dir, rec.preview_image_filename)
    safe_delete_file(settings.artifacts_dir, rec.annotated_image_filename)
    db.delete(rec)
    db.commit()
