import hashlib
import io
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

import cv2
import pymupdf as fitz
import numpy as np
import pytesseract
import zxingcpp
from PIL import Image, ImageOps

from app.config import discover_tesseract_cmd, settings
from app.constants import get_expected_code_type
from app.services.field_extractor import extract_academic_fields


def _load_document_image(file_path: Path, mime_type: str) -> tuple[np.ndarray, dict[str, Any]]:
    """
    Load an image (BGR) from JPG/PNG or render pages of a PDF via PyMuPDF.
    Returns (primary_bgr_image, pdf_metadata) with extra pages included for multi-page QR/barcode scans.
    """
    pdf_meta: dict[str, Any] = {
        "is_pdf": mime_type == "application/pdf",
        "page_count": 1,
        "embedded_text": "",
        "extra_pages_bgr": [],
    }

    if mime_type == "application/pdf":
        with fitz.open(str(file_path)) as doc:
            pdf_meta["page_count"] = doc.page_count
            pages_to_scan = min(doc.page_count, 5)
            embedded_chunks: list[str] = []
            primary_bgr: np.ndarray | None = None
            extra_pages: list[np.ndarray] = []

            for page_idx in range(pages_to_scan):
                page = doc[page_idx]
                page_txt = (page.get_text("text") or "").strip()
                if page_txt:
                    embedded_chunks.append(page_txt)
                pix = page.get_pixmap(dpi=240, alpha=False)
                img_array = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, pix.n)
                bgr_page = cv2.cvtColor(img_array, cv2.COLOR_RGB2BGR)
                if page_idx == 0:
                    primary_bgr = bgr_page
                else:
                    extra_pages.append(bgr_page)

            pdf_meta["embedded_text"] = "\n".join(embedded_chunks)
            pdf_meta["extra_pages_bgr"] = extra_pages
            if primary_bgr is None:
                raise ValueError("PDF contains no renderable pages.")
            return primary_bgr, pdf_meta

    with Image.open(file_path) as pil_img:
        pil_img = ImageOps.exif_transpose(pil_img).convert("RGB")
        rgb = np.array(pil_img)
        bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
        return bgr, pdf_meta


def _resize_for_analysis(bgr: np.ndarray, max_dim: int = 1800) -> np.ndarray:
    h, w = bgr.shape[:2]
    scale = min(1.0, max_dim / float(max(h, w)))
    if scale < 1.0:
        return cv2.resize(bgr, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)
    return bgr.copy()


