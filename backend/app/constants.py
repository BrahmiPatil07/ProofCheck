from enum import Enum


class DocumentType(str, Enum):
    TENTH_MARKS_CARD = "10th_marks_card"
    SSLC_MARKS_CARD = "sslc_marks_card"  # Legacy alias mapped to 10th_marks_card + karnataka_state_board
    PUC_MARKS_CARD = "puc_marks_card"
    DEGREE_SEMESTER_MARKS_CARD = "degree_semester_marks_card"
    COURSE_COMPLETION_CERTIFICATE = "course_completion_certificate"
    COLLEGE_IDENTITY_CARD = "college_identity_card"


class BoardType(str, Enum):
    KARNATAKA_STATE_BOARD = "karnataka_state_board"
    CBSE = "cbse"


BOARD_META: dict[str, dict] = {
    BoardType.KARNATAKA_STATE_BOARD.value: {
        "key": BoardType.KARNATAKA_STATE_BOARD.value,
        "label": "Karnataka State Board (SSLC)",
        "short_label": "Karnataka State Board",
    },
    BoardType.CBSE.value: {
        "key": BoardType.CBSE.value,
        "label": "CBSE Board (10th Marks Card)",
        "short_label": "CBSE Board",
    },
}


DOCUMENT_TYPE_META: dict[str, dict] = {
    DocumentType.TENTH_MARKS_CARD.value: {
        "key": DocumentType.TENTH_MARKS_CARD.value,
        "label": "10th Marks Card (SSLC / CBSE)",
        "short_description": "Class 10 / SSLC statement of marks. Requires selecting Karnataka State Board or CBSE Board.",
        "requires_board": True,
        "expected_code_type": "qr",
        "boards": [
            BOARD_META[BoardType.KARNATAKA_STATE_BOARD.value],
            BOARD_META[BoardType.CBSE.value],
        ],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "total_or_percentage", "exam_session"],
    },
    DocumentType.PUC_MARKS_CARD.value: {
        "key": DocumentType.PUC_MARKS_CARD.value,
        "label": "PUC Marks Card",
        "short_description": "Pre-University Certificate (Class 12 / Intermediate) statement of marks.",
        "requires_board": False,
        "expected_code_type": "qr",
        "boards": [],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "total_or_percentage", "exam_session"],
    },
    DocumentType.DEGREE_SEMESTER_MARKS_CARD.value: {
        "key": DocumentType.DEGREE_SEMESTER_MARKS_CARD.value,
        "label": "Degree Semester Marks Card",
        "short_description": "University undergraduate or postgraduate semester grade / marks card.",
        "requires_board": False,
        "expected_code_type": "qr",
        "boards": [],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "semester_or_year", "total_or_percentage"],
    },
    DocumentType.COURSE_COMPLETION_CERTIFICATE.value: {
        "key": DocumentType.COURSE_COMPLETION_CERTIFICATE.value,
        "label": "Course Completion Certificate",
        "short_description": "Institutional certificate confirming academic or training program completion.",
        "requires_board": False,
        "expected_code_type": "qr",
        "boards": [],
        "expected_fields": ["student_name", "institution_or_board", "course_name", "issue_date"],
    },
    DocumentType.COLLEGE_IDENTITY_CARD.value: {
        "key": DocumentType.COLLEGE_IDENTITY_CARD.value,
        "label": "College Identity Card",
        "short_description": "Student identification card issued by a college or university.",
        "requires_board": False,
        "expected_code_type": "barcode",
        "boards": [],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "course_name"],
    },
}


def get_expected_code_type(document_type: str) -> str:
    """Return expected verification code type ('qr' or 'barcode') configured for a document category."""
    norm_type, _ = normalize_doc_type_and_board(document_type, None)
    meta = DOCUMENT_TYPE_META.get(norm_type) or {}
    return str(meta.get("expected_code_type") or "qr")


def category_has_photo_area(document_type: str, board: str | None = None) -> bool:
    """Return whether the document category/board typically includes a student photograph placement box."""
    norm_type, norm_board = normalize_doc_type_and_board(document_type, board)
    for slot in PRELOADED_LIBRARY_SLOTS:
        if slot["document_type"] == norm_type and slot["board"] == norm_board:
            return bool(slot.get("has_standard_photo_area", False))
    return norm_type != DocumentType.COURSE_COMPLETION_CERTIFICATE.value


