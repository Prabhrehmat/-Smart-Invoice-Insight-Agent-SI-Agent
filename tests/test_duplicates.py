"""Tests for DuplicateDetectionAgent and FraudAnomalyAgent."""

import pytest
from backend.app import create_app
from backend.agents.duplicate_agent import DuplicateDetectionAgent
from backend.agents.fraud_agent import FraudAnomalyAgent
from backend.models.schema import Invoice, db


@pytest.fixture
def app_ctx(tmp_path):
    db_file = tmp_path / "test_dup.db"
    app = create_app({"TESTING": True, "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}"})
    with app.app_context():
        yield app


def test_duplicate_and_anomaly_detection(app_ctx):
    existing = Invoice(
        invoice_uid="INV-EXIST-01",
        vendor_name="QuickFix Services",
        invoice_number="2024-407-08",
        invoice_date="2022-12-08",
        currency="USD",
        subtotal=540.0,
        tax_amount=20.0,
        grand_total=560.0,
        file_name="inv1.pdf",
        stored_file_path="inv1.pdf",
        file_hash="abc123hash",
        file_type="pdf",
        status="APPROVED",
    )
    db.session.add(existing)
    db.session.commit()

    dup_agent = DuplicateDetectionAgent()
    dup_res, _ = dup_agent.check(
        {"vendor_name": "QuickFix Services", "invoice_number": "2024-407-08", "invoice_date": "2022-12-08", "grand_total": 560.0},
        file_hash="different_hash",
    )
    assert dup_res["is_duplicate"] is True
    assert dup_res["matches"][0]["match_type"] == "vendor_invoice_num"

    fraud_agent = FraudAnomalyAgent(high_amount_threshold=50000.0, risk_threshold=60.0)
    anom_res, _ = fraud_agent.analyze(
        {
            "vendor_name": "Nova Consulting Group",
            "invoice_number": "NCG-777",
            "subtotal": 53571.43,
            "tax_amount": 21428.57,
            "grand_total": 75000.0,
        },
        duplicate_result={"is_duplicate": False},
    )
    assert anom_res["risk_score"] >= 50.0
    assert any(r["rule"] == "HIGH_INVOICE_AMOUNT" for r in anom_res["triggered_rules"])
    assert any(r["rule"] == "UNEXPECTED_TAX_RATE" for r in anom_res["triggered_rules"])
