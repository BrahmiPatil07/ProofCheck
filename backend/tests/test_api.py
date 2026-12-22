import io
import os
from pathlib import Path

import numpy as np
import pymupdf as fitz
import pytest
from fastapi.testclient import TestClient
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy import inspect

TEST_DB_PATH = Path(__file__).resolve().parent / "test_proofcheck.db"
os.environ["PROOFCHECK_DATABASE_URL"] = f"sqlite:///{TEST_DB_PATH.as_posix()}"

from app.config import settings  # noqa: E402
from app.database import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import (  # noqa: E402
    DocumentCategory,
    ExtractedDocumentInfo,
    FabricatedTestDocument,
    ReferenceDocument,
    UploadedDocument,
    User,
    VerificationHistory,
    VerificationResult,
)
from app.services import ai_detector  # noqa: E402
from app.services.fabricated_tests import seed_fabricated_test_documents  # noqa: E402
from app.services.reference_library import seed_document_categories, sync_preloaded_library  # noqa: E402
from app.routers import references as references_router  # noqa: E402
from app.routers import verifications as verifications_router  # noqa: E402
from storage import supabase_client  # noqa: E402


@pytest.fixture(autouse=True)
def mock_ai_detector_default(monkeypatch):
    """Ensure automated unit tests never accidentally consume live Reality Defender monthly quota."""
    monkeypatch.setattr(
        ai_detector,
        "_scan_image_file_with_sdk",
        lambda _image_path: {"request_id": "test-mock", "status": "AUTHENTIC", "score": 0.05},
    )


@pytest.fixture(autouse=True)
def mock_supabase_storage(monkeypatch):
    """Route bucket upload/download/delete calls to an isolated in-memory store during tests."""
    bucket_store: dict[tuple[str, str], tuple[bytes, str]] = {}

    def _upload(bucket: str, object_path: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        clean_bucket = supabase_client._validate_bucket(bucket)
        clean_path = supabase_client._sanitize_object_path(object_path)
        bucket_store[(clean_bucket, clean_path)] = (bytes(data), content_type)
        return f"{clean_bucket}/{clean_path}"

    def _download(bucket: str, object_path: str) -> bytes:
        clean_bucket = supabase_client._validate_bucket(bucket)
        clean_path = supabase_client._sanitize_object_path(object_path)
        item = bucket_store.get((clean_bucket, clean_path))
        if item is None:
            raise supabase_client.SupabaseStorageError(f"Object not found in '{clean_bucket}'.")
        return item[0]

    def _delete(bucket: str, object_path: str, ignore_missing: bool = True) -> bool:
        clean_bucket = supabase_client._validate_bucket(bucket)
        clean_path = supabase_client._sanitize_object_path(object_path)
        existed = bucket_store.pop((clean_bucket, clean_path), None) is not None
        if not existed and not ignore_missing:
            raise supabase_client.SupabaseStorageError(f"Object not found in '{clean_bucket}'.")
        return existed

    def _exists(bucket: str, object_path: str) -> bool:
        try:
            clean_bucket = supabase_client._validate_bucket(bucket)
            clean_path = supabase_client._sanitize_object_path(object_path)
        except supabase_client.SupabaseStorageError:
            return False
        item = bucket_store.get((clean_bucket, clean_path))
        return item is not None and len(item[0]) > 0

    for mod in (supabase_client, verifications_router, references_router):
        monkeypatch.setattr(mod, "upload_file_to_bucket", _upload)
        monkeypatch.setattr(mod, "delete_file_from_bucket", _delete)
    monkeypatch.setattr(supabase_client, "download_file_from_bucket", _download)
    monkeypatch.setattr(supabase_client, "file_exists_in_bucket", _exists)
    monkeypatch.setattr(verifications_router, "download_file_from_bucket", _download)
    return bucket_store


@pytest.fixture(autouse=True)
def reset_db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    db = SessionLocal()
    try:
        cats = seed_document_categories(db)
        sync_preloaded_library(db)
        seed_fabricated_test_documents(db, cats)
    finally:
        db.close()
    yield
    Base.metadata.drop_all(bind=engine)


@pytest.fixture
def client():
    with TestClient(app) as c:
        yield c


def _load_font(size: int = 28):
    for candidate in [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
    ]:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _make_sample_document_png(
    institution: str,
    title: str,
    student_name: str = "AARAV SHARMA",
    reg_no: str = "2024REG0198",
    extra_line: str = "Grand Total: 562 / 625",
    tamper_box: bool = False,
) -> bytes:
    img = Image.new("RGB", (1100, 1400), (250, 251, 253))
    draw = ImageDraw.Draw(img)
    title_font = _load_font(28)
    body_font = _load_font(24)

    draw.rectangle([50, 50, 1050, 210], outline=(20, 40, 80), width=4)
    draw.text((80, 80), institution, fill=(15, 30, 65), font=title_font)
    draw.text((80, 135), title, fill=(30, 50, 90), font=body_font)

    draw.text((80, 280), f"Candidate Name: {student_name}", fill=(20, 20, 20), font=body_font)
    draw.text((80, 345), f"Register No: {reg_no}", fill=(20, 20, 20), font=body_font)
    draw.text((80, 410), "Examination Session: March 2024", fill=(20, 20, 20), font=body_font)
    draw.text((80, 475), extra_line, fill=(20, 20, 20), font=body_font)
    draw.text((80, 540), "Date of Issue: 15-05-2024", fill=(20, 20, 20), font=body_font)

    draw.ellipse([780, 1020, 940, 1180], outline=(30, 70, 190), width=5)
    draw.text((825, 1085), "SEAL", fill=(30, 70, 190), font=body_font)

    if tamper_box:
        rng = np.random.default_rng(42)
        noise = rng.integers(0, 255, (180, 280, 3), dtype=np.uint8)
        arr = np.array(img)
        arr[450:630, 300:580] = noise
        img = Image.fromarray(arr)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _register_user(client: TestClient, email: str, is_admin: bool = False) -> str:
    res = client.post(
        "/api/auth/register",
        json={"full_name": "Test Reviewer", "email": email, "password": "VerifyPass123"},
    )
    assert res.status_code == 201, res.text
    if is_admin:
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.email == email).first()
            u.is_admin = True
            db.commit()
        finally:
            db.close()
    return res.json()["access_token"]


def test_database_schema_and_idempotent_seeding(client: TestClient):
    inspector = inspect(engine)
    tables = set(inspector.get_table_names())
    expected_tables = {
        "users",
        "document_categories",
        "reference_documents",
        "fabricated_test_documents",
        "uploaded_documents",
        "extracted_document_info",
        "verification_results",
        "verification_history",
        "verification_records",
    }
    assert expected_tables.issubset(tables)

    # Re-run seeders to confirm zero duplicates
    db = SessionLocal()
    try:
        cats = seed_document_categories(db)
        sync_preloaded_library(db)
        seed_fabricated_test_documents(db, cats)
        assert db.query(DocumentCategory).count() == 6
        assert db.query(ReferenceDocument).count() == 6
        assert db.query(FabricatedTestDocument).count() == 6
    finally:
        db.close()


def test_categories_references_and_fallback_metadata(client: TestClient):
    cats_res = client.get("/api/categories")
    assert cats_res.status_code == 200
    cats = cats_res.json()
    assert len(cats) == 6
    assert {c["category_code"] for c in cats} == {
        "karnataka_sslc",
        "cbse_10th",
        "puc_marks_card",
        "degree_semester_marks_card",
        "course_completion_certificate",
        "college_identity_card",
    }

    token = _register_user(client, "refs@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # Library status clearly reports genuine_available=False and fallback_available=True
    lib_res = client.get("/api/references/library-status", headers=headers)
    assert lib_res.status_code == 200
    slots = lib_res.json()
    assert len(slots) == 6
    for slot in slots:
        assert slot["genuine_available"] is False
        assert slot["fallback_available"] is True
        assert slot["status_label"] == "Reference Sample Not Available"

    # Reference retrieval with fallbacks returns full Section 3 metadata
    refs_res = client.get("/api/references?include_fallbacks=true", headers=headers)
    assert refs_res.status_code == 200
    refs = refs_res.json()
    assert len(refs) == 6
    for r in refs:
        assert r["document_code"]
        assert r["reference_file_path"].endswith("template_fallback.json")
        assert r["reference_type"] == "template_fallback"
        assert r["verification_status"] == "missing_genuine_sample"
        assert r["reference_source"] == "system_template_fallback"


def test_fabricated_test_documents_separate_and_detectable(client: TestClient):
    token = _register_user(client, "tester@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # Fetch controlled test documents (strictly separate from reference_documents)
    tests_res = client.get("/api/test-documents", headers=headers)
    assert tests_res.status_code == 200
    tests = tests_res.json()
    assert len(tests) == 6
    assert {t["tamper_type"] for t in tests} == {
        "modified_student_name",
        "modified_marks",
        "altered_photograph",
        "changed_qr_barcode",
        "modified_logo_seal",
        "altered_layout",
    }

    # Verify TEST-CHG-QR-04 (Degree Marks Card with real QR payload contradicting printed USN)
    qr_test = next(t for t in tests if t["test_code"] == "TEST-CHG-QR-04")
    qr_bytes = (settings.BASE_DIR if hasattr(settings, "BASE_DIR") else settings.fabricated_tests_dir.parent) / qr_test["file_path"]
    ver_res = client.post(
        "/api/verifications",
        headers=headers,
        data={"document_type": qr_test["document_type"]},
        files={"file": ("qr_tamper.png", qr_bytes.read_bytes(), "image/png")},
    )
    assert ver_res.status_code == 201, ver_res.text
    ver_data = ver_res.json()
    assert ver_data["qr_results"]["codes_detected"] >= 1
    assert ver_data["status"] == "suspicious"
    assert any(inc["category"] == "qr_ocr_mismatch" for inc in ver_data["inconsistencies"])

    # Verify TEST-ALT-LAYOUT-06 (Altered landscape PUC layout against template fallback)
    layout_test = next(t for t in tests if t["test_code"] == "TEST-ALT-LAYOUT-06")
    layout_bytes = settings.fabricated_tests_dir.parent / layout_test["file_path"]
    lay_res = client.post(
        "/api/verifications",
        headers=headers,
        data={"document_type": layout_test["document_type"]},
        files={"file": ("layout_tamper.png", layout_bytes.read_bytes(), "image/png")},
    )
    assert lay_res.status_code == 201
    assert lay_res.json()["status"] == "suspicious"


def test_two_step_upload_analyze_validation_and_history(client: TestClient):
    token = _register_user(client, "pipeline@example.com")
    headers = {"Authorization": f"Bearer {token}"}

    # Reject unsupported format and > 10 MB upload
    bad_ext = client.post(
        "/api/verifications/upload",
        headers=headers,
        data={"document_type": "puc_marks_card"},
        files={"file": ("malware.exe", b"MZ123", "application/octet-stream")},
    )
    assert bad_ext.status_code == 400

    oversized = b"\x89PNG\r\n\x1a\n" + (b"0" * (10 * 1024 * 1024 + 5))
    too_big = client.post(
        "/api/verifications/upload",
        headers=headers,
        data={"document_type": "puc_marks_card"},
        files={"file": ("huge.png", oversized, "image/png")},
    )
    assert too_big.status_code == 413

    # Missing board for 10th_marks_card must fail
    sample = _make_sample_document_png(
        "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD",
        "SSLC MARKS CARD",
    )
    no_board = client.post(
        "/api/verifications/upload",
        headers=headers,
        data={"document_type": "10th_marks_card"},
        files={"file": ("sslc.png", sample, "image/png")},
    )
    assert no_board.status_code == 400

    # Step 1: Standalone upload -> uploaded_documents
    up_res = client.post(
        "/api/verifications/upload",
        headers=headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("sslc_clean.png", sample, "image/png")},
    )
    assert up_res.status_code == 201, up_res.text
    uploaded_id = up_res.json()["id"]
    assert up_res.json()["upload_status"] == "uploaded"

    # Step 2: Analyze uploaded document -> OCR, OpenCV, template fallback -> Inconclusive
    an_res = client.post(
        f"/api/verifications/analyze/{uploaded_id}",
        headers=headers,
    )
    assert an_res.status_code == 201, an_res.text
    detail = an_res.json()
    assert detail["status"] == "inconclusive"
    assert detail["reference_comparison"]["template_fallback_used"] is True
    assert detail["extracted_info"]["ocr"]["available"] is True
    assert detail["uploaded_document_id"] == uploaded_id

    # Verify history table endpoint & relational rows in SQLite
    hist_res = client.get("/api/verifications/history", headers=headers)
    assert hist_res.status_code == 200
    hist_items = hist_res.json()
    assert len(hist_items) == 1
    assert hist_items[0]["category_code"] == "karnataka_sslc"

    db = SessionLocal()
    try:
        assert db.query(UploadedDocument).count() == 1
        assert db.query(ExtractedDocumentInfo).count() == 1
        assert db.query(VerificationResult).count() == 1
        assert db.query(VerificationHistory).count() == 1
    finally:
        db.close()


def test_admin_library_genuine_comparison_and_isolation(client: TestClient):
    admin_token = _register_user(client, "admin_p1@example.com", is_admin=True)
    user_token = _register_user(client, "user_p1@example.com", is_admin=False)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    # Admin adds a genuine reference for CBSE 10th
    cbse_ref_bytes = _make_sample_document_png(
        "Central Board of Secondary Education",
        "CBSE 10TH MARKS CARD",
        extra_line="CGPA: 9.4",
    )
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "10th_marks_card",
            "board": "cbse",
            "institution_name": "Central Board of Secondary Education",
            "document_version": "2024-CBSE",
            "is_system_reference": "true",
        },
        files={"file": ("cbse_ref.png", cbse_ref_bytes, "image/png")},
    )
    assert ref_res.status_code == 201
    cbse_ref_id = ref_res.json()["id"]
    assert ref_res.json()["reference_type"] == "genuine_original"
    assert ref_res.json()["verification_status"] == "verified_reference"

    # Normal user verifies matching CBSE 10th card -> Consistent with Reference
    cbse_upload = _make_sample_document_png(
        "Central Board of Secondary Education",
        "CBSE 10TH MARKS CARD",
        student_name="ROHAN VERMA",
        reg_no="2024CBSE882",
        extra_line="CGPA: 9.1",
    )
    ver_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "cbse"},
        files={"file": ("rohan_cbse.png", cbse_upload, "image/png")},
    )
    assert ver_res.status_code == 201
    assert ver_res.json()["status"] == "consistent"
    assert ver_res.json()["reference_id"] == cbse_ref_id

    # Cross-board attempt (Karnataka SSLC explicitly pointed at CBSE ref) -> HTTP 400
    cross = client.post(
        "/api/verifications",
        headers=user_headers,
        data={
            "document_type": "10th_marks_card",
            "board": "karnataka_state_board",
            "reference_id": str(cbse_ref_id),
        },
        files={"file": ("sslc.png", cbse_upload, "image/png")},
    )
    assert cross.status_code == 400


