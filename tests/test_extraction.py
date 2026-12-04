"""Tests for OCR and structured extraction agents."""

from pathlib import Path
from backend.agents.extractor_agent import ExtractorAgent
from backend.agents.ocr_agent import OCRAgent
from backend.config import Config
from backend.evaluation.generate_test_invoices import generate_dataset


def test_ocr_and_extract_multi_item_pdf(tmp_path):
    generate_dataset(Config.TEST_INVOICES_FOLDER)
    pdf_path = Config.TEST_INVOICES_FOLDER / "inv_01_quickfix.pdf"

    ocr = OCRAgent(Config.TESSERACT_CMD, tmp_path)
    ocr_res, ocr_rec = ocr.process(pdf_path, "pdf", "TEST-01")
    assert ocr_res["success"] is True
    assert "QuickFix Services" in ocr_res["ocr_text"]
    assert ocr_rec.status == "DONE"

    extractor = ExtractorAgent(api_key="", allow_demo_fallback=True)
    extracted, mode, ext_rec = extractor.extract(ocr_res["ocr_text"])
    assert mode == "demo_fallback"
    assert extracted["vendor_name"] == "QuickFix Services"
    assert extracted["invoice_number"] == "2024-407-08"
    assert extracted["invoice_date"] == "2022-12-08"
    assert extracted["subtotal"] == 540.0
    assert extracted["tax_amount"] == 20.0
    assert extracted["grand_total"] == 560.0
    assert len(extracted["line_items"]) == 2


def test_ocr_handles_scanned_png(tmp_path):
    generate_dataset(Config.TEST_INVOICES_FOLDER)
    png_path = Config.TEST_INVOICES_FOLDER / "inv_06_scanned_lowq.png"

    ocr = OCRAgent(Config.TESSERACT_CMD, tmp_path)
    ocr_res, _ = ocr.process(png_path, "png", "TEST-PNG")
    assert ocr_res["success"] is True
    assert "Tech Supply" in ocr_res["ocr_text"]


def test_api_failure_falls_back_gracefully_or_fails():
    extractor_strict = ExtractorAgent(api_key="", allow_demo_fallback=False)
    _, mode, rec = extractor_strict.extract("Invoice Number: 123")
    assert mode == "failed"
    assert rec.status == "FAILED"
