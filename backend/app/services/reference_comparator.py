import json
import math
import re
from difflib import SequenceMatcher
from typing import Any
from urllib.parse import urlparse

import numpy as np

from app.config import settings
from app.constants import (
    STATUS_LABELS,
    VerificationStatus,
    category_has_photo_area,
    get_document_display_label,
    get_expected_code_type,
    normalize_doc_type_and_board,
)
from app.models.entities import ReferenceDocument
from app.services.ai_detector import (
    AI_STATUS_MANIPULATED,
    AI_STATUS_REFERENCE_CONFIRMED,
    AI_STATUS_UNAVAILABLE,
)
from app.services.image_pipeline import extract_elements_from_image_path


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    if not vec_a or not vec_b or len(vec_a) != len(vec_b):
        return 0.0
    a = np.array(vec_a, dtype=np.float32)
    b = np.array(vec_b, dtype=np.float32)
    denom = float(np.linalg.norm(a) * np.linalg.norm(b))
    if denom <= 1e-8:
        return 0.0
    return float(np.dot(a, b) / denom)


def _normalize_text_tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]{3,}", (text or "").lower()))


def _make_issue(
    category: str,
    severity: str,
    element: str,
    difference: str,
    reason: str,
) -> dict[str, Any]:
    return {
        "category": category,
        "severity": severity,
        "element": element,
        "difference": difference,
        "reason": reason,
        "evidence": f"{element}: {difference} {reason}",
    }


def _closest_element_pair(
    doc_boxes: list[dict[str, Any]],
    ref_boxes: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], float]:
    """Find the closest (doc_box, ref_box, normalized_center_distance) pair."""
    best_pair: tuple[dict[str, Any], dict[str, Any], float] | None = None
    for d in doc_boxes:
        for r in ref_boxes:
            dist = math.hypot(float(d.get("cx", 0)) - float(r.get("cx", 0)), float(d.get("cy", 0)) - float(r.get("cy", 0)))
            if best_pair is None or dist < best_pair[2]:
                best_pair = (d, r, dist)
    assert best_pair is not None
    return best_pair


def _circular_hue_distance(h1: float, h2: float) -> float:
    diff = abs(h1 - h2)
    return min(diff, 180.0 - diff)


def _is_qr_code(code: dict[str, Any]) -> bool:
    kind = (code.get("code_kind") or "").strip().lower()
    if kind == "qr":
        return True
    if kind == "barcode":
        return False
    fmt = (code.get("format") or "").strip().lower()
    return any(tok in fmt for tok in ("qr", "microqr", "rmqr"))


def _fuzzy_name_matches_text(qr_name: str, printed_name: str | None, raw_text: str) -> bool:
    """Check whether a QR-encoded student name matches printed OCR name or printed page text cleanly."""
    clean_qr = re.sub(r"[^a-z\s]", " ", (qr_name or "").lower())
    qr_tokens = [t for t in clean_qr.split() if len(t) >= 2]
    if not qr_tokens:
        return True

    raw_lower = re.sub(r"[^a-z\s]", " ", (raw_text or "").lower())
    raw_words = raw_lower.split()

    def _token_present(tok: str, pool: list[str]) -> bool:
        return any(
            tok == w or SequenceMatcher(None, tok, w).ratio() >= 0.80
            for w in pool
        )

    if printed_name:
        clean_printed = re.sub(r"[^a-z\s]", " ", printed_name.lower())
        printed_words = clean_printed.split()
        if printed_words:
            # Significant tokens (length >= 3) must mostly agree with printed student name
            sig_qr = [t for t in qr_tokens if len(t) >= 3] or qr_tokens
            matched_on_field = sum(1 for t in sig_qr if _token_present(t, printed_words))
            if matched_on_field >= math.ceil(len(sig_qr) * 0.65):
                return True
            # If printed_name is confident and disagrees, still verify it wasn't just mislabelled by OCR elsewhere on page
            matched_on_page = sum(1 for t in sig_qr if _token_present(t, raw_words))
            return matched_on_page >= len(sig_qr)

    sig_qr = [t for t in qr_tokens if len(t) >= 3] or qr_tokens
    matched_on_page = sum(1 for t in sig_qr if _token_present(t, raw_words))
    return matched_on_page >= math.ceil(len(sig_qr) * 0.65)


def _extract_numeric_total(val: str | None) -> int | None:
    if not val:
        return None
    m = re.search(r"(\d{2,4})", str(val))
    if not m:
        return None
    try:
        return int(m.group(1))
    except ValueError:
        return None


_NON_NAME_QR_WORDS = frozenset({
    "distinction", "first", "second", "third", "pass", "passed", "fail", "failed",
    "class", "division", "eligible", "completed", "genuine", "verified", "regular",
    "january", "february", "march", "april", "may", "june", "july", "august",
    "september", "october", "november", "december", "jan", "feb", "mar", "apr",
    "jun", "jul", "aug", "sep", "oct", "nov", "dec", "sslc", "puc", "cbse", "kseab",
})


def _parse_qr_payload(payload: str) -> dict[str, Any]:
    """
    Classify QR content type (URL, Structured JSON, Key-Value, Delimited, Plain Text, Encrypted/Encoded)
    and extract only fields explicitly present in the payload.
    """
    raw = (payload or "").strip()
    lower = raw.lower()
    fields: dict[str, Any] = {}

    if lower.startswith(("http://", "https://")):
        tail = urlparse(raw).path.rstrip("/").split("/")[-1]
        if tail and len(tail) >= 4 and re.search(r"\d", tail) and "-" not in tail:
            fields["reference_token"] = tail
        return {"content_type": "URL", "fields": fields}

    if raw.startswith("{") and raw.endswith("}"):
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                subj = obj.get("credentialSubject") if isinstance(obj.get("credentialSubject"), dict) else obj
                for key in ("issuedTo", "studentName", "student_name", "candidateName", "name"):
                    if subj.get(key) and isinstance(subj[key], str):
                        fields["student_name"] = subj[key].strip()
                        break
                for key in ("registerNumber", "register_number", "regNo", "rollNumber", "usn", "id"):
                    if subj.get(key) and isinstance(subj[key], (str, int)):
                        fields["register_number"] = str(subj[key]).strip()
                        break
                for key in ("totalMarks", "total_marks", "marks", "total"):
                    if subj.get(key) is not None:
                        fields["total_marks"] = str(subj[key]).strip()
                        break
                for key in ("course", "courseName", "program"):
                    if subj.get(key) and isinstance(subj[key], str):
                        fields["course_name"] = subj[key].strip()
                        break
                return {"content_type": "Structured JSON", "fields": fields}
        except Exception:
            pass

    # Key-value format (e.g. REG:123456|NAME:Rahul Kumar|TOTAL:540 or multiline key:value)
    if re.search(r"(?:^|[|\n;])\s*(?:reg(?:ister)?|roll|usn|name|student|candidate|total|marks|dob)\s*[:=]", raw, re.I):
        reg_m = re.search(r"(?:reg(?:ister)?(?:\s*no)?|roll(?:\s*no)?|usn|id)\s*[:=]\s*([^|\n;,]+)", raw, re.I)
        if reg_m:
            fields["register_number"] = reg_m.group(1).strip()
        name_m = re.search(r"(?:student(?:\s*name)?|candidate(?:\s*name)?|name)\s*[:=]\s*([^|\n;,]+)", raw, re.I)
        if name_m:
            fields["student_name"] = name_m.group(1).strip()
        tot_m = re.search(r"(?:grand\s*total|total(?:\s*marks)?|marks)\s*[:=]\s*(\d{2,4})", raw, re.I)
        if tot_m:
            fields["total_marks"] = tot_m.group(1).strip()
        dob_m = re.search(r"(?:dob|date\s*of\s*birth)\s*[:=]\s*([^|\n;,]+)", raw, re.I)
        if dob_m:
            fields["date_of_birth"] = dob_m.group(1).strip()
        return {"content_type": "Key-Value Data", "fields": fields}

    # Delimited board/university format (e.g., '962364 - SRISHTI SANDESH PATIL - ... - 354 - SECOND - ...')
    if re.search(r"\s-\s|[\|;]", raw) or (raw.count("-") >= 2 and any(c.isdigit() for c in raw)):
        parts = [p.strip() for p in re.split(r"\s*[\|;]\s*|\s+-\s+|-(?=[A-Z0-9])", raw) if p.strip()]
        if len(parts) >= 2:
            name_parts: list[str] = []
            for idx, part in enumerate(parts):
                p_low = part.lower()
                if idx == 0 and re.fullmatch(r"[A-Za-z0-9/]{5,24}", part):
                    fields["register_number"] = part
                    continue
                if re.fullmatch(r"\d{2,4}", part):
                    num = int(part)
                    if idx == 1 and 1980 <= num <= 2035:
                        fields["exam_year"] = part
                    elif 35 <= num <= 1500 and "total_marks" not in fields:
                        fields["total_marks"] = part
                    continue
                words = [w.lower() for w in re.findall(r"[A-Za-z]+", part)]
                if (
                    words
                    and not any(c.isdigit() for c in part)
                    and not all(w in _NON_NAME_QR_WORDS for w in words)
                    and len(part) >= 3
                ):
                    name_parts.append(part)
            if name_parts:
                fields["student_name"] = name_parts[0]
            return {"content_type": "Structured Delimited Data", "fields": fields}

    # Detect likely encrypted / base64 ciphertext / hash strings that carry no readable printed text
    if len(raw) >= 24 and " " not in raw and not re.search(r"[a-z]{4,}\s+[a-z]{4,}", lower):
        return {"content_type": "Encrypted or Encoded Content", "fields": fields}

    return {"content_type": "Plain Text", "fields": fields}