def test_auth_registration_login_and_422_messages(client: TestClient):
    # Invalid email + short password -> meaningful HTTP 422
    bad_reg = client.post(
        "/api/auth/register",
        json={"full_name": "A", "email": "not-an-email", "password": "short"},
    )
    assert bad_reg.status_code == 422
    body = bad_reg.json()
    assert isinstance(body["detail"], str)
    assert "valid email" in body["detail"].lower()
    assert len(body["errors"]) == 3

    # Password without digit -> meaningful HTTP 422
    no_digit = client.post(
        "/api/auth/register",
        json={"full_name": "Ayesha", "email": "ayesha@example.com", "password": "onlyletters"},
    )
    assert no_digit.status_code == 422
    assert "letter and one number" in no_digit.json()["detail"].lower()

    # Valid registration with whitespace trimming
    ok_reg = client.post(
        "/api/auth/register",
        json={"full_name": "  Ayesha Khan  ", "email": "  AYESHA@Example.com ", "password": "Password123"},
    )
    assert ok_reg.status_code == 201, ok_reg.text
    reg_data = ok_reg.json()
    assert reg_data["user"]["email"] == "ayesha@example.com"
    assert reg_data["user"]["full_name"] == "Ayesha Khan"

    # Login with invalid email format -> HTTP 422
    bad_login = client.post(
        "/api/auth/login",
        json={"email": "bad-email", "password": "Password123"},
    )
    assert bad_login.status_code == 422

    # Valid login + /api/auth/me
    ok_login = client.post(
        "/api/auth/login",
        json={"email": "ayesha@example.com", "password": "Password123"},
    )
    assert ok_login.status_code == 200
    token = ok_login.json()["access_token"]
    me_res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert me_res.status_code == 200
    assert me_res.json()["email"] == "ayesha@example.com"


def test_simplified_report_and_qr_outcomes_with_original_and_fabricated(client: TestClient):
    import zxingcpp

    admin_token = _register_user(client, "admin_qr@example.com", is_admin=True)
    user_token = _register_user(client, "user_qr@example.com", is_admin=False)
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    # Helper to attach a QR code to sample PNG
    def _with_qr(base_bytes: bytes, payload: str, corrupt: bool = False) -> bytes:
        img = Image.open(io.BytesIO(base_bytes)).convert("RGB")
        bc = zxingcpp.create_barcode(payload, zxingcpp.BarcodeFormat.QRCode)
        qr_arr = zxingcpp.write_barcode_to_image(bc, scale=6)
        qr_pil = Image.fromarray(qr_arr).convert("RGB")
        if corrupt:
            # Blur + partially obscure QR center so finder corners remain but payload is unreadable
            from PIL import ImageFilter
            qr_pil = qr_pil.filter(ImageFilter.GaussianBlur(radius=4))
            d = ImageDraw.Draw(qr_pil)
            qw, qh = qr_pil.size
            d.rectangle([qw // 4, qh // 4, (3 * qw) // 4, (3 * qh) // 4], fill=(255, 255, 255))
        img.paste(qr_pil, (80, 1020))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    # 1. Seed a genuine Degree Semester reference with QR code
    ref_base = _make_sample_document_png(
        "Visvesvaraya Technological University",
        "DEGREE SEMESTER MARKS CARD",
        student_name="KIRAN RAO",
        reg_no="1BG21CS042",
        extra_line="Semester: VI  SGPA: 8.92",
    )
    ref_qr = _with_qr(ref_base, "REG:1BG21CS042|NAME:KIRAN RAO|SGPA:8.92")
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "degree_semester_marks_card",
            "institution_name": "Visvesvaraya Technological University",
            "document_version": "2024-VTU",
            "is_system_reference": "true",
        },
        files={"file": ("vtu_ref.png", ref_qr, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text

    # 2. Original matching document with matching QR -> Consistent + QR Information Matches + Could Not Be Authenticated
    orig_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card"},
        files={"file": ("kiran_original.png", ref_qr, "image/png")},
    )
    assert orig_res.status_code == 201, orig_res.text
    orig_data = orig_res.json()
    assert orig_data["status_label"] == "Correct – No Mismatches Detected"
    ur = orig_data["reference_comparison"]["user_report"]
    assert ur["clarity_message"] == "The uploaded document scan is clear enough for automated screening."
    assert "student_name" not in ur["document_information"]
    assert "register_number" not in ur["document_information"]
    assert ur["qr_verification"]["scan_outcome"] == "QR Code Scanned Successfully"
    assert ur["qr_verification"]["match_outcome"] == "QR Information Matches"
    assert ur["qr_verification"]["auth_outcome"] == "QR Code Could Not Be Authenticated"
    assert ur["recommendation"]

    # 3. Fabricated QR mismatch test fixture (TEST-CHG-QR-04) -> Suspicious + QR Information Mismatch
    tests = client.get("/api/test-documents", headers=user_headers).json()
    qr_test = next(t for t in tests if t["test_code"] == "TEST-CHG-QR-04")
    fab_bytes = (settings.fabricated_tests_dir.parent / qr_test["file_path"]).read_bytes()
    fab_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": qr_test["document_type"]},
        files={"file": ("fabricated_qr.png", fab_bytes, "image/png")},
    )
    assert fab_res.status_code == 201, fab_res.text
    fab_data = fab_res.json()
    assert fab_data["status_label"] == "Suspicious: Manual Review Required"
    fab_ur = fab_data["reference_comparison"]["user_report"]
    assert fab_ur["qr_verification"]["scan_outcome"] == "QR Code Scanned Successfully"
    assert fab_ur["qr_verification"]["match_outcome"] == "QR Information Mismatch"
    assert fab_ur["qr_verification"]["auth_outcome"] == "QR Code Could Not Be Authenticated"

    # 4. Unreadable QR code -> NOT marked as fraudulent / Mismatch Found
    corrupt_qr = _with_qr(ref_base, "REG:1BG21CS042|NAME:KIRAN RAO", corrupt=True)
    unr_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card"},
        files={"file": ("corrupt_qr.png", corrupt_qr, "image/png")},
    )
    assert unr_res.status_code == 201, unr_res.text
    unr_data = unr_res.json()
    assert unr_data["status"] != "suspicious"
    unr_ur = unr_data["reference_comparison"]["user_report"]
    assert unr_ur["qr_verification"]["scan_outcome"] in {"QR Code Unreadable", "QR Code Not Found"}


def test_supabase_token_validation_and_user_provisioning(client: TestClient, monkeypatch):
    import time
    import jwt as pyjwt
    from fastapi import HTTPException, status
    from app.services import security

    monkeypatch.setattr(settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(settings, "supabase_jwt_secret", "")

    supa_uid = "9b2f7c10-4c6e-4f88-a0c1-223344556677"
    sample_jwt = pyjwt.encode(
        {
            "sub": supa_uid,
            "email": "supa.student@example.edu",
            "aud": "authenticated",
            "iss": "https://example.supabase.co/auth/v1",
            "exp": int(time.time()) + 3600,
        },
        "dummy-signing-key",
        algorithm="HS256",
    )

    def _fake_verify(token: str) -> dict:
        if token == sample_jwt:
            return {
                "id": supa_uid,
                "email": "supa.student@example.edu",
                "user_metadata": {"full_name": "Supabase Student"},
            }
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication session.",
        )

    monkeypatch.setattr(security, "_verify_supabase_token", _fake_verify)

    # 1. Valid Supabase token auto-provisions local User and works across endpoints
    me_res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {sample_jwt}"})
    assert me_res.status_code == 200, me_res.text
    me_data = me_res.json()
    assert me_data["email"] == "supa.student@example.edu"
    assert me_data["full_name"] == "Supabase Student"

    # Dashboard / verifications list works with Supabase token
    hist_res = client.get("/api/verifications", headers={"Authorization": f"Bearer {sample_jwt}"})
    assert hist_res.status_code == 200
    assert hist_res.json() == []

    # 2. Invalid/forged Supabase-shaped token is rejected with 401
    bad_jwt = pyjwt.encode(
        {
            "sub": supa_uid,
            "aud": "authenticated",
            "iss": "https://example.supabase.co/auth/v1",
            "exp": int(time.time()) + 3600,
        },
        "forged-key",
        algorithm="HS256",
    )
    bad_res = client.get("/api/auth/me", headers={"Authorization": f"Bearer {bad_jwt}"})
    assert bad_res.status_code == 401


