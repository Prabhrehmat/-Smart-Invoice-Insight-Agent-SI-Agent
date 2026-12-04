"""REST API routes for asynchronous processing, dashboard charts, human review, vendors, exports, and evaluation."""

import json
import shutil
import threading
import uuid
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict

from flask import Blueprint, Response, current_app, g, jsonify, request

from backend.config import Config
from backend.database import normalize_vendor_name
from backend.models.schema import Invoice, ProcessingHistory, Vendor, db
from backend.services.auth_service import login_required, role_required
from backend.services.export_service import (
    filter_invoices,
    generate_csv_bytes,
    generate_excel_bytes,
    generate_pdf_report_bytes,
)
from backend.services.workflow_service import AgenticWorkflowOrchestrator
from backend.utils.file_security import compute_sha256, save_uploaded_invoice
from backend.evaluation.evaluator import run_evaluation_suite

api_bp = Blueprint("api", __name__, url_prefix="/api")

# In-memory job tracker for real-time Agentic Loop Processing UI updates
_JOBS: Dict[str, Dict[str, Any]] = {}
_JOBS_LOCK = threading.Lock()


def _init_job(job_id: str, file_name: str) -> None:
    with _JOBS_LOCK:
        _JOBS[job_id] = {
            "job_id": job_id,
            "file_name": file_name,
            "state": "running",
            "steps": {
                "ocr": {"label": "OCR Extraction", "subtitle": "Reading text from invoice", "status": "pending", "detail": ""},
                "extractor": {"label": "Extractor Agent", "subtitle": "AI extracting structured data", "status": "pending", "detail": ""},
                "validation": {"label": "Validation Module", "subtitle": "Checking for errors", "status": "pending", "detail": ""},
                "reviewer": {"label": "Reviewer Agent", "subtitle": "AI correcting mistakes", "status": "pending", "detail": ""},
                "duplicate": {"label": "Duplicate Detection", "subtitle": "Checking existing records", "status": "pending", "detail": ""},
                "anomaly": {"label": "Anomaly Detection", "subtitle": "Scoring financial risk", "status": "pending", "detail": ""},
                "decision": {"label": "Decision Agent", "subtitle": "Evaluating approval rules", "status": "pending", "detail": ""},
                "storage": {"label": "Storage Module", "subtitle": "Saving to database & CSV", "status": "pending", "detail": ""},
            },
            "result": None,
            "error": None,
        }


def _update_job_step(job_id: str, event: Dict[str, Any]) -> None:
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return
        step_key = event.get("step")
        if step_key in job["steps"]:
            job["steps"][step_key]["status"] = event.get("status", "running")
            job["steps"][step_key]["detail"] = event.get("detail", "")


@api_bp.route("/health")
def health():
    return jsonify({"status": "ok", "openai_configured": bool(current_app.config.get("OPENAI_API_KEY"))})


@api_bp.route("/invoices/process", methods=["POST"])
@login_required
def process_invoice():
    """Upload and trigger the 8-agent processing pipeline asynchronously with live progress."""
    if "file" not in request.files:
        return jsonify({"error": "No file part in request."}), 400

    file_storage = request.files["file"]
    try:
        saved_path, clean_name, ext, file_hash = save_uploaded_invoice(
            file_storage=file_storage,
            upload_dir=current_app.config["UPLOAD_FOLDER"],
            allowed_extensions=current_app.config["ALLOWED_EXTENSIONS"],
            max_bytes=current_app.config["MAX_CONTENT_LENGTH"],
        )
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    job_id = uuid.uuid4().hex[:12]
    _init_job(job_id, clean_name)

    app_obj = current_app._get_current_object()
    uploader_id = g.current_user.id

    def _worker():
        with app_obj.app_context():
            try:
                orchestrator = AgenticWorkflowOrchestrator(Config)
                res = orchestrator.run(
                    file_path=saved_path,
                    file_name=clean_name,
                    file_ext=ext,
                    file_hash=file_hash,
                    uploaded_by=uploader_id,
                    progress_callback=lambda ev: _update_job_step(job_id, ev),
                )
                with _JOBS_LOCK:
                    _JOBS[job_id]["state"] = "completed"
                    _JOBS[job_id]["result"] = res
            except Exception as exc:
                with _JOBS_LOCK:
                    _JOBS[job_id]["state"] = "failed"
                    _JOBS[job_id]["error"] = str(exc)

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()

    return jsonify({"job_id": job_id, "file_name": clean_name}), 202