# Institution-specific verified barcode symbology rules (empty until explicitly verified & configured)
INSTITUTION_BARCODE_RULES: dict[str, set[str]] = {}


def _normalize_barcode_token(value: str) -> str:
    """Normalize permitted separators/spaces while retaining meaningful alphanumeric ID characters."""
    return re.sub(r"[\s\-_/:\.#]+", "", (value or "").strip().lower())


def _ocr_confusable_norm(value: str) -> str:
    """Normalize common single-glyph OCR confusions (1/l/I -> i, 0/O -> o) without masking distinct digits."""
    return _normalize_barcode_token(value).replace("1", "i").replace("l", "i").replace("0", "o")


def _extract_barcode_identifier_variants(payload: str) -> list[str]:
    """
    Extract normalized candidate identifiers from a decoded barcode payload, handling URL tails,
    key-value wrappers, and common student ID prefixes (e.g. STU-CSE001, ID:CSE001).
    """
    raw = (payload or "").strip()
    if not raw:
        return []
    candidates: list[str] = []

    if raw.lower().startswith(("http://", "https://")):
        tail = urlparse(raw).path.rstrip("/").split("/")[-1]
        if tail:
            raw = tail

    kv_m = re.search(r"(?:id|usn|roll|reg(?:no)?|code|stu(?:dent)?)\s*[:=]\s*([A-Za-z0-9\-/]+)", raw, re.I)
    if kv_m:
        candidates.append(_normalize_barcode_token(kv_m.group(1)))

    norm = _normalize_barcode_token(raw)
    if norm:
        candidates.append(norm)
        stripped_prefix = re.sub(r"^(?:student|stud|stu|card|rollno|regno|roll|reg|usn|id)", "", norm)
        if len(stripped_prefix) >= 4 and stripped_prefix != norm:
            candidates.append(stripped_prefix)

    dedup: list[str] = []
    for c in candidates:
        if c and c not in dedup:
            dedup.append(c)
    return dedup


def _resolve_institution_barcode_rule(institution_hint: str) -> set[str] | None:
    hint_low = (institution_hint or "").lower()
    for inst_kw, allowed_fmts in INSTITUTION_BARCODE_RULES.items():
        if inst_kw in hint_low:
            return {f.lower() for f in allowed_fmts}
    return None