def test_supabase_storage_integration_and_user_paths(client: TestClient, mock_supabase_storage, monkeypatch):
    import time
    import jwt as pyjwt
    from app.services import security

    # 1. Verify path sanitization and bucket allow-list guardrails across all 3 private buckets
    assert supabase_client.ALLOWED_BUCKETS == {
        "reference-documents",
        "uploaded-documents",
        "test-documents",
    }
    with pytest.raises(supabase_client.SupabaseStorageError):
        supabase_client.upload_file_to_bucket("invalid-bucket", "a/b.png", b"123", "image/png")
    with pytest.raises(supabase_client.SupabaseStorageError):
        supabase_client.upload_file_to_bucket("test-documents", "../escape.png", b"123", "image/png")

    test_key = supabase_client.build_user_storage_path("user-uuid-1", 1, "sample_test.png")
    ref = supabase_client.upload_file_to_bucket("test-documents", test_key, b"test-bytes", "image/png")
    assert ref == "test-documents/user-uuid-1/sample_test.png"
    assert supabase_client.download_file_from_bucket("test-documents", test_key) == b"test-bytes"
    assert supabase_client.delete_file_from_bucket("test-documents", test_key) is True

    # 2. Authenticate as a Supabase user and test reference + verification upload/analyze/delete
    monkeypatch.setattr(settings, "supabase_url", "https://example.supabase.co")
    monkeypatch.setattr(settings, "supabase_jwt_secret", "")
    supa_uid = "3e90a1b2-1111-2222-3333-444455556666"
    supa_jwt = pyjwt.encode(
        {
            "sub": supa_uid,
            "email": "storage.tester@example.edu",
            "aud": "authenticated",
            "iss": "https://example.supabase.co/auth/v1",
            "exp": int(time.time()) + 3600,
        },
        "dummy-signing-key",
        algorithm="HS256",
    )
    monkeypatch.setattr(
        security,
        "_verify_supabase_token",
        lambda token: {
            "id": supa_uid,
            "email": "storage.tester@example.edu",
            "user_metadata": {"full_name": "Storage Tester"},
        },
    )
    headers = {"Authorization": f"Bearer {supa_jwt}"}

    sample_png = _make_sample_document_png(
        "Central Board of Secondary Education",
        "10TH MARKS CARD",
        student_name="PRIYA NAIR",
        reg_no="CBSE20259911",
    )

    # Upload personal reference -> stored under reference-documents/<supabase_uid>/...
    ref_res = client.post(
        "/api/references",
        headers=headers,
        data={
            "document_type": "10th_marks_card",
            "board": "cbse",
            "institution_name": "Central Board of Secondary Education",
            "document_version": "2025-SUPA",
        },
        files={"file": ("cbse_ref.png", sample_png, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text
    ref_data = ref_res.json()
    assert ref_data["reference_file_path"].startswith(f"reference-documents/{supa_uid}/")
    ref_bucket, ref_obj_path = supabase_client.parse_bucket_and_path(ref_data["reference_file_path"])
    assert (ref_bucket, ref_obj_path) in mock_supabase_storage

    # Two-step upload -> stored under uploaded-documents/<supabase_uid>/..., then analyze downloads from bucket
    up_res = client.post(
        "/api/verifications/upload",
        headers=headers,
        data={"document_type": "10th_marks_card", "board": "cbse"},
        files={"file": ("student_cbse.png", sample_png, "image/png")},
    )
    assert up_res.status_code == 201, up_res.text
    up_data = up_res.json()
    assert up_data["file_path"].startswith(f"uploaded-documents/{supa_uid}/")
    up_bucket, up_obj_path = supabase_client.parse_bucket_and_path(up_data["file_path"])
    assert (up_bucket, up_obj_path) in mock_supabase_storage

    analyze_res = client.post(
        f"/api/verifications/analyze/{up_data['id']}",
        headers=headers,
    )
    assert analyze_res.status_code == 201, analyze_res.text
    verif_id = analyze_res.json()["id"]

    # Deleting verification and reference cleans up objects from Supabase Storage buckets
    del_v = client.delete(f"/api/verifications/{verif_id}", headers=headers)
    assert del_v.status_code == 204
    assert (up_bucket, up_obj_path) not in mock_supabase_storage

    del_r = client.delete(f"/api/references/{ref_data['id']}", headers=headers)
    assert del_r.status_code == 204
    assert (ref_bucket, ref_obj_path) not in mock_supabase_storage

    # 3. Verify clean 502 error handling if Supabase Storage upload fails
    def _failing_upload(*_args, **_kwargs):
        raise supabase_client.SupabaseStorageError("Simulated storage outage")

    monkeypatch.setattr(verifications_router, "upload_file_to_bucket", _failing_upload)
    fail_res = client.post(
        "/api/verifications",
        headers=headers,
        data={"document_type": "10th_marks_card", "board": "cbse"},
        files={"file": ("fail.png", sample_png, "image/png")},
    )
    assert fail_res.status_code == 502


def test_multipage_pdf_small_rotated_and_multiple_qr_detection(client: TestClient):
    import zxingcpp

    user_token = _register_user(client, "qr_multi@example.com")
    headers = {"Authorization": f"Bearer {user_token}"}

    # Build a 2-page PDF: page 1 has text only, page 2 has two small QRs (one rotated 90 degrees)
    page1_bytes = _make_sample_document_png(
        "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD",
        "SSLC MARKS CARD",
        student_name="DEEPAK SHETTY",
        reg_no="2025SSLC007",
    )
    page2_img = Image.new("RGB", (1100, 1400), (255, 255, 255))
    bc1 = zxingcpp.create_barcode("https://kseab.example.edu/verify/SSLC007", zxingcpp.BarcodeFormat.QRCode)
    qr1 = Image.fromarray(zxingcpp.write_barcode_to_image(bc1, scale=2)).convert("RGB")
    bc2 = zxingcpp.create_barcode("DOC:KSEAB-2025-ANNEX", zxingcpp.BarcodeFormat.QRCode)
    qr2 = Image.fromarray(zxingcpp.write_barcode_to_image(bc2, scale=2)).convert("RGB").rotate(90, expand=True)
    page2_img.paste(qr1, (100, 120))
    page2_img.paste(qr2, (720, 950))
    p2_buf = io.BytesIO()
    page2_img.save(p2_buf, format="PNG")

    pdf = fitz.open()
    p1 = pdf.new_page(width=595, height=842)
    p1.insert_image(p1.rect, stream=page1_bytes)
    p2 = pdf.new_page(width=595, height=842)
    p2.insert_image(p2.rect, stream=p2_buf.getvalue())
    pdf_bytes = pdf.tobytes()
    pdf.close()

    res = client.post(
        "/api/verifications",
        headers=headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("sslc_multipage.pdf", pdf_bytes, "application/pdf")},
    )
    assert res.status_code == 201, res.text
    data = res.json()
    assert data["qr_results"]["qr_count"] >= 2
    assert data["qr_results"]["pages_scanned"] == 2
    ur = data["reference_comparison"]["user_report"]
    assert ur["qr_verification"]["scan_outcome"] == "QR Code Scanned Successfully"
    assert ur["qr_verification"]["auth_outcome"] == "QR Code Could Not Be Authenticated"


def test_student_details_not_flagged_and_specific_layout_checks(client: TestClient):
    admin_token = _register_user(client, "admin_layout@example.com", is_admin=True)
    user_token = _register_user(client, "user_layout@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    def _make_card(student_name: str, reg_no: str, marks: str, shift_seal: bool = False) -> bytes:
        img = Image.new("RGB", (1100, 1400), (250, 251, 253))
        draw = ImageDraw.Draw(img)
        title_font = _load_font(28)
        body_font = _load_font(24)
        draw.rectangle([40, 40, 1060, 1360], outline=(20, 40, 80), width=4)
        draw.rectangle([70, 70, 1030, 220], outline=(20, 40, 80), width=3)
        draw.text((100, 95), "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD", fill=(15, 30, 65), font=title_font)
        draw.text((100, 150), "SSLC MARKS CARD", fill=(30, 50, 90), font=body_font)
        draw.text((100, 300), f"Candidate Name: {student_name}", fill=(20, 20, 20), font=body_font)
        draw.text((100, 365), f"Register No: {reg_no}", fill=(20, 20, 20), font=body_font)
        draw.text((100, 430), "Examination Session: March 2024", fill=(20, 20, 20), font=body_font)
        draw.text((100, 495), f"Grand Total: {marks}", fill=(20, 20, 20), font=body_font)
        seal_box = [140, 1040, 300, 1200] if shift_seal else [780, 1040, 940, 1200]
        draw.ellipse(seal_box, outline=(25, 70, 200), width=6)
        draw.text((seal_box[0] + 45, seal_box[1] + 65), "SEAL", fill=(25, 70, 200), font=body_font)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    ref_bytes = _make_card("STUDENT ONE", "2024KA0001", "590 / 625", shift_seal=False)
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "10th_marks_card",
            "board": "karnataka_state_board",
            "institution_name": "Karnataka Secondary Education Examination Board",
            "document_version": "2024-KSEAB",
            "is_system_reference": "true",
        },
        files={"file": ("kseab_ref.png", ref_bytes, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text

    # 1. Completely different student details (name, reg no, marks) + same fixed layout -> Consistent!
    student2_bytes = _make_card("ANANYA DESAI", "2025KA9988", "412 / 625", shift_seal=False)
    ok_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("ananya_sslc.png", student2_bytes, "image/png")},
    )
    assert ok_res.status_code == 201, ok_res.text
    ok_data = ok_res.json()
    assert ok_data["status"] == "consistent"
    ok_ur = ok_data["reference_comparison"]["user_report"]
    assert "student_name" not in ok_ur["document_information"]
    assert "register_number" not in ok_ur["document_information"]
    assert all(c["check"] != "Student Details" for c in ok_ur["verification_checks"])

    # 2. Shifted official seal position -> Specific issue mentioning Seal (not vague "Document Layout Mismatch")
    shifted_seal_bytes = _make_card("ANANYA DESAI", "2025KA9988", "412 / 625", shift_seal=True)
    sh_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("shifted_seal.png", shifted_seal_bytes, "image/png")},
    )
    assert sh_res.status_code == 201, sh_res.text
    sh_ur = sh_res.json()["reference_comparison"]["user_report"]
    assert any("seal" in issue["difference"].lower() for issue in sh_ur["issues_found"])
    assert all("document layout mismatch" not in issue["difference"].lower() for issue in sh_ur["issues_found"])


