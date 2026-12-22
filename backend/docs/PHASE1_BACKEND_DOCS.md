# ProofCheck — Phase 1 Backend & Database Documentation

## 1. Free & Open-Source Technology Stack
- **Web Framework:** FastAPI (Python 3.14) + Uvicorn
- **Database & ORM:** SQLite + SQLAlchemy 2.x
- **OCR:** Tesseract OCR (`pytesseract`)
- **Image & PDF Processing:** OpenCV (`opencv-python-headless`), Pillow, PyMuPDF (`pymupdf`)
- **QR / Barcode Decoding:** `zxing-cpp` + OpenCV `QRCodeDetector`
- **Auth & Security:** `bcrypt`, `PyJWT`

---

## 2. Backend Folder Structure

```text
backend/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── constants.py
│   ├── database.py
│   ├── main.py
│   ├── models/
│   │   ├── __init__.py
│   │   └── entities.py
│   ├── routers/
│   │   ├── __init__.py
│   │   ├── auth.py
│   │   ├── categories.py
│   │   ├── references.py
│   │   ├── system.py
│   │   ├── test_documents.py
│   │   └── verifications.py
│   ├── schemas/
│   │   ├── __init__.py
│   │   └── dto.py
│   └── services/
│       ├── __init__.py
│       ├── fabricated_tests.py
│       ├── field_extractor.py
│       ├── image_pipeline.py
│       ├── reference_comparator.py
│       ├── reference_library.py
│       └── security.py
├── docs/
│   └── PHASE1_BACKEND_DOCS.md
├── fabricated_test_documents/          # Controlled fabricated test cases (isolated from references)
├── reference_library/                  # Organized 6-category reference library + template fallbacks
│   ├── 10th_marks_card/
│   │   ├── cbse/
│   │   └── karnataka_state_board/
│   ├── college_identity_card/
│   ├── course_completion_certificate/
│   ├── degree_semester_marks_card/
│   └── puc_marks_card/
├── scripts/
│   ├── init_db.py                      # Idempotent DB initialization & seeding script
│   └── manage_admin.py                 # Grant/revoke admin permissions
├── storage/
│   ├── artifacts/                      # Rendered preview & annotated overlay PNGs
│   ├── references/                     # Secure UUID-named reference uploads
│   └── uploads/                        # Secure UUID-named user uploads
├── tests/
│   └── test_api.py
├── proofcheck.db
└── requirements.txt
```

---

## 3. Relational Database Schema

1. **`users`**: `id` (PK), `full_name`, `email` (UNIQUE), `password_hash`, `is_admin`, `created_at`
2. **`document_categories`**: `id` (PK), `category_code` (UNIQUE), `document_type`, `board`, `name`, `description`, `expected_fields_json`, `created_at`
   - Seeded with the 6 categories: `karnataka_sslc`, `cbse_10th`, `puc_marks_card`, `degree_semester_marks_card`, `course_completion_certificate`, `college_identity_card`.
