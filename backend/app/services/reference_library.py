import hashlib
import json

from sqlalchemy import or_
from sqlalchemy.orm import Session

from app.config import BASE_DIR, settings
from app.constants import DOCUMENT_TYPE_META, PRELOADED_LIBRARY_SLOTS
from app.models.entities import DocumentCategory, ReferenceDocument, User
from app.services.image_pipeline import analyze_document_file
from app.services.security import safe_delete_file, save_secure_bytes
from storage import supabase_client


MIME_MAP = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}


def ensure_reference_library_folders() -> None:
    """Create organized directories and template fallback specs for all 6 document categories."""
    for slot in PRELOADED_LIBRARY_SLOTS:
        folder = settings.reference_library_dir / slot["folder"]
        folder.mkdir(parents=True, exist_ok=True)
        readme = folder / "README.txt"
        if not readme.exists():
            readme.write_text(
                f"ProofCheck Preloaded Reference Folder: {slot['title']}\n"
                f"Category Code: {slot['category_code']}\n"
                f"Document Type: {slot['document_type']}\n"
                f"Board: {slot['board'] or 'N/A'}\n\n"
                "Place genuine, authorized original reference files (.pdf, .jpg, .jpeg, .png) here.\n"
                "Optionally include metadata.json mapping filenames to institution_name, document_version, and notes.\n"
                "Do NOT place fabricated or synthetic documents here.\n",
                encoding="utf-8",
            )

        fallback_file = folder / "template_fallback.json"
        fallback_payload = {
            "document_code": slot["ref_doc_code"],
            "category_code": slot["category_code"],
            "document_type": slot["document_type"],
            "board": slot["board"],
            "board_or_institution": slot["board_or_institution"],
            "reference_type": "template_fallback",
            "is_genuine_original": False,
            "verification_status": "missing_genuine_sample",
            "expected_fields": slot["expected_fields"],
            "expected_keywords": slot["expected_keywords"],
            "expected_aspect_ratio_range": [0.65, 1.55],
            "note": (
                "Template-based structural fallback used only because a genuine original reference sample "
                "has not yet been supplied for this category."
            ),
        }
        fallback_file.write_text(json.dumps(fallback_payload, indent=2), encoding="utf-8")


def seed_document_categories(db: Session) -> dict[str, DocumentCategory]:
    """Idempotently seed the 6 required academic document categories."""
    categories_by_code: dict[str, DocumentCategory] = {}
    for slot in PRELOADED_LIBRARY_SLOTS:
        code = slot["category_code"]
        meta = DOCUMENT_TYPE_META.get(slot["document_type"], {})
        cat = db.query(DocumentCategory).filter(DocumentCategory.category_code == code).first()
        if cat is None:
            cat = DocumentCategory(
                category_code=code,
                document_type=slot["document_type"],
                board=slot["board"],
                name=slot["title"],
                description=meta.get("short_description", slot["title"]),
                expected_fields_json=json.dumps(slot["expected_fields"]),
            )
            db.add(cat)
            db.flush()
        else:
            cat.name = slot["title"]
            cat.document_type = slot["document_type"]
            cat.board = slot["board"]
            cat.expected_fields_json = json.dumps(slot["expected_fields"])
        categories_by_code[code] = cat

    db.commit()
    return categories_by_code