def test_exact_and_reencoded_reference_passes_verification(client: TestClient):
    admin_token = _register_user(client, "admin_exact@example.com", is_admin=True)
    user_token = _register_user(client, "user_exact@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    # 1. Missing genuine reference -> Inconclusive status with "Manual Review Required" label
    sample_png = _make_sample_document_png(
        "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD",
        "SSLC MARKS CARD",
    )
    inc_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("no_ref.png", sample_png, "image/png")},
    )
    assert inc_res.status_code == 201, inc_res.text
    assert inc_res.json()["status"] == "inconclusive"
    assert inc_res.json()["status_label"] == "Manual Review Required"

    # 2. Store reference under short acronym institution_name "KSEAB"
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "10th_marks_card",
            "board": "karnataka_state_board",
            "institution_name": "KSEAB",
            "document_version": "2024-KSEAB",
            "is_system_reference": "true",
        },
        files={"file": ("kseab_orig.png", sample_png, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text

    # 3. Upload exact same file -> "Correct – No Mismatches Detected" with zero issues
    exact_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("kseab_orig.png", sample_png, "image/png")},
    )
    assert exact_res.status_code == 201, exact_res.text
    exact_data = exact_res.json()
    assert exact_data["status"] == "consistent"
    assert exact_data["status_label"] == "Correct – No Mismatches Detected"
    assert exact_data["inconsistencies"] == []

    # 4. Upload re-encoded JPEG (different hash) -> passes without false mismatches
    im = Image.open(io.BytesIO(sample_png)).convert("RGB")
    jpg_buf = io.BytesIO()
    im.save(jpg_buf, format="JPEG", quality=82)
    jpg_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("kseab_reencoded.jpg", jpg_buf.getvalue(), "image/jpeg")},
    )
    assert jpg_res.status_code == 201, jpg_res.text
    jpg_data = jpg_res.json()
    assert jpg_data["status"] == "consistent"
    assert jpg_data["inconsistencies"] == []

    # 5. Upload PDF export of the same document -> passes without false mismatches
    pdf = fitz.open()
    page = pdf.new_page(width=im.width, height=im.height)
    page.insert_image(page.rect, stream=sample_png)
    pdf_bytes = pdf.tobytes()
    pdf.close()
    pdf_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("kseab_export.pdf", pdf_bytes, "application/pdf")},
    )
    assert pdf_res.status_code == 201, pdf_res.text
    pdf_data = pdf_res.json()
    assert pdf_data["status"] == "consistent"
    assert pdf_data["inconsistencies"] == []


def test_all_six_categories_exact_reexported_and_scanned_reference_pass(client: TestClient):
    import zxingcpp
    from PIL import ImageFilter

    admin_token = _register_user(client, "admin_all6@example.com", is_admin=True)
    user_token = _register_user(client, "user_all6@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    categories = [
        ("10th_marks_card", "karnataka_state_board", "KSEAB", "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD", "SSLC MARKS CARD", True, False),
        ("10th_marks_card", "cbse", "CBSE", "CENTRAL BOARD OF SECONDARY EDUCATION", "CBSE CLASS 10 MARKS CARD", True, False),
        ("puc_marks_card", None, "DPUE Karnataka", "DEPARTMENT OF PRE-UNIVERSITY EDUCATION KARNATAKA", "PUC MARKS CARD", True, True),
        ("degree_semester_marks_card", None, "Visvesvaraya Technological University", "VISVESVARAYA TECHNOLOGICAL UNIVERSITY", "DEGREE SEMESTER MARKS CARD", True, False),
        ("course_completion_certificate", None, "National Institute of Technology", "NATIONAL INSTITUTE OF TECHNOLOGY", "COURSE COMPLETION CERTIFICATE", True, False),
        ("college_identity_card", None, "RV College of Engineering", "RV COLLEGE OF ENGINEERING", "COLLEGE IDENTITY CARD", False, True),
    ]

    for doc_type, board, inst_label, header_text, doc_title, add_qr, add_barcode in categories:
        base_bytes = _make_sample_document_png(
            header_text,
            doc_title,
            student_name="SANJAY KUMAR",
            reg_no="1RV24CS099",
            extra_line="Result: PASS",
        )
        img = Image.open(io.BytesIO(base_bytes)).convert("RGB")
        if doc_type == "college_identity_card":
            # Make ID card wider proportions while preserving all text/codes cleanly
            img = img.crop((0, 0, 1100, 820))
            if add_barcode:
                bc = zxingcpp.create_barcode("1RV24CS099", zxingcpp.BarcodeFormat.Code128)
                bc_arr = zxingcpp.write_barcode_to_image(bc, scale=3)
                bc_pil = Image.fromarray(bc_arr).convert("RGB")
                img.paste(bc_pil, (80, 620))
        else:
            if add_qr:
                qr_bc = zxingcpp.create_barcode("REG:1RV24CS099|DOC:VERIFIED", zxingcpp.BarcodeFormat.QRCode)
                qr_pil = Image.fromarray(zxingcpp.write_barcode_to_image(qr_bc, scale=5)).convert("RGB")
                img.paste(qr_pil, (80, 1020))
            if add_barcode:
                bc = zxingcpp.create_barcode("1RV24CS099", zxingcpp.BarcodeFormat.Code128)
                bc_pil = Image.fromarray(zxingcpp.write_barcode_to_image(bc, scale=3)).convert("RGB")
                img.paste(bc_pil, (320, 1060))

        orig_buf = io.BytesIO()
        img.save(orig_buf, format="PNG")
        orig_bytes = orig_buf.getvalue()

        ref_form = {
            "document_type": doc_type,
            "institution_name": inst_label,
            "document_version": f"2025-{doc_type}",
            "is_system_reference": "true",
        }
        if board:
            ref_form["board"] = board

        ref_res = client.post(
            "/api/references",
            headers=admin_headers,
            data=ref_form,
            files={"file": (f"{doc_type}_ref.png", orig_bytes, "image/png")},
        )
        assert ref_res.status_code == 201, f"{doc_type}/{board} ref upload failed: {ref_res.text}"

        ver_form = {"document_type": doc_type}
        if board:
            ver_form["board"] = board

        # 1) Exact original file -> "Correct – No Mismatches Detected" & 0 errors/mismatches
        exact_res = client.post(
            "/api/verifications",
            headers=user_headers,
            data=ver_form,
            files={"file": (f"{doc_type}_exact.png", orig_bytes, "image/png")},
        )
        assert exact_res.status_code == 201, f"{doc_type}/{board} exact failed: {exact_res.text}"
        exact_data = exact_res.json()
        assert exact_data["status"] == "consistent", f"{doc_type}/{board}: {exact_data}"
        assert exact_data["status_label"] == "Correct – No Mismatches Detected", f"{doc_type}/{board}: {exact_data['status_label']}"
        assert exact_data["inconsistencies"] == [], f"{doc_type}/{board}: {exact_data['inconsistencies']}"
        exact_ur = exact_data["reference_comparison"]["user_report"]
        assert exact_ur["issues_found"] == []
        assert "passed the verification checks. No suspicious differences were identified." in exact_ur["explanation"]
        assert exact_ur["ai_content_analysis"]["status"] == "Reference Match Confirmed"
        assert "matches the verified reference copy" in exact_ur["ai_content_analysis"]["summary"]
        assert "Exact match with the stored" not in str(exact_ur)
        assert "Version " not in str(exact_ur)

        # 2) Re-exported PDF -> passes consistently without false mismatches
        pdf = fitz.open()
        page = pdf.new_page(width=img.width, height=img.height)
        page.insert_image(page.rect, stream=orig_bytes)
        pdf_bytes = pdf.tobytes()
        pdf.close()
        pdf_res = client.post(
            "/api/verifications",
            headers=user_headers,
            data=ver_form,
            files={"file": (f"{doc_type}_export.pdf", pdf_bytes, "application/pdf")},
        )
        assert pdf_res.status_code == 201, f"{doc_type}/{board} PDF failed: {pdf_res.text}"
        pdf_data = pdf_res.json()
        assert pdf_data["status"] == "consistent", f"{doc_type}/{board} PDF: {pdf_data['inconsistencies']}"
        assert pdf_data["inconsistencies"] == []

        # 3) Blurred/tilted scanned copy -> consistent OR Manual Review Required (never fake/suspicious)
        scanned_img = img.filter(ImageFilter.GaussianBlur(radius=2.2)).rotate(1.8, fillcolor=(250, 251, 253))
        scan_buf = io.BytesIO()
        scanned_img.save(scan_buf, format="JPEG", quality=72)
        scan_res = client.post(
            "/api/verifications",
            headers=user_headers,
            data=ver_form,
            files={"file": (f"{doc_type}_scan.jpg", scan_buf.getvalue(), "image/jpeg")},
        )
        assert scan_res.status_code == 201, f"{doc_type}/{board} scan failed: {scan_res.text}"
        scan_data = scan_res.json()
        assert scan_data["status"] in {"consistent", "inconclusive"}, (
            f"{doc_type}/{board} scanned copy wrongly flagged suspicious: {scan_data['inconsistencies']}"
        )
        if scan_data["status"] == "inconclusive":
            assert scan_data["status_label"] == "Manual Review Required"


