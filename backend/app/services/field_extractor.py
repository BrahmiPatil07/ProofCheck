import re
from typing import Any

from app.constants import DOCUMENT_TYPE_META


FIELD_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "student_name": [
        re.compile(r"(?:candidate(?:'s)?|student(?:'s)?)\s*name\s*[:\-]\s*([A-Za-z][A-Za-z\s\.]{2,60})", re.I),
        re.compile(r"(?:name\s*of\s*(?:the\s*)?(?:student|candidate))\s*[:\-]?\s*([A-Za-z][A-Za-z\s\.]{2,60})", re.I),
        re.compile(r"(?:this\s+is\s+to\s+certify\s+that)\s+(?:mr\.|ms\.|mrs\.)?\s*([A-Za-z][A-Za-z\s\.]{2,60})", re.I),
        re.compile(r"(?:^|\n)\s*name\s*[:\-]\s*([A-Za-z][A-Za-z\s\.]{2,60})", re.I),
    ],
    "guardian_name": [
        re.compile(r"(?:father(?:'s)?|mother(?:'s)?|parent(?:'s)?|guardian(?:'s)?)\s*name\s*[:\-]\s*([A-Za-z][A-Za-z\s\.]{2,60})", re.I),
        re.compile(r"(?:s/o|d/o|c/o)\s*[:\-]?\s*([A-Za-z][A-Za-z\s\.]{2,60})", re.I),
    ],
    "date_of_birth": [
        re.compile(r"(?:date\s*of\s*birth|d\.?o\.?b\.?|birth\s*date)\s*[:\-]\s*(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", re.I),
    ],
    "register_number": [
        re.compile(r"(?:register|reg\.?|registration|roll|usn|prn|enrollment|enroll|student\s*id|card\s*id|seat|hall\s*ticket|id)\s*(?:no\.?|number|#)?\s*[:\-]\s*([A-Z0-9][A-Z0-9\-\/]{3,28})", re.I),
        re.compile(r"(?:^|\n)\s*(?:id|usn|roll|prn)\s+([A-Z0-9][A-Z0-9\-\/]{4,24})\b", re.I),
        re.compile(r"\b([1-9][A-Z]{2}\d{2}[A-Z]{2,4}\d{3})\b"),  # Common university USN pattern
    ],
    "certificate_number": [
        re.compile(r"(?:certificate|sl\.?|serial|sr\.?|card|marks\s*card)\s*(?:no\.?|number|#)\s*[:\-]\s*([A-Z0-9][A-Z0-9\-\/]{3,28})", re.I),
    ],
    "institution_or_board": [
        re.compile(
            r"([A-Z0-9][A-Za-z0-9\s,&\.\-]{4,85}?(?:university|board|institute|institution|college|school|polytechnic|academy|examination\s+board))",
            re.I,
        ),
    ],
    "course_name": [
        re.compile(r"(?:course|program(?:me)?|degree|branch|department|stream)\s*[:\-]\s*([A-Za-z0-9][A-Za-z0-9\s,&\.\-\(\)]{2,70})", re.I),
        re.compile(r"\b(B\.?E\.?|B\.?Tech|B\.?Sc|B\.?Com|B\.?A\.?|M\.?Tech|M\.?Sc|MCA|MBA|BCA|SSLC|PUC|II\s*PUC)\b(?:\s*(?:in|-)\s*([A-Za-z\s&]{3,45}))?", re.I),
    ],
    "semester_or_year": [
        re.compile(r"(?:semester|sem\.?|year)\s*[:\-]?\s*(I{1,3}V?|VI{0,3}|[1-8](?:st|nd|rd|th)?)\b", re.I),
    ],
    "exam_session": [
        re.compile(r"(?:exam(?:ination)?|month\s*(?:&|and)?\s*year|session|held\s+in)\s*[:\-]?\s*((?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*[\s,\-/]*(?:19|20)\d{2}|(?:19|20)\d{2}\s*[-/]\s*(?:19|20)?\d{2})", re.I),
    ],
    "issue_date": [
        re.compile(r"(?:date\s*of\s*issue|issued\s*on|valid\s*(?:till|upto))\s*[:\-]\s*(\d{1,2}[\/\-\.]\d{1,2}[\/\-\.]\d{2,4}|\d{1,2}\s+[A-Za-z]{3,9}\s+\d{4})", re.I),
    ],
    "total_or_percentage": [
        re.compile(r"(?:grand\s*total|total\s*marks|marks\s*obtained|aggregate\s*marks?)\s*[:\-]\s*(\d{1,4}(?:\s*/\s*\d{1,4})?)", re.I),
        re.compile(r"(?:^|\n)\s*total\s*[:\-]\s*(\d{1,4}(?:\s*/\s*\d{1,4})?)", re.I),
        re.compile(r"(?:percentage|aggregate|sgpa|cgpa|gpa)\s*[:\-]\s*(\d{1,3}(?:\.\d{1,2})?\s*%?)", re.I),
    ],
    "result_status": [
        re.compile(r"(?:result|class|division|status)\s*[:\-]\s*(PASS(?:ED)?|FAIL(?:ED)?|FIRST\s+CLASS(?:\s+WITH\s+DISTINCTION)?|SECOND\s+CLASS|DISTINCTION|COMPLETED|ELIGIBLE)", re.I),
    ],
}