def sync_preloaded_library(db: Session) -> None:
    """
    Seed document categories, index any genuine reference files in backend/reference_library/,
    and maintain honest template_fallback records when genuine originals are missing.
    Idempotent across repeated executions.
    """
    ensure_reference_library_folders()
    categories = seed_document_categories(db)

    existing_disk_refs = (
        db.query(ReferenceDocument)
        .filter(
            ReferenceDocument.is_system_reference.is_(True),
            ReferenceDocument.source_origin == "preloaded_library",
        )
        .all()
    )
    by_rel_path = {ref.source_rel_path: ref for ref in existing_disk_refs if ref.source_rel_path}
    seen_rel_paths: set[str] = set()

    for slot in PRELOADED_LIBRARY_SLOTS:
        cat = categories[slot["category_code"]]
        folder = settings.reference_library_dir / slot["folder"]
        meta_file = folder / "metadata.json"
        meta_map: dict = {}
        if meta_file.is_file():
            try:
                meta_map = json.loads(meta_file.read_text(encoding="utf-8"))
            except Exception:
                meta_map = {}

        genuine_count_in_slot = 0
        for idx, candidate in enumerate(sorted(folder.iterdir()), start=1):
            if not candidate.is_file():
                continue
            ext = candidate.suffix.lower()
            if ext not in MIME_MAP:
                continue

            rel_path = candidate.relative_to(settings.reference_library_dir).as_posix()
            seen_rel_paths.add(rel_path)
            raw_bytes = candidate.read_bytes()
            if not raw_bytes or len(raw_bytes) > settings.max_upload_bytes:
                continue

            genuine_count_in_slot += 1
            digest = hashlib.sha256(raw_bytes).hexdigest()
            doc_code = f"REF-{slot['category_code'].upper()}-{idx:03d}"
            file_meta = meta_map.get(candidate.name, {})
            institution_name = str(file_meta.get("institution_name") or slot["board_or_institution"])[:200]
            document_version = str(file_meta.get("document_version") or candidate.stem)[:80]
            notes = file_meta.get("notes")

            existing = by_rel_path.get(rel_path)
            if existing is not None and existing.sha256_hash == digest:
                existing.category_id = cat.id
                existing.document_code = existing.document_code or doc_code
                continue

            stored_filename, _ = save_secure_bytes(settings.references_dir, ext, raw_bytes)
            stored_path = settings.references_dir / stored_filename
            canonical_mime = MIME_MAP[ext]

            try:
                analysis = analyze_document_file(stored_path, canonical_mime, slot["document_type"])
            except Exception:
                safe_delete_file(settings.references_dir, stored_filename)
                continue

            safe_delete_file(settings.artifacts_dir, analysis.get("annotated_image_filename"))

            if existing is not None:
                safe_delete_file(settings.references_dir, existing.stored_filename)
                safe_delete_file(settings.artifacts_dir, existing.preview_image_filename)
                existing.category_id = cat.id
                existing.document_code = doc_code
                existing.document_type = slot["document_type"]
                existing.board = slot["board"]
                existing.institution_name = institution_name
                existing.document_version = document_version
                existing.notes = notes
                existing.reference_file_path = f"reference_library/{rel_path}"
                existing.reference_source = "project_team_supplied"
                existing.reference_type = "genuine_original"
                existing.verification_status = "verified_reference"
                existing.original_filename = candidate.name
                existing.stored_filename = stored_filename
                existing.preview_image_filename = analysis.get("preview_image_filename")
                existing.mime_type = canonical_mime
                existing.file_size = len(raw_bytes)
                existing.sha256_hash = digest
                existing.extracted_text = analysis["extracted_info"].get("ocr_text_preview", "")
                existing.extracted_fields_json = json.dumps(analysis["extracted_info"])
                existing.qr_payloads_json = json.dumps(analysis["qr_results"].get("codes", []))
                existing.layout_metrics_json = json.dumps(analysis["layout_metrics"])
                existing.ocr_engine_status = analysis["ocr_result"]["status"]
            else:
                new_ref = ReferenceDocument(
                    document_code=doc_code,
                    category_id=cat.id,
                    owner_id=None,
                    is_system_reference=True,
                    source_origin="preloaded_library",
                    document_type=slot["document_type"],
                    board=slot["board"],
                    institution_name=institution_name,
                    document_version=document_version,
                    notes=notes,
                    reference_file_path=f"reference_library/{rel_path}",
                    reference_source="project_team_supplied",
                    reference_type="genuine_original",
                    verification_status="verified_reference",
                    original_filename=candidate.name,
                    stored_filename=stored_filename,
                    source_rel_path=rel_path,
                    preview_image_filename=analysis.get("preview_image_filename"),
                    mime_type=canonical_mime,
                    file_size=len(raw_bytes),
                    sha256_hash=digest,
                    extracted_text=analysis["extracted_info"].get("ocr_text_preview", ""),
                    extracted_fields_json=json.dumps(analysis["extracted_info"]),
                    qr_payloads_json=json.dumps(analysis["qr_results"].get("codes", [])),
                    layout_metrics_json=json.dumps(analysis["layout_metrics"]),
                    ocr_engine_status=analysis["ocr_result"]["status"],
                )
                db.add(new_ref)

        # Manage template_fallback entry when no genuine original sample exists in this slot
        fallback_code = slot["ref_doc_code"]
        fallback_path = folder / "template_fallback.json"
        fallback_bytes = fallback_path.read_bytes()
        fallback_digest = hashlib.sha256(fallback_bytes).hexdigest()
        fallback_rel = f"reference_library/{slot['folder']}/template_fallback.json"

        existing_fallback = (
            db.query(ReferenceDocument)
            .filter(ReferenceDocument.document_code == fallback_code)
            .first()
        )
        if genuine_count_in_slot == 0:
            fallback_fields_info = {
                "fields": {},
                "expected_fields": slot["expected_fields"],
                "expected_keywords": slot["expected_keywords"],
                "present_expected_fields": [],
                "missing_expected_fields": slot["expected_fields"],
            }
            fallback_layout = {"aspect_ratio_range": [0.65, 1.55], "thumbnail_32x32": []}
            if existing_fallback is None:
                db.add(
                    ReferenceDocument(
                        document_code=fallback_code,
                        category_id=cat.id,
                        owner_id=None,
                        is_system_reference=True,
                        source_origin="template_fallback",
                        document_type=slot["document_type"],
                        board=slot["board"],
                        institution_name=slot["board_or_institution"],
                        document_version="template-fallback-v1",
                        notes="Template-based fallback active because a genuine original reference has not been supplied yet.",
                        reference_file_path=fallback_rel,
                        reference_source="system_template_fallback",
                        reference_type="template_fallback",
                        verification_status="missing_genuine_sample",
                        original_filename="template_fallback.json",
                        stored_filename="template_fallback.json",
                        source_rel_path=fallback_rel,
                        preview_image_filename=None,
                        mime_type="application/json",
                        file_size=len(fallback_bytes),
                        sha256_hash=fallback_digest,
                        extracted_text=" ".join(slot["expected_keywords"]),
                        extracted_fields_json=json.dumps(fallback_fields_info),
                        qr_payloads_json="[]",
                        layout_metrics_json=json.dumps(fallback_layout),
                        ocr_engine_status="template_spec",
                    )
                )
            else:
                existing_fallback.category_id = cat.id
                existing_fallback.reference_file_path = fallback_rel
                existing_fallback.sha256_hash = fallback_digest
                existing_fallback.file_size = len(fallback_bytes)
                existing_fallback.extracted_fields_json = json.dumps(fallback_fields_info)
                existing_fallback.layout_metrics_json = json.dumps(fallback_layout)
        elif existing_fallback is not None:
            db.delete(existing_fallback)

    # Clean up preloaded_library entries whose source files were removed from disk
    for rel_path, stale_ref in by_rel_path.items():
        if rel_path not in seen_rel_paths:
            safe_delete_file(settings.references_dir, stale_ref.stored_filename)
            safe_delete_file(settings.artifacts_dir, stale_ref.preview_image_filename)
            db.delete(stale_ref)

    db.commit()