def _evaluate_qr_and_barcodes(
    qr_results: dict[str, Any],
    extracted_fields: dict[str, str],
    raw_text: str,
    ref_codes: list[dict[str, Any]],
    expected_code_type: str = "qr",
    institution_hint: str = "",
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """
    Compare decoded QR codes or barcodes according to the selected document category:
    - College Identity Card ('barcode'): validates decoded barcode content ONLY against the printed
      student ID on that SAME card (never comparing student-specific barcode values or symbology
      against another student's reference unless a verified institution rule exists).
    - Academic cards/certificates ('qr'): cross-verifies readable QR fields against printed OCR text.
    """
    codes: list[dict[str, Any]] = qr_results.get("codes", [])
    qr_codes = [c for c in codes if _is_qr_code(c)]
    barcodes = [c for c in codes if not _is_qr_code(c)]

    ref_qr_codes = [c for c in ref_codes if _is_qr_code(c)]
    qr_region_detected = bool(qr_results.get("qr_region_detected"))
    barcode_region_detected = bool(qr_results.get("barcode_region_detected"))

    findings: list[dict[str, Any]] = []
    text_lower = (raw_text or "").lower()
    reg_no = (extracted_fields.get("register_number") or "").strip().lower()
    printed_name = (extracted_fields.get("student_name") or "").strip()
    printed_total_num = _extract_numeric_total(extracted_fields.get("total_or_percentage"))
    doc_tokens = _normalize_text_tokens(text_lower)

    qr_formats = sorted({str(c.get("format") or "QRCode") for c in qr_codes})
    barcode_formats = sorted({str(c.get("format") or "Barcode") for c in barcodes})

    if expected_code_type == "barcode":
        # Normalized printed identifier(s) strictly from THIS SAME identity card
        reg_norm = _normalize_barcode_token(reg_no)
        text_norm = _normalize_barcode_token(raw_text)
        cert_norm = _normalize_barcode_token(extracted_fields.get("certificate_number") or "")
        printed_id_norms = [x for x in (reg_norm, cert_norm) if len(x) >= 4]

        inst_rule = _resolve_institution_barcode_rule(
            f"{institution_hint} {extracted_fields.get('institution_or_board', '')}"
        )

        barcode_mismatched = False
        barcode_matched = False
        barcode_format_status: str | None = None

        for bc in barcodes:
            payload = (bc.get("payload") or "").strip()
            bc_fmt = (bc.get("format") or "").strip()
            bc_fmt_low = bc_fmt.lower()
            bc_variants = _extract_barcode_identifier_variants(payload)

            if inst_rule is not None:
                if bc_fmt_low and bc_fmt_low not in inst_rule:
                    barcode_mismatched = True
                    findings.append(
                        _make_issue(
                            category="barcode_format_mismatch",
                            severity="medium",
                            element="Barcode Format",
                            difference=f"The detected barcode format ({bc_fmt}) does not match the institution's required format.",
                            reason="This institution specifies a required barcode symbology for student identity cards.",
                        )
                    )
                    barcode_format_status = f"Barcode format ({bc_fmt}) does not match institution rule."
                else:
                    barcode_format_status = f"Barcode format ({bc_fmt}) matches institution rule."

            # Compare decoded barcode ONLY against THIS card's printed student ID / OCR text
            matched_this_bc = False
            printed_confusables = [_ocr_confusable_norm(pid) for pid in printed_id_norms]
            text_confusable = _ocr_confusable_norm(raw_text)
            for var in bc_variants:
                if any(var == pid or var in pid or pid in var for pid in printed_id_norms):
                    matched_this_bc = True
                    break
                if len(var) >= 4 and var in text_norm:
                    matched_this_bc = True
                    break
                var_conf = _ocr_confusable_norm(var)
                if len(var_conf) >= 4 and (
                    any(var_conf == pc or var_conf in pc or pc in var_conf for pc in printed_confusables)
                    or var_conf in text_confusable
                ):
                    matched_this_bc = True
                    break

            if matched_this_bc:
                barcode_matched = True
            elif reg_norm and len(reg_norm) >= 4 and bc_variants:
                # Decoded barcode disagrees with the student identifier printed on THIS identity card
                barcode_mismatched = True
                findings.append(
                    _make_issue(
                        category="barcode_ocr_mismatch",
                        severity="high",
                        element="Barcode Content",
                        difference="Barcode content does not match printed student ID.",
                        reason="The decoded barcode identifier disagrees with the student ID printed on this identity card.",
                    )
                )

        if barcodes and barcode_format_status is None:
            barcode_format_status = "Barcode format identified, but no institution-specific format rule is available."

        if barcodes:
            scan_outcome = "Barcode detected and decoded."
            if barcode_mismatched:
                bc_status = "Barcode content does not match printed student ID."
                bc_summary = (
                    "Barcode detected and decoded. Barcode content does not match printed student ID."
                )
            elif barcode_matched:
                bc_status = "Barcode content matches printed student ID."
                bc_summary = (
                    "Barcode detected and decoded. Barcode content matches printed student ID."
                )
            else:
                bc_status = "Barcode detected and decoded."
                bc_summary = (
                    "Barcode detected and decoded, but no readable printed student ID could be confirmed for comparison."
                )
        elif barcode_region_detected:
            scan_outcome = "Barcode detected but could not be decoded."
            bc_status = "Barcode detected but could not be decoded."
            bc_summary = (
                "Barcode detected but could not be decoded. Please inspect the card manually or upload a clearer image."
            )
        else:
            scan_outcome = "Barcode not detected."
            bc_status = "Barcode not detected."
            bc_summary = "Barcode not detected on this College Identity Card."

        return {
            "expected_code_type": "barcode",
            "show_qr_section": False,
            "show_barcode_section": True,
            "scan_outcome": scan_outcome,
            "match_outcome": bc_status,
            "auth_outcome": "Barcode Could Not Be Authenticated" if barcodes else None,
            "qr_check_status": None,
            "barcode_check_status": bc_status,
            "barcode_format_status": barcode_format_status,
            "combined_code_status": bc_status,
            "barcode_summary": bc_summary,
            "summary": bc_summary,
            "qr_count": 0,
            "barcode_count": len(barcodes),
            "qr_formats": [],
            "barcode_formats": barcode_formats,
            "qr_payloads": [],
            "barcode_payloads": [c.get("payload") for c in barcodes],
            "qr_content_types": [],
            "qr_extracted_fields": {},
        }, findings

    # Academic documents & certificates expecting QR codes
    qr_matched = False
    qr_mismatched = False
    qr_content_types: list[str] = []
    merged_qr_fields: dict[str, Any] = {}

    for code in qr_codes:
        payload = (code.get("payload") or "").strip()
        payload_lower = payload.lower()
        parsed_qr = _parse_qr_payload(payload)
        qtype = parsed_qr["content_type"]
        qfields = parsed_qr["fields"]
        if qtype not in qr_content_types:
            qr_content_types.append(qtype)
        merged_qr_fields.update(qfields)

        # 1. Cross-verify Register Number in QR vs OCR printed register number
        qr_reg = (qfields.get("register_number") or "").strip().lower()
        if qr_reg:
            if reg_no:
                if qr_reg != reg_no and qr_reg not in reg_no and reg_no not in qr_reg:
                    qr_mismatched = True
                    findings.append(
                        _make_issue(
                            category="qr_ocr_mismatch",
                            severity="high",
                            element="Register Number",
                            difference="Register Number Mismatch – Printed register number does not match the QR information.",
                            reason="A genuine document QR code must contain the same register number printed on the marks card.",
                        )
                    )
                else:
                    qr_matched = True
            elif qr_reg in text_lower or any(
                SequenceMatcher(None, qr_reg, tok).ratio() >= 0.78 for tok in doc_tokens
            ):
                qr_matched = True

        # 2. Cross-verify Student Name in QR vs OCR printed student name & page text
        qr_name = (qfields.get("student_name") or "").strip()
        if qr_name and (printed_name or len(text_lower) >= 30):
            if not _fuzzy_name_matches_text(qr_name, printed_name, raw_text):
                qr_mismatched = True
                findings.append(
                    _make_issue(
                        category="qr_student_name_mismatch",
                        severity="high",
                        element="Printed Student Name",
                        difference="Student Name Mismatch – Printed information does not match the QR information.",
                        reason="The student name printed on this document differs from the student name encoded inside its QR code.",
                    )
                )
            else:
                qr_matched = True

        # 3. Cross-verify Total Marks in QR vs OCR printed Total Marks (only when QR carries numeric total)
        qr_total_num = _extract_numeric_total(qfields.get("total_marks"))
        if qr_total_num is not None and printed_total_num is not None:
            if qr_total_num != printed_total_num:
                qr_mismatched = True
                findings.append(
                    _make_issue(
                        category="qr_marks_mismatch",
                        severity="high",
                        element="Marks",
                        difference="Marks Mismatch – Printed total marks do not match the QR information.",
                        reason="The total marks printed on this document do not match the marks stored inside the QR code.",
                    )
                )
            else:
                qr_matched = True

        # 4. Compare URL verification host against genuine reference URL domain
        if qtype == "URL" and ref_qr_codes:
            doc_host = urlparse(payload_lower).netloc
            ref_hosts = {
                urlparse((rq.get("payload") or "").strip().lower()).netloc
                for rq in ref_qr_codes
                if (rq.get("payload") or "").strip().lower().startswith("http")
            }
            ref_hosts.discard("")
            if doc_host and ref_hosts and doc_host not in ref_hosts:
                qr_mismatched = True
                findings.append(
                    _make_issue(
                        category="qr_reference_domain_mismatch",
                        severity="high",
                        element="QR Verification Link",
                        difference=f"The QR code points to '{doc_host}', which differs from the reference verification source.",
                        reason="Official marks cards from the same board or institution should link to the same verification domain.",
                    )
                )
            elif doc_host and doc_host in ref_hosts:
                qr_matched = True

        # 5. Fallback non-URL plain text cross-check only when NO structured student fields matched yet
        if qtype == "Plain Text" and not qfields and not qr_mismatched and len(payload) >= 6:
            qr_tokens = _normalize_text_tokens(payload.replace("_", " "))
            if len(qr_tokens) >= 2 and doc_tokens and len(qr_tokens & doc_tokens) > 0:
                qr_matched = True
            elif any((rq.get("payload") or "").strip().lower() == payload_lower for rq in ref_qr_codes):
                qr_matched = True

    if qr_codes:
        scan_outcome = "QR Code Scanned Successfully"
        auth_outcome = "QR Code Could Not Be Authenticated"
        if qr_mismatched:
            match_outcome = "QR Information Mismatch"
            qr_check_status = "QR Code Mismatch – Manual Review Required"
            qr_summary = (
                "QR Code Scanned Successfully, but printed details on the document do not match the QR code information."
            )
        elif qr_matched:
            match_outcome = "QR Information Matches"
            qr_check_status = "QR Code Matched"
            qr_summary = (
                "QR Code Matched against readable printed details. However, QR Code Could Not Be Authenticated "
                "because no official issuing authority database is connected."
            )
        else:
            match_outcome = "Could Not Verify"
            qr_check_status = "Could Not Verify"
            if "Encrypted or Encoded Content" in qr_content_types:
                qr_summary = (
                    "QR Code Scanned Successfully, but its contents appear encrypted or encoded and could not be independently verified."
                )
            elif "URL" in qr_content_types:
                qr_summary = (
                    "QR Code Scanned Successfully (verification URL), but external portal contents could not be independently verified offline."
                )
            else:
                qr_summary = (
                    "QR Code Scanned Successfully, but its contents could not be independently verified without an official registry."
                )
    elif qr_region_detected:
        scan_outcome = "QR Code Unreadable"
        match_outcome = "Could Not Verify"
        auth_outcome = "QR Code Could Not Be Authenticated"
        qr_check_status = "QR Code Unreadable – Manual Review Required"
        qr_summary = (
            "A QR code was detected on this document, but it could not be decoded clearly due to image blur or distortion."
        )
    else:
        scan_outcome = "QR Code Not Found"
        match_outcome = "QR Code Not Detected"
        auth_outcome = None
        qr_check_status = "QR Code Not Detected"
        qr_summary = "No QR code was detected on this document."

    return {
        "expected_code_type": "qr",
        "show_qr_section": True,
        "show_barcode_section": True,
        "scan_outcome": scan_outcome,
        "match_outcome": match_outcome,
        "auth_outcome": auth_outcome,
        "qr_check_status": qr_check_status,
        "barcode_check_status": "Barcode Not Detected",
        "combined_code_status": qr_check_status,
        "barcode_summary": "Barcodes are not expected for this academic document category.",
        "summary": qr_summary,
        "qr_count": len(qr_codes),
        "barcode_count": 0,
        "qr_formats": qr_formats,
        "barcode_formats": [],
        "qr_payloads": [c.get("payload") for c in qr_codes],
        "barcode_payloads": [],
        "qr_content_types": qr_content_types,
        "qr_extracted_fields": merged_qr_fields,
    }, findings


def _load_reference_elements(selected_ref: ReferenceDocument, ref_layout: dict[str, Any]) -> dict[str, Any]:
    """Return fixed-element layout metrics for a reference, deriving from its preview PNG if older."""
    elements = ref_layout.get("elements")
    if isinstance(elements, dict) and elements:
        return elements
    preview_name = getattr(selected_ref, "preview_image_filename", None)
    if preview_name:
        preview_path = settings.artifacts_dir / preview_name
        if preview_path.is_file():
            return extract_elements_from_image_path(preview_path)
    return {}


_BOARD_ALIAS_TOKENS: dict[str, set[str]] = {
    "kseab": {"karnataka", "secondary", "education", "examination", "school", "assessment", "board", "sslc"},
    "karnataka_state_board": {"karnataka", "secondary", "education", "examination", "school", "assessment", "board", "sslc"},
    "cbse": {"central", "board", "secondary", "education", "cbse"},
    "dpue": {"department", "pre", "university", "education", "puc", "karnataka"},
    "puc": {"pre", "university", "education", "puc"},
    "vtu": {"visvesvaraya", "technological", "university", "vtu"},
}


def _evaluate_institution_match(
    selected_ref: ReferenceDocument,
    norm_board: str | None,
    extracted_fields: dict[str, str],
    raw_text: str,
    layout_sim: float = 0.0,
) -> tuple[bool | None, float | None]:
    """Compare fixed header/institution wording using full names, common acronyms, and reference header text."""
    ref_tokens = _normalize_text_tokens(selected_ref.institution_name)
    for tok in list(ref_tokens):
        if tok in _BOARD_ALIAS_TOKENS:
            ref_tokens |= _BOARD_ALIAS_TOKENS[tok]
    if norm_board and norm_board in _BOARD_ALIAS_TOKENS:
        ref_tokens |= _BOARD_ALIAS_TOKENS[norm_board]

    ref_header_text = "\n".join((getattr(selected_ref, "extracted_text", "") or "").splitlines()[:6])
    ref_header_tokens = _normalize_text_tokens(ref_header_text)

    extracted_inst = extracted_fields.get("institution_or_board", "")
    doc_header_tokens = _normalize_text_tokens("\n".join(raw_text.splitlines()[:8]))
    target_tokens = _normalize_text_tokens(extracted_inst) | doc_header_tokens

    if not target_tokens or (not ref_tokens and not ref_header_tokens):
        return None, None

    # Check direct overlap against expanded institution/alias tokens
    inst_overlap = (
        round(len(ref_tokens & target_tokens) / max(1, len(ref_tokens)), 3)
        if ref_tokens
        else 0.0
    )
    # Also check overlap against the reference document's own OCR header lines
    header_overlap = (
        round(len(ref_header_tokens & doc_header_tokens) / max(1, len(ref_header_tokens)), 3)
        if ref_header_tokens and doc_header_tokens
        else 0.0
    )
    best_overlap = max(inst_overlap, header_overlap)

    # Match if overlap ratio >= 0.35, at least 2 words overlap, or strong visual match + 1 shared word
    shared_count = len((ref_tokens | ref_header_tokens) & target_tokens)
    matched = best_overlap >= 0.35 or shared_count >= 2 or (layout_sim >= 0.85 and shared_count >= 1)
    return matched, best_overlap


def evaluate_against_reference(
    document_type: str,
    analysis: dict[str, Any],
    matching_references: list[ReferenceDocument],
    board: str | None = None,
    explicit_reference_id: int | None = None,
    ai_analysis: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Compare an analyzed document against same-type and same-board references using
    fixed institutional layout elements (never flagging student-specific differences).
    """
    norm_type, norm_board = normalize_doc_type_and_board(document_type, board)
    doc_label = get_document_display_label(norm_type, norm_board)
    ocr_info = analysis["ocr_result"]
    pdf_diag = analysis["pdf_diagnostics"]
    extracted_info = analysis["extracted_info"]
    extracted_fields: dict[str, str] = extracted_info.get("fields", {})
    raw_text: str = extracted_info.get("ocr_text_preview", "")
    qr_results: dict[str, Any] = analysis["qr_results"]
    visual = analysis["visual_analysis"]
    layout = analysis["layout_metrics"]
    doc_elements: dict[str, Any] = layout.get("elements") or {}
    suspicious_regions: list[dict[str, Any]] = analysis["suspicious_regions"]

    inconsistencies: list[dict[str, Any]] = []

    # 1. Intrinsic PDF layer & localized visual / alignment checks
    if pdf_diag.get("text_layer_mismatch"):
        inconsistencies.append(
            _make_issue(
                category="pdf_text_layer_mismatch",
                severity="high",
                element="PDF Embedded Text",
                difference="The hidden text inside this PDF differs from the visible text shown on the page.",
                reason="A mismatch between hidden and visible text can happen when a PDF has been manually altered.",
            )
        )

    ela_regions = [r for r in suspicious_regions if r.get("type") == "compression_residual_outlier"]
    alignment_regions = [
        r for r in suspicious_regions if r.get("type") in {"text_baseline_misalignment", "text_size_outlier"}
    ]

    if ela_regions:
        max_ela_score = max(r.get("score", 0.0) for r in ela_regions)
        ela_severity = "high" if (len(ela_regions) >= 2 and max_ela_score >= 40.0) else "medium"
        inconsistencies.append(
            _make_issue(
                category="localized_visual_anomaly",
                severity=ela_severity,
                element="Document Surface",
                difference=f"Unusual visual differences were detected in {len(ela_regions)} section(s) of the document.",
                reason="Localized surface differences can indicate pasted or edited content and should be inspected manually.",
            )
        )

    has_baseline_issue = any(r.get("type") == "text_baseline_misalignment" for r in alignment_regions)
    has_font_issue = any(r.get("type") == "text_size_outlier" for r in alignment_regions)
    if has_baseline_issue:
        inconsistencies.append(
            _make_issue(
                category="text_alignment_anomaly",
                severity="medium",
                element="Text Block Alignment",
                difference="Text lines in part of the document appear unevenly aligned compared to surrounding lines.",
                reason="Uneven line alignment may indicate edited text or scanning distortion.",
            )
        )
    if has_font_issue:
        inconsistencies.append(
            _make_issue(
                category="font_size_anomaly",
                severity="medium",
                element="Font Size and Formatting",
                difference="Font size in a section differs noticeably from the rest of the document.",
                reason="Unexpected font size changes can happen when text has been replaced.",
            )
        )

    # 2. Enforce strict same-type and same-board reference selection (prefer exact SHA-256 match first)
    upload_sha256 = analysis.get("file_sha256")
    same_type_refs = [
        r
        for r in matching_references
        if r.document_type == norm_type and (r.board or None) == norm_board
    ]
    selected_ref: ReferenceDocument | None = None

    if explicit_reference_id is not None:
        selected_ref = next((r for r in same_type_refs if r.id == explicit_reference_id), None)
    elif same_type_refs:
        non_fallback = [r for r in same_type_refs if getattr(r, "reference_type", "") != "template_fallback"]
        pool = non_fallback if non_fallback else same_type_refs
        if upload_sha256:
            exact_hit = next((r for r in pool if getattr(r, "sha256_hash", None) == upload_sha256), None)
            if exact_hit is not None:
                selected_ref = exact_hit
        if selected_ref is None:
            best_score = -1.0
            for ref in pool:
                try:
                    ref_layout = json.loads(ref.layout_metrics_json or "{}")
                except json.JSONDecodeError:
                    ref_layout = {}
                sim = _cosine_similarity(
                    layout.get("thumbnail_32x32", []),
                    ref_layout.get("thumbnail_32x32", []),
                )
                bonus = 0.01 if getattr(ref, "is_system_reference", False) else 0.0
                if (sim + bonus) > best_score:
                    best_score = sim + bonus
                    selected_ref = ref

    exact_file_match = bool(
        selected_ref is not None
        and getattr(selected_ref, "reference_type", "") != "template_fallback"
        and upload_sha256
        and getattr(selected_ref, "sha256_hash", None) == upload_sha256
    )

    expected_code_type = get_expected_code_type(norm_type)
    expects_photo_area = category_has_photo_area(norm_type, norm_board)
    ref_qrs: list[dict[str, Any]] = []
    if selected_ref is not None:
        ref_qrs = json.loads(selected_ref.qr_payloads_json or "[]")

    qr_verification, qr_findings = _evaluate_qr_and_barcodes(
        qr_results,
        extracted_fields,
        raw_text,
        ref_qrs,
        expected_code_type=expected_code_type,
        institution_hint=(selected_ref.institution_name if selected_ref is not None else ""),
    )
    inconsistencies.extend(qr_findings)

    # Track per-element outcomes for structured checks (no vague "Not Available" labels)
    layout_mismatch_flag = False
    is_blurry_early = bool(
        visual.get("image_metrics", {}).get("blurry_image")
        or visual.get("image_metrics", {}).get("low_resolution")
    )
    photo_uncertain = bool(visual.get("photo_uncertain"))
    photo_placement_section: dict[str, Any] = {
        "applicable": expects_photo_area,
        "status": "Manual Review Required" if expects_photo_area else "Not Applicable for Category",
        "note": (
            "This document category does not use a standard student photograph area; placement comparison was skipped."
            if not expects_photo_area
            else "Photograph placement comparison pending."
        ),
    }

    if not expects_photo_area:
        photo_check_status = "Manual Review Required"
        photo_check_note = (
            "This document category does not use a standard student photograph area."
        )
    elif visual.get("photo_detected"):
        photo_check_status = "Manual Review Required"
        photo_check_note = (
            "A photograph region was detected; reference placement coordinates are required to compare positioning."
        )
    elif photo_uncertain or is_blurry_early:
        photo_check_status = "Manual Review Required"
        photo_check_note = (
            "Photograph region could not be reliably confirmed due to scan clarity or framing. Manual review is recommended."
        )
    else:
        photo_check_status = "Photograph Not Detected"
        photo_check_note = "No photograph region was detected on this document."
    photo_placement_section["status"] = photo_check_status if expects_photo_area else "Not Applicable for Category"
    if expects_photo_area:
        photo_placement_section["note"] = photo_check_note

    seal_logo_status = (
        "Manual Review Required"
        if (visual.get("seal_or_stamp_detected") or visual.get("header_emblem_detected"))
        else "Could Not Verify"
    )
    seal_logo_note = (
        "An institution logo or seal was detected; visual inspection is needed to confirm authenticity."
        if (visual.get("seal_or_stamp_detected") or visual.get("header_emblem_detected"))
        else "No clear institution logo or seal was detected."
    )
    text_align_status = (
        "Manual Review Required"
        if (has_baseline_issue or has_font_issue)
        else ("Matched" if visual.get("text_alignment", {}).get("analyzed") else "Could Not Verify")
    )
    text_align_note = (
        "Some text alignment or font size variation was detected in this document."
        if (has_baseline_issue or has_font_issue)
        else "Printed text lines appear evenly aligned."
    )

    if selected_ref is None:
        reference_comparison = {
            "reference_found": False,
            "genuine_reference_available": False,
            "template_fallback_used": False,
            "reference_status": "Reference Sample Not Available",
            "reference_id": None,
            "document_code": None,
            "institution_name": None,
            "document_version": None,
            "document_type": norm_type,
            "board": norm_board,
            "document_type_label": doc_label,
            "is_system_reference": False,
            "message": f"No reference document is available for {doc_label}.",
        }
    elif exact_file_match:
        # Exact file match across ALL document categories: clear any heuristic compression/OCR/typography noise
        inconsistencies = []
        layout_mismatch_flag = False
        text_align_status = "Matched"
        text_align_note = "Printed text lines and formatting match the reference document."
        if expects_photo_area:
            if visual.get("photo_detected"):
                photo_check_status = "Photograph Placement Matched"
                photo_check_note = "Photograph region placement and normalized dimensions match the reference document."
            else:
                photo_check_status = "Photograph Not Detected"
                photo_check_note = "No photograph region is present on this reference document."
            photo_placement_section["applicable"] = True
            photo_placement_section["status"] = photo_check_status
            photo_placement_section["note"] = photo_check_note
        if visual.get("seal_or_stamp_detected") or visual.get("header_emblem_detected"):
            seal_logo_status = "Matched"
            seal_logo_note = "Logo and seal placement match the reference."
        if expected_code_type == "qr" and qr_verification.get("qr_count", 0) > 0:
            qr_verification["qr_check_status"] = "QR Code Matched"
            qr_verification["match_outcome"] = "QR Information Matches"
            qr_verification["combined_code_status"] = "QR Code Matched"
        if expected_code_type == "barcode" and qr_verification.get("barcode_count", 0) > 0:
            qr_verification["barcode_check_status"] = "Barcode content matches printed student ID."
            qr_verification["scan_outcome"] = "Barcode detected and decoded."
            qr_verification["match_outcome"] = "Barcode content matches printed student ID."
            qr_verification["barcode_summary"] = (
                "Barcode detected and decoded. Barcode content matches printed student ID."
            )
            qr_verification["summary"] = qr_verification["barcode_summary"]
            qr_verification["combined_code_status"] = "Barcode content matches printed student ID."

        reference_comparison = {
            "reference_found": True,
            "genuine_reference_available": True,
            "exact_file_match": True,
            "template_fallback_used": False,
            "reference_status": "Verified Reference Match",
            "reference_id": selected_ref.id,
            "document_code": selected_ref.document_code,
            "institution_name": selected_ref.institution_name,
            "document_version": selected_ref.document_version,
            "document_type": norm_type,
            "board": norm_board,
            "document_type_label": doc_label,
            "is_system_reference": bool(getattr(selected_ref, "is_system_reference", False)),
            "layout_similarity": 1.0,
            "aspect_ratio_delta": 0.0,
            "institution_match": True,
            "reference_had_qr": len(ref_qrs) > 0,
            "message": "The uploaded document has passed the verification checks. No suspicious differences were identified.",
        }
    elif getattr(selected_ref, "reference_type", "") == "template_fallback":
        ref_layout = json.loads(selected_ref.layout_metrics_json or "{}")
        ref_meta = json.loads(selected_ref.extracted_fields_json or "{}")
        expected_keywords = [kw.lower() for kw in ref_meta.get("expected_keywords", [])]
        aspect_range = ref_layout.get("aspect_ratio_range", [0.65, 1.55])
        doc_aspect = float(layout.get("aspect_ratio") or 0.0)
        if doc_aspect > 0 and (doc_aspect < aspect_range[0] or doc_aspect > aspect_range[1]):
            layout_mismatch_flag = True
            inconsistencies.append(
                _make_issue(
                    category="aspect_ratio_deviation",
                    severity="high" if (doc_aspect > 2.0 or doc_aspect < 0.45) else "medium",
                    element="Page Proportions",
                    difference=f"Page proportions differ noticeably from the standard format for {doc_label}.",
                    reason="An altered or cropped page shape does not match the expected document format.",
                )
            )

        lower_text = raw_text.lower()
        matched_keywords = [kw for kw in expected_keywords if kw in lower_text]
        if expected_keywords and len(matched_keywords) == 0 and ocr_info.get("available"):
            inconsistencies.append(
                _make_issue(
                    category="institution_or_category_keyword_mismatch",
                    severity="high",
                    element="Institutional Header",
                    difference=f"Expected issuing board or document wording for {doc_label} was not found.",
                    reason="Official academic documents display fixed header wording matching their issuing board or institution.",
                )
            )

        reference_comparison = {
            "reference_found": False,
            "genuine_reference_available": False,
            "template_fallback_used": True,
            "reference_status": "Reference Sample Not Available",
            "reference_id": selected_ref.id,
            "document_code": selected_ref.document_code,
            "institution_name": selected_ref.institution_name,
            "document_version": selected_ref.document_version,
            "document_type": norm_type,
            "board": norm_board,
            "document_type_label": doc_label,
            "is_system_reference": True,
            "institution_match": bool(matched_keywords) if expected_keywords else None,
            "message": (
                f"An official reference sample is not yet available for {doc_label}, so only basic format checks were performed."
            ),
        }
    else:
        ref_layout = json.loads(selected_ref.layout_metrics_json or "{}")
        ref_elements = _load_reference_elements(selected_ref, ref_layout)
        try:
            ref_extracted_meta = json.loads(selected_ref.extracted_fields_json or "{}")
        except json.JSONDecodeError:
            ref_extracted_meta = {}
        ref_fields = ref_extracted_meta.get("fields") or {}
        ref_subject_marks = ref_extracted_meta.get("subject_marks") or {}
        ref_raw_text = getattr(selected_ref, "extracted_text", "") or ""

        # Determine if this uploaded test document corresponds to the SAME student as the genuine reference
        doc_qr_payload_set = {
            (c.get("payload") or "").strip().lower()
            for c in qr_results.get("codes", [])
            if _is_qr_code(c) and (c.get("payload") or "").strip() and not (c.get("payload") or "").strip().lower().startswith("http")
        }
        ref_qr_payload_set = {
            (c.get("payload") or "").strip().lower()
            for c in ref_qrs
            if _is_qr_code(c) and (c.get("payload") or "").strip() and not (c.get("payload") or "").strip().lower().startswith("http")
        }
        doc_reg_norm = re.sub(r"[^a-z0-9]", "", (extracted_fields.get("register_number") or "").lower())
        ref_reg_norm = re.sub(r"[^a-z0-9]", "", (ref_fields.get("register_number") or "").lower())

        shared_non_url_qr = bool(doc_qr_payload_set and ref_qr_payload_set and (doc_qr_payload_set & ref_qr_payload_set))
        matching_student_reg = bool(doc_reg_norm and ref_reg_norm and len(doc_reg_norm) >= 5 and doc_reg_norm == ref_reg_norm)
        is_same_student_reference = shared_non_url_qr or matching_student_reg

        layout_sim = round(
            _cosine_similarity(
                layout.get("thumbnail_32x32", []),
                ref_layout.get("thumbnail_32x32", []),
            ),
            3,
        )
        ref_aspect = float(ref_layout.get("aspect_ratio") or 0.0)
        doc_aspect = float(layout.get("aspect_ratio") or 0.0)
        aspect_delta = round(abs(doc_aspect - ref_aspect), 3) if ref_aspect > 0 else None

        # Check fixed issuing board / institution header only (never student-specific details)
        institution_match, inst_overlap = _evaluate_institution_match(
            selected_ref, norm_board, extracted_fields, raw_text, layout_sim=layout_sim
        )
        same_document_visual_match = bool(
            layout_sim >= 0.88
            and (aspect_delta is None or aspect_delta <= 0.05)
            and institution_match is not False
        )
        if same_document_visual_match:
            # Re-encoded JPEG/PNG/PDF exports of the exact same document naturally create minor
            # compression residuals or typography jitter; suppress those while preserving real QR/barcode/content checks
            inconsistencies = [
                inc
                for inc in inconsistencies
                if inc["category"]
                not in {
                    "localized_visual_anomaly",
                    "text_alignment_anomaly",
                    "font_size_anomaly",
                }
            ]
            if not inconsistencies:
                text_align_status = "Matched"
                text_align_note = "Printed text alignment and formatting align with the reference."

        # Student-specific record checks (runs ONLY when comparing against the same student's reference, never against generic templates)
        if is_same_student_reference:
            ref_name = (ref_fields.get("student_name") or "").strip()
            doc_name = (extracted_fields.get("student_name") or "").strip()
            already_flagged_name = any(inc["category"] == "qr_student_name_mismatch" for inc in inconsistencies)
            if ref_name and doc_name and not already_flagged_name:
                if not _fuzzy_name_matches_text(ref_name, doc_name, raw_text):
                    inconsistencies.append(
                        _make_issue(
                            category="student_name_reference_mismatch",
                            severity="high",
                            element="Printed Student Name",
                            difference="Student Name Mismatch – Printed student name differs from the student-specific genuine reference.",
                            reason="A verified student record retained on the same card must keep the same student name.",
                        )
                    )

            already_flagged_marks = any(inc["category"] == "qr_marks_mismatch" for inc in inconsistencies)
            ref_total = _extract_numeric_total(ref_fields.get("total_or_percentage"))
            doc_total = _extract_numeric_total(extracted_fields.get("total_or_percentage"))
            marks_mismatched = False
            if ref_total is not None and doc_total is not None and ref_total != doc_total and not already_flagged_marks:
                marks_mismatched = True
                inconsistencies.append(
                    _make_issue(
                        category="marks_reference_mismatch",
                        severity="high",
                        element="Marks",
                        difference="Marks Mismatch – Printed total marks differ from the corresponding genuine reference.",
                        reason="Changed total marks on the same student's marks card require manual review.",
                    )
                )

            doc_subject_marks = extracted_info.get("subject_marks") or {}
            if ref_subject_marks and doc_subject_marks and not marks_mismatched and not already_flagged_marks:
                changed_subjects = [
                    subj
                    for subj, r_score in ref_subject_marks.items()
                    if subj in doc_subject_marks and int(doc_subject_marks[subj]) != int(r_score)
                ]
                if changed_subjects:
                    inconsistencies.append(
                        _make_issue(
                            category="subject_marks_reference_mismatch",
                            severity="high",
                            element="Marks",
                            difference="Marks Mismatch – Subject marks differ from the corresponding genuine reference.",
                            reason="One or more subject marks differ from the verified marks card for this student.",
                        )
                    )

        if institution_match is False and ocr_info.get("available"):
            inconsistencies.append(
                _make_issue(
                    category="institution_mismatch",
                    severity="high",
                    element="Issuing Institution Title",
                    difference=f"The issuing board or institution name does not match '{selected_ref.institution_name}'.",
                    reason="A genuine document must match the fixed board or institution name on the reference.",
                )
            )

        # A. Page proportions
        if aspect_delta is not None and aspect_delta > 0.25:
            layout_mismatch_flag = True
            inconsistencies.append(
                _make_issue(
                    category="aspect_ratio_deviation",
                    severity="high" if aspect_delta > 0.5 else "medium",
                    element="Page Proportions",
                    difference="Page proportions differ from the reference document.",
                    reason="Cropped, stretched, or mismatched page proportions indicate the layout differs from the standard reference.",
                )
            )

        # B. Document border thickness
        doc_border = doc_elements.get("border") or {}
        ref_border = ref_elements.get("border") or {}
        if not same_document_visual_match and doc_border.get("has_border") and ref_border.get("has_border"):
            doc_bt = float(doc_border.get("thickness_norm", 0.0))
            ref_bt = float(ref_border.get("thickness_norm", 0.0))
            if ref_bt > 0 and abs(doc_bt - ref_bt) > max(0.008, ref_bt * 0.75):
                layout_mismatch_flag = True
                inconsistencies.append(
                    _make_issue(
                        category="border_thickness_mismatch",
                        severity="medium",
                        element="Document Border",
                        difference="Border thickness differs from the reference.",
                        reason="Differences in border width can indicate an edited template or reprinted frame.",
                    )
                )

        # C. Photograph placement & bounding-box dimensions ONLY (never comparing faces, identities, colors, or pixel content)
        doc_photos = doc_elements.get("photos") or []
        ref_photos = ref_elements.get("photos") or []
        if expects_photo_area or ref_photos:
            photo_placement_section["applicable"] = True
            if doc_photos and ref_photos:
                d_photo, r_photo, photo_dist = _closest_element_pair(doc_photos, ref_photos)
                d_w = float(d_photo.get("w", 0))
                d_h = float(d_photo.get("h", 0))
                r_w = max(1e-6, float(r_photo.get("w", 0)))
                r_h = max(1e-6, float(r_photo.get("h", 0)))
                d_area = d_w * d_h
                r_area = max(1e-6, r_w * r_h)
                w_ratio = d_w / r_w
                h_ratio = d_h / r_h
                area_ratio = d_area / r_area

                photo_issues: list[str] = []
                # Tolerate minor camera alignment, scanning shifts, and bounding-box margin variations
                if photo_dist > 0.16:
                    photo_issues.append("position")
                    inconsistencies.append(
                        _make_issue(
                            category="photo_position_mismatch",
                            severity="medium",
                            element="Photograph Placement",
                            difference="Normalized photograph position differs from the reference placement box.",
                            reason="Verify that the photograph box aligns with the expected layout region.",
                        )
                    )
                if w_ratio < 0.55 or w_ratio > 1.80 or h_ratio < 0.55 or h_ratio > 1.80 or area_ratio < 0.50 or area_ratio > 2.00:
                    photo_issues.append("bounding-box dimensions")
                    inconsistencies.append(
                        _make_issue(
                            category="photo_size_mismatch",
                            severity="medium",
                            element="Photograph Placement",
                            difference="Normalized photograph bounding-box dimensions differ from the reference frame.",
                            reason="A significantly larger or smaller photograph frame compared to the reference requires review.",
                        )
                    )

                if photo_issues:
                    photo_check_status = "Photograph Placement Mismatch"
                    photo_check_note = (
                        f"Photograph {' and '.join(photo_issues)} differ from the reference (only placement and size are compared; photograph contents are not compared)."
                    )
                else:
                    # Compare photograph appearance ONLY when comparing against the same student's genuine reference
                    photo_replaced = False
                    if is_same_student_reference and d_photo.get("patch_16x16") and r_photo.get("patch_16x16"):
                        patch_sim = _cosine_similarity(d_photo["patch_16x16"], r_photo["patch_16x16"])
                        if patch_sim < 0.80:
                            photo_replaced = True
                            inconsistencies.append(
                                _make_issue(
                                    category="photo_appearance_mismatch",
                                    severity="high",
                                    element="Photograph",
                                    difference="Photograph – Visual difference detected against student-specific reference.",
                                    reason="The photograph inside the card differs significantly from the verified reference for this same student.",
                                )
                            )
                    if photo_replaced:
                        photo_check_status = "Manual Review Required"
                        photo_check_note = "Photograph differs significantly from the corresponding student-specific reference."
                    else:
                        photo_check_status = "Photograph Placement Matched"
                        photo_check_note = (
                            "Normalized photograph placement and bounding-box dimensions match the reference (student photograph contents are not compared)."
                        )
            elif ref_photos and not doc_photos:
                if is_blurry_early or photo_uncertain:
                    photo_check_status = "Manual Review Required"
                    photo_check_note = (
                        "The reference has a photograph placement box, but one could not be reliably detected due to scan clarity."
                    )
                else:
                    photo_check_status = "Photograph Not Detected"
                    photo_check_note = (
                        "Photograph Not Detected where the genuine reference document expects a photograph."
                    )
                    inconsistencies.append(
                        _make_issue(
                            category="photo_missing_or_unconfirmed",
                            severity="medium",
                            element="Photograph Placement",
                            difference="No photograph region was detected in the expected reference placement area.",
                            reason="A missing or obscured photograph area requires manual review.",
                        )
                    )
            else:
                # Document may have a photo (or neither), but reference placement coordinates were unavailable
                photo_check_status = "Manual Review Required"
                photo_check_note = (
                    "Reference photograph placement coordinates are not available for automated placement comparison. Manual review is required."
                )

            photo_placement_section["status"] = photo_check_status
            photo_placement_section["note"] = photo_check_note

        # D. Institution logo position (ignore minor header contour splits when full-page similarity >= 0.90)
        doc_logos = doc_elements.get("logos") or []
        ref_logos = ref_elements.get("logos") or []
        logo_mismatch = False
        if not same_document_visual_match and doc_logos and ref_logos:
            _, _, logo_dist = _closest_element_pair(doc_logos, ref_logos)
            if logo_dist > 0.15:
                logo_mismatch = True
                layout_mismatch_flag = True
                inconsistencies.append(
                    _make_issue(
                        category="logo_position_mismatch",
                        severity="medium",
                        element="Institution Logo",
                        difference="Institution logo position differs from the reference.",
                        reason="An official emblem or logo should remain in a fixed position in the document header.",
                    )
                )

        # E. Official seal position or ink appearance
        doc_seals = doc_elements.get("seals") or []
        ref_seals = ref_elements.get("seals") or []
        seal_mismatch = False
        if doc_seals and ref_seals:
            d_seal, r_seal, seal_dist = _closest_element_pair(doc_seals, ref_seals)
            hue_diff = _circular_hue_distance(float(d_seal.get("hue", 0.0)), float(r_seal.get("hue", 0.0)))
            if seal_dist > 0.18 or hue_diff > 35.0:
                seal_mismatch = True
                layout_mismatch_flag = True
                inconsistencies.append(
                    _make_issue(
                        category="seal_mismatch",
                        severity="medium",
                        element="Official Seal",
                        difference="Seal position or appearance differs from the reference.",
                        reason="Shifted placement or a noticeably different ink color on the official seal requires manual review.",
                    )
                )

        if logo_mismatch or seal_mismatch:
            seal_logo_status = "Mismatch Found"
            seal_logo_note = "Institution logo or seal placement differs from the reference."
        elif (doc_logos and ref_logos) or (doc_seals and ref_seals) or (same_document_visual_match and (doc_logos or doc_seals)):
            seal_logo_status = "Matched"
            seal_logo_note = "Logo and seal placement align with the reference; visual inspection is still advised."
        elif doc_logos or doc_seals or ref_logos or ref_seals:
            seal_logo_status = "Manual Review Required"
            seal_logo_note = "Logo or seal elements could not be paired automatically with the reference; check visually."

        # F. QR code or barcode positions vs reference (strictly matching category's expected code type)
        if expected_code_type == "qr":
            doc_qr_pos = doc_elements.get("qrs") or []
            ref_qr_pos = ref_elements.get("qrs") or []
            if doc_qr_pos and ref_qr_pos:
                _, _, qr_dist = _closest_element_pair(doc_qr_pos, ref_qr_pos)
                if qr_dist > 0.16:
                    layout_mismatch_flag = True
                    qr_verification["qr_check_status"] = "QR Code Mismatch – Manual Review Required"
                    qr_verification["combined_code_status"] = "QR Code Mismatch – Manual Review Required"
                    inconsistencies.append(
                        _make_issue(
                            category="qr_position_mismatch",
                            severity="medium",
                            element="QR Code Position",
                            difference="QR code position differs from the reference.",
                            reason="The QR code sits in a different area than on the standard reference layout.",
                        )
                    )
        else:
            doc_bc_pos = doc_elements.get("barcodes") or []
            ref_bc_pos = ref_elements.get("barcodes") or []
            if not same_document_visual_match and doc_bc_pos and ref_bc_pos:
                _, _, bc_dist = _closest_element_pair(doc_bc_pos, ref_bc_pos)
                if bc_dist > 0.30:
                    layout_mismatch_flag = True
                    inconsistencies.append(
                        _make_issue(
                            category="barcode_position_mismatch",
                            severity="medium",
                            element="Barcode Position",
                            difference="Barcode placement appears in a noticeably different zone from the reference layout.",
                            reason="The barcode sits in a different area than on the reference identity card template.",
                        )
                    )

        # G. Text block alignment & font size vs reference
        doc_tl = doc_elements.get("text_layout") or {}
        ref_tl = ref_elements.get("text_layout") or {}
        if not same_document_visual_match and doc_tl.get("line_count", 0) >= 3 and ref_tl.get("line_count", 0) >= 3:
            margin_diff = abs(float(doc_tl.get("body_left_margin_norm", 0.0)) - float(ref_tl.get("body_left_margin_norm", 0.0)))
            if margin_diff > 0.12 and not has_baseline_issue:
                layout_mismatch_flag = True
                text_align_status = "Mismatch Found"
                text_align_note = "Body text block alignment differs from the reference."
                inconsistencies.append(
                    _make_issue(
                        category="text_block_margin_mismatch",
                        severity="medium",
                        element="Text Block Alignment",
                        difference="Text block alignment differs from the reference.",
                        reason="Shifted text columns or margins may indicate re-typed or altered document sections.",
                    )
                )
            ref_fh = float(ref_tl.get("body_font_height_norm", 0.0))
            doc_fh = float(doc_tl.get("body_font_height_norm", 0.0))
            if ref_fh > 0 and doc_fh > 0:
                fh_ratio = doc_fh / ref_fh
                if (fh_ratio > 1.6 or fh_ratio < 0.62) and not has_font_issue:
                    layout_mismatch_flag = True
                    text_align_status = "Mismatch Found"
                    text_align_note = "Printed font size differs noticeably from the reference."
                    inconsistencies.append(
                        _make_issue(
                            category="reference_font_size_mismatch",
                            severity="medium",
                            element="Font Size and Style",
                            difference="Font size in the document body differs noticeably from the reference.",
                            reason="Different font sizing compared to the standard template may indicate replaced text.",
                        )
                    )

        # H. Specific regional structure difference if overall layout similarity is very low
        if layout_sim < 0.25 and not visual["image_metrics"].get("blurry_image"):
            layout_mismatch_flag = True
            header_delta = abs(float(layout.get("header_edge_density", 0.0)) - float(ref_layout.get("header_edge_density", 0.0)))
            body_delta = abs(float(layout.get("body_edge_density", 0.0)) - float(ref_layout.get("body_edge_density", 0.0)))
            footer_delta = abs(float(layout.get("footer_edge_density", 0.0)) - float(ref_layout.get("footer_edge_density", 0.0)))
            section_name, section_diff = max(
                [
                    ("Institutional Header", "The institutional header layout differs noticeably from the reference."),
                    ("Body Layout", "The main body table or text layout differs noticeably from the reference."),
                    ("Footer and Signature Area", "The footer, signature, or bottom seal area differs noticeably from the reference."),
                ],
                key=lambda item: header_delta if item[0] == "Institutional Header" else (body_delta if item[0] == "Body Layout" else footer_delta),
            )
            inconsistencies.append(
                _make_issue(
                    category="section_structure_mismatch",
                    severity="high",
                    element=section_name,
                    difference=section_diff,
                    reason="A major structural difference in this section suggests the document layout does not match the reference template.",
                )
            )

        ref_expected_qrs = [c for c in ref_qrs if _is_qr_code(c)]
        if expected_code_type == "qr" and not same_document_visual_match and len(ref_expected_qrs) > 0 and qr_verification.get("qr_count", 0) == 0 and not qr_results.get("qr_region_detected"):
            inconsistencies.append(
                _make_issue(
                    category="missing_expected_qr",
                    severity="medium",
                    element="QR Code",
                    difference="The reference document includes a QR code, but none was detected on this upload.",
                    reason="Missing expected verification codes should be checked manually against an official copy.",
                )
            )

        reference_comparison = {
            "reference_found": True,
            "genuine_reference_available": True,
            "template_fallback_used": False,
            "reference_status": "Compared Against Reference",
            "reference_id": selected_ref.id,
            "document_code": selected_ref.document_code,
            "institution_name": selected_ref.institution_name,
            "document_version": selected_ref.document_version,
            "document_type": norm_type,
            "board": norm_board,
            "document_type_label": doc_label,
            "is_system_reference": bool(getattr(selected_ref, "is_system_reference", False)),
            "layout_similarity": layout_sim,
            "aspect_ratio_delta": aspect_delta,
            "institution_match": institution_match,
            "reference_had_qr": len(ref_qrs) > 0,
            "message": "Document structure and expected layout features were checked against the category reference.",
        }

    # 3. Determine final preliminary screening outcome
    is_blurry = bool(visual["image_metrics"].get("blurry_image") or visual["image_metrics"].get("low_resolution"))
    has_high_severity = any(item["severity"] == "high" for item in inconsistencies)
    has_medium_count = sum(1 for item in inconsistencies if item["severity"] == "medium")

    ai_section = ai_analysis or {
        "performed": False,
        "cached": False,
        "status": AI_STATUS_UNAVAILABLE,
        "headline": AI_STATUS_UNAVAILABLE,
        "summary": "Optional AI Content Analysis was not selected for this verification.",
        "pages_analyzed": 0,
    }
    if exact_file_match:
        # Exact original reference match never triggers external override or false mismatch
        ai_section = {
            "performed": False,
            "cached": False,
            "status": AI_STATUS_REFERENCE_CONFIRMED,
            "headline": AI_STATUS_REFERENCE_CONFIRMED,
            "summary": (
                "The uploaded document matches the verified reference copy. "
                "No differences were identified during document comparison."
            ),
            "pages_analyzed": 0,
        }
    raw_ai_status = str(ai_section.get("status") or "").strip()
    ai_flagged = (not exact_file_match) and (
        raw_ai_status == AI_STATUS_MANIPULATED
        or "manipulated content detected" in raw_ai_status.lower()
        or "manipulation detected" in raw_ai_status.lower()
        and "no ai" not in raw_ai_status.lower()
    )

    if exact_file_match:
        status = VerificationStatus.CONSISTENT.value
    elif has_high_severity or (has_medium_count >= 2 and not is_blurry):
        status = VerificationStatus.SUSPICIOUS.value
    elif not reference_comparison["reference_found"]:
        status = VerificationStatus.INCONCLUSIVE.value
    elif is_blurry and has_medium_count >= 1:
        # Uncertain blurry scan should prompt Manual Review Required rather than flagging as fake
        status = VerificationStatus.INCONCLUSIVE.value
    elif not ocr_info.get("available") and not pdf_diag.get("has_embedded_text"):
        status = VerificationStatus.INCONCLUSIVE.value
    elif is_blurry and len(extracted_fields) == 0:
        status = VerificationStatus.INCONCLUSIVE.value
    elif len(inconsistencies) == 1:
        status = VerificationStatus.INCONCLUSIVE.value
    elif len(raw_text) < 25:
        status = VerificationStatus.INCONCLUSIVE.value
    elif ai_flagged:
        # Do not mark a structurally consistent document as fake solely from AI detector; flag for manual review
        status = VerificationStatus.INCONCLUSIVE.value
    else:
        status = VerificationStatus.CONSISTENT.value

    status_label = (
        "Correct – No Mismatches Detected"
        if (exact_file_match and status == VerificationStatus.CONSISTENT.value)
        else STATUS_LABELS[status]
    )

    # 4. Build clean plain-English Verification Checks (no student-detail comparisons)
    clarity_message = (
        "The uploaded scan is slightly blurry or low-resolution, which may limit automated element detection."
        if is_blurry
        else "The uploaded document scan is clear enough for automated screening."
    )

    if layout_mismatch_flag:
        layout_status = "Mismatch Found"
        layout_note = "One or more fixed layout elements differ from the reference; see Issues Found below."
    elif not exact_file_match and any(inc["category"] == "localized_visual_anomaly" for inc in inconsistencies):
        layout_status = "Manual Review Required"
        layout_note = "Unusual surface differences were detected and should be checked visually."
    elif reference_comparison["reference_found"]:
        layout_status = "Matched"
        layout_note = "Fixed page structure and proportions align with the reference document."
    else:
        layout_status = "Could Not Verify"
        layout_note = "No genuine reference sample is available for full structural comparison."

    if not reference_comparison["reference_found"]:
        ref_check_status = "Manual Review Required" if not reference_comparison.get("template_fallback_used") else "Could Not Verify"
        ref_check_note = "Reference sample not available for this document category."
    elif status == VerificationStatus.CONSISTENT.value:
        ref_check_status = "Matched"
        ref_check_note = "The uploaded document passed reference comparison checks with no suspicious differences."
    elif layout_mismatch_flag:
        ref_check_status = "Mismatch Found"
        ref_check_note = "Specific fixed-element differences were found when comparing against the reference."
    else:
        ref_check_status = "Manual Review Required"
        ref_check_note = "Comparison completed with items requiring human review."

    verification_checks = [
        {"check": "Document Proportions & Structure", "status": layout_status, "note": layout_note},
    ]
    if photo_placement_section.get("applicable"):
        verification_checks.append(
            {"check": "Photograph Placement", "status": photo_check_status, "note": photo_check_note}
        )
    verification_checks.extend(
        [
            {"check": "Institution Logo & Seal", "status": seal_logo_status, "note": seal_logo_note},
            {"check": "Text Alignment & Font Formatting", "status": text_align_status, "note": text_align_note},
        ]
    )
    if qr_verification.get("show_qr_section", True):
        verification_checks.append(
            {"check": "QR Code", "status": qr_verification["qr_check_status"], "note": qr_verification["summary"]}
        )
    verification_checks.append(
        {"check": "Barcode", "status": qr_verification["barcode_check_status"], "note": qr_verification["barcode_summary"]}
    )
    verification_checks.append(
        {"check": "Reference Document Comparison", "status": ref_check_status, "note": ref_check_note}
    )

    # 5. Simple 2-3 sentence Explanation & clear Recommendation
    if status == VerificationStatus.CONSISTENT.value:
        explanation = (
            "The uploaded document has passed the verification checks. "
            "No suspicious differences were identified."
        )
        recommendation = (
            "Preliminary screening found no suspicious differences. For official admissions, employment, or legal decisions, "
            "confirm the document directly with the issuing board, school, or university."
        )
    elif status == VerificationStatus.SUSPICIOUS.value:
        first_diff = inconsistencies[0].get("difference") if inconsistencies else "Specific differences were found."
        explanation = (
            f"Automated screening found specific structural or verification differences on this {doc_label} that require review. "
            f"{first_diff}"
        )
        recommendation = (
            "Do not accept this document based on automated screening alone. Review the specific differences listed below and "
            "confirm the record directly with the issuing board or institution."
        )
    else:
        if not reference_comparison["reference_found"]:
            explanation = (
                f"A genuine reference sample is not currently available for {doc_label}, so a full fixed-element comparison could not be completed. "
                "The result is therefore inconclusive."
            )
            recommendation = (
                "Compare this document manually against an official original, or add a genuine reference sample to the Reference Library."
            )
        elif ai_flagged and not inconsistencies:
            explanation = (
                f"Fixed document elements aligned with expectations for this {doc_label}, however AI Content Analysis reported: "
                "Possible AI-Generated or Manipulated Content Detected – Manual Review Required. Because an AI detection result alone does not prove a document is fake, manual review is required."
            )
            recommendation = (
                "Inspect the document carefully and confirm the student record directly with the issuing board or university before accepting it."
            )
        else:
            explanation = (
                f"Some checks on this {doc_label} could not be confirmed due to scan clarity or a single minor observation. "
                "Automated screening cannot make a conclusive determination."
            )
            recommendation = (
                "Upload a clearer scan or perform a manual verification directly with the issuing institution."
            )

    if ai_flagged and status == VerificationStatus.SUSPICIOUS.value:
        explanation = (
            f"{explanation} In addition, AI Content Analysis reported: "
            "Possible AI-Generated or Manipulated Content Detected – Manual Review Required."
        )

    # Text-only report metadata with NO student-specific personal information
    user_report = {
        "clarity_message": clarity_message,
        "document_information": {
            "document_type": DOCUMENT_TYPE_META_LABEL(norm_type),
            "board_or_institution": (
                doc_label if norm_board else (reference_comparison.get("institution_name") or "Not Specified")
            ),
            "reference_used": (
                "Category Reference Available"
                if reference_comparison.get("reference_found")
                else "Reference Sample Not Available"
            ),
        },
        "verification_checks": verification_checks,
        "photograph_placement": photo_placement_section,
        "qr_verification": qr_verification,
        "ai_content_analysis": ai_section,
        "issues_found": [
            {
                "element": item["element"],
                "difference": item["difference"],
                "reason": item["reason"],
                "severity": item["severity"],
            }
            for item in inconsistencies
        ],
        "overall_result": status_label,
        "explanation": explanation,
        "recommendation": recommendation,
    }

    reference_comparison["user_report"] = user_report

    return {
        "status": status,
        "status_label": status_label,
        "reference_comparison": reference_comparison,
        "inconsistencies": inconsistencies,
        "explanation": explanation,
    }


def DOCUMENT_TYPE_META_LABEL(norm_type: str) -> str:
    return get_document_display_label(norm_type, None)
