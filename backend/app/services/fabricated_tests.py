import hashlib
from pathlib import Path

import numpy as np
import zxingcpp
from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from app.config import settings
from app.models.entities import DocumentCategory, FabricatedTestDocument


def _load_font(size: int = 26):
    for candidate in [
        r"C:\Windows\Fonts\arial.ttf",
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\calibri.ttf",
    ]:
        if Path(candidate).is_file():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default()


def _create_base_test_image(
    institution: str,
    header_title: str,
    lines: list[str],
    size: tuple[int, int] = (1100, 1400),
    include_seal: bool = True,
    include_photo: bool = False,
) -> Image.Image:
    w, h = size
    img = Image.new("RGB", (w, h), (249, 250, 252))
    draw = ImageDraw.Draw(img)
    title_font = _load_font(28)
    body_font = _load_font(24)
    banner_font = _load_font(18)

    # Explicit non-genuine test watermark banner
    draw.rectangle([0, 0, w, 40], fill=(185, 28, 28))
    draw.text((20, 10), "CONTROLLED FABRICATED TEST CASE - FOR SYSTEM TESTING ONLY", fill=(255, 255, 255), font=banner_font)

    draw.rectangle([50, 65, w - 50, 220], outline=(15, 39, 68), width=4)
    draw.text((75, 90), institution, fill=(15, 39, 68), font=title_font)
    draw.text((75, 145), header_title, fill=(30, 58, 138), font=body_font)

    y = 270
    for line in lines:
        draw.text((75, y), line, fill=(20, 20, 20), font=body_font)
        y += 60

    if include_photo:
        draw.rectangle([w - 280, 270, w - 80, 510], outline=(51, 65, 85), width=3, fill=(226, 232, 240))
        draw.text((w - 235, 380), "PHOTO", fill=(71, 85, 105), font=body_font)

    if include_seal:
        draw.ellipse([w - 280, h - 320, w - 110, h - 150], outline=(29, 78, 216), width=5)
        draw.text((w - 230, h - 250), "SEAL", fill=(29, 78, 216), font=body_font)

    return img


def _paste_qr(img: Image.Image, payload: str, pos: tuple[int, int] = (80, 1040)) -> Image.Image:
    bc = zxingcpp.create_barcode(payload, zxingcpp.BarcodeFormat.QRCode)
    qr_arr = zxingcpp.write_barcode_to_image(bc, scale=6)
    qr_pil = Image.fromarray(qr_arr).convert("RGB")
    img.paste(qr_pil, pos)
    return img