def test_reality_defender_ai_integration_and_guardrails(client, monkeypatch):
    from realitydefender import RealityDefenderError
    from app.models.entities import ExternalApiUsage
    from app.services.reference_comparator import evaluate_against_reference

    user_token = _register_user(client, "ai_tester@example.com")
    admin_token = _register_user(client, "ai_admin@example.com", is_admin=True)
    user_headers = {"Authorization": f"Bearer {user_token}"}
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    monkeypatch.setattr(settings, "reality_defender_api_key", "rd_test_dummy_key_only_for_unit_tests")

    # Capabilities endpoint must expose quota metadata and NEVER leak the secret key
    caps = client.get("/api/system/capabilities")
    assert caps.status_code == 200
    caps_json = caps.json()
    assert caps_json["ai_detector_configured"] is True
    assert caps_json["ai_monthly_limit"] == 50
    assert caps_json["ai_scans_remaining"] == 50
    assert "rd_test_dummy_key_only_for_unit_tests" not in caps.text

    # Upload an authentic admin reference card
    ref_bytes = _make_sample_document_png(
        institution="VISVESVARAYA TECHNOLOGICAL UNIVERSITY",
        title="DEGREE SEMESTER MARKS CARD",
        student_name="ORIGINAL REF STUDENT",
        reg_no="REG99001",
    )
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "degree_semester_marks_card",
            "institution_name": "Test University Reference",
            "document_version": "2026-AI",
            "is_system_reference": "true",
        },
        files={"file": ("deg_ref.png", ref_bytes, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text
    ref_id = ref_res.json()["id"]

    # 1) Without user consent -> Analysis unavailable, zero scans consumed
    call_counter = {"count": 0}

    def _mock_manipulated(_image_path):
        call_counter["count"] += 1
        return {"request_id": f"req-{call_counter['count']}", "status": "MANIPULATED", "score": 0.96}

    monkeypatch.setattr(ai_detector, "_scan_image_file_with_sdk", _mock_manipulated)

    png_bytes = _make_sample_document_png(
        institution="VISVESVARAYA TECHNOLOGICAL UNIVERSITY",
        title="DEGREE SEMESTER MARKS CARD",
        student_name="DIFFERENT STUDENT NAME",
        reg_no="REG99002",
    )

    no_consent_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id), "ai_consent": "false"},
        files={"file": ("test_no_consent.png", png_bytes, "image/png")},
    )
    assert no_consent_res.status_code == 201, no_consent_res.text
    no_consent_ai = no_consent_res.json()["reference_comparison"]["user_report"]["ai_content_analysis"]
    assert no_consent_ai["status"] == "Analysis Unavailable"
    assert call_counter["count"] == 0

    # 2) Exact genuine reference upload WITH ai_consent=true -> skips API, MUST keep exact match result & Reference Match Confirmed
    exact_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id), "ai_consent": "true"},
        files={"file": ("exact_ref.png", ref_bytes, "image/png")},
    )
    assert exact_res.status_code == 201, exact_res.text
    exact_data = exact_res.json()
    assert exact_data["status"] == "consistent"
    assert exact_data["status_label"] == "Correct – No Mismatches Detected"
    exact_ai = exact_data["reference_comparison"]["user_report"]["ai_content_analysis"]
    assert exact_ai["status"] == "Reference Match Confirmed"
    assert exact_ai["summary"] == "The uploaded document matches the verified reference copy. No differences were identified during document comparison."
    assert call_counter["count"] == 0

    # Guardrail check directly in evaluate_against_reference: even if an AI verdict is passed, exact match wins
    from app.models.entities import ReferenceDocument

    dummy_ref = ReferenceDocument(
        id=999,
        document_code="REF-TEST-EXACT",
        document_type="degree_semester_marks_card",
        institution_name="Test University Reference",
        document_version="2026-AI",
        sha256_hash="a" * 64,
        reference_type="genuine_sample",
        verification_status="verified_reference",
    )
    direct_guard = evaluate_against_reference(
        document_type="degree_semester_marks_card",
        analysis={
            "file_sha256": "a" * 64,
            "ocr_result": {"engine_status": "available"},
            "pdf_diagnostics": {},
            "extracted_info": {"fields": {}, "ocr_text_preview": ""},
            "qr_results": {},
            "visual_analysis": {"image_metrics": {}},
            "layout_metrics": {"elements": {}},
            "suspicious_regions": [],
        },
        matching_references=[dummy_ref],
        board=None,
        explicit_reference_id=999,
        ai_analysis={"status": "AI manipulation detected", "headline": "AI-generated or manipulated content detected.", "summary": "test"},
    )
    assert direct_guard["status"] == "consistent"
    assert direct_guard["status_label"] == "Correct – No Mismatches Detected"

    # 3) JPG upload with consent -> detects AI manipulation, includes required wording, caches second upload
    test_img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
    jpg_buf = io.BytesIO()
    test_img.save(jpg_buf, format="JPEG", quality=92)
    jpg_bytes = jpg_buf.getvalue()

    ai_jpg_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id), "ai_consent": "true"},
        files={"file": ("test_ai.jpg", jpg_bytes, "image/jpeg")},
    )
    assert ai_jpg_res.status_code == 201, ai_jpg_res.text
    ai_jpg_data = ai_jpg_res.json()
    ai_section = ai_jpg_data["reference_comparison"]["user_report"]["ai_content_analysis"]
    assert ai_section["status"] == "Possible AI-Generated or Manipulated Content Detected – Manual Review Required"
    assert "Possible AI-Generated or Manipulated Content Detected" in ai_section["summary"]
    assert call_counter["count"] == 1
    assert "rd_test_dummy_key_only_for_unit_tests" not in ai_jpg_res.text

    # Re-uploading identical bytes hits SHA-256 cache without burning another scan
    cached_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id), "ai_consent": "true"},
        files={"file": ("test_ai_again.jpg", jpg_bytes, "image/jpeg")},
    )
    assert cached_res.status_code == 201, cached_res.text
    assert cached_res.json()["reference_comparison"]["user_report"]["ai_content_analysis"]["status"] == "Possible AI-Generated or Manipulated Content Detected – Manual Review Required"
    assert call_counter["count"] == 1

    # 4) PDF rendering via PyMuPDF + authentic verdict
    monkeypatch.setattr(
        ai_detector,
        "_scan_image_file_with_sdk",
        lambda _p: {"request_id": "req-pdf", "status": "AUTHENTIC", "score": 0.02},
    )
    pdf_doc = fitz.open()
    p1 = pdf_doc.new_page(width=test_img.width, height=test_img.height)
    p1.insert_image(fitz.Rect(0, 0, test_img.width, test_img.height), stream=png_bytes)
    p2 = pdf_doc.new_page(width=test_img.width, height=test_img.height)
    p2.insert_image(fitz.Rect(0, 0, test_img.width, test_img.height), stream=png_bytes)
    pdf_bytes = pdf_doc.tobytes()
    pdf_doc.close()

    pdf_ai_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id), "ai_consent": "true"},
        files={"file": ("test_clean.pdf", pdf_bytes, "application/pdf")},
    )
    assert pdf_ai_res.status_code == 201, pdf_ai_res.text
    pdf_ai_section = pdf_ai_res.json()["reference_comparison"]["user_report"]["ai_content_analysis"]
    assert pdf_ai_section["status"] == "No AI Manipulation Detected"
    assert pdf_ai_section["pages_analyzed"] == 2

    # 5) Unsupported file & API failure & monthly quota exhaustion fail gracefully
    db = SessionLocal()
    try:
        unsupported = ai_detector.analyze_document_ai(
            db=db,
            raw_bytes=b"hello",
            mime_type="text/plain",
            file_sha256="u" * 64,
            ai_consent=True,
        )
        assert unsupported["status"] == "Analysis Unavailable"

        def _raise_err(_p):
            raise RealityDefenderError("Simulated server error", "server_error")

        monkeypatch.setattr(ai_detector, "_scan_image_file_with_sdk", _raise_err)
        api_err = ai_detector.analyze_document_ai(
            db=db,
            raw_bytes=png_bytes,
            mime_type="image/png",
            file_sha256="e" * 64,
            ai_consent=True,
        )
        assert api_err["status"] == "Analysis Unavailable"

        # Exhaust quota (50/50)
        usage_row = db.query(ExternalApiUsage).first()
        assert usage_row is not None
        usage_row.scans_used = 50
        db.commit()
        quota_out = ai_detector.analyze_document_ai(
            db=db,
            raw_bytes=png_bytes,
            mime_type="image/png",
            file_sha256="q" * 64,
            ai_consent=True,
        )
        assert quota_out["status"] == "Analysis Unavailable"
        assert "50" in quota_out["summary"]
    finally:
        db.close()


def test_reference_library_status_personal_system_isolation_and_storage_checks(
    client: TestClient, mock_supabase_storage
):
    user_a_token = _register_user(client, "owner_a@example.com")
    user_b_token = _register_user(client, "other_b@example.com")
    admin_token = _register_user(client, "sys_admin@example.com", is_admin=True)
    headers_a = {"Authorization": f"Bearer {user_a_token}"}
    headers_b = {"Authorization": f"Bearer {user_b_token}"}
    headers_admin = {"Authorization": f"Bearer {admin_token}"}

    # User A uploads TWO personal genuine Karnataka SSLC references (is_system_reference=False)
    sslc_bytes = _make_sample_document_png(
        "Karnataka Secondary Education Examination Board",
        "SSLC MARKS CARD",
    )
    up_ids = []
    for ver in ("2022", "2024"):
        res = client.post(
            "/api/references",
            headers=headers_a,
            data={
                "document_type": "10th_marks_card",
                "board": "karnataka_state_board",
                "institution_name": "KSEAB",
                "document_version": ver,
                "is_system_reference": "false",
            },
            files={"file": (f"sslc_{ver}.png", sslc_bytes, "image/png")},
        )
        assert res.status_code == 201, res.text
        up_ids.append(res.json())

    # User A's Karnataka SSLC card MUST show Reference Sample Available (count=2), all other 5 Not Available
    slots_a = {s["category_code"]: s for s in client.get("/api/references/library-status", headers=headers_a).json()}
    assert slots_a["karnataka_sslc"]["available"] is True
    assert slots_a["karnataka_sslc"]["genuine_available"] is True
    assert slots_a["karnataka_sslc"]["status_label"] == "Reference Sample Available"
    assert slots_a["karnataka_sslc"]["reference_count"] == 2
    assert len(slots_a["karnataka_sslc"]["references"]) == 2
    for other_code in ("cbse_10th", "puc_marks_card", "degree_semester_marks_card", "course_completion_certificate", "college_identity_card"):
        assert slots_a[other_code]["available"] is False
        assert slots_a[other_code]["status_label"] == "Reference Sample Not Available"

    # User B must NOT see User A's private references (user isolation preserved)
    slots_b = {s["category_code"]: s for s in client.get("/api/references/library-status", headers=headers_b).json()}
    assert slots_b["karnataka_sslc"]["available"] is False
    assert slots_b["karnataka_sslc"]["status_label"] == "Reference Sample Not Available"
    assert slots_b["karnataka_sslc"]["reference_count"] == 0

    # Admin publishes shared PUC reference -> BOTH User A and User B see Reference Sample Available under PUC
    puc_bytes = _make_sample_document_png("Department of Pre-University Education", "PUC MARKS CARD")
    admin_res = client.post(
        "/api/references",
        headers=headers_admin,
        data={
            "document_type": "puc_marks_card",
            "institution_name": "DPUE Karnataka",
            "document_version": "2024-System",
            "is_system_reference": "true",
        },
        files={"file": ("puc_sys.png", puc_bytes, "image/png")},
    )
    assert admin_res.status_code == 201, admin_res.text

    slots_b_after = {s["category_code"]: s for s in client.get("/api/references/library-status", headers=headers_b).json()}
    assert slots_b_after["puc_marks_card"]["available"] is True
    assert slots_b_after["puc_marks_card"]["status_label"] == "Reference Sample Available"
    assert slots_b_after["puc_marks_card"]["reference_count"] == 1
    assert slots_b_after["karnataka_sslc"]["available"] is False

    # If a reference's file disappears from Supabase Storage, it must NOT count as available in library-status OR verification
    for created in up_ids:
        bucket, obj_path = supabase_client.parse_bucket_and_path(created["reference_file_path"])
        mock_supabase_storage.pop((bucket, obj_path), None)

    slots_a_missing = {s["category_code"]: s for s in client.get("/api/references/library-status", headers=headers_a).json()}
    assert slots_a_missing["karnataka_sslc"]["available"] is False
    assert slots_a_missing["karnataka_sslc"]["status_label"] == "Reference Sample Not Available"
    assert client.get("/api/references?document_type=10th_marks_card&board=karnataka_state_board", headers=headers_a).json() == []

    # Verification must stay consistent with availability: falls back to unavailable rather than matching missing file
    ver_res = client.post(
        "/api/verifications",
        headers=headers_a,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board"},
        files={"file": ("test_sslc.png", sslc_bytes, "image/png")},
    )
    assert ver_res.status_code == 201
    assert ver_res.json()["reference_comparison"]["genuine_reference_available"] is False
    assert ver_res.json()["reference_comparison"]["reference_status"] == "Reference Sample Not Available"

    # Pointing verification explicitly at an inaccessible reference returns 404
    explicit_res = client.post(
        "/api/verifications",
        headers=headers_a,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": str(up_ids[0]["id"])},
        files={"file": ("test_sslc.png", sslc_bytes, "image/png")},
    )
    assert explicit_res.status_code == 404

    # Deleting PUC reference immediately switches category back to Reference Sample Not Available
    del_res = client.delete(f"/api/references/{admin_res.json()['id']}", headers=headers_admin)
    assert del_res.status_code == 204
    slots_b_deleted = {s["category_code"]: s for s in client.get("/api/references/library-status", headers=headers_b).json()}
    assert slots_b_deleted["puc_marks_card"]["available"] is False
    assert slots_b_deleted["puc_marks_card"]["status_label"] == "Reference Sample Not Available"


