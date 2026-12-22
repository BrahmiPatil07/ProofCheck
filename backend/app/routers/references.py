import json
import uuid
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import settings
from app.constants import (
    BOARD_META,
    DOCUMENT_TYPE_META,
    PRELOADED_LIBRARY_SLOTS,
    BoardType,
    DocumentType,
    normalize_doc_type_and_board,
    resolve_category_code,
)
from app.database import get_db
from app.models.entities import DocumentCategory, ReferenceDocument, User
from app.schemas.dto import LibrarySlotStatusResponse, ReferenceDocumentResponse
from app.services.image_pipeline import analyze_document_bytes
from app.services.reference_library import is_reference_accessible, query_accessible_references
from app.services.security import (
    generate_storage_identity,
    get_current_user,
    safe_delete_file,
    validate_and_read_upload,
)
from storage.supabase_client import (
    BUCKET_REFERENCE_DOCUMENTS,
    SupabaseStorageError,
    build_user_storage_path,
    delete_file_from_bucket,
    parse_bucket_and_path,
    upload_file_to_bucket,
)


router = APIRouter(prefix="/api/references", tags=["Reference Documents"])


def _validate_type_and_board(document_type: DocumentType, board: str | None) -> tuple[str, str | None]:
    norm_type, norm_board = normalize_doc_type_and_board(document_type.value, board)
    if norm_type == DocumentType.TENTH_MARKS_CARD.value:
        if norm_board not in {BoardType.KARNATAKA_STATE_BOARD.value, BoardType.CBSE.value}:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please select a board for 10th Marks Card: 'karnataka_state_board' or 'cbse'.",
            )
    return norm_type, norm_board


def _to_reference_response(ref: ReferenceDocument) -> ReferenceDocumentResponse:
    label = DOCUMENT_TYPE_META.get(ref.document_type, {}).get("label", ref.document_type)
    board_label = BOARD_META[ref.board]["label"] if ref.board and ref.board in BOARD_META else None
    return ReferenceDocumentResponse(
        id=ref.id,
        document_code=ref.document_code,
        category_id=ref.category_id,
        document_type=DocumentType(ref.document_type),
        document_type_label=label,
        board=ref.board,
        board_label=board_label,
        is_system_reference=bool(ref.is_system_reference),
        source_origin=ref.source_origin or "user_upload",
        institution_name=ref.institution_name,
        document_version=ref.document_version,
        reference_file_path=ref.reference_file_path or f"storage/references/{ref.stored_filename}",
        reference_source=ref.reference_source or "user_upload",
        reference_type=ref.reference_type or "user_reference",
        verification_status=ref.verification_status or "user_supplied",
        notes=ref.notes,
        original_filename=ref.original_filename,
        mime_type=ref.mime_type,
        file_size=ref.file_size,
        sha256_hash=ref.sha256_hash,
        extracted_fields=json.loads(ref.extracted_fields_json or "{}"),
        qr_payloads=json.loads(ref.qr_payloads_json or "[]"),
        layout_metrics=json.loads(ref.layout_metrics_json or "{}"),
        ocr_engine_status=ref.ocr_engine_status,
        preview_url=f"/api/references/{ref.id}/preview" if ref.preview_image_filename else None,
        created_at=ref.created_at,
    )