def is_reference_accessible(ref: ReferenceDocument) -> bool:
    """Verify that a reference record is valid and its backing file is accessible in storage or on disk."""
    if ref is None or not ref.sha256_hash or int(ref.file_size or 0) <= 0:
        return False

    if (ref.reference_type or "") == "template_fallback":
        rel = (ref.reference_file_path or "").strip().lstrip("/")
        if not rel:
            return False
        candidate = (BASE_DIR / rel).resolve()
        try:
            candidate.relative_to(BASE_DIR.resolve())
        except ValueError:
            return False
        return candidate.is_file() and candidate.stat().st_size > 0

    bucket_location = supabase_client.parse_bucket_and_path(ref.reference_file_path)
    if bucket_location is not None:
        return supabase_client.file_exists_in_bucket(bucket_location[0], bucket_location[1])

    if (ref.source_origin or "") == "preloaded_library" and ref.source_rel_path:
        lib_file = (settings.reference_library_dir / ref.source_rel_path).resolve()
        try:
            lib_file.relative_to(settings.reference_library_dir.resolve())
        except ValueError:
            return False
        if lib_file.is_file() and lib_file.stat().st_size > 0:
            return True

    if ref.stored_filename:
        local_file = (settings.references_dir / ref.stored_filename).resolve()
        try:
            local_file.relative_to(settings.references_dir.resolve())
        except ValueError:
            return False
        return local_file.is_file() and local_file.stat().st_size > 0

    return False


def query_accessible_references(
    db: Session,
    current_user: User,
    document_type: str | None = None,
    board: str | None = None,
    include_fallbacks: bool = False,
    match_board_strictly: bool = False,
) -> list[ReferenceDocument]:
    """
    Single shared reference lookup used by library status, reference listing, and document verification.
    Includes shared system references and the current user's personal references whose files are accessible.
    """
    query = db.query(ReferenceDocument).filter(
        or_(
            ReferenceDocument.is_system_reference.is_(True),
            ReferenceDocument.owner_id == current_user.id,
        )
    )
    if not include_fallbacks:
        query = query.filter(ReferenceDocument.reference_type != "template_fallback")

    if document_type is not None:
        query = query.filter(ReferenceDocument.document_type == document_type)
        if board is not None:
            query = query.filter(ReferenceDocument.board == board)
        elif match_board_strictly:
            query = query.filter(ReferenceDocument.board.is_(None))

    rows = query.order_by(
        ReferenceDocument.is_system_reference.desc(),
        ReferenceDocument.created_at.desc(),
    ).all()
    return [ref for ref in rows if is_reference_accessible(ref)]
