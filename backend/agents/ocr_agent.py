"""A. OCR / Document Processing Agent.

Supports PDF (PyMuPDF text extraction + rendered OCR fallback for scanned PDFs)
and JPG/JPEG/PNG images with Pillow preprocessing + Tesseract OCR.
"""

import time
from pathlib import Path
from typing import Any, Dict, Tuple

import pymupdf as fitz
import pytesseract
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from backend.agents import AgentExecutionRecord, now_iso


class OCRAgent:
    """Extracts text and OCR quality signals from PDF and image invoices."""

    name = "OCR / Document Processing Agent"

    def __init__(self, tesseract_cmd: str, processed_dir: Path) -> None:
        self.tesseract_cmd = tesseract_cmd
        self.processed_dir = processed_dir
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd

    @staticmethod
    def preprocess_image(img: Image.Image) -> Image.Image:
        """Apply grayscale, autocontrast, upscale, and sharpening to improve OCR accuracy."""
        gray = ImageOps.grayscale(img)
        width, height = gray.size
        if width < 1200:
            scale = max(2, int(round(1400 / max(width, 1))))
            gray = gray.resize((width * scale, height * scale), Image.Resampling.LANCZOS)
        contrasted = ImageOps.autocontrast(gray, cutoff=1)
        enhanced = ImageEnhance.Contrast(contrasted).enhance(1.35)
        sharpened = enhanced.filter(ImageFilter.SHARPEN)
        return sharpened

    def _run_tesseract(self, img: Image.Image) -> Tuple[str, float]:
        """Run Tesseract OCR on a preprocessed PIL image and compute mean word confidence."""
        prepped = self.preprocess_image(img)
        text = pytesseract.image_to_string(prepped, config="--psm 6")
        try:
            data = pytesseract.image_to_data(prepped, output_type=pytesseract.Output.DICT)
            confs = [
                float(c)
                for c, w in zip(data.get("conf", []), data.get("text", []))
                if str(c).lstrip("-").isdigit() and float(c) >= 0 and str(w).strip()
            ]
            mean_conf = (sum(confs) / len(confs)) / 100.0 if confs else (0.72 if text.strip() else 0.0)
        except Exception:
            mean_conf = 0.72 if text.strip() else 0.0
        return text.strip(), round(max(0.0, min(1.0, mean_conf)), 3)

    def process(self, file_path: Path, file_ext: str, invoice_uid: str) -> Tuple[Dict[str, Any], AgentExecutionRecord]:
        """Extract text, generate preview image, and compute OCR quality score."""
        started_at = now_iso()
        t0 = time.perf_counter()
        self.processed_dir.mkdir(parents=True, exist_ok=True)
        preview_path = self.processed_dir / f"{invoice_uid}_preview.png"

        try:
            ext = file_ext.lower()
            pages_processed = 0
            ocr_method = "tesseract"
            text_chunks = []
            confidences = []

            if ext == "pdf":
                doc = fitz.open(str(file_path))
                pages_processed = len(doc)
                if pages_processed == 0:
                    raise ValueError("PDF file contains zero pages.")

                for idx, page in enumerate(doc):
                    # Save preview of page 1
                    if idx == 0:
                        pix_prev = page.get_pixmap(matrix=fitz.Matrix(1.8, 1.8), alpha=False)
                        pix_prev.save(str(preview_path))

                    embedded_text = (page.get_text("text") or "").strip()
                    if len(embedded_text) >= 40:
                        text_chunks.append(embedded_text)
                        confidences.append(0.95)
                        ocr_method = "pymupdf_text_layer"
                    else:
                        pix = page.get_pixmap(matrix=fitz.Matrix(250 / 72, 250 / 72), alpha=False)
                        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
                        ocr_txt, ocr_conf = self._run_tesseract(img)
                        if ocr_txt:
                            text_chunks.append(ocr_txt)
                        confidences.append(ocr_conf)
                        ocr_method = "pymupdf_rendered_tesseract"
                doc.close()
            else:
                with Image.open(file_path) as raw_img:
                    rgb_img = raw_img.convert("RGB")
                    rgb_img.save(str(preview_path), format="PNG")
                    ocr_txt, ocr_conf = self._run_tesseract(rgb_img)
                    pages_processed = 1
                    if ocr_txt:
                        text_chunks.append(ocr_txt)
                    confidences.append(ocr_conf)

            full_text = "\n\n".join(text_chunks).strip()
            avg_conf = round(sum(confidences) / len(confidences), 3) if confidences else 0.0

            if not full_text:
                duration_ms = (time.perf_counter() - t0) * 1000.0
                ended_at = now_iso()
                record = AgentExecutionRecord(
                    agent_name=self.name,
                    status="FAILED",
                    started_at=started_at,
                    ended_at=ended_at,
                    duration_ms=duration_ms,
                    summary="No readable text could be extracted from document.",
                    issues=[{"code": "OCR_EMPTY", "severity": "critical", "message": "Document yielded empty OCR text."}],
                    output={"ocr_quality_score": 0.0, "pages": pages_processed, "method": ocr_method},
                )
                return {
                    "success": False,
                    "ocr_text": "",
                    "ocr_quality_score": 0.0,
                    "preview_path": str(preview_path) if preview_path.exists() else "",
                    "pages": pages_processed,
                    "method": ocr_method,
                    "error": "Unreadable document: no text detected.",
                }, record

            duration_ms = (time.perf_counter() - t0) * 1000.0
            ended_at = now_iso()
            status = "DONE" if avg_conf >= 0.55 else "WARNING"
            summary = f"Extracted {len(full_text)} chars across {pages_processed} page(s) via {ocr_method} (quality {int(avg_conf * 100)}%)."

            record = AgentExecutionRecord(
                agent_name=self.name,
                status=status,
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                summary=summary,
                issues=(
                    [{"code": "LOW_OCR_QUALITY", "severity": "warning", "message": "Low scan clarity detected during OCR."}]
                    if avg_conf < 0.55
                    else []
                ),
                output={
                    "ocr_quality_score": avg_conf,
                    "char_count": len(full_text),
                    "pages": pages_processed,
                    "method": ocr_method,
                },
            )
            return {
                "success": True,
                "ocr_text": full_text,
                "ocr_quality_score": avg_conf,
                "preview_path": str(preview_path) if preview_path.exists() else "",
                "pages": pages_processed,
                "method": ocr_method,
            }, record

        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            ended_at = now_iso()
            record = AgentExecutionRecord(
                agent_name=self.name,
                status="FAILED",
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                summary=f"OCR failure: {exc}",
                issues=[{"code": "OCR_EXCEPTION", "severity": "critical", "message": str(exc)}],
            )
            return {
                "success": False,
                "ocr_text": "",
                "ocr_quality_score": 0.0,
                "preview_path": "",
                "error": str(exc),
            }, record