def _preprocess_for_ocr(bgr: np.ndarray) -> tuple[np.ndarray, dict[str, Any]]:
    """Apply OpenCV preprocessing (grayscale, denoise, CLAHE, deskew estimate, sharpness)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    brightness = float(np.mean(gray))
    contrast = float(np.std(gray))

    denoised = cv2.fastNlMeansDenoising(gray, None, h=8, templateWindowSize=7, searchWindowSize=21)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    enhanced = clahe.apply(denoised)

    # Estimate skew angle using text foreground points
    inv = cv2.threshold(enhanced, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    coords = np.column_stack(np.where(inv > 0))
    skew_angle = 0.0
    if len(coords) > 200:
        rect = cv2.minAreaRect(coords)
        angle = rect[-1]
        if angle < -45:
            angle = -(90 + angle)
        else:
            angle = -angle
        if abs(angle) <= 15.0:
            skew_angle = round(float(angle), 2)

    # Deskew gently if tilt is noticeable (1.0 - 12.0 deg)
    ocr_ready = enhanced
    if 1.0 <= abs(skew_angle) <= 12.0:
        h, w = enhanced.shape[:2]
        center = (w // 2, h // 2)
        matrix = cv2.getRotationMatrix2D(center, skew_angle, 1.0)
        ocr_ready = cv2.warpAffine(
            enhanced,
            matrix,
            (w, h),
            flags=cv2.INTER_CUBIC,
            borderMode=cv2.BORDER_REPLICATE,
        )

    metrics = {
        "width": int(bgr.shape[1]),
        "height": int(bgr.shape[0]),
        "aspect_ratio": round(bgr.shape[1] / max(1, bgr.shape[0]), 4),
        "sharpness_laplacian": round(sharpness, 2),
        "mean_brightness": round(brightness, 2),
        "contrast_std": round(contrast, 2),
        "estimated_skew_deg": skew_angle,
        "low_resolution": bool(bgr.shape[1] < 600 or bgr.shape[0] < 400),
        "blurry_image": bool(sharpness < 45.0),
    }
    return ocr_ready, metrics


def _run_tesseract_ocr(ocr_img: np.ndarray) -> dict[str, Any]:
    """Run Tesseract OCR and extract text plus average word confidence."""
    cmd = discover_tesseract_cmd()
    if not cmd:
        return {
            "available": False,
            "status": "tesseract_unavailable",
            "version": None,
            "text": "",
            "mean_confidence": None,
            "word_count": 0,
            "error": "Tesseract OCR executable is not installed on the host.",
        }

    pytesseract.pytesseract.tesseract_cmd = cmd
    try:
        version = str(pytesseract.get_tesseract_version())
        text_psm6 = pytesseract.image_to_string(ocr_img, config="--oem 3 --psm 6")
        data = pytesseract.image_to_data(ocr_img, config="--oem 3 --psm 6", output_type=pytesseract.Output.DICT)
        confs: list[float] = []
        words: list[str] = []
        for word, conf in zip(data.get("text", []), data.get("conf", [])):
            w = (word or "").strip()
            try:
                c = float(conf)
            except (ValueError, TypeError):
                c = -1.0
            if w and c >= 0:
                words.append(w)
                confs.append(c)

        # Fallback sparse pass if PSM 6 yielded very little text
        final_text = text_psm6.strip()
        if len(final_text) < 40:
            text_psm11 = pytesseract.image_to_string(ocr_img, config="--oem 3 --psm 11").strip()
            if len(text_psm11) > len(final_text):
                final_text = text_psm11

        mean_conf = round(sum(confs) / len(confs), 2) if confs else 0.0
        return {
            "available": True,
            "status": "ok",
            "version": version,
            "text": final_text,
            "mean_confidence": mean_conf,
            "word_count": len(words),
            "word_data": data,
            "error": None,
        }
    except Exception as exc:
        return {
            "available": False,
            "status": "tesseract_error",
            "version": None,
            "text": "",
            "mean_confidence": None,
            "word_count": 0,
            "word_data": None,
            "error": str(exc),
        }


def _analyze_text_alignment(word_data: dict | None, img_height: int) -> dict[str, Any]:
    """Evaluate line baseline jitter and font-height consistency across extracted OCR words."""
    if not word_data:
        return {"analyzed": False, "line_count": 0, "anomalies": []}

    lines: dict[tuple[int, int, int], list[dict[str, int]]] = {}
    texts = word_data.get("text", [])
    confs = word_data.get("conf", [])
    lefts = word_data.get("left", [])
    tops = word_data.get("top", [])
    widths = word_data.get("width", [])
    heights = word_data.get("height", [])
    blocks = word_data.get("block_num", [])
    pars = word_data.get("par_num", [])
    line_nums = word_data.get("line_num", [])

    for idx in range(len(texts)):
        word = (texts[idx] or "").strip()
        try:
            conf = float(confs[idx])
        except (ValueError, TypeError):
            conf = -1.0
        if len(word) < 2 or conf < 40:
            continue
        key = (int(blocks[idx]), int(pars[idx]), int(line_nums[idx]))
        lines.setdefault(key, []).append(
            {
                "left": int(lefts[idx]),
                "top": int(tops[idx]),
                "width": int(widths[idx]),
                "height": int(heights[idx]),
            }
        )

    body_lines: list[dict[str, Any]] = []
    for words in lines.values():
        if len(words) < 2:
            continue
        mean_top = float(np.mean([w["top"] for w in words]))
        if mean_top < img_height * 0.20:
            continue
        med_h = float(np.median([w["height"] for w in words]))
        baselines = [w["top"] + w["height"] for w in words]
        jitter = float(np.std(baselines))
        min_x = min(w["left"] for w in words)
        min_y = min(w["top"] for w in words)
        max_x = max(w["left"] + w["width"] for w in words)
        max_y = max(w["top"] + w["height"] for w in words)
        body_lines.append(
            {
                "median_height": med_h,
                "baseline_jitter": jitter,
                "bbox": [min_x, min_y, max_x - min_x, max_y - min_y],
            }
        )

    anomalies: list[dict[str, Any]] = []
    if len(body_lines) >= 3:
        global_med_h = float(np.median([ln["median_height"] for ln in body_lines]))
        for ln in body_lines:
            if ln["baseline_jitter"] > max(16.0, ln["median_height"] * 0.72):
                anomalies.append(
                    {
                        "type": "text_baseline_misalignment",
                        "bbox": ln["bbox"],
                        "score": round(ln["baseline_jitter"], 2),
                        "description": (
                            "Some text on this line appears unevenly aligned, which may be caused by editing or scanning distortion."
                        ),
                    }
                )
            elif global_med_h > 8.0 and (ln["median_height"] > global_med_h * 3.2 or ln["median_height"] < global_med_h * 0.25):
                anomalies.append(
                    {
                        "type": "text_size_outlier",
                        "bbox": ln["bbox"],
                        "score": round(ln["median_height"], 2),
                        "description": (
                            "The text size on this line differs noticeably from the surrounding document text."
                        ),
                    }
                )

    return {
        "analyzed": True,
        "line_count": len(body_lines),
        "body_lines": body_lines,
        "anomalies": anomalies[:4],
    }


def _is_qr_format(fmt: str | None) -> bool:
    clean = (fmt or "").strip().lower()
    return any(tok in clean for tok in ("qr", "microqr", "rmqr"))


def _iou(box_a: list[int], box_b: list[int]) -> float:
    ax, ay, aw, ah = box_a
    bx, by, bw, bh = box_b
    x1 = max(ax, bx)
    y1 = max(ay, by)
    x2 = min(ax + aw, bx + bw)
    y2 = min(ay + ah, by + bh)
    inter = max(0, x2 - x1) * max(0, y2 - y1)
    if inter <= 0:
        return 0.0
    union = aw * ah + bw * bh - inter
    return inter / max(1, union)


def _find_qr_candidate_boxes(bgr: np.ndarray) -> list[tuple[int, int, int, int]]:
    """Locate dense square/rectangular regions and grid tiles likely to hold small or blurred QR codes."""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (3, 3), 0)
    grad = cv2.morphologyEx(blur, cv2.MORPH_GRADIENT, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)))
    _, bw = cv2.threshold(grad, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    closed = cv2.morphologyEx(bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (9, 9)), iterations=2)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    candidates: list[tuple[int, int, int, int, int]] = []
    min_dim = min(h, w)
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        aspect = cw / max(1, ch)
        if 0.6 <= aspect <= 3.5 and (min_dim * 0.035) <= cw <= (w * 0.55) and (min_dim * 0.035) <= ch <= (h * 0.45):
            patch = bw[y : y + ch, x : x + cw]
            if float(np.mean(patch > 0)) >= 0.22:
                pad = max(16, int(max(cw, ch) * 0.25))
                x1, y1 = max(0, x - pad), max(0, y - pad)
                x2, y2 = min(w, x + cw + pad), min(h, y + ch + pad)
                candidates.append((cw * ch, x1, y1, x2, y2))

    candidates.sort(reverse=True)
    boxes: list[tuple[int, int, int, int]] = [(x1, y1, x2, y2) for _, x1, y1, x2, y2 in candidates[:6]]

    # Add overlapping 3x3 grid tiles so small QRs in corners/headers/footers are always cropped and zoomed
    for ry in (0.0, 0.30, 0.55):
        for rx in (0.0, 0.30, 0.55):
            x1, y1 = int(w * rx), int(h * ry)
            x2, y2 = min(w, int(w * (rx + 0.45))), min(h, int(h * (ry + 0.45)))
            boxes.append((x1, y1, x2, y2))

    return boxes


def _is_plausible_barcode_quad(gray_img: np.ndarray, pts: np.ndarray | None) -> bool:
    """Confirm a candidate 1D barcode box has straight parallel bar stripes (not plain printed text)."""
    if pts is None or len(pts) < 4:
        return False
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    h, w = gray_img.shape[:2]
    x1 = max(0, int(min(xs)))
    y1 = max(0, int(min(ys)))
    x2 = min(w, int(max(xs)))
    y2 = min(h, int(max(ys)))
    bw = x2 - x1
    bh = y2 - y1
    if max(bw, bh) < 36 or min(bw, bh) < 16:
        return False
    patch = gray_img[y1:y2, x1:x2].astype(np.float32)
    if patch.size == 0 or float(np.std(patch)) < 18.0:
        return False

    if bw >= bh:
        top_band = np.mean(patch[max(0, int(bh * 0.20)) : max(1, int(bh * 0.36)), :], axis=0)
        bot_band = np.mean(patch[max(0, int(bh * 0.64)) : max(1, int(bh * 0.80)), :], axis=0)
    else:
        top_band = np.mean(patch[:, max(0, int(bw * 0.20)) : max(1, int(bw * 0.36))], axis=1)
        bot_band = np.mean(patch[:, max(0, int(bw * 0.64)) : max(1, int(bw * 0.80))], axis=1)

    if top_band.size < 16 or float(np.std(top_band)) < 8.0 or float(np.std(bot_band)) < 8.0:
        return False
    corr = float(np.corrcoef(top_band, bot_band)[0, 1])
    mid = 0.5 * (float(np.min(top_band)) + float(np.max(top_band)))
    transitions = int(np.sum((top_band > mid)[:-1] != (top_band > mid)[1:]))
    return corr >= 0.60 and transitions >= 12


def _find_barcode_candidate_boxes(bgr: np.ndarray) -> tuple[list[tuple[int, int, int, int]], bool]:
    """
    Locate 1D horizontal and vertical barcode regions using directional Sobel gradients
    and OpenCV's dedicated BarcodeDetector. Returns (roi_boxes, barcode_region_detected).
    """
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    boxes: list[tuple[int, int, int, int]] = []
    seen_rects: list[list[int]] = []
    region_detected = False

    def _push_box(x1: int, y1: int, x2: int, y2: int) -> None:
        rect = [x1, y1, max(1, x2 - x1), max(1, y2 - y1)]
        if any(_iou(rect, s) > 0.55 for s in seen_rects):
            return
        seen_rects.append(rect)
        boxes.append((x1, y1, x2, y2))

    # OpenCV BarcodeDetector region check on full page and 2x upscaled page
    try:
        bc_det = cv2.barcode.BarcodeDetector()
        for scale in (1.0, 1.8):
            img_probe = bgr if scale == 1.0 else cv2.resize(bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
            probe_gray = cv2.cvtColor(img_probe, cv2.COLOR_BGR2GRAY)
            det_ok, pts = bc_det.detect(img_probe)
            if det_ok and pts is not None and len(pts) > 0:
                for quad in pts:
                    if _is_plausible_barcode_quad(probe_gray, quad):
                        region_detected = True
                    xs = [float(p[0]) / scale for p in quad]
                    ys = [float(p[1]) / scale for p in quad]
                    pad_x = max(24, int((max(xs) - min(xs)) * 0.18))
                    pad_y = max(18, int((max(ys) - min(ys)) * 0.35))
                    _push_box(
                        max(0, int(min(xs)) - pad_x),
                        max(0, int(min(ys)) - pad_y),
                        min(w, int(max(xs)) + pad_x),
                        min(h, int(max(ys)) + pad_y),
                    )
    except Exception:
        pass

    grad_x = np.abs(cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=-1))
    grad_y = np.abs(cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=-1))

    # Pass A: Horizontal linear barcodes (vertical bars -> strong grad_x, weak grad_y)
    horiz_diff = cv2.convertScaleAbs(cv2.subtract(grad_x, grad_y))
    horiz_blur = cv2.GaussianBlur(horiz_diff, (5, 5), 0)
    _, horiz_bw = cv2.threshold(horiz_blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    horiz_closed = cv2.morphologyEx(
        horiz_bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (23, 5)), iterations=2
    )
    horiz_closed = cv2.erode(horiz_closed, None, iterations=2)
    horiz_closed = cv2.dilate(horiz_closed, None, iterations=2)
    contours_h, _ = cv2.findContours(horiz_closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours_h:
        x, y, cw, ch = cv2.boundingRect(cnt)
        aspect = cw / max(1, ch)
        if 1.4 <= aspect <= 15.0 and cw >= max(45, int(w * 0.06)) and ch >= max(14, int(h * 0.015)):
            patch = horiz_bw[y : y + ch, x : x + cw]
            if float(np.mean(patch > 0)) >= 0.25:
                pad_x = max(24, int(cw * 0.15))
                pad_y = max(16, int(ch * 0.35))
                _push_box(max(0, x - pad_x), max(0, y - pad_y), min(w, x + cw + pad_x), min(h, y + ch + pad_y))

    # Pass B: Vertical linear barcodes (horizontal bars along margins)
    vert_diff = cv2.convertScaleAbs(cv2.subtract(grad_y, grad_x))
    vert_blur = cv2.GaussianBlur(vert_diff, (5, 5), 0)
    _, vert_bw = cv2.threshold(vert_blur, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    vert_closed = cv2.morphologyEx(
        vert_bw, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_RECT, (5, 23)), iterations=2
    )
    vert_closed = cv2.erode(vert_closed, None, iterations=2)
    vert_closed = cv2.dilate(vert_closed, None, iterations=2)
    contours_v, _ = cv2.findContours(vert_closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for cnt in contours_v:
        x, y, cw, ch = cv2.boundingRect(cnt)
        aspect = cw / max(1, ch)
        if 0.06 <= aspect <= 0.72 and ch >= max(45, int(h * 0.06)) and cw >= max(14, int(w * 0.015)):
            patch = vert_bw[y : y + ch, x : x + cw]
            if float(np.mean(patch > 0)) >= 0.25:
                pad_x = max(16, int(cw * 0.35))
                pad_y = max(24, int(ch * 0.15))
                _push_box(max(0, x - pad_x), max(0, y - pad_y), min(w, x + cw + pad_x), min(h, y + ch + pad_y))

    return boxes[:10], region_detected


def _scan_barcode_crop(
    crop_bgr: np.ndarray,
    offset_x: int,
    offset_y: int,
    add_code_fn,
    page_num: int,
) -> tuple[bool, bool]:
    """Pad quiet zones, enhance contrast, upscale, and decode 1D/linear barcodes cleanly."""
    if crop_bgr.size == 0:
        return False, False

    decoded_any = False
    region_detected = False
    pad = 28

    try:
        bc_det = cv2.barcode.BarcodeDetector()
    except Exception:
        bc_det = None

    for scale in (1.0, 2.5, 3.5):
        scaled = crop_bgr if scale == 1.0 else cv2.resize(crop_bgr, None, fx=scale, fy=scale, interpolation=cv2.INTER_CUBIC)
        padded = cv2.copyMakeBorder(scaled, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=(255, 255, 255))
        gray = cv2.cvtColor(padded, cv2.COLOR_BGR2GRAY)
        clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(gray)
        _, otsu = cv2.threshold(clahe, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)

        for label, variant in (("bc-bgr", padded), ("bc-clahe", clahe), ("bc-otsu", otsu)):
            for rot_code in (None, cv2.ROTATE_90_CLOCKWISE):
                try_img = variant if rot_code is None else cv2.rotate(variant, rot_code)
                try:
                    for res in zxingcpp.read_barcodes(try_img):
                        fmt = str(res.format).replace("BarcodeFormat.", "")
                        if _is_qr_format(fmt):
                            continue
                        bbox = None
                        if rot_code is None:
                            pos = res.position
                            xs = [(x - pad) / scale for x in (pos.top_left.x, pos.top_right.x, pos.bottom_left.x, pos.bottom_right.x)]
                            ys = [(y - pad) / scale for y in (pos.top_left.y, pos.top_right.y, pos.bottom_left.y, pos.bottom_right.y)]
                            bbox = [
                                int(offset_x + max(0.0, min(xs))),
                                int(offset_y + max(0.0, min(ys))),
                                max(6, int(max(xs) - min(xs))),
                                max(6, int(max(ys) - min(ys))),
                            ]
                        add_code_fn(fmt, res.text, bbox, f"zxing-cpp ({label})", page_num)
                        decoded_any = True
                        region_detected = True
                except Exception:
                    pass

        if bc_det is not None:
            for label, var in (("cv-bgr", padded), ("cv-clahe", clahe), ("cv-otsu", otsu)):
                var_gray = var if var.ndim == 2 else gray
                try:
                    ok, decoded_info, decoded_types, points = bc_det.detectAndDecodeWithType(var)
                    if points is not None and len(points) > 0:
                        if any(_is_plausible_barcode_quad(var_gray, quad) for quad in points):
                            region_detected = True
                    if ok and decoded_info:
                        for idx, payload in enumerate(decoded_info):
                            if payload:
                                fmt = str(decoded_types[idx]) if decoded_types and idx < len(decoded_types) else "Barcode"
                                fmt = fmt.replace("BarcodeType.", "") or "Barcode"
                                bbox = None
                                if points is not None and idx < len(points):
                                    pts = points[idx]
                                    xs = [(float(p[0]) - pad) / scale for p in pts]
                                    ys = [(float(p[1]) - pad) / scale for p in pts]
                                    bbox = [
                                        int(offset_x + max(0.0, min(xs))),
                                        int(offset_y + max(0.0, min(ys))),
                                        max(6, int(max(xs) - min(xs))),
                                        max(6, int(max(ys) - min(ys))),
                                    ]
                                add_code_fn(fmt, payload, bbox, f"opencv-barcode ({label})", page_num)
                                decoded_any = True
                except Exception:
                    pass
        if decoded_any:
            break

    return decoded_any, region_detected


def _is_plausible_qr_quad(img_gray: np.ndarray, pts: np.ndarray | None) -> bool:
    """Confirm a candidate QR polygon is nearly square, sized reasonably, and filled with dense interior modules."""
    if pts is None or len(pts) < 4:
        return False
    xs = [float(p[0]) for p in pts]
    ys = [float(p[1]) for p in pts]
    h, w = img_gray.shape[:2]
    x1 = max(0, int(min(xs)))
    y1 = max(0, int(min(ys)))
    x2 = min(w, int(max(xs)))
    y2 = min(h, int(max(ys)))
    bw = x2 - x1
    bh = y2 - y1
    if bw < 22 or bh < 22:
        return False
    aspect = bw / max(1, bh)
    if not (0.68 <= aspect <= 1.45):
        return False
    # Check center 60% interior to reject empty paper text-box corners detected by QRCodeDetector
    cx1 = x1 + max(2, int(bw * 0.2))
    cy1 = y1 + max(2, int(bh * 0.2))
    cx2 = x2 - max(2, int(bw * 0.2))
    cy2 = y2 - max(2, int(bh * 0.2))
    center = img_gray[cy1:cy2, cx1:cx2]
    if center.size < 100:
        return False
    dark_frac = float(np.mean(center < 165))
    return dark_frac >= 0.14 and float(np.std(center)) >= 18.0


def _scan_crop_with_variants(
    crop_bgr: np.ndarray,
    offset_x: int,
    offset_y: int,
    detector: cv2.QRCodeDetector,
    add_code_fn,
    page_num: int,
) -> tuple[bool, bool]:
    """
    Upscale, enhance, and rotate a cropped ROI to decode small, blurred, or rotated QR/barcodes.
    Returns (decoded_any_qr, detected_qr_region).
    """
    if crop_bgr.size == 0:
        return False, False

    decoded_qr = False
    region_found = False

    def _map_bbox(xs: list[float], ys: list[float], scale: float) -> list[int]:
        x1 = int(offset_x + min(xs) / scale)
        y1 = int(offset_y + min(ys) / scale)
        bw = max(4, int((max(xs) - min(xs)) / scale))
        bh = max(4, int((max(ys) - min(ys)) / scale))
        return [x1, y1, bw, bh]

    # Primary zoom pass (2.5x); only escalate to 3.8x if a QR region was detected but unreadable
    up = cv2.resize(crop_bgr, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
    up_gray = cv2.cvtColor(up, cv2.COLOR_BGR2GRAY)
    clahe = cv2.createCLAHE(clipLimit=2.5, tileGridSize=(8, 8)).apply(up_gray)
    sharp = cv2.addWeighted(up_gray, 1.5, cv2.GaussianBlur(up_gray, (0, 0), 2), -0.5, 0)

    for label, variant in (("roi", up), ("roi-clahe", clahe), ("roi-sharp", sharp)):
        try:
            results = zxingcpp.read_barcodes(variant)
        except Exception:
            results = []
        if results:
            for res in results:
                pos = res.position
                xs = [pos.top_left.x, pos.top_right.x, pos.bottom_left.x, pos.bottom_right.x]
                ys = [pos.top_left.y, pos.top_right.y, pos.bottom_left.y, pos.bottom_right.y]
                fmt = str(res.format).replace("BarcodeFormat.", "")
                bbox = _map_bbox(xs, ys, 2.5)
                add_code_fn(fmt, res.text, bbox, f"zxing-cpp ({label})", page_num)
                if "qr" in fmt.lower():
                    decoded_qr = True
                    region_found = True

    if not decoded_qr:
        try:
            det_ok, det_pts = detector.detect(up)
            if det_ok and det_pts is not None and len(det_pts) > 0:
                if _is_plausible_qr_quad(up_gray, det_pts[0]):
                    region_found = True
                val, _ = detector.decode(up, det_pts)
                if val:
                    pts = det_pts[0]
                    bbox = _map_bbox([float(p[0]) for p in pts], [float(p[1]) for p in pts], 2.5)
                    add_code_fn("QRCode", val, bbox, "opencv-qr (roi)", page_num)
                    decoded_qr = True
                    region_found = True
        except Exception:
            pass

    # Escalate to 3.8x + adaptive thresholding + rotation retries when a QR was spotted or tile wasn't decoded
    if region_found and not decoded_qr:
        up_hi = cv2.resize(crop_bgr, None, fx=3.8, fy=3.8, interpolation=cv2.INTER_CUBIC)
        hi_gray = cv2.cvtColor(up_hi, cv2.COLOR_BGR2GRAY)
        hi_clahe = cv2.createCLAHE(clipLimit=2.8, tileGridSize=(8, 8)).apply(hi_gray)
        hi_sharp = cv2.addWeighted(hi_gray, 1.6, cv2.GaussianBlur(hi_gray, (0, 0), 2), -0.6, 0)
        hi_adap = cv2.adaptiveThreshold(
            hi_clahe, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 7
        )
        for variant in (hi_sharp, hi_adap):
            for rot_code in (None, cv2.ROTATE_90_CLOCKWISE, cv2.ROTATE_180, cv2.ROTATE_90_COUNTERCLOCKWISE):
                img_try = variant if rot_code is None else cv2.rotate(variant, rot_code)
                try:
                    for res in zxingcpp.read_barcodes(img_try):
                        fmt = str(res.format).replace("BarcodeFormat.", "")
                        add_code_fn(fmt, res.text, None, "zxing-cpp (roi-enhanced)", page_num)
                        if "qr" in fmt.lower():
                            decoded_qr = True
                except Exception:
                    pass
                if decoded_qr:
                    break
            if decoded_qr:
                break

    return decoded_qr, region_found


def _detect_qr_and_barcodes(
    bgr: np.ndarray,
    enhanced_gray: np.ndarray,
    extra_pages_bgr: list[np.ndarray] | None = None,
    expected_code_type: str | None = None,
) -> dict[str, Any]:
    """
    Detect and decode QR codes or barcodes controlled by the selected document category's
    expected_code_type ('qr', 'barcode', or None for both).
    """
    scan_qr = expected_code_type != "barcode"
    scan_barcode = expected_code_type != "qr"

    found: list[dict[str, Any]] = []
    seen_keys: set[tuple[str, str, str]] = set()

    def _add_code(fmt: str, text: str, bbox: list[int] | None, engine: str, page: int = 1) -> None:
        cleaned = (text or "").strip()
        if not cleaned:
            return
        code_kind = "qr" if _is_qr_format(fmt) else "barcode"
        if code_kind == "qr" and not scan_qr:
            return
        if code_kind == "barcode" and not scan_barcode:
            return
        key = (code_kind, re.sub(r"[\s_\-]+", "", fmt.lower()), cleaned)
        if key in seen_keys:
            return
        seen_keys.add(key)
        found.append(
            {
                "code_kind": code_kind,
                "format": fmt,
                "payload": cleaned,
                "bbox": bbox if page == 1 else None,
                "page": page,
                "decoder": engine,
            }
        )

    detector = cv2.QRCodeDetector()
    qr_region_detected = False
    barcode_region_detected = False

    pages: list[tuple[int, np.ndarray, np.ndarray | None]] = [(1, bgr, enhanced_gray)]
    for idx, extra_bgr in enumerate(extra_pages_bgr or [], start=2):
        extra_gray = cv2.cvtColor(extra_bgr, cv2.COLOR_BGR2GRAY)
        pages.append((idx, extra_bgr, extra_gray))

    for page_num, page_bgr, page_gray in pages:
        # Pass 1: Full-page zxing-cpp (filtered cleanly by expected_code_type inside _add_code)
        for label, img in (("original", page_bgr), ("enhanced", page_gray)):
            if img is None:
                continue
            try:
                for res in zxingcpp.read_barcodes(img):
                    pos = res.position
                    xs = [pos.top_left.x, pos.top_right.x, pos.bottom_left.x, pos.bottom_right.x]
                    ys = [pos.top_left.y, pos.top_right.y, pos.bottom_left.y, pos.bottom_right.y]
                    bbox = [int(min(xs)), int(min(ys)), int(max(xs) - min(xs)), int(max(ys) - min(ys))]
                    _add_code(str(res.format).replace("BarcodeFormat.", ""), res.text, bbox, f"zxing-cpp ({label})", page_num)
            except Exception:
                pass

        # Pass 2: Full-page OpenCV QRCodeDetector (only when QR codes are expected)
        if scan_qr:
            try:
                page_raw_gray = cv2.cvtColor(page_bgr, cv2.COLOR_BGR2GRAY)
                ok, decoded_info, points, _ = detector.detectAndDecodeMulti(page_bgr)
                if points is not None and len(points) > 0:
                    if any(_is_plausible_qr_quad(page_raw_gray, pts) for pts in points):
                        qr_region_detected = True
                if ok and decoded_info:
                    for idx, payload in enumerate(decoded_info):
                        if payload and points is not None and idx < len(points):
                            pts = points[idx]
                            xs = [int(p[0]) for p in pts]
                            ys = [int(p[1]) for p in pts]
                            bbox = [min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys)]
                            _add_code("QRCode", payload, bbox, "opencv-qr", page_num)
            except Exception:
                pass

        # Pass 3: Fast full-page 2.0x zxing-cpp scan for small/dense codes
        h, w = page_bgr.shape[:2]
        if max(h, w) * 2.0 <= 4200:
            up_full = cv2.resize(page_bgr, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
            try:
                for res in zxingcpp.read_barcodes(up_full):
                    pos = res.position
                    xs = [pos.top_left.x, pos.top_right.x, pos.bottom_left.x, pos.bottom_right.x]
                    ys = [pos.top_left.y, pos.top_right.y, pos.bottom_left.y, pos.bottom_right.y]
                    bbox = [
                        int(min(xs) / 2.0),
                        int(min(ys) / 2.0),
                        max(4, int((max(xs) - min(xs)) / 2.0)),
                        max(4, int((max(ys) - min(ys)) / 2.0)),
                    ]
                    _add_code(
                        str(res.format).replace("BarcodeFormat.", ""),
                        res.text,
                        bbox,
                        "zxing-cpp (scale-2.0x)",
                        page_num,
                    )
            except Exception:
                pass

        # Pass 4: Targeted ROI cropping, enlargement, and contrast/threshold enhancement for QRs
        if scan_qr:
            for x1, y1, x2, y2 in _find_qr_candidate_boxes(page_bgr):
                crop = page_bgr[y1:y2, x1:x2]
                _, roi_region_found = _scan_crop_with_variants(
                    crop, x1, y1, detector, _add_code, page_num
                )
                if roi_region_found:
                    qr_region_detected = True

        # Pass 5: Dedicated 1D linear barcode region localization, quiet-zone padding, and multi-decoder pass
        if scan_barcode:
            bc_boxes, bc_det_flag = _find_barcode_candidate_boxes(page_bgr)
            if bc_det_flag:
                barcode_region_detected = True
            for x1, y1, x2, y2 in bc_boxes:
                crop = page_bgr[y1:y2, x1:x2]
                _, bc_roi_flag = _scan_barcode_crop(crop, x1, y1, _add_code, page_num)
                if bc_roi_flag:
                    barcode_region_detected = True

    qr_codes_only = [c for c in found if c.get("code_kind") == "qr" or _is_qr_format(c.get("format"))]
    barcodes_only = [c for c in found if c not in qr_codes_only]
    if scan_qr and qr_codes_only:
        qr_region_detected = True
    if scan_barcode and barcodes_only:
        barcode_region_detected = True

    if not scan_qr:
        qr_scan_status = "Not Applicable"
    elif qr_codes_only:
        qr_scan_status = "QR Code Scanned Successfully"
    elif qr_region_detected:
        qr_scan_status = "QR Code Unreadable"
    else:
        qr_scan_status = "QR Code Not Found"

    if not scan_barcode:
        barcode_scan_status = "Barcode Not Detected"
    elif barcodes_only:
        barcode_scan_status = "Barcode Scanned Successfully"
    elif barcode_region_detected:
        barcode_scan_status = "Barcode Unreadable"
    else:
        barcode_scan_status = "Barcode Not Found"

    return {
        "expected_code_type": expected_code_type or "both",
        "codes_detected": len(found),
        "codes": found,
        "qr_count": len(qr_codes_only),
        "barcode_count": len(barcodes_only),
        "qr_region_detected": qr_region_detected,
        "barcode_region_detected": barcode_region_detected,
        "qr_scan_status": qr_scan_status,
        "barcode_scan_status": barcode_scan_status,
        "pages_scanned": len(pages),
        "note": "A readable QR code or barcode alone does not prove document authenticity without a trusted reference or official verification source.",
    }


def _detect_portrait_frame_boxes(
    bgr: np.ndarray,
    gray: np.ndarray,
    exclude_boxes: list[list[int]] | None = None,
) -> tuple[list[list[int]], bool]:
    """
    Detect passport/ID photograph bounding boxes purely by rectangular frame geometry
    and continuous non-blank fill (never inspecting or comparing identity, facial features, or colors).
    """
    h, w = bgr.shape[:2]
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    edges = cv2.Canny(clahe, 40, 130)
    closed_edges = cv2.dilate(edges, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3)), iterations=1)
    _, otsu_inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)

    candidates: list[tuple[int, list[int]]] = []
    uncertain_candidate = False
    excluded = exclude_boxes or []

    for mask in (closed_edges, otsu_inv):
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for cnt in contours:
            x, y, cw, ch = cv2.boundingRect(cnt)
            if not (w * 0.045 <= cw <= w * 0.26 and h * 0.055 <= ch <= h * 0.26):
                continue
            aspect = cw / max(1, ch)
            if not (0.55 <= aspect <= 1.32):
                continue
            box = [int(x), int(y), int(cw), int(ch)]
            if any(_iou(box, ex) > 0.30 for ex in excluded):
                continue

            cnt_area = cv2.contourArea(cnt)
            rect_area = max(1, cw * ch)
            extent = cnt_area / float(rect_area)

            # Inspect inset patch solely to confirm a filled continuous-tone photograph box vs empty white paper
            inset_x = max(2, int(cw * 0.08))
            inset_y = max(2, int(ch * 0.08))
            patch_g = gray[y + inset_y : y + ch - inset_y, x + inset_x : x + cw - inset_x]
            if patch_g.size < 100:
                continue

            white_frac = float(np.mean(patch_g > 235))
            dark_frac = float(np.mean(patch_g < 25))
            mid_frac = float(np.mean((patch_g >= 28) & (patch_g <= 230)))
            std_val = float(np.std(patch_g))

            # Reject mostly blank white frames / stamped seals
            if white_frac > 0.68:
                if extent >= 0.78 and y < int(h * 0.65) and 0.65 <= aspect <= 1.05 and float(np.mean(edges[y : y + ch, x : x + cw] > 0)) > 0.08:
                    uncertain_candidate = True
                continue

            # Exclude solid black rectangles or binary QR/barcodes (few mid-tones)
            if (white_frac + dark_frac) > 0.78 and mid_frac < 0.22:
                continue

            # Accept any continuous-tone portrait frame based purely on grayscale structure (color-independent)
            if mid_frac >= 0.26 and std_val >= 12.0:
                candidates.append((cw * ch, box))

    candidates.sort(reverse=True, key=lambda item: item[0])
    kept: list[list[int]] = []
    for _, box in candidates:
        if any(_iou(box, kb) > 0.35 for kb in kept):
            continue
        kept.append(box)
        if len(kept) >= 4:
            break
    return kept, uncertain_candidate


def _detect_visual_elements(
    bgr: np.ndarray,
    code_boxes: list[list[int]] | None = None,
) -> dict[str, Any]:
    """Inspect photograph/face region, ink stamps/seals, header logo/emblem regions, and layout metrics."""
    h, w = bgr.shape[:2]
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    clahe_gray = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8)).apply(gray)

    # 1. Photograph / portrait detection first (multi-pass face cascade + portrait-frame detector)
    #    Only exclude detected QR/barcode boxes so studio-colored portrait frames are never discarded as ink seals.
    face_boxes: list[list[int]] = []
    cascade_names = ("haarcascade_frontalface_default.xml", "haarcascade_frontalface_alt2.xml")
    min_face = max(20, int(min(h, w) * 0.028))
    for c_name in cascade_names:
        c_path = os.path.join(cv2.data.haarcascades, c_name)
        if not os.path.isfile(c_path):
            continue
        try:
            face_cascade = cv2.CascadeClassifier(c_path)
            for src_gray, scale_factor in ((gray, 1.0), (clahe_gray, 1.0)):
                faces = face_cascade.detectMultiScale(
                    src_gray, scaleFactor=1.08, minNeighbors=4, minSize=(min_face, min_face)
                )
                for (fx, fy, fw, fh) in faces:
                    box = [int(fx / scale_factor), int(fy / scale_factor), int(fw / scale_factor), int(fh / scale_factor)]
                    if not any(_iou(box, fb) > 0.35 for fb in face_boxes):
                        face_boxes.append(box)
            if not face_boxes:
                # Upscale top 60% portrait region for small ID photos on full A4 scans
                top_crop = clahe_gray[: int(h * 0.62), :]
                up_top = cv2.resize(top_crop, None, fx=1.8, fy=1.8, interpolation=cv2.INTER_CUBIC)
                faces_up = face_cascade.detectMultiScale(
                    up_top, scaleFactor=1.08, minNeighbors=4, minSize=(32, 32)
                )
                for (fx, fy, fw, fh) in faces_up:
                    box = [int(fx / 1.8), int(fy / 1.8), max(16, int(fw / 1.8)), max(16, int(fh / 1.8))]
                    if not any(_iou(box, fb) > 0.35 for fb in face_boxes):
                        face_boxes.append(box)
        except Exception:
            pass

    frame_boxes, photo_uncertain = _detect_portrait_frame_boxes(
        bgr, gray, exclude_boxes=(code_boxes or [])
    )

    photo_boxes: list[list[int]] = []
    for fb in frame_boxes:
        photo_boxes.append(fb)
    for fbox in face_boxes:
        fx, fy, fw, fh = fbox
        fcx, fcy = fx + fw / 2.0, fy + fh / 2.0
        enclosed = any(kb[0] <= fcx <= kb[0] + kb[2] and kb[1] <= fcy <= kb[1] + kb[3] for kb in photo_boxes)
        if not enclosed and not any(_iou(fbox, kb) > 0.35 for kb in photo_boxes):
            pad_x = int(fw * 0.22)
            pad_top = int(fh * 0.22)
            pad_bot = int(fh * 0.48)
            px1 = max(0, fx - pad_x)
            py1 = max(0, fy - pad_top)
            px2 = min(w, fx + fw + pad_x)
            py2 = min(h, fy + fh + pad_bot)
            photo_boxes.append([px1, py1, px2 - px1, py2 - py1])

    # 2. Ink stamp / seal detection (exclude confirmed photograph boxes so colored studio photos are never flagged as seals)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    sat_mask = cv2.inRange(hsv, np.array([0, 55, 40]), np.array([180, 255, 235]))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    sat_closed = cv2.morphologyEx(sat_mask, cv2.MORPH_CLOSE, kernel, iterations=2)
    contours, _ = cv2.findContours(sat_closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)

    seal_boxes: list[list[int]] = []
    emblem_boxes: list[list[int]] = []
    min_area = (w * h) * 0.0012
    max_area = (w * h) * 0.08
    candidates_boxes: list[tuple[int, int, int, int, int]] = []
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        area = cw * ch
        if area < min_area or area > max_area:
            continue
        aspect = cw / max(1, ch)
        if 0.6 <= aspect <= 1.5:
            box = [int(x), int(y), int(cw), int(ch)]
            if any(_iou(box, pb) > 0.30 for pb in photo_boxes):
                continue
            candidates_boxes.append((area, int(x), int(y), int(cw), int(ch)))

    candidates_boxes.sort(reverse=True)
    kept_boxes: list[list[int]] = []
    for _, x, y, cw, ch in candidates_boxes:
        cx, cy = x + cw / 2.0, y + ch / 2.0
        if any(kx <= cx <= kx + kw and ky <= cy <= ky + kh for kx, ky, kw, kh in kept_boxes):
            continue
        kept_boxes.append([x, y, cw, ch])
        if y < int(h * 0.28):
            emblem_boxes.append([x, y, cw, ch])
        else:
            seal_boxes.append([x, y, cw, ch])

    # 3. Layout structural signatures & fixed visual element geometry (for reference comparison)
    resized_thumb = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    thumb_norm = (resized_thumb - resized_thumb.mean()) / (resized_thumb.std() + 1e-6)
    edges = cv2.Canny(gray, 80, 180)
    header_density = float(np.mean(edges[: max(1, h // 4), :] > 0))
    body_density = float(np.mean(edges[max(1, h // 4) : max(2, (3 * h) // 4), :] > 0))
    footer_density = float(np.mean(edges[max(2, (3 * h) // 4) :, :] > 0))

    # Detect outer frame/border contour & normalized border thickness
    border_metrics = _detect_border_metrics(gray, edges, w, h)

    # Also detect dark/monochrome logo/emblem blocks in top 28% header if no colored emblem was found
    if not emblem_boxes:
        emblem_boxes = _detect_header_monochrome_logos(gray, w, h)

    def _norm_box(box: list[int]) -> dict[str, float]:
        bx, by, bw_px, bh_px = box
        return {
            "cx": round((bx + bw_px / 2.0) / max(1, w), 4),
            "cy": round((by + bh_px / 2.0) / max(1, h), 4),
            "w": round(bw_px / max(1, w), 4),
            "h": round(bh_px / max(1, h), 4),
        }

    def _photo_entry(box: list[int]) -> dict[str, Any]:
        """Compute normalized bounds and lightweight 16x16 structural signature for student-specific comparisons."""
        entry: dict[str, Any] = _norm_box(box)
        bx, by, bw_px, bh_px = box
        crop = gray[max(0, by) : min(h, by + bh_px), max(0, bx) : min(w, bx + bw_px)]
        if crop.size >= 64:
            small = cv2.resize(crop, (16, 16), interpolation=cv2.INTER_AREA).astype(np.float32)
            norm = (small - small.mean()) / (small.std() + 1e-6)
            entry["patch_16x16"] = [round(float(v), 3) for v in norm.flatten().tolist()]
        return entry

    def _seal_entry(box: list[int]) -> dict[str, float]:
        bx, by, bw_px, bh_px = box
        patch_hsv = hsv[by : by + bh_px, bx : bx + bw_px]
        sat_pixels = patch_hsv[patch_hsv[:, :, 1] > 45]
        mean_hue = float(np.mean(sat_pixels[:, 0])) if sat_pixels.size > 0 else 0.0
        return {**_norm_box(box), "hue": round(mean_hue, 1)}

    return {
        "photo_detected": len(photo_boxes) > 0,
        "photo_uncertain": bool(photo_uncertain and not photo_boxes),
        "photo_boxes": photo_boxes[:5],
        "seal_or_stamp_detected": len(seal_boxes) > 0,
        "seal_boxes": seal_boxes[:5],
        "header_emblem_detected": len(emblem_boxes) > 0,
        "emblem_boxes": emblem_boxes[:5],
        "layout_metrics": {
            "aspect_ratio": round(w / max(1, h), 4),
            "header_edge_density": round(header_density, 4),
            "body_edge_density": round(body_density, 4),
            "footer_edge_density": round(footer_density, 4),
            "thumbnail_32x32": [round(float(v), 3) for v in thumb_norm.flatten().tolist()],
            "elements": {
                "photos": [_photo_entry(b) for b in photo_boxes[:5]],
                "logos": [_norm_box(b) for b in emblem_boxes[:5]],
                "seals": [_seal_entry(b) for b in seal_boxes[:5]],
                "border": border_metrics,
            },
        },
    }


def _detect_border_metrics(gray: np.ndarray, edges: np.ndarray, w: int, h: int) -> dict[str, Any]:
    """Estimate whether an outer frame border is present and its normalized thickness."""
    _, inv = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    contours, _ = cv2.findContours(inv, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    border_box: list[int] | None = None
    best_area = 0
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        if cw >= w * 0.65 and ch >= h * 0.65 and (cw * ch) > best_area:
            best_area = cw * ch
            border_box = [int(x), int(y), int(cw), int(ch)]

    if border_box is None:
        return {"has_border": False, "thickness_norm": 0.0}

    bx, by, bw, bh = border_box
    strip_w = max(4, int(w * 0.03))
    left_strip = inv[by : by + bh, bx : min(w, bx + strip_w)]
    thickness_px = float(np.mean(np.sum(left_strip > 0, axis=1))) if left_strip.size > 0 else 0.0
    return {
        "has_border": True,
        "thickness_norm": round(thickness_px / max(1, w), 5),
        "coverage": round((bw * bh) / max(1, w * h), 3),
    }


def _detect_header_monochrome_logos(gray: np.ndarray, w: int, h: int) -> list[list[int]]:
    """Fallback header emblem detector for dark/grayscale institutional seals or crests."""
    header_h = max(40, int(h * 0.28))
    header = gray[:header_h, :]
    _, inv = cv2.threshold(header, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)
    closed = cv2.morphologyEx(inv, cv2.MORPH_CLOSE, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5)), iterations=2)
    contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    logos: list[list[int]] = []
    min_area = (w * h) * 0.0018
    max_area = (w * h) * 0.055
    for cnt in contours:
        x, y, cw, ch = cv2.boundingRect(cnt)
        area = cw * ch
        aspect = cw / max(1, ch)
        if min_area <= area <= max_area and 0.6 <= aspect <= 1.65:
            logos.append([int(x), int(y), int(cw), int(ch)])
    return logos[:5]


def _detect_localized_anomalies(
    bgr: np.ndarray,
    mime_type: str,
    exclude_boxes: list[list[int]] | None = None,
) -> list[dict[str, Any]]:
    """
    Compute Error Level Analysis (ELA) grid to flag localized regions whose JPEG
    re-compression residuals significantly exceed the rest of the document.
    Cells overlapping detected photograph regions are excluded so differing student portraits
    never trigger content-based anomalies.
    """
    h, w = bgr.shape[:2]
    encode_param = [int(cv2.IMWRITE_JPEG_QUALITY), 90]
    ok, encoded = cv2.imencode(".jpg", bgr, encode_param)
    if not ok:
        return []
    recompressed = cv2.imdecode(encoded, cv2.IMREAD_COLOR)
    diff = cv2.absdiff(bgr, recompressed).astype(np.float32)
    ela_map = np.mean(diff, axis=2)

    grid_rows, grid_cols = 8, 8
    cell_h = max(1, h // grid_rows)
    cell_w = max(1, w // grid_cols)
    cell_scores: list[tuple[int, int, float]] = []

    for r in range(grid_rows):
        for c in range(grid_cols):
            y1, y2 = r * cell_h, min(h, (r + 1) * cell_h)
            x1, x2 = c * cell_w, min(w, (c + 1) * cell_w)
            patch = ela_map[y1:y2, x1:x2]
            if patch.size == 0:
                continue
            # 95th percentile emphasizes localized edited edges rather than uniform background
            score = float(np.percentile(patch, 95))
            cell_scores.append((r, c, score))

    if not cell_scores:
        return []

    vals = np.array([s[2] for s in cell_scores], dtype=np.float32)
    median = float(np.median(vals))
    mad = float(np.median(np.abs(vals - median))) + 1e-6

    # Conservative threshold to avoid flagging normal scans/PDF renders
    threshold = max(24.0, median + 6.0 * mad)
    excluded = exclude_boxes or []
    suspicious: list[dict[str, Any]] = []
    for r, c, score in cell_scores:
        if score > threshold:
            x = int(c * cell_w)
            y = int(r * cell_h)
            bw = int(min(w - x, cell_w))
            bh = int(min(h - y, cell_h))
            cell_box = [x, y, bw, bh]
            if any(_iou(cell_box, ex) > 0.15 for ex in excluded):
                continue
            suspicious.append(
                {
                    "type": "compression_residual_outlier",
                    "bbox": [x, y, bw, bh],
                    "score": round(score, 2),
                    "baseline_median": round(median, 2),
                    "description": (
                        "An unusual difference was found in this part of the document. "
                        "Visual inspection is recommended."
                    ),
                }
            )

    # Cap to top 6 highest-scoring regions
    suspicious.sort(key=lambda item: item["score"], reverse=True)
    return suspicious[:6]


def _render_preview_and_annotation(
    bgr: np.ndarray,
    qr_results: dict[str, Any],
    visual_elements: dict[str, Any],
    suspicious_regions: list[dict[str, Any]],
) -> tuple[str, str]:
    """Save clean preview PNG and an annotated evidence PNG with bounding boxes."""
    preview_name = f"preview_{uuid.uuid4().hex}.png"
    annotated_name = f"annotated_{uuid.uuid4().hex}.png"

    cv2.imwrite(str(settings.artifacts_dir / preview_name), bgr)

    annotated = bgr.copy()
    for code in qr_results.get("codes", []):
        bbox = code.get("bbox")
        if bbox and len(bbox) == 4:
            x, y, bw, bh = bbox
            cv2.rectangle(annotated, (x, y), (x + bw, y + bh), (180, 95, 25), 3)
            cv2.putText(annotated, code.get("format", "Code"), (x, max(20, y - 8)), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (180, 95, 25), 2)

    for box in visual_elements.get("photo_boxes", []):
        x, y, bw, bh = box
        cv2.rectangle(annotated, (x, y), (x + bw, y + bh), (120, 120, 20), 2)
        cv2.putText(annotated, "Photo", (x, max(20, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (120, 120, 20), 2)

    for box in visual_elements.get("seal_boxes", []):
        x, y, bw, bh = box
        cv2.rectangle(annotated, (x, y), (x + bw, y + bh), (140, 100, 30), 2)
        cv2.putText(annotated, "Seal/Ink", (x, max(20, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (140, 100, 30), 2)

    for box in visual_elements.get("emblem_boxes", []):
        x, y, bw, bh = box
        cv2.rectangle(annotated, (x, y), (x + bw, y + bh), (130, 80, 30), 2)
        cv2.putText(annotated, "Emblem", (x, max(20, y - 6)), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (130, 80, 30), 2)

    for region in suspicious_regions:
        bbox = region.get("bbox")
        if bbox and len(bbox) == 4:
            x, y, bw, bh = bbox
            cv2.rectangle(annotated, (x, y), (x + bw, y + bh), (36, 44, 198), 3)
            cv2.putText(annotated, "Review Area", (x + 4, min(annotated.shape[0] - 8, y + 20)), cv2.FONT_HERSHEY_SIMPLEX, 0.52, (36, 44, 198), 2)

    cv2.imwrite(str(settings.artifacts_dir / annotated_name), annotated)
    return preview_name, annotated_name


def _token_overlap(text_a: str, text_b: str) -> float:
    tokens_a = set(re.findall(r"[a-z0-9]{3,}", text_a.lower()))
    tokens_b = set(re.findall(r"[a-z0-9]{3,}", text_b.lower()))
    if not tokens_a or not tokens_b:
        return 0.0
    return round(len(tokens_a & tokens_b) / len(tokens_a | tokens_b), 3)


def analyze_document_file(file_path: Path, mime_type: str, document_type: str) -> dict[str, Any]:
    """
    Execute the complete ProofCheck preprocessing, OCR, field extraction,
    QR/barcode decoding, visual/layout inspection, and anomaly detection pipeline.
    """
    file_sha256 = hashlib.sha256(file_path.read_bytes()).hexdigest()
    raw_bgr, pdf_meta = _load_document_image(file_path, mime_type)
    bgr = _resize_for_analysis(raw_bgr)
    ocr_img, image_metrics = _preprocess_for_ocr(bgr)
    ocr_result = _run_tesseract_ocr(ocr_img)

    # Combine OCR text with PDF embedded text only for diagnostic comparison; keep both visible
    ocr_text = ocr_result.get("text", "")
    embedded_text = (pdf_meta.get("embedded_text") or "").strip()

    effective_text = ocr_text if len(ocr_text) >= 20 else embedded_text
    text_layer_mismatch = False
    text_layer_overlap = None
    if pdf_meta["is_pdf"] and len(embedded_text) >= 40 and len(ocr_text) >= 40:
        text_layer_overlap = _token_overlap(embedded_text, ocr_text)
        if text_layer_overlap < 0.35:
            text_layer_mismatch = True

    extracted = extract_academic_fields(effective_text, document_type)
    expected_code_type = get_expected_code_type(document_type)
    qr_results = _detect_qr_and_barcodes(
        bgr,
        ocr_img,
        extra_pages_bgr=pdf_meta.get("extra_pages_bgr"),
        expected_code_type=expected_code_type,
    )
    code_boxes = [c["bbox"] for c in qr_results.get("codes", []) if c.get("bbox")]
    visual_elements = _detect_visual_elements(bgr, code_boxes=code_boxes)
    text_alignment = _analyze_text_alignment(ocr_result.get("word_data"), bgr.shape[0])

    # Attach normalized QR/barcode and text-layout positions inside layout_metrics["elements"]
    img_h, img_w = bgr.shape[:2]
    elements = visual_elements["layout_metrics"].setdefault("elements", {})
    elements["qrs"] = [
        {
            "cx": round((c["bbox"][0] + c["bbox"][2] / 2.0) / max(1, img_w), 4),
            "cy": round((c["bbox"][1] + c["bbox"][3] / 2.0) / max(1, img_h), 4),
            "w": round(c["bbox"][2] / max(1, img_w), 4),
            "h": round(c["bbox"][3] / max(1, img_h), 4),
        }
        for c in qr_results.get("codes", [])
        if (c.get("code_kind") == "qr" or _is_qr_format(c.get("format"))) and c.get("bbox")
    ]
    elements["barcodes"] = [
        {
            "cx": round((c["bbox"][0] + c["bbox"][2] / 2.0) / max(1, img_w), 4),
            "cy": round((c["bbox"][1] + c["bbox"][3] / 2.0) / max(1, img_h), 4),
            "w": round(c["bbox"][2] / max(1, img_w), 4),
            "h": round(c["bbox"][3] / max(1, img_h), 4),
        }
        for c in qr_results.get("codes", [])
        if not (c.get("code_kind") == "qr" or _is_qr_format(c.get("format"))) and c.get("bbox")
    ]
    body_lines = text_alignment.get("body_lines", [])
    if body_lines:
        left_margins = [ln["bbox"][0] / max(1, img_w) for ln in body_lines]
        font_heights = [ln["median_height"] / max(1, img_h) for ln in body_lines]
        elements["text_layout"] = {
            "body_left_margin_norm": round(float(np.median(left_margins)), 4),
            "body_font_height_norm": round(float(np.median(font_heights)), 5),
            "line_count": len(body_lines),
        }
    else:
        elements["text_layout"] = {"line_count": 0}

    suspicious_regions = (
        _detect_localized_anomalies(bgr, mime_type, exclude_boxes=visual_elements.get("photo_boxes"))
        + text_alignment.get("anomalies", [])
    )
    preview_name, annotated_name = _render_preview_and_annotation(
        bgr, qr_results, visual_elements, suspicious_regions
    )

    return {
        "file_sha256": file_sha256,
        "ocr_result": {
            "available": ocr_result["available"],
            "status": ocr_result["status"],
            "version": ocr_result["version"],
            "mean_confidence": ocr_result["mean_confidence"],
            "word_count": ocr_result["word_count"],
            "error": ocr_result["error"],
            "raw_text_excerpt": ocr_text[:2500],
        },
        "pdf_diagnostics": {
            "is_pdf": pdf_meta["is_pdf"],
            "page_count": pdf_meta["page_count"],
            "has_embedded_text": bool(embedded_text),
            "embedded_text_excerpt": embedded_text[:1500] if embedded_text else "",
            "ocr_vs_pdf_token_overlap": text_layer_overlap,
            "text_layer_mismatch": text_layer_mismatch,
        },
        "extracted_info": {
            **extracted,
            "ocr_text_preview": effective_text[:2500],
        },
        "qr_results": qr_results,
        "visual_analysis": {
            "image_metrics": image_metrics,
            "photo_detected": visual_elements["photo_detected"],
            "photo_uncertain": visual_elements.get("photo_uncertain", False),
            "photo_count": len(visual_elements["photo_boxes"]),
            "seal_or_stamp_detected": visual_elements["seal_or_stamp_detected"],
            "seal_count": len(visual_elements["seal_boxes"]),
            "header_emblem_detected": visual_elements["header_emblem_detected"],
            "emblem_count": len(visual_elements["emblem_boxes"]),
            "text_alignment": {
                "analyzed": text_alignment["analyzed"],
                "body_line_count": text_alignment["line_count"],
                "alignment_anomaly_count": len(text_alignment["anomalies"]),
            },
        },
        "layout_metrics": visual_elements["layout_metrics"],
        "suspicious_regions": suspicious_regions,
        "preview_image_filename": preview_name,
        "annotated_image_filename": annotated_name,
    }


def extract_elements_from_image_path(image_path: Path) -> dict[str, Any]:
    """Compute fixed-element layout geometry from an existing preview image (read-only helper)."""
    bgr = cv2.imread(str(image_path))
    if bgr is None:
        return {}
    vis = _detect_visual_elements(bgr)
    return vis.get("layout_metrics", {}).get("elements", {})


def analyze_document_bytes(
    raw_bytes: bytes,
    filename: str,
    mime_type: str,
    document_type: str,
) -> dict[str, Any]:
    """Stage bytes in a short-lived temporary directory to run the file-based analysis pipeline."""
    safe_name = Path(filename).name or "document"
    with tempfile.TemporaryDirectory(prefix="proofcheck_") as tmp_dir:
        tmp_path = Path(tmp_dir) / safe_name
        tmp_path.write_bytes(raw_bytes)
        return analyze_document_file(tmp_path, mime_type, document_type)