@api_bp.route("/invoices/process-sample/<sample_key>", methods=["POST"])
@login_required
def process_sample_invoice(sample_key: str):
    """Run one of the bundled sample invoices for instant 1-click demonstration."""
    sample_map = {
        "normal": "inv_01_quickfix.pdf",
        "gstin": "inv_02_globalparts.pdf",
        "bad_total": "inv_04_bad_total.pdf",
        "scanned": "inv_06_scanned_lowq.png",
        "anomaly": "inv_07_suspicious_anomaly.pdf",
    }
    fname = sample_map.get(sample_key)
    if not fname:
        return jsonify({"error": "Unknown sample key."}), 404

    src_path = Path(current_app.config["TEST_INVOICES_FOLDER"]) / fname
    if not src_path.exists():
        from backend.evaluation.generate_test_invoices import generate_dataset
        generate_dataset(Path(current_app.config["TEST_INVOICES_FOLDER"]))

    if not src_path.exists():
        return jsonify({"error": "Sample invoice file missing."}), 404

    upload_dir = Path(current_app.config["UPLOAD_FOLDER"])
    upload_dir.mkdir(parents=True, exist_ok=True)
    saved_path = upload_dir / f"{uuid.uuid4().hex[:10]}_{fname}"
    shutil.copy2(src_path, saved_path)
    ext = fname.rsplit(".", 1)[1].lower()
    file_hash = compute_sha256(saved_path)

    job_id = uuid.uuid4().hex[:12]
    _init_job(job_id, fname)

    app_obj = current_app._get_current_object()
    uploader_id = g.current_user.id

    def _worker():
        with app_obj.app_context():
            try:
                orchestrator = AgenticWorkflowOrchestrator(Config)
                res = orchestrator.run(
                    file_path=saved_path,
                    file_name=fname,
                    file_ext=ext,
                    file_hash=file_hash,
                    uploaded_by=uploader_id,
                    progress_callback=lambda ev: _update_job_step(job_id, ev),
                )
                with _JOBS_LOCK:
                    _JOBS[job_id]["state"] = "completed"
                    _JOBS[job_id]["result"] = res
            except Exception as exc:
                with _JOBS_LOCK:
                    _JOBS[job_id]["state"] = "failed"
                    _JOBS[job_id]["error"] = str(exc)

    threading.Thread(target=_worker, daemon=True).start()
    return jsonify({"job_id": job_id, "file_name": fname}), 202


@api_bp.route("/jobs/<job_id>", methods=["GET"])
@login_required
def get_job_status(job_id: str):
    """Poll real-time step progress for an in-flight invoice processing job."""
    with _JOBS_LOCK:
        job = _JOBS.get(job_id)
        if not job:
            return jsonify({"error": "Job not found"}), 404
        return jsonify(job)


@api_bp.route("/invoices/<int:invoice_id>", methods=["GET"])
@login_required
def get_invoice_detail(invoice_id: int):
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404
    data = invoice.to_dict()
    data["line_items"] = [li.to_dict() for li in invoice.line_items]
    return jsonify(data)


@api_bp.route("/invoices/<int:invoice_id>/review", methods=["POST"])
@role_required("admin", "reviewer")
def submit_human_review(invoice_id: int):
    """Human-in-the-loop correction, approval, or rejection endpoint."""
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice:
        return jsonify({"error": "Invoice not found"}), 404

    payload = request.get_json(silent=True) or {}
    action = (payload.get("action") or "").upper()
    if action not in {"APPROVED", "REJECTED"}:
        return jsonify({"error": "Action must be APPROVED or REJECTED."}), 400

    reason = (payload.get("reason") or "").strip() or f"Manually marked {action} by {g.current_user.username}."
    prev_status = invoice.status
    changes = {}

    editable_fields = [
        ("vendor_name", str),
        ("vendor_gstin", str),
        ("invoice_number", str),
        ("invoice_date", str),
        ("due_date", str),
        ("currency", str),
        ("subtotal", float),
        ("tax_amount", float),
        ("discount", float),
        ("grand_total", float),
    ]
    for field, caster in editable_fields:
        if field in payload and payload[field] not in (None, ""):
            try:
                new_val = caster(payload[field])
            except (TypeError, ValueError):
                return jsonify({"error": f"Invalid value for {field}"}), 400
            old_val = getattr(invoice, field)
            if old_val != new_val:
                changes[field] = {"old": old_val, "new": new_val}
                setattr(invoice, field, new_val)

    invoice.status = action
    invoice.decision_reason = reason
    invoice.reviewed_by = g.current_user.id

    db.session.add(
        ProcessingHistory(
            invoice_id=invoice.id,
            actor_id=g.current_user.id,
            action=f"HUMAN_{action}",
            previous_status=prev_status,
            new_status=action,
            changes_json=json.dumps(changes),
            notes=reason,
        )
    )
    db.session.commit()

    return jsonify({"status": "ok", "invoice": invoice.to_dict(), "changes": changes})