def seed_fabricated_test_documents(db: Session, categories: dict[str, DocumentCategory]) -> None:
    """
    Generate and register 6 controlled fabricated test cases inside backend/fabricated_test_documents/
    and the fabricated_test_documents table. Never mixed with reference_documents.
    Idempotent across repeated runs.
    """
    settings.fabricated_tests_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(100)

    specs = [
        {
            "test_code": "TEST-MOD-NAME-01",
            "category_code": "karnataka_sslc",
            "tamper_type": "modified_student_name",
            "title": "Modified Student Name (Karnataka SSLC)",
            "description": "Student name line shows pasted splice noise and baseline shift relative to body text.",
            "board_or_institution": "Karnataka Secondary Education Examination Board",
            "filename": "test_01_modified_student_name.png",
        },
        {
            "test_code": "TEST-MOD-MARKS-02",
            "category_code": "cbse_10th",
            "tamper_type": "modified_marks",
            "title": "Modified Marks / CGPA (CBSE 10th)",
            "description": "High-frequency patch inserted over the Grand Total / CGPA area.",
            "board_or_institution": "Central Board of Secondary Education",
            "filename": "test_02_modified_marks.png",
        },
        {
            "test_code": "TEST-ALT-PHOTO-03",
            "category_code": "college_identity_card",
            "tamper_type": "altered_photograph",
            "title": "Altered Photograph Box (College Identity Card)",
            "description": "Photograph region contains pasted noise texture simulating photo replacement.",
            "board_or_institution": "Bengaluru Institute of Technology",
            "filename": "test_03_altered_photograph.png",
        },
        {
            "test_code": "TEST-CHG-QR-04",
            "category_code": "degree_semester_marks_card",
            "tamper_type": "changed_qr_barcode",
            "title": "Changed QR Code Payload (Degree Semester Marks Card)",
            "description": "Embedded QR code encodes Register No 9999FAKE999 contradicting printed USN 1BG21CS042.",
            "board_or_institution": "Visvesvaraya Technological University",
            "filename": "test_04_changed_qr_barcode.png",
        },
        {
            "test_code": "TEST-MOD-SEAL-05",
            "category_code": "course_completion_certificate",
            "tamper_type": "modified_logo_seal",
            "title": "Modified Logo / Seal Region (Course Completion Certificate)",
            "description": "Seal area overlaid with mismatched compression patch.",
            "board_or_institution": "National Skills Training Institute",
            "filename": "test_05_modified_logo_seal.png",
        },
        {
            "test_code": "TEST-ALT-LAYOUT-06",
            "category_code": "puc_marks_card",
            "tamper_type": "altered_layout",
            "title": "Altered Document Layout (PUC Marks Card)",
            "description": "Extreme landscape aspect ratio (1500x600) deviating from standard PUC portrait layout.",
            "board_or_institution": "Department of Pre-University Education",
            "filename": "test_06_altered_layout.png",
        },
    ]

    for spec in specs:
        cat = categories[spec["category_code"]]
        target_path = settings.fabricated_tests_dir / spec["filename"]

        if spec["tamper_type"] == "modified_student_name":
            img = _create_base_test_image(
                "KARNATAKA SECONDARY EDUCATION EXAMINATION BOARD",
                "SSLC STATEMENT OF MARKS",
                [
                    "Candidate Name: ALTERED TEST NAME",
                    "Register No: 2024KASSLC101",
                    "Examination Session: March 2024",
                    "Grand Total: 540 / 625",
                    "Result: PASS",
                ],
            )
            arr = np.array(img)
            arr[260:320, 260:640] = rng.integers(0, 255, (60, 380, 3), dtype=np.uint8)
            img = Image.fromarray(arr)
        elif spec["tamper_type"] == "modified_marks":
            img = _create_base_test_image(
                "CENTRAL BOARD OF SECONDARY EDUCATION",
                "CBSE 10TH MARKS STATEMENT",
                [
                    "Candidate Name: TEST STUDENT CBSE",
                    "Register No: 2024CBSE202",
                    "Examination Session: March 2024",
                    "Grand Total: 499 / 500",
                    "Result: PASS",
                ],
            )
            arr = np.array(img)
            arr[445:565, 250:550] = rng.integers(0, 255, (120, 300, 3), dtype=np.uint8)
            img = Image.fromarray(arr)
        elif spec["tamper_type"] == "altered_photograph":
            img = _create_base_test_image(
                "BENGALURU INSTITUTE OF TECHNOLOGY",
                "STUDENT COLLEGE IDENTITY CARD",
                [
                    "Student Name: TEST ID STUDENT",
                    "Register No: 1BI22CS088",
                    "Course: B.E. Computer Science",
                    "Date of Issue: 01-08-2024",
                ],
                include_photo=True,
            )
            arr = np.array(img)
            arr[275:505, 825:1015] = rng.integers(0, 255, (230, 190, 3), dtype=np.uint8)
            img = Image.fromarray(arr)
        elif spec["tamper_type"] == "changed_qr_barcode":
            img = _create_base_test_image(
                "VISVESVARAYA TECHNOLOGICAL UNIVERSITY",
                "DEGREE SEMESTER MARKS CARD",
                [
                    "Student Name: TEST DEGREE STUDENT",
                    "Register No: 1BG21CS042",
                    "Semester: VI",
                    "SGPA: 8.92",
                    "Result: FIRST CLASS",
                ],
            )
            img = _paste_qr(img, "REG:9999FAKE999|NAME:UNRELATED_PERSON|SGPA:4.10")
        elif spec["tamper_type"] == "modified_logo_seal":
            img = _create_base_test_image(
                "NATIONAL SKILLS TRAINING INSTITUTE",
                "COURSE COMPLETION CERTIFICATE",
                [
                    "Student Name: TEST CERT STUDENT",
                    "Course: Applied Data Science",
                    "Date of Issue: 12-06-2024",
                    "Result: COMPLETED",
                ],
            )
            arr = np.array(img)
            arr[1070:1260, 810:1000] = rng.integers(0, 255, (190, 190, 3), dtype=np.uint8)
            img = Image.fromarray(arr)
        else:  # altered_layout
            img = _create_base_test_image(
                "DEPARTMENT OF PRE-UNIVERSITY EDUCATION",
                "II PUC MARKS CARD",
                [
                    "Student Name: TEST PUC STUDENT",
                    "Register No: 2024PUC555",
                    "Grand Total: 510 / 600",
                ],
                size=(1500, 560),
                include_seal=False,
            )

        if not target_path.exists():
            img.save(target_path, format="PNG")

        raw_bytes = target_path.read_bytes()
        digest = hashlib.sha256(raw_bytes).hexdigest()
        rel_path = f"fabricated_test_documents/{spec['filename']}"

        existing = (
            db.query(FabricatedTestDocument)
            .filter(FabricatedTestDocument.test_code == spec["test_code"])
            .first()
        )
        if existing is None:
            db.add(
                FabricatedTestDocument(
                    test_code=spec["test_code"],
                    category_id=cat.id,
                    document_type=cat.document_type,
                    board=cat.board,
                    board_or_institution=spec["board_or_institution"],
                    tamper_type=spec["tamper_type"],
                    title=spec["title"],
                    description=spec["description"],
                    file_path=rel_path,
                    mime_type="image/png",
                    file_size=len(raw_bytes),
                    sha256_hash=digest,
                    expected_outcome="suspicious",
                    is_controlled_test=True,
                )
            )
        else:
            existing.category_id = cat.id
            existing.file_path = rel_path
            existing.file_size = len(raw_bytes)
            existing.sha256_hash = digest

    db.commit()