# The 6 mandatory preloaded reference library categories
PRELOADED_LIBRARY_SLOTS: list[dict] = [
    {
        "slot_key": "10th_marks_card__karnataka_state_board",
        "category_code": "karnataka_sslc",
        "ref_doc_code": "REF-KA-SSLC-TPL",
        "document_type": DocumentType.TENTH_MARKS_CARD.value,
        "board": BoardType.KARNATAKA_STATE_BOARD.value,
        "has_standard_photo_area": True,
        "title": "Karnataka State Board SSLC Marks Card",
        "board_or_institution": "Karnataka Secondary Education Examination Board (KSEAB)",
        "expected_keywords": ["karnataka", "secondary", "sslc", "marks"],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "total_or_percentage", "exam_session"],
        "folder": "10th_marks_card/karnataka_state_board",
    },
    {
        "slot_key": "10th_marks_card__cbse",
        "category_code": "cbse_10th",
        "ref_doc_code": "REF-CBSE-10TH-TPL",
        "document_type": DocumentType.TENTH_MARKS_CARD.value,
        "board": BoardType.CBSE.value,
        "has_standard_photo_area": False,
        "title": "CBSE 10th Marks Card",
        "board_or_institution": "Central Board of Secondary Education (CBSE)",
        "expected_keywords": ["central", "board", "secondary", "cbse"],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "total_or_percentage", "exam_session"],
        "folder": "10th_marks_card/cbse",
    },
    {
        "slot_key": "puc_marks_card",
        "category_code": "puc_marks_card",
        "ref_doc_code": "REF-PUC-MC-TPL",
        "document_type": DocumentType.PUC_MARKS_CARD.value,
        "board": None,
        "has_standard_photo_area": True,
        "title": "PUC Marks Card",
        "board_or_institution": "Department of Pre-University Education",
        "expected_keywords": ["pre-university", "puc", "marks"],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "total_or_percentage", "exam_session"],
        "folder": "puc_marks_card",
    },
    {
        "slot_key": "degree_semester_marks_card",
        "category_code": "degree_semester_marks_card",
        "ref_doc_code": "REF-DEG-SEM-TPL",
        "document_type": DocumentType.DEGREE_SEMESTER_MARKS_CARD.value,
        "board": None,
        "has_standard_photo_area": True,
        "title": "Degree Semester Marks Card",
        "board_or_institution": "University Examination Authority",
        "expected_keywords": ["university", "semester", "grade", "marks"],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "semester_or_year", "total_or_percentage"],
        "folder": "degree_semester_marks_card",
    },
    {
        "slot_key": "course_completion_certificate",
        "category_code": "course_completion_certificate",
        "ref_doc_code": "REF-COURSE-CERT-TPL",
        "document_type": DocumentType.COURSE_COMPLETION_CERTIFICATE.value,
        "board": None,
        "has_standard_photo_area": False,
        "title": "Course Completion Certificate",
        "board_or_institution": "Issuing Academic / Training Institution",
        "expected_keywords": ["certificate", "completion", "course"],
        "expected_fields": ["student_name", "institution_or_board", "course_name", "issue_date"],
        "folder": "course_completion_certificate",
    },
    {
        "slot_key": "college_identity_card",
        "category_code": "college_identity_card",
        "ref_doc_code": "REF-COL-ID-TPL",
        "document_type": DocumentType.COLLEGE_IDENTITY_CARD.value,
        "board": None,
        "has_standard_photo_area": True,
        "title": "College Identity Card",
        "board_or_institution": "Issuing College / Institute",
        "expected_keywords": ["identity", "college", "student"],
        "expected_fields": ["student_name", "register_number", "institution_or_board", "course_name"],
        "folder": "college_identity_card",
    },
]


def resolve_category_code(document_type: str, board: str | None) -> str:
    norm_type, norm_board = normalize_doc_type_and_board(document_type, board)
    for slot in PRELOADED_LIBRARY_SLOTS:
        if slot["document_type"] == norm_type and slot["board"] == norm_board:
            return slot["category_code"]
    return norm_type


def normalize_doc_type_and_board(document_type: str, board: str | None) -> tuple[str, str | None]:
    """Normalize legacy sslc_marks_card alias to 10th_marks_card + karnataka_state_board."""
    if document_type == DocumentType.SSLC_MARKS_CARD.value:
        return DocumentType.TENTH_MARKS_CARD.value, board or BoardType.KARNATAKA_STATE_BOARD.value
    clean_board = board.strip().lower() if board and board.strip() else None
    if document_type != DocumentType.TENTH_MARKS_CARD.value:
        clean_board = None
    return document_type, clean_board


def get_document_display_label(document_type: str, board: str | None = None) -> str:
    norm_type, norm_board = normalize_doc_type_and_board(document_type, board)
    if norm_type == DocumentType.TENTH_MARKS_CARD.value and norm_board in BOARD_META:
        return BOARD_META[norm_board]["label"]
    meta = DOCUMENT_TYPE_META.get(norm_type)
    return meta["label"] if meta else document_type


class VerificationStatus(str, Enum):
    CONSISTENT = "consistent"
    SUSPICIOUS = "suspicious"
    INCONCLUSIVE = "inconclusive"


STATUS_LABELS: dict[str, str] = {
    VerificationStatus.CONSISTENT.value: "Correct – No Mismatches Detected",
    VerificationStatus.SUSPICIOUS.value: "Suspicious: Manual Review Required",
    VerificationStatus.INCONCLUSIVE.value: "Manual Review Required",
}
