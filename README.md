# ProofCheck — AI-Assisted Academic Document Authenticity Screening

ProofCheck is a preliminary academic document screening application built with React, Vite, Tailwind CSS, FastAPI, OpenCV, Tesseract OCR, PyMuPDF, ZXing (`zxing-cpp`), and SQLite/SQLAlchemy.

## Supported Document Types

1. **SSLC Marks Card**
2. **PUC Marks Card**
3. **Degree Semester Marks Card**
4. **Course Completion Certificate**
5. **College Identity Card**

## Local Development Setup

### 1. Backend (FastAPI)

```powershell
cd "c:\mini project\backend"
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Verify backend tests:

```powershell
cd "c:\mini project\backend"
.\.venv\Scripts\python.exe -m pytest -v
```

### 2. Frontend (React + Vite)

```powershell
cd "c:\mini project\frontend"
npm.cmd run dev
```

Open `http://127.0.0.1:5173`.

## Important Screening & Launch Notes

- **Preliminary Screening Only:** ProofCheck does not guarantee 100% authenticity detection and is not connected to government, examination board, or university registries.
- **Pre-Launch Checklist Remaining for Production:**
  - Connect a custom domain and enable HTTPS/TLS termination.
  - Replace `[PLACEHOLDER: ...]` fields in `PrivacyPolicyPage.jsx` and `TermsPage.jsx` with the operator's legal entity, jurisdiction, and contact details.
  - Set a strong production `PROOFCHECK_SECRET_KEY` and configure `PROOFCHECK_DATABASE_URL` (e.g., PostgreSQL) if deploying beyond single-node SQLite.