def test_photograph_and_separate_qr_barcode_detection_and_reports(client: TestClient):
    import zxingcpp

    admin_token = _register_user(client, "admin_pqr@example.com", is_admin=True)
    user_token = _register_user(client, "user_pqr@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    def _draw_portrait_photo(img: Image.Image, box: tuple[int, int, int, int] = (860, 260, 1005, 440)) -> None:
        """Render a realistic continuous-tone portrait frame (subtle face + jacket + studio backdrop) without Haar assumptions."""
        x1, y1, x2, y2 = box
        draw = ImageDraw.Draw(img)
        # Studio slate-blue portrait background with textured gradient
        draw.rectangle([x1, y1, x2, y2], fill=(95, 128, 165), outline=(35, 45, 65), width=2)
        cx = (x1 + x2) // 2
        # Shoulders / suit
        draw.chord([x1 + 14, y1 + 115, x2 - 14, y2 + 30], 180, 360, fill=(42, 48, 60))
        # Neck & head
        draw.rectangle([cx - 12, y1 + 98, cx + 12, y1 + 126], fill=(196, 152, 124))
        draw.ellipse([cx - 26, y1 + 42, cx + 26, y1 + 106], fill=(208, 164, 134))
        # Hair
        draw.chord([cx - 27, y1 + 36, cx + 27, y1 + 78], 180, 360, fill=(38, 30, 26))

    def _build_marks_card(
        reg_no: str,
        include_photo: bool = True,
        qr_payload: str | None = None,
        barcode_payload: str | None = None,
    ) -> bytes:
        base = _make_sample_document_png(
            institution="VISVESVARAYA TECHNOLOGICAL UNIVERSITY",
            title="DEGREE SEMESTER MARKS CARD",
            student_name="SANJAY KULKARNI",
            reg_no=reg_no,
            extra_line="Result: First Class with Distinction",
        )
        img = Image.open(io.BytesIO(base)).convert("RGB")
        if include_photo:
            _draw_portrait_photo(img, (855, 255, 1015, 445))
        if qr_payload:
            qr_bc = zxingcpp.create_barcode(qr_payload, zxingcpp.BarcodeFormat.QRCode)
            qr_img = Image.fromarray(zxingcpp.write_barcode_to_image(qr_bc, scale=3)).convert("RGB")
            img.paste(qr_img, (110, 990))
        if barcode_payload:
            bar_bc = zxingcpp.create_barcode(barcode_payload, zxingcpp.BarcodeFormat.Code128)
            bar_arr = zxingcpp.write_barcode_to_image(bar_bc, scale=2)
            bar_img = Image.fromarray(bar_arr).convert("RGB").resize((290, 72))
            img.paste(bar_img, (380, 1040))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    # Verify category-based expected_code_type configuration API
    dt_map = {dt["key"]: dt for dt in client.get("/api/system/document-types").json()}
    assert dt_map["college_identity_card"]["expected_code_type"] == "barcode"
    for qr_cat in ("10th_marks_card", "puc_marks_card", "degree_semester_marks_card", "course_completion_certificate"):
        assert dt_map[qr_cat]["expected_code_type"] == "qr"

    # Case 1: Genuine marks card (degree) with photograph + QR code -> 'QR Code Matched' & 'Barcode Not Detected'
    ref_qr_bytes = _build_marks_card("2025VTU1001", include_photo=True, qr_payload="REG:2025VTU1001|STATUS:GENUINE")
    ref1 = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "degree_semester_marks_card",
            "institution_name": "Visvesvaraya Technological University",
            "document_version": "2025-QR",
            "is_system_reference": "true",
        },
        files={"file": ("vtu_qr_ref.png", ref_qr_bytes, "image/png")},
    )
    assert ref1.status_code == 201, ref1.text

    c1_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref1.json()["id"])},
        files={"file": ("vtu_qr_exact.png", ref_qr_bytes, "image/png")},
    )
    assert c1_res.status_code == 201, c1_res.text
    c1_data = c1_res.json()
    assert c1_data["status_label"] == "Correct – No Mismatches Detected"
    assert c1_data["visual_analysis"]["photo_detected"] is True
    c1_checks = {c["check"]: c for c in c1_data["reference_comparison"]["user_report"]["verification_checks"]}
    assert c1_checks["Photograph Placement"]["status"] == "Photograph Placement Matched"
    assert c1_checks["QR Code"]["status"] == "QR Code Matched"
    assert c1_checks["Barcode"]["status"] == "Barcode Not Detected"

    # Academic document with a mismatched QR code -> 'QR Code Mismatch – Manual Review Required' and 'Barcode Not Detected'
    bad_qr_bytes = _build_marks_card("2025VTU1001", include_photo=True, qr_payload="REG:9999OTHER|STATUS:FAKE")
    bad_qr_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref1.json()["id"])},
        files={"file": ("vtu_qr_bad.png", bad_qr_bytes, "image/png")},
    )
    assert bad_qr_res.status_code == 201, bad_qr_res.text
    bad_qr_data = bad_qr_res.json()
    assert bad_qr_data["status"] == "suspicious"
    bad_qr_checks = {c["check"]: c for c in bad_qr_data["reference_comparison"]["user_report"]["verification_checks"]}
    assert bad_qr_checks["QR Code"]["status"] == "QR Code Mismatch – Manual Review Required"
    assert bad_qr_checks["Barcode"]["status"] == "Barcode Not Detected"
    assert not any("barcode" in inc.get("category", "") for inc in bad_qr_data["inconsistencies"])

    # Academic document with NO photograph AND missing QR -> 'Photograph Not Detected', 'QR Code Not Detected', 'Barcode Not Detected'
    for cat_key, board_val, title_txt, inst_txt in (
        ("10th_marks_card", "karnataka_state_board", "SSLC MARKS CARD", "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD"),
        ("10th_marks_card", "cbse", "CBSE 10TH MARKS CARD", "CENTRAL BOARD OF SECONDARY EDUCATION"),
        ("puc_marks_card", None, "PUC MARKS CARD", "DEPARTMENT OF PRE UNIVERSITY EDUCATION KARNATAKA"),
        ("course_completion_certificate", None, "COURSE COMPLETION CERTIFICATE", "NATIONAL INSTITUTE OF TECHNOLOGY"),
    ):
        plain_doc = _make_sample_document_png(
            institution=inst_txt,
            title=title_txt,
            student_name="MEERA NAIR",
            reg_no="2025REG5511",
        )
        form = {"document_type": cat_key}
        if board_val:
            form["board"] = board_val
        r_cat = client.post(
            "/api/verifications",
            headers=user_headers,
            data=form,
            files={"file": (f"{cat_key}_{board_val or 'std'}.png", plain_doc, "image/png")},
        )
        assert r_cat.status_code == 201, r_cat.text
        d_cat = r_cat.json()
        ur_cat = d_cat["reference_comparison"]["user_report"]
        checks_cat = {c["check"]: c for c in ur_cat["verification_checks"]}
        if cat_key == "course_completion_certificate" or board_val == "cbse":
            assert "Photograph Placement" not in checks_cat
            assert ur_cat["photograph_placement"]["applicable"] is False
        else:
            assert checks_cat["Photograph Placement"]["status"] == "Photograph Not Detected"
        assert checks_cat["QR Code"]["status"] == "QR Code Not Detected"
        assert checks_cat["Barcode"]["status"] == "Barcode Not Detected"
        assert not any("barcode" in inc.get("category", "") for inc in d_cat["inconsistencies"])

    # College Identity Card: hides QR Code completely, detects & verifies Barcodes
    def _build_college_id(reg_no: str, barcode_payload: str | None = None, corrupt_barcode: bool = False) -> bytes:
        base = _make_sample_document_png(
            institution="BMS COLLEGE OF ENGINEERING",
            title="COLLEGE IDENTITY CARD",
            student_name="ROHIT SHARMA",
            reg_no=reg_no,
            extra_line="Course: B.E. Computer Science",
        )
        img = Image.open(io.BytesIO(base)).convert("RGB")
        _draw_portrait_photo(img, (855, 255, 1015, 445))
        if barcode_payload:
            bar_bc = zxingcpp.create_barcode(barcode_payload, zxingcpp.BarcodeFormat.Code128)
            bar_arr = zxingcpp.write_barcode_to_image(bar_bc, scale=2)
            bar_img = Image.fromarray(bar_arr).convert("RGB").resize((300, 74))
            if corrupt_barcode:
                # Obscure full bar height across middle segment so bars remain visible on sides but cannot decode
                draw_bc = ImageDraw.Draw(bar_img)
                draw_bc.rectangle([90, 0, 210, 74], fill=(40, 40, 40))
            img.paste(bar_img, (380, 1040))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    id_ref_bytes = _build_college_id("2025ID3003", barcode_payload="2025ID3003")
    id_ref = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "college_identity_card",
            "institution_name": "BMS College of Engineering",
            "document_version": "2025-ID",
            "is_system_reference": "true",
        },
        files={"file": ("id_ref.png", id_ref_bytes, "image/png")},
    )
    assert id_ref.status_code == 201, id_ref.text

    # 1) College ID Card with matching barcode (JPEG copy) -> no QR row, 'Barcode Matched'
    im_id = Image.open(io.BytesIO(id_ref_bytes)).convert("RGB")
    id_jpg = io.BytesIO()
    im_id.save(id_jpg, format="JPEG", quality=92)
    id_ok = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": str(id_ref.json()["id"])},
        files={"file": ("id_ok.jpg", id_jpg.getvalue(), "image/jpeg")},
    )
    assert id_ok.status_code == 201, id_ok.text
    id_ok_data = id_ok.json()
    assert id_ok_data["visual_analysis"]["photo_detected"] is True
    assert id_ok_data["qr_results"]["barcode_count"] >= 1
    assert id_ok_data["qr_results"]["qr_count"] == 0
    id_ok_ur = id_ok_data["reference_comparison"]["user_report"]
    id_ok_checks = {c["check"]: c for c in id_ok_ur["verification_checks"]}
    assert "QR Code" not in id_ok_checks
    assert id_ok_ur["qr_verification"]["show_qr_section"] is False
    assert id_ok_checks["Barcode"]["status"] == "Barcode content matches printed student ID."
    assert id_ok_checks["Photograph Placement"]["status"] == "Photograph Placement Matched"
    assert "QR Code Not" not in str(id_ok_ur)

    # 2) College ID Card with altered barcode -> no QR row, 'Barcode content does not match printed student ID.'
    id_bad_bytes = _build_college_id("2025ID3003", barcode_payload="FAKE99998888")
    id_bad = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": str(id_ref.json()["id"])},
        files={"file": ("id_bad.png", id_bad_bytes, "image/png")},
    )
    assert id_bad.status_code == 201, id_bad.text
    id_bad_data = id_bad.json()
    assert id_bad_data["status"] == "suspicious"
    id_bad_checks = {c["check"]: c for c in id_bad_data["reference_comparison"]["user_report"]["verification_checks"]}
    assert "QR Code" not in id_bad_checks
    assert id_bad_checks["Barcode"]["status"] == "Barcode content does not match printed student ID."

    # 3) College ID Card missing barcode -> no QR row, 'Barcode not detected.'
    id_missing_bytes = _build_college_id("2025ID3003", barcode_payload=None)
    id_missing = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": str(id_ref.json()["id"])},
        files={"file": ("id_missing.png", id_missing_bytes, "image/png")},
    )
    assert id_missing.status_code == 201, id_missing.text
    id_missing_checks = {c["check"]: c for c in id_missing.json()["reference_comparison"]["user_report"]["verification_checks"]}
    assert "QR Code" not in id_missing_checks
    assert id_missing_checks["Barcode"]["status"] == "Barcode not detected."

    # 4) College ID Card with unreadable barcode -> 'Barcode detected but could not be decoded.' or 'Barcode not detected.'
    id_unr_bytes = _build_college_id("2025ID3003", barcode_payload="2025ID3003", corrupt_barcode=True)
    id_unr = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": str(id_ref.json()["id"])},
        files={"file": ("id_unr.png", id_unr_bytes, "image/png")},
    )
    assert id_unr.status_code == 201, id_unr.text
    id_unr_checks = {c["check"]: c for c in id_unr.json()["reference_comparison"]["user_report"]["verification_checks"]}
    assert "QR Code" not in id_unr_checks
    assert id_unr_checks["Barcode"]["status"] in {"Barcode detected but could not be decoded.", "Barcode not detected."}