@router.get("/library-status", response_model=list[LibrarySlotStatusResponse])
def get_library_status(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    accessible_refs = query_accessible_references(db, current_user, include_fallbacks=True)
    slots: list[LibrarySlotStatusResponse] = []
    for slot in PRELOADED_LIBRARY_SLOTS:
        matched = [
            ref
            for ref in accessible_refs
            if ref.document_type == slot["document_type"] and (ref.board or None) == slot["board"]
        ]
        genuine = [_to_reference_response(r) for r in matched if r.reference_type != "template_fallback"]
        fallbacks = [r for r in matched if r.reference_type == "template_fallback"]
        genuine_available = len(genuine) > 0
        fallback_available = len(fallbacks) > 0
        slots.append(
            LibrarySlotStatusResponse(
                slot_key=slot["slot_key"],
                category_code=slot["category_code"],
                document_type=slot["document_type"],
                board=slot["board"],
                title=slot["title"],
                folder=slot["folder"],
                available=genuine_available,
                genuine_available=genuine_available,
                fallback_available=fallback_available,
                status_label=(
                    "Reference Sample Available"
                    if genuine_available
                    else "Reference Sample Not Available"
                ),
                reference_count=len(genuine),
                references=genuine,
            )
        )
    return slots


@router.get("", response_model=list[ReferenceDocumentResponse])
def list_references(
    document_type: DocumentType | None = Query(default=None),
    board: str | None = Query(default=None),
    include_fallbacks: bool = Query(default=False),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    norm_type: str | None = None
    norm_board: str | None = None
    if document_type is not None:
        norm_type, norm_board = normalize_doc_type_and_board(document_type.value, board)

    refs = query_accessible_references(
        db=db,
        current_user=current_user,
        document_type=norm_type,
        board=norm_board,
        include_fallbacks=include_fallbacks,
        match_board_strictly=(document_type is not None),
    )
    return [_to_reference_response(ref) for ref in refs]


@router.post("", response_model=ReferenceDocumentResponse, status_code=status.HTTP_201_CREATED)
async def upload_reference_document(
    document_type: DocumentType = Form(...),
    board: str | None = Form(default=None),
    institution_name: str = Form(..., min_length=2, max_length=200),
    document_version: str = Form(..., min_length=1, max_length=80),
    notes: str | None = Form(default=None, max_length=500),
    is_system_reference: bool = Form(default=False),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if is_system_reference and not current_user.is_admin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only administrators can add shared preloaded library references.",
        )

    norm_type, norm_board = _validate_type_and_board(document_type, board)
    clean_inst = institution_name.strip()
    clean_ver = document_version.strip()
    if len(clean_inst) < 2 or len(clean_ver) < 1:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Institution name and document version are required.",
        )

    raw_bytes, safe_name, ext, canonical_mime = await validate_and_read_upload(file)
    stored_filename, sha256_hex = generate_storage_identity(ext, raw_bytes)
    object_path = build_user_storage_path(
        current_user.supabase_uid,
        current_user.id,
        stored_filename,
        subfolder="system" if is_system_reference else None,
    )
    try:
        storage_ref = upload_file_to_bucket(
            BUCKET_REFERENCE_DOCUMENTS, object_path, raw_bytes, canonical_mime
        )
    except SupabaseStorageError as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Unable to store reference document in Supabase Storage.",
        ) from exc

    try:
        analysis = analyze_document_bytes(raw_bytes, stored_filename, canonical_mime, norm_type)
    except Exception as exc:
        try:
            delete_file_from_bucket(BUCKET_REFERENCE_DOCUMENTS, object_path, ignore_missing=True)
        except SupabaseStorageError:
            pass
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Failed to process reference document: {exc}",
        ) from exc

    safe_delete_file(settings.artifacts_dir, analysis.get("annotated_image_filename"))

    cat_code = resolve_category_code(norm_type, norm_board)
    cat = db.query(DocumentCategory).filter(DocumentCategory.category_code == cat_code).first()

    ref = ReferenceDocument(
        document_code=f"REF-{cat_code.upper()}-{uuid.uuid4().hex[:8].upper()}",
        category_id=cat.id if cat else None,
        owner_id=current_user.id,
        is_system_reference=bool(is_system_reference),
        source_origin="admin_upload" if is_system_reference else "user_upload",
        document_type=norm_type,
        board=norm_board,
        institution_name=clean_inst,
        document_version=clean_ver,
        notes=notes.strip() if notes and notes.strip() else None,
        reference_file_path=storage_ref,
        reference_source="admin_verified_upload" if is_system_reference else "user_upload",
        reference_type="genuine_original" if is_system_reference else "user_reference",
        verification_status="verified_reference" if is_system_reference else "user_supplied",
        original_filename=safe_name,
        stored_filename=stored_filename,
        preview_image_filename=analysis.get("preview_image_filename"),
        mime_type=canonical_mime,
        file_size=len(raw_bytes),
        sha256_hash=sha256_hex,
        extracted_text=analysis["extracted_info"].get("ocr_text_preview", ""),
        extracted_fields_json=json.dumps(analysis["extracted_info"]),
        qr_payloads_json=json.dumps(analysis["qr_results"].get("codes", [])),
        layout_metrics_json=json.dumps(analysis["layout_metrics"]),
        ocr_engine_status=analysis["ocr_result"]["status"],
    )
    db.add(ref)
    try:
        db.commit()
    except Exception:
        db.rollback()
        try:
            delete_file_from_bucket(BUCKET_REFERENCE_DOCUMENTS, object_path, ignore_missing=True)
        except SupabaseStorageError:
            pass
        safe_delete_file(settings.artifacts_dir, analysis.get("preview_image_filename"))
        raise
    db.refresh(ref)
    return _to_reference_response(ref)