_NON_SUBJECT_PREFIX = re.compile(
    r"\b(?:register|reg|roll|usn|total|grand|marks\s+obtained|percentage|cgpa|sgpa|date|birth|dob|year|session|semester|sl\.?\s*no|page|max|min)\b",
    re.I,
)
_SUBJECT_LINE_PATTERN = re.compile(
    r"^([A-Za-z][A-Za-z\s&/\-]{2,34}?)\s*(?:[:\-]|\s{1,})\s*(\d{1,3})(?:\s*/\s*(?:100|125|150|200|50))?(?:\s+[PFpf]\b|\s+PASS\b|\s+FAIL\b|\s*$)",
    re.I,
)


def _extract_subject_marks(lines: list[str]) -> dict[str, int]:
    """Extract subject name -> obtained mark pairs from OCR table lines where cleanly readable."""
    subjects: dict[str, int] = {}
    for ln in lines:
        if _NON_SUBJECT_PREFIX.search(ln):
            continue
        m = _SUBJECT_LINE_PATTERN.match(ln.strip())
        if not m:
            continue
        subj = re.sub(r"\s+", " ", m.group(1)).strip(" .,:;-").lower()
        try:
            score = int(m.group(2))
        except (ValueError, TypeError):
            continue
        if len(subj) >= 3 and 0 <= score <= 200:
            subjects[subj] = score
    return subjects


def _clean_value(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", raw).strip(" .,:;-|\t\n\r")
    # Truncate runaway line captures at common trailing field labels
    stop_match = re.split(
        r"\b(?:reg(?:ister)?\s*no|roll\s*no|usn|date\s*of\s*birth|d\.?o\.?b|date\s*of\s*issue|semester|marks|total|result|father|mother|course|valid)\b",
        cleaned,
        maxsplit=1,
        flags=re.I,
    )
    if stop_match and len(stop_match[0].strip()) >= 2:
        cleaned = stop_match[0].strip(" .,:;-|")
    return cleaned[:100]


def extract_academic_fields(text: str, document_type: str) -> dict[str, Any]:
    """
    Extract structured student and certificate metadata from OCR or PDF text.
    Only returns values directly observed in the extracted text.
    """
    fields: dict[str, str] = {}
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]

    for field_name, patterns in FIELD_PATTERNS.items():
        for pattern in patterns:
            match = pattern.search(text)
            if not match:
                continue
            groups = [g for g in match.groups() if g]
            candidate = " ".join(groups) if groups else match.group(0)
            cleaned = _clean_value(candidate)
            if len(cleaned) >= 2:
                fields[field_name] = cleaned
                break

    # Header fallback for institution name from top 5 lines if not matched by regex
    if "institution_or_board" not in fields and lines:
        for line in lines[:5]:
            if re.search(r"(university|board|college|institute|school|academy|sslc|puc)", line, re.I):
                fields["institution_or_board"] = _clean_value(line)
                break

    subject_marks = _extract_subject_marks(lines)
    meta = DOCUMENT_TYPE_META.get(document_type, {})
    expected = meta.get("expected_fields", [])
    present_expected = [f for f in expected if f in fields]
    missing_expected = [f for f in expected if f not in fields]

    return {
        "fields": fields,
        "subject_marks": subject_marks,
        "expected_fields": expected,
        "present_expected_fields": present_expected,
        "missing_expected_fields": missing_expected,
        "line_count": len(lines),
        "character_count": len(text.strip()),
    }