def test_photograph_placement_ignores_student_identity_and_content(client: TestClient):
    """
    Two genuine documents with completely different student photos at the same normalized
    bounding-box placement must match ('Photograph Placement Matched' + Consistent).
    """
    admin_token = _register_user(client, "admin_photo@example.com", is_admin=True)
    user_token = _register_user(client, "user_photo@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    def _card_with_student_photo(
        student_name: str,
        reg_no: str,
        photo_rect: tuple[int, int, int, int],
        bg_color: tuple[int, int, int],
        shirt_color: tuple[int, int, int],
        skin_color: tuple[int, int, int],
        face_shift_x: int = 0,
    ) -> bytes:
        base = _make_sample_document_png(
            institution="VISVESVARAYA TECHNOLOGICAL UNIVERSITY",
            title="DEGREE SEMESTER MARKS CARD",
            student_name=student_name,
            reg_no=reg_no,
            extra_line="Result: First Class",
        )
        img = Image.open(io.BytesIO(base)).convert("RGB")
        x1, y1, x2, y2 = photo_rect
        d = ImageDraw.Draw(img)
        d.rectangle([x1, y1, x2, y2], fill=bg_color, outline=(30, 40, 55), width=2)
        cx = (x1 + x2) // 2 + face_shift_x
        d.chord([x1 + 12, int(y1 + (y2 - y1) * 0.60), x2 - 12, y2 + 25], 180, 360, fill=shirt_color)
        d.ellipse([cx - 24, int(y1 + (y2 - y1) * 0.22), cx + 24, int(y1 + (y2 - y1) * 0.56)], fill=skin_color)
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    # Genuine reference with Student A's photo (blue backdrop, dark blazer)
    ref_bytes = _card_with_student_photo(
        student_name="ADITYA RAO",
        reg_no="2025VTU1111",
        photo_rect=(855, 255, 1015, 445),
        bg_color=(85, 125, 175),
        shirt_color=(32, 36, 48),
        skin_color=(212, 168, 138),
        face_shift_x=0,
    )
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "degree_semester_marks_card",
            "institution_name": "Visvesvaraya Technological University",
            "document_version": "2025-PHOTO",
            "is_system_reference": "true",
        },
        files={"file": ("vtu_photo_ref.png", ref_bytes, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text
    ref_id = ref_res.json()["id"]

    # Genuine test document for Student B: completely different colors/face/shirt + resized JPEG scan, SAME placement
    student_b_png = _card_with_student_photo(
        student_name="PRIYA SHARMA",
        reg_no="2025VTU8899",
        photo_rect=(860, 260, 1012, 442),
        bg_color=(205, 185, 135),
        shirt_color=(165, 45, 55),
        skin_color=(168, 118, 92),
        face_shift_x=10,
    )
    im_b = Image.open(io.BytesIO(student_b_png)).convert("RGB").resize((880, 1120))
    buf_b = io.BytesIO()
    im_b.save(buf_b, format="JPEG", quality=88)

    ok_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id)},
        files={"file": ("student_b_same_placement.jpg", buf_b.getvalue(), "image/jpeg")},
    )
    assert ok_res.status_code == 201, ok_res.text
    ok_data = ok_res.json()
    assert ok_data["status"] == "consistent", f"Different student photo triggered non-consistent: {ok_data['inconsistencies']}"
    ok_ur = ok_data["reference_comparison"]["user_report"]
    assert ok_ur["photograph_placement"]["applicable"] is True
    assert ok_ur["photograph_placement"]["status"] == "Photograph Placement Matched"
    ok_checks = {c["check"]: c for c in ok_ur["verification_checks"]}
    assert ok_checks["Photograph Placement"]["status"] == "Photograph Placement Matched"

    # Moved photograph placement -> 'Photograph Placement Mismatch'
    moved_bytes = _card_with_student_photo(
        student_name="PRIYA SHARMA",
        reg_no="2025VTU8899",
        photo_rect=(90, 620, 245, 800),
        bg_color=(205, 185, 135),
        shirt_color=(165, 45, 55),
        skin_color=(168, 118, 92),
    )
    mv_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_id)},
        files={"file": ("moved_photo.png", moved_bytes, "image/png")},
    )
    assert mv_res.status_code == 201, mv_res.text
    mv_ur = mv_res.json()["reference_comparison"]["user_report"]
    assert mv_ur["photograph_placement"]["status"] == "Photograph Placement Mismatch"

    # Reference without indexed photograph coordinates -> 'Manual Review Required'
    no_photo_ref_bytes = _make_sample_document_png(
        institution="VISVESVARAYA TECHNOLOGICAL UNIVERSITY",
        title="DEGREE SEMESTER MARKS CARD",
    )
    ref_np = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "degree_semester_marks_card",
            "institution_name": "Visvesvaraya Technological University",
            "document_version": "2025-NOPHOTO-REF",
            "is_system_reference": "true",
        },
        files={"file": ("no_photo_ref.png", no_photo_ref_bytes, "image/png")},
    )
    assert ref_np.status_code == 201
    lim_res = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "degree_semester_marks_card", "reference_id": str(ref_np.json()["id"])},
        files={"file": ("student_b.png", student_b_png, "image/png")},
    )
    assert lim_res.status_code == 201
    assert lim_res.json()["reference_comparison"]["user_report"]["photograph_placement"]["status"] == "Manual Review Required"


def test_qr_retained_while_printed_details_modified_detection(client: TestClient):
    """
    Verify QR+OCR cross-verification and student-specific checks detect name/photo/marks tampering
    even when the original genuine QR code is left unchanged.
    """
    import zxingcpp

    admin_token = _register_user(client, "admin_cross@example.com", is_admin=True)
    user_token = _register_user(client, "user_cross@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    rahul_qr_payload = "123456 - RAHUL KUMAR - SURESH KUMAR - 540 - DISTINCTION - MARCH 2024"

    def _build_sslc_card(
        student_name: str,
        reg_no: str,
        math_mark: int,
        total_mark: int,
        qr_payload: str | None = rahul_qr_payload,
        photo_variant: str = "rahul",
    ) -> bytes:
        img = Image.new("RGB", (1100, 1400), (250, 251, 253))
        draw = ImageDraw.Draw(img)
        title_font = _load_font(28)
        body_font = _load_font(24)

        draw.rectangle([40, 40, 1060, 200], outline=(20, 40, 80), width=4)
        draw.text((80, 72), "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD", fill=(15, 30, 65), font=title_font)
        draw.text((80, 130), "SSLC MARKS CARD", fill=(30, 50, 90), font=body_font)

        draw.text((80, 260), f"Candidate Name: {student_name}", fill=(20, 20, 20), font=body_font)
        draw.text((80, 320), f"Register No: {reg_no}", fill=(20, 20, 20), font=body_font)
        draw.text((80, 380), "Date of Birth: 14-06-2008", fill=(20, 20, 20), font=body_font)
        draw.text((80, 440), "Examination Session: March 2024", fill=(20, 20, 20), font=body_font)

        # Subject marks table
        draw.text((80, 540), f"Mathematics: {math_mark}", fill=(20, 20, 20), font=body_font)
        draw.text((80, 600), "Science: 90", fill=(20, 20, 20), font=body_font)
        draw.text((80, 660), "English: 92", fill=(20, 20, 20), font=body_font)
        draw.text((80, 740), f"Grand Total: {total_mark} / 625", fill=(20, 20, 20), font=body_font)

        # Portrait photograph box (distinct structured intensity patterns between rahul vs intruder)
        x1, y1, x2, y2 = (845, 250, 1015, 445)
        if photo_variant == "rahul":
            draw.rectangle([x1, y1, x2, y2], fill=(60, 90, 140), outline=(30, 40, 55), width=2)
            draw.rectangle([x1 + 20, y1 + 120, x2 - 20, y2 - 6], fill=(22, 26, 36))
            draw.ellipse([x1 + 52, y1 + 36, x2 - 52, y1 + 112], fill=(215, 175, 145))
        else:
            # Swapped photograph: inverted bright background + dark upper band + diagonal sash contrast
            draw.rectangle([x1, y1, x2, y2], fill=(215, 200, 165), outline=(30, 40, 55), width=2)
            draw.rectangle([x1 + 6, y1 + 6, x2 - 6, y1 + 85], fill=(35, 30, 28))
            draw.polygon([(x1 + 20, y2 - 10), (x2 - 15, y1 + 90), (x2 - 15, y2 - 10)], fill=(180, 50, 60))

        draw.ellipse([780, 1020, 940, 1180], outline=(30, 70, 190), width=5)
        draw.text((825, 1085), "SEAL", fill=(30, 70, 190), font=body_font)

        if qr_payload:
            qr_bc = zxingcpp.create_barcode(qr_payload, zxingcpp.BarcodeFormat.QRCode)
            qr_img = Image.fromarray(zxingcpp.write_barcode_to_image(qr_bc, scale=3)).convert("RGB")
            img.paste(qr_img, (100, 960))

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    # Upload Rahul Kumar's original genuine SSLC marks card as student reference
    rahul_orig = _build_sslc_card("RAHUL KUMAR", "123456", 88, 540, qr_payload=rahul_qr_payload, photo_variant="rahul")
    ref_res = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "10th_marks_card",
            "board": "karnataka_state_board",
            "institution_name": "KSEAB",
            "document_version": "2024-SSLC",
            "is_system_reference": "true",
        },
        files={"file": ("rahul_original.png", rahul_orig, "image/png")},
    )
    assert ref_res.status_code == 201, ref_res.text
    ref_id = str(ref_res.json()["id"])

    # 1. Original genuine marks card -> Correct – No Mismatches Detected
    t1 = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": ref_id},
        files={"file": ("1_genuine.png", rahul_orig, "image/png")},
    )
    assert t1.status_code == 201
    d1 = t1.json()
    assert d1["status"] == "consistent"
    assert d1["status_label"] == "Correct – No Mismatches Detected"
    assert d1["inconsistencies"] == []

    # 2. ONLY student name changed (Rahul Kumar -> Arjun Kumar), original QR kept -> Suspicious
    name_changed = _build_sslc_card("ARJUN KUMAR", "123456", 88, 540, qr_payload=rahul_qr_payload, photo_variant="rahul")
    t2 = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": ref_id},
        files={"file": ("2_name_changed.png", name_changed, "image/png")},
    )
    assert t2.status_code == 201
    d2 = t2.json()
    assert d2["status"] == "suspicious", d2["inconsistencies"]
    assert any("Student Name Mismatch" in inc["difference"] for inc in d2["inconsistencies"])

    # 3. ONLY photograph changed (swapped photo), original QR & Rahul's text kept -> Suspicious
    photo_changed = _build_sslc_card("RAHUL KUMAR", "123456", 88, 540, qr_payload=rahul_qr_payload, photo_variant="intruder")
    t3 = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": ref_id},
        files={"file": ("3_photo_changed.png", photo_changed, "image/png")},
    )
    assert t3.status_code == 201
    d3 = t3.json()
    assert d3["status"] == "suspicious", d3["inconsistencies"]
    assert any(inc["category"] == "photo_appearance_mismatch" for inc in d3["inconsistencies"])

    # 4. ONLY marks changed (total 540 -> 595, math 88 -> 99), original QR kept -> Suspicious
    marks_changed = _build_sslc_card("RAHUL KUMAR", "123456", 99, 595, qr_payload=rahul_qr_payload, photo_variant="rahul")
    t4 = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": ref_id},
        files={"file": ("4_marks_changed.png", marks_changed, "image/png")},
    )
    assert t4.status_code == 201
    d4 = t4.json()
    assert d4["status"] == "suspicious", d4["inconsistencies"]
    assert any("Marks Mismatch" in inc["difference"] for inc in d4["inconsistencies"])

    # 5. Multiple printed details changed (Arjun Kumar + swapped photo + marks 595) while original QR kept
    multi_changed = _build_sslc_card("ARJUN KUMAR", "123456", 99, 595, qr_payload=rahul_qr_payload, photo_variant="intruder")
    t5 = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": ref_id},
        files={"file": ("5_multi_changed.png", multi_changed, "image/png")},
    )
    assert t5.status_code == 201
    d5 = t5.json()
    assert d5["status"] == "suspicious"
    diffs5 = " | ".join(inc["difference"] for inc in d5["inconsistencies"])
    assert "Student Name Mismatch" in diffs5
    assert "Marks Mismatch" in diffs5
    assert any(inc["category"] == "photo_appearance_mismatch" for inc in d5["inconsistencies"])

    # Encrypted/encoded QR without readable student fields -> honest 'Could Not Verify' (never fake mismatch)
    enc_card = _build_sslc_card(
        "MEERA NAIR",
        "654321",
        91,
        560,
        qr_payload="U2FsdGVkX1+vupppZksvRf5pq5g5XjFRlipRkwB0K1Y96Q==",
        photo_variant="intruder",
    )
    t_enc = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "10th_marks_card", "board": "karnataka_state_board", "reference_id": ref_id},
        files={"file": ("encrypted_qr.png", enc_card, "image/png")},
    )
    assert t_enc.status_code == 201
    ur_enc = t_enc.json()["reference_comparison"]["user_report"]
    assert ur_enc["qr_verification"]["qr_check_status"] == "Could Not Verify"
    assert "Encrypted or Encoded Content" in ur_enc["qr_verification"]["qr_content_types"]