@router.put("/{reference_id}", response_model=ReferenceDocumentResponse)
async def update_or_replace_reference(
    reference_id: int,
    institution_name: str = Form(..., min_length=2, max_length=200),
    document_version: str = Form(..., min_length=1, max_length=80),
    notes: str | None = Form(default=None, max_length=500),
    file: UploadFile | None = File(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ref = db.query(ReferenceDocument).filter(ReferenceDocument.id == reference_id).first()
    if ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference document not found.")

    if ref.is_system_reference:
        if not current_user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can update or replace preloaded library references.",
            )
    elif ref.owner_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference document not found.")

    ref.institution_name = institution_name.strip()
    ref.document_version = document_version.strip()
    ref.notes = notes.strip() if notes and notes.strip() else None

    if file is not None and file.filename:
        raw_bytes, safe_name, ext, canonical_mime = await validate_and_read_upload(file)
        stored_filename, sha256_hex = generate_storage_identity(ext, raw_bytes)
        object_path = build_user_storage_path(
            current_user.supabase_uid,
            current_user.id,
            stored_filename,
            subfolder="system" if ref.is_system_reference else None,
        )
        try:
            storage_ref = upload_file_to_bucket(
                BUCKET_REFERENCE_DOCUMENTS, object_path, raw_bytes, canonical_mime
            )
        except SupabaseStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unable to store replacement reference document in Supabase Storage.",
            ) from exc

        try:
            analysis = analyze_document_bytes(
                raw_bytes, stored_filename, canonical_mime, ref.document_type
            )
        except Exception as exc:
            try:
                delete_file_from_bucket(BUCKET_REFERENCE_DOCUMENTS, object_path, ignore_missing=True)
            except SupabaseStorageError:
                pass
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Failed to process replacement reference file: {exc}",
            ) from exc

        safe_delete_file(settings.artifacts_dir, analysis.get("annotated_image_filename"))
        old_bucket_location = parse_bucket_and_path(ref.reference_file_path)
        if old_bucket_location is not None:
            try:
                delete_file_from_bucket(
                    old_bucket_location[0], old_bucket_location[1], ignore_missing=True
                )
            except SupabaseStorageError:
                pass
        if ref.stored_filename != "template_fallback.json":
            safe_delete_file(settings.references_dir, ref.stored_filename)
        safe_delete_file(settings.artifacts_dir, ref.preview_image_filename)

        ref.original_filename = safe_name
        ref.stored_filename = stored_filename
        ref.reference_file_path = storage_ref
        ref.preview_image_filename = analysis.get("preview_image_filename")
        ref.mime_type = canonical_mime
        ref.file_size = len(raw_bytes)
        ref.sha256_hash = sha256_hex
        ref.extracted_text = analysis["extracted_info"].get("ocr_text_preview", "")
        ref.extracted_fields_json = json.dumps(analysis["extracted_info"])
        ref.qr_payloads_json = json.dumps(analysis["qr_results"].get("codes", []))
        ref.layout_metrics_json = json.dumps(analysis["layout_metrics"])
        ref.ocr_engine_status = analysis["ocr_result"]["status"]
        if ref.is_system_reference:
            ref.source_origin = "admin_upload"
            ref.reference_source = "admin_verified_upload"
            ref.reference_type = "genuine_original"
            ref.verification_status = "verified_reference"

    db.commit()
    db.refresh(ref)
    return _to_reference_response(ref)


@router.get("/{reference_id}/preview")
def get_reference_preview(
    reference_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ref = (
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
    if ref is None or not ref.preview_image_filename:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference preview not found.")
    target = (settings.artifacts_dir / ref.preview_image_filename).resolve()
    if settings.artifacts_dir.resolve() not in target.parents or not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Preview file missing.")
    return FileResponse(path=target, media_type="image/png")


@router.delete("/{reference_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reference_document(
    reference_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    ref = db.query(ReferenceDocument).filter(ReferenceDocument.id == reference_id).first()
    if ref is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference document not found.")

    if ref.is_system_reference:
        if not current_user.is_admin:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Only administrators can remove shared preloaded library references.",
            )
    elif ref.owner_id != current_user.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Reference document not found.")

    bucket_location = parse_bucket_and_path(ref.reference_file_path)
    if bucket_location is not None:
        try:
            delete_file_from_bucket(bucket_location[0], bucket_location[1], ignore_missing=True)
        except SupabaseStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Unable to delete reference document from Supabase Storage.",
            ) from exc

    if ref.stored_filename != "template_fallback.json":
        safe_delete_file(settings.references_dir, ref.stored_filename)
    safe_delete_file(settings.artifacts_dir, ref.preview_image_filename)
    db.delete(ref)
    db.commit()
