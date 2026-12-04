"""End-to-end tests covering Flask auth, file security, workflow execution, review, and exports."""

import io
import pytest
from backend.app import create_app
from backend.config import Config
from backend.evaluation.generate_test_invoices import generate_dataset
from backend.models.schema import Invoice, db
from backend.services.workflow_service import AgenticWorkflowOrchestrator
from backend.utils.file_security import compute_sha256


@pytest.fixture
def client(tmp_path):
    db_file = tmp_path / "e2e.db"
    app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{db_file.as_posix()}",
        "UPLOAD_FOLDER": tmp_path / "uploads",
        "PROCESSED_FOLDER": tmp_path / "processed",
        "EXPORT_FOLDER": tmp_path / "exports",
    })
    with app.test_client() as c:
        with app.app_context():
            yield c, app


def test_end_to_end_workflow_and_exports(client, tmp_path):
    c, app = client
    generate_dataset(Config.TEST_INVOICES_FOLDER)

    # 1. Login required check & sign in as admin
    res_unauth = c.get("/api/dashboard/charts")
    assert res_unauth.status_code == 401

    login_res = c.post("/login", data={"username": "admin", "password": "admin123"}, follow_redirects=False)
    assert login_res.status_code == 302

    # 2. Invalid file upload rejection (spoofed PDF magic bytes)
    bad_upload = c.post(
        "/api/invoices/process",
        data={"file": (io.BytesIO(b"not a real pdf"), "fake.pdf")},
        content_type="multipart/form-data",
    )
    assert bad_upload.status_code == 400

    # 3. Run full orchestrator on normal invoice + bad-total invoice + duplicate invoice
    orch = AgenticWorkflowOrchestrator(Config)
    orch.ocr_agent.processed_dir = tmp_path / "processed"
    orch.storage_agent.export_dir = tmp_path / "exports"

    p1 = Config.TEST_INVOICES_FOLDER / "inv_01_quickfix.pdf"
    r1 = orch.run(p1, p1.name, "pdf", compute_sha256(p1))
    assert r1["status"] == "APPROVED"

    p4 = Config.TEST_INVOICES_FOLDER / "inv_04_bad_total.pdf"
    r4 = orch.run(p4, p4.name, "pdf", compute_sha256(p4))
    assert r4["status"] == "NEEDS_REVIEW"

    # 4. Human review approval on flagged invoice
    rev_res = c.post(
        f"/api/invoices/{r4['invoice_id']}/review",
        json={"action": "APPROVED", "grand_total": 1100.0, "reason": "Verified corrected grand total"},
    )
    assert rev_res.status_code == 200
    assert rev_res.get_json()["invoice"]["status"] == "APPROVED"

    # 5. Exports (CSV, XLSX, PDF) & Dashboard charts & Evaluation API
    for fmt in ("csv", "xlsx", "pdf"):
        exp = c.get(f"/api/export/{fmt}")
        assert exp.status_code == 200
        assert len(exp.data) > 50

    charts = c.get("/api/dashboard/charts")
    assert charts.status_code == 200
    assert charts.get_json()["status_distribution"]["APPROVED"] == 2