def test_college_id_barcode_five_student_scenarios(client: TestClient):
    """Test cases A-E for College Identity Card barcode verification:
    A: Genuine Student A ID card with barcode A (reference student)
    B: Genuine Student B ID card with barcode B (different ID and different barcode symbology)
    C: Genuine Student C ID card with barcode C (permitted prefix/separator format)
    D: Student B ID card with Student A's barcode copied onto it
    E: Student B ID card with modified printed ID number (CSE009) and original barcode (CSE002)
    """
    import zxingcpp

    admin_token = _register_user(client, "admin_bc5@example.com", is_admin=True)
    user_token = _register_user(client, "user_bc5@example.com")
    admin_headers = {"Authorization": f"Bearer {admin_token}"}
    user_headers = {"Authorization": f"Bearer {user_token}"}

    def _font(size: int):
        for path in ("C:\\Windows\\Fonts\\arial.ttf", "arial.ttf", "DejaVuSans.ttf"):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
        return ImageFont.load_default()

    def _make_student_id_card(
        student_name: str,
        printed_id: str,
        barcode_payload: str,
        barcode_fmt=zxingcpp.BarcodeFormat.Code128,
        photo_tone: tuple[int, int, int] = (75, 110, 155),
    ) -> bytes:
        img = Image.new("RGB", (900, 560), (248, 250, 252))
        d = ImageDraw.Draw(img)

        # Fixed institutional border, header banner, logo, seal
        d.rectangle([14, 14, 886, 546], outline=(15, 38, 72), width=5)
        d.rectangle([20, 20, 880, 125], fill=(15, 38, 72))
        # Fixed logo emblem
        d.ellipse([42, 34, 112, 104], fill=(224, 236, 252), outline=(255, 255, 255), width=3)
        d.text((62, 58), "PC", fill=(15, 38, 72), font=_font(24))
        d.text((135, 42), "PROOFCHECK INSTITUTE OF TECHNOLOGY", fill=(255, 255, 255), font=_font(26))
        d.text((135, 80), "STUDENT IDENTITY CARD", fill=(195, 215, 245), font=_font(18))

        # Fixed student photograph slot on left
        d.rectangle([50, 155, 240, 395], fill=(235, 240, 246), outline=(40, 60, 90), width=3)
        d.ellipse([105, 185, 185, 265], fill=photo_tone)
        d.rectangle([80, 275, 210, 385], fill=photo_tone)

        # Printed student details
        d.text((275, 175), f"Name: {student_name}", fill=(20, 28, 38), font=_font(28))
        d.text((275, 235), f"Student ID: {printed_id}", fill=(20, 28, 38), font=_font(28))
        d.text((275, 295), "Department: Computer Science", fill=(45, 55, 70), font=_font(22))
        d.text((275, 340), "Valid Thru: May 2028", fill=(45, 55, 70), font=_font(22))

        # Fixed official seal on right
        d.ellipse([735, 165, 845, 275], outline=(15, 38, 72), width=3)
        d.text((755, 210), "SEAL", fill=(15, 38, 72), font=_font(20))

        # Barcode at bottom
        bc_obj = zxingcpp.create_barcode(barcode_payload, barcode_fmt)
        bc_arr = zxingcpp.write_barcode_to_image(bc_obj, scale=2)
        bc_pil = Image.fromarray(bc_arr).convert("RGB").resize((460, 90), Image.Resampling.NEAREST)
        img.paste(bc_pil, (275, 420))

        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    # Create genuine reference ID card for Student A (CSE001, Code128)
    card_a_bytes = _make_student_id_card(
        student_name="Asha Nair",
        printed_id="CSE001",
        barcode_payload="CSE001",
        barcode_fmt=zxingcpp.BarcodeFormat.Code128,
        photo_tone=(75, 110, 155),
    )
    ref_resp = client.post(
        "/api/references",
        headers=admin_headers,
        data={
            "document_type": "college_identity_card",
            "institution_name": "ProofCheck Institute of Technology",
            "document_version": "2026-ID",
            "is_system_reference": "true",
        },
        files={"file": ("ref_student_a.png", card_a_bytes, "image/png")},
    )
    assert ref_resp.status_code == 201, ref_resp.text
    ref_id = str(ref_resp.json()["id"])

    # Case A: Genuine Student A ID card with barcode A (re-encoded JPEG) -> matches printed ID
    im_a = Image.open(io.BytesIO(card_a_bytes)).convert("RGB")
    buf_a_jpg = io.BytesIO()
    im_a.save(buf_a_jpg, format="JPEG", quality=93)
    res_a = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": ref_id},
        files={"file": ("student_a.jpg", buf_a_jpg.getvalue(), "image/jpeg")},
    )
    assert res_a.status_code == 201, res_a.text
    data_a = res_a.json()
    ur_a = data_a["reference_comparison"]["user_report"]
    checks_a = {c["check"]: c for c in ur_a["verification_checks"]}
    assert "QR Code" not in checks_a
    assert checks_a["Barcode"]["status"] == "Barcode content matches printed student ID."
    assert data_a["status"] != "suspicious"

    # Case B: Genuine Student B ID card with barcode B (CSE002, Code39 symbology differs from ref Code128)
    card_b_bytes = _make_student_id_card(
        student_name="Rohan Verma",
        printed_id="CSE002",
        barcode_payload="CSE002",
        barcode_fmt=zxingcpp.BarcodeFormat.Code39,
        photo_tone=(130, 85, 70),
    )
    res_b = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": ref_id},
        files={"file": ("student_b.png", card_b_bytes, "image/png")},
    )
    assert res_b.status_code == 201, res_b.text
    data_b = res_b.json()
    ur_b = data_b["reference_comparison"]["user_report"]
    checks_b = {c["check"]: c for c in ur_b["verification_checks"]}
    assert checks_b["Barcode"]["status"] == "Barcode content matches printed student ID."
    assert ur_b["qr_verification"]["barcode_format_status"] == "Barcode format identified, but no institution-specific format rule is available."
    assert "Barcode Format differs from the reference" not in str(ur_b)
    assert "differs from the reference barcode format" not in str(ur_b)
    assert data_b["status"] != "suspicious"

    # Case C: Genuine Student C ID card with barcode C using permitted prefix/separator (STU-CSE-003 vs printed CSE003)
    card_c_bytes = _make_student_id_card(
        student_name="Meera Kulkarni",
        printed_id="CSE003",
        barcode_payload="STU-CSE-003",
        barcode_fmt=zxingcpp.BarcodeFormat.Code128,
        photo_tone=(70, 130, 95),
    )
    res_c = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": ref_id},
        files={"file": ("student_c.png", card_c_bytes, "image/png")},
    )
    assert res_c.status_code == 201, res_c.text
    data_c = res_c.json()
    ur_c = data_c["reference_comparison"]["user_report"]
    checks_c = {c["check"]: c for c in ur_c["verification_checks"]}
    assert checks_c["Barcode"]["status"] == "Barcode content matches printed student ID."
    assert data_c["status"] != "suspicious"

    # Case D: Student B ID card (printed CSE002) with Student A's barcode (CSE001) copied onto it
    card_d_bytes = _make_student_id_card(
        student_name="Rohan Verma",
        printed_id="CSE002",
        barcode_payload="CSE001",
        barcode_fmt=zxingcpp.BarcodeFormat.Code128,
        photo_tone=(130, 85, 70),
    )
    res_d = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": ref_id},
        files={"file": ("student_d_copied_barcode.png", card_d_bytes, "image/png")},
    )
    assert res_d.status_code == 201, res_d.text
    data_d = res_d.json()
    ur_d = data_d["reference_comparison"]["user_report"]
    checks_d = {c["check"]: c for c in ur_d["verification_checks"]}
    assert checks_d["Barcode"]["status"] == "Barcode content does not match printed student ID."
    assert data_d["status"] == "suspicious"

    # Case E: Student B ID card with modified printed ID number (CSE009) and original barcode (CSE002)
    card_e_bytes = _make_student_id_card(
        student_name="Rohan Verma",
        printed_id="CSE009",
        barcode_payload="CSE002",
        barcode_fmt=zxingcpp.BarcodeFormat.Code39,
        photo_tone=(130, 85, 70),
    )
    res_e = client.post(
        "/api/verifications",
        headers=user_headers,
        data={"document_type": "college_identity_card", "reference_id": ref_id},
        files={"file": ("student_e_modified_id.png", card_e_bytes, "image/png")},
    )
    assert res_e.status_code == 201, res_e.text
    data_e = res_e.json()
    ur_e = data_e["reference_comparison"]["user_report"]
    checks_e = {c["check"]: c for c in ur_e["verification_checks"]}
    assert checks_e["Barcode"]["status"] == "Barcode content does not match printed student ID."
    assert data_e["status"] == "suspicious"

    print(
        "BARCODE_A_TO_E_RESULTS:",
        {
            "A": {"overall": ur_a["overall_result"], "barcode": checks_a["Barcode"]["status"], "decoded": ur_a["qr_verification"].get("barcode_decoded_values")},
            "B": {"overall": ur_b["overall_result"], "barcode": checks_b["Barcode"]["status"], "format_status": ur_b["qr_verification"].get("barcode_format_status"), "decoded": ur_b["qr_verification"].get("barcode_decoded_values")},
            "C": {"overall": ur_c["overall_result"], "barcode": checks_c["Barcode"]["status"], "decoded": ur_c["qr_verification"].get("barcode_decoded_values")},
            "D": {"overall": ur_d["overall_result"], "barcode": checks_d["Barcode"]["status"], "detail": checks_d["Barcode"].get("detail"), "decoded": ur_d["qr_verification"].get("barcode_decoded_values")},
            "E": {"overall": ur_e["overall_result"], "barcode": checks_e["Barcode"]["status"], "detail": checks_e["Barcode"].get("detail"), "decoded": ur_e["qr_verification"].get("barcode_decoded_values")},
        },
    )












