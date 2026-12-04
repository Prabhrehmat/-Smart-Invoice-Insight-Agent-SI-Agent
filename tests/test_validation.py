"""Tests for ValidationAgent, ReviewerAgent, and Confidence Scoring."""

from backend.agents.reviewer_agent import ReviewerAgent
from backend.agents.validation_agent import ValidationAgent
from backend.services.confidence_service import compute_field_confidences


def test_validation_catches_tax_exceeding_total_and_math_mismatch():
    validator = ValidationAgent(rounding_tolerance=0.50)
    bad_data = {
        "vendor_name": "Acme Corp",
        "invoice_number": "INV-100",
        "invoice_date": "2025-01-10",
        "currency": "USD",
        "subtotal": 100.0,
        "tax_amount": 200.0,
        "discount": 0.0,
        "grand_total": 150.0,
        "line_items": [],
    }
    res, _ = validator.validate(bad_data)
    codes = {i["code"] for i in res["issues"]}
    assert "TAX_EXCEEDS_TOTAL" in codes
    assert "GRAND_TOTAL_MISMATCH" in codes
    assert res["critical_count"] >= 2


def test_validation_catches_missing_mandatory_and_invalid_gstin():
    validator = ValidationAgent()
    res, _ = validator.validate({
        "vendor_name": "Test Co",
        "vendor_gstin": "BADGSTIN123",
        "currency": "INR",
        "grand_total": 500.0,
    })
    codes = {i["code"] for i in res["issues"]}
    assert "MISSING_INVOICE_NUMBER" in codes
    assert "MISSING_INVOICE_DATE" in codes
    assert "INVALID_GSTIN" in codes


def test_reviewer_agent_fixes_date_and_recovers_grand_total_from_ocr():
    ocr_text = (
        "QuickFix Services\n"
        "Invoice Number: 2024-407-08\n"
        "Invoice Date: 08/12/2022\n"
        "Subtotal: $540.00\n"
        "Tax Amount: $20.00\n"
        "Grand Total: $560.00\n"
    )
    initial = {
        "vendor_name": "QuickFix Services",
        "invoice_number": "2024-407-08",
        "invoice_date": "08/12/2022",
        "currency": "USD",
        "subtotal": 540.0,
        "tax_amount": 20.0,
        "discount": 0.0,
        "grand_total": 540.0,  # Wrongly picked subtotal initially
        "line_items": [],
    }
    validator = ValidationAgent()
    val_res, _ = validator.validate(initial, ocr_text=ocr_text)
    assert val_res["critical_count"] >= 1

    reviewer = ReviewerAgent(api_key="", allow_demo_fallback=True)
    reviewed, corrections, _ = reviewer.review(ocr_text, initial, val_res["issues"], ["grand_total"])
    assert reviewed["grand_total"] == 560.0
    assert reviewed["invoice_date"] == "2022-12-08"
    assert len(corrections) >= 2


def test_confidence_scoring_separates_indicators():
    extracted = {
        "vendor_name": "QuickFix Services",
        "invoice_number": "2024-407-08",
        "invoice_date": "2022-12-08",
        "grand_total": 560.0,
        "evidence": {"vendor_name": "QuickFix Services"},
    }
    conf = compute_field_confidences(
        extracted,
        ocr_text="QuickFix Services 2024-407-08 2022-12-08 Grand Total $560.00",
        ocr_quality=0.92,
        validation_issues=[],
        model_assessments={"vendor_name": 0.95},
    )
    assert conf["overall"] > 0.75
    assert "ocr_quality" in conf["fields"]["vendor_name"]["indicators"]
    assert "evidence_match" in conf["fields"]["vendor_name"]["indicators"]