3. **`reference_documents`**: `id` (PK), `document_code` (UNIQUE), `category_id` (FK -> `document_categories.id`), `owner_id` (FK -> `users.id`, nullable for system references), `is_system_reference`, `source_origin`, `document_type`, `board`, `institution_name`, `document_version`, `reference_file_path`, `reference_source`, `reference_type`, `verification_status`, `original_filename`, `stored_filename`, `preview_image_filename`, `mime_type`, `file_size`, `sha256_hash`, `extracted_text`, `extracted_fields_json`, `qr_payloads_json`, `layout_metrics_json`, `ocr_engine_status`, `created_at`
4. **`fabricated_test_documents`** *(strictly isolated from `reference_documents`)*: `id` (PK), `test_code` (UNIQUE), `category_id` (FK -> `document_categories.id`), `document_type`, `board`, `board_or_institution`, `tamper_type`, `title`, `description`, `file_path`, `mime_type`, `file_size`, `sha256_hash`, `expected_outcome`, `is_controlled_test`, `created_at`
5. **`uploaded_documents`**: `id` (PK), `user_id` (FK -> `users.id`), `category_id` (FK -> `document_categories.id`), `document_type`, `board`, `original_filename`, `stored_filename`, `file_path`, `preview_image_filename`, `annotated_image_filename`, `mime_type`, `file_size`, `sha256_hash`, `upload_status`, `created_at`
6. **`extracted_document_info`**: `id` (PK), `uploaded_document_id` (FK -> `uploaded_documents.id`, UNIQUE), `ocr_engine_status`, `ocr_version`, `ocr_confidence`, `word_count`, `raw_ocr_text`, `embedded_pdf_text`, `text_layer_mismatch`, `structured_fields_json`, `qr_barcodes_json`, `visual_features_json`, `layout_metrics_json`, `created_at`
7. **`verification_results`**: `id` (PK), `uploaded_document_id` (FK -> `uploaded_documents.id`, UNIQUE), `reference_document_id` (FK -> `reference_documents.id`), `status`, `status_label`, `reference_comparison_json`, `inconsistencies_json`, `suspicious_regions_json`, `explanation`, `external_registry_status`, `created_at`
8. **`verification_history`**: `id` (PK), `user_id` (FK -> `users.id`), `uploaded_document_id` (FK -> `uploaded_documents.id`), `verification_result_id` (FK -> `verification_results.id`), `legacy_record_id` (FK -> `verification_records.id`), `category_code`, `original_filename`, `status`, `status_label`, `summary`, `created_at`
9. **`verification_records`**: Summary/report table kept synchronized for direct report queries and artifact retrieval.

---

## 4. API Endpoints (Interactive Docs at `/docs`)

- **Health & System**
  - `GET /api/health` — Backend liveness check
  - `GET /api/system/document-types` — Supported document types & 10th board options
  - `GET /api/system/capabilities` — OCR/CV/QR module readiness (`external_registry_connected: false`)
  - `GET /api/categories` — List all 6 relational `document_categories`
- **Authentication**
  - `POST /api/auth/register` — Create account
  - `POST /api/auth/login` — Sign in and receive JWT bearer token
  - `GET /api/auth/me` — Inspect current authenticated user
- **Reference Library**
  - `GET /api/references/library-status` — Status of all 6 preloaded categories (`genuine_available` vs `template_fallback`)
  - `GET /api/references` — List accessible references (`?include_fallbacks=true` includes template fallbacks)
  - `POST /api/references` — Upload a personal reference or (admin only) preloaded library sample
  - `PUT /api/references/{reference_id}` — Update/replace reference metadata or file
  - `GET /api/references/{reference_id}/preview` — Authenticated preview PNG
  - `DELETE /api/references/{reference_id}` — Delete reference
- **Controlled Fabricated Test Documents**
  - `GET /api/test-documents` — List controlled fabricated test cases (filterable by `tamper_type`)
  - `GET /api/test-documents/{test_code}` — Inspect specific test case metadata
- **Document Upload, OCR, Comparison & History** *(Max 10 MB; PDF, JPG, JPEG, PNG)*
  - `POST /api/verifications` — Atomic upload, validation, OCR, OpenCV inspection, QR decoding, reference comparison, and report generation
  - `POST /api/verifications/upload` — Validate and persist upload in `uploaded_documents`
  - `POST /api/verifications/analyze/{uploaded_document_id}` — Analyze a previously uploaded document
  - `GET /api/verifications` — List verification summaries for the signed-in user
  - `GET /api/verifications/history` — Query normalized `verification_history` entries
  - `GET /api/verifications/{verification_id}` — Full structured verification report
  - `GET /api/verifications/{verification_id}/artifact/{kind}` — Protected `preview` or `annotated` PNG
  - `DELETE /api/verifications/{verification_id}` — Permanently delete verification record and stored files

---

## 5. Instructions to Initialize and Run the Backend

```powershell
cd "c:\mini project\backend"

# 1. Initialize & seed database tables (safe to run multiple times)
.\.venv\Scripts\python.exe scripts\init_db.py

# 2. Run automated backend tests
.\.venv\Scripts\python.exe -m pytest -v

# 3. Start FastAPI server (Swagger UI at http://127.0.0.1:8000/docs)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```