@api_bp.route("/dashboard/charts", methods=["GET"])
@login_required
def dashboard_charts():
    """Return real aggregated analytics for Chart.js dashboard charts."""
    invoices = Invoice.query.all()

    monthly = defaultdict(lambda: {"count": 0, "amount": 0.0})
    vendor_spend = defaultdict(float)
    status_dist = {"APPROVED": 0, "NEEDS_REVIEW": 0, "REJECTED": 0}

    for inv in invoices:
        status_dist[inv.status] = status_dist.get(inv.status, 0) + 1
        vname = inv.vendor_name or "Unknown"
        vendor_spend[vname] += float(inv.grand_total or 0.0)

        month_key = "Unknown"
        if inv.invoice_date and len(inv.invoice_date) >= 7:
            month_key = inv.invoice_date[:7]
        elif inv.created_at:
            month_key = inv.created_at.strftime("%Y-%m")
        monthly[month_key]["count"] += 1
        monthly[month_key]["amount"] += float(inv.grand_total or 0.0)

    sorted_months = sorted(k for k in monthly.keys() if k != "Unknown")
    top_vendors = sorted(vendor_spend.items(), key=lambda x: x[1], reverse=True)[:7]

    return jsonify({
        "monthly": {
            "labels": sorted_months,
            "amounts": [round(monthly[m]["amount"], 2) for m in sorted_months],
            "counts": [monthly[m]["count"] for m in sorted_months],
        },
        "vendors": {
            "labels": [v[0] for v in top_vendors],
            "amounts": [round(v[1], 2) for v in top_vendors],
        },
        "status_distribution": status_dist,
    })


@api_bp.route("/vendors", methods=["POST"])
@role_required("admin", "reviewer")
def create_vendor():
    payload = request.get_json(silent=True) or {}
    name = (payload.get("name") or "").strip()
    if not name:
        return jsonify({"error": "Vendor name is required."}), 400

    norm = normalize_vendor_name(name)
    if Vendor.query.filter_by(normalized_name=norm).first():
        return jsonify({"error": "Vendor already exists."}), 409

    vendor = Vendor(
        name=name,
        normalized_name=norm,
        gstin=(payload.get("gstin") or "").strip().upper() or None,
        address=(payload.get("address") or "").strip() or None,
        email=(payload.get("email") or "").strip() or None,
        phone=(payload.get("phone") or "").strip() or None,
        default_currency=(payload.get("default_currency") or "USD").strip().upper(),
        payment_terms=(payload.get("payment_terms") or "").strip() or None,
        is_verified=bool(payload.get("is_verified", True)),
        notes=(payload.get("notes") or "").strip() or None,
    )
    db.session.add(vendor)
    db.session.commit()
    return jsonify({"vendor": vendor.to_dict()}), 201


@api_bp.route("/vendors/<int:vendor_id>", methods=["PUT"])
@role_required("admin", "reviewer")
def update_vendor(vendor_id: int):
    vendor = db.session.get(Vendor, vendor_id)
    if not vendor:
        return jsonify({"error": "Vendor not found"}), 404

    payload = request.get_json(silent=True) or {}
    if payload.get("name"):
        vendor.name = payload["name"].strip()
        vendor.normalized_name = normalize_vendor_name(vendor.name)
    for field in ("gstin", "address", "email", "phone", "default_currency", "payment_terms", "notes"):
        if field in payload:
            val = (payload[field] or "").strip()
            setattr(vendor, field, val.upper() if field in {"gstin", "default_currency"} and val else (val or None))
    if "is_verified" in payload:
        vendor.is_verified = bool(payload["is_verified"])

    db.session.commit()
    return jsonify({"vendor": vendor.to_dict()})


@api_bp.route("/export/<fmt>", methods=["GET"])
@login_required
def export_report(fmt: str):
    """Export filtered invoices as CSV, Excel (.xlsx), or PDF."""
    date_from = request.args.get("date_from") or None
    date_to = request.args.get("date_to") or None
    vendor = request.args.get("vendor") or None
    status = request.args.get("status") or None
    invoices = filter_invoices(date_from, date_to, vendor, status)

    fmt = fmt.lower()
    if fmt == "csv":
        data = generate_csv_bytes(invoices)
        return Response(
            data,
            mimetype="text/csv",
            headers={"Content-Disposition": "attachment; filename=agentic_invoices_report.csv"},
        )
    if fmt in {"xlsx", "excel"}:
        data = generate_excel_bytes(invoices)
        return Response(
            data,
            mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": "attachment; filename=agentic_invoices_report.xlsx"},
        )
    if fmt == "pdf":
        data = generate_pdf_report_bytes(invoices)
        return Response(
            data,
            mimetype="application/pdf",
            headers={"Content-Disposition": "attachment; filename=agentic_invoices_report.pdf"},
        )
    return jsonify({"error": "Unsupported export format. Use csv, xlsx, or pdf."}), 400


@api_bp.route("/evaluation/run", methods=["POST", "GET"])
@login_required
def run_evaluation():
    """Run real evaluation metrics against labeled test invoices in data/test_invoices/."""
    report = run_evaluation_suite(current_app.config["TEST_INVOICES_FOLDER"])
    return jsonify(report)
