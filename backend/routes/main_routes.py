"""Web UI routes for Upload, Dashboard, Results, Monitor, History, Vendors, Reports, Review, and Evaluation."""

import json
from pathlib import Path
from flask import Blueprint, abort, current_app, g, render_template, request, send_file

from backend.models.schema import Invoice, ProcessingHistory, Vendor, db
from backend.services.auth_service import login_required, role_required
from backend.services.export_service import filter_invoices

main_bp = Blueprint("main", __name__)


def _safe_json(raw: str, default):
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


@main_bp.route("/")
@main_bp.route("/upload")
@login_required
def upload_page():
    """PPT-matched main Upload Invoice screen with live Agentic Loop Processing view."""
    api_configured = bool(current_app.config.get("OPENAI_API_KEY"))
    return render_template(
        "upload.html",
        user=g.current_user,
        api_configured=api_configured,
        active_nav="upload",
    )


@main_bp.route("/dashboard")
@login_required
def dashboard():
    """Enterprise financial analytics dashboard."""
    invoices = Invoice.query.all()
    total = len(invoices)
    approved = sum(1 for i in invoices if i.status == "APPROVED")
    rejected = sum(1 for i in invoices if i.status == "REJECTED")
    pending = sum(1 for i in invoices if i.status == "NEEDS_REVIEW")
    duplicates = sum(1 for i in invoices if i.is_duplicate)
    total_value = round(sum(float(i.grand_total or 0.0) for i in invoices), 2)
    total_tax = round(sum(float(i.tax_amount or 0.0) for i in invoices), 2)
    avg_time = round(sum(float(i.processing_time_sec or 0.0) for i in invoices) / total, 2) if total else 0.0
    avg_iter = round(sum(int(i.loop_iterations or 1) for i in invoices) / total, 2) if total else 0.0

    recent_invoices = Invoice.query.order_by(Invoice.created_at.desc()).limit(6).all()
    return render_template(
        "dashboard.html",
        user=g.current_user,
        active_nav="dashboard",
        kpis={
            "total": total,
            "approved": approved,
            "rejected": rejected,
            "pending": pending,
            "duplicates": duplicates,
            "total_value": total_value,
            "total_tax": total_tax,
            "avg_time": avg_time,
            "avg_iter": avg_iter,
        },
        recent_invoices=recent_invoices,
    )


@main_bp.route("/invoices/<int:invoice_id>")
@login_required
def invoice_result(invoice_id: int):
    """Invoice Results page showing extracted fields, confidence, preview, validation, reviewer fixes, duplicates & anomalies."""
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice:
        abort(404)

    confidence_report = _safe_json(invoice.field_confidences_json, {"overall": 0.0, "overall_percent": 0, "fields": {}})
    evidence = _safe_json(invoice.evidence_json, {})
    initial_ext = _safe_json(invoice.initial_extraction_json, {})
    reviewed_ext = _safe_json(invoice.reviewed_extraction_json, {})
    final_ext = _safe_json(invoice.final_extraction_json, {})

    preview_file = Path(current_app.config["PROCESSED_FOLDER"]) / f"{invoice.invoice_uid}_preview.png"
    has_preview = preview_file.exists()

    return render_template(
        "results.html",
        user=g.current_user,
        active_nav="history",
        invoice=invoice,
        confidence_report=confidence_report,
        evidence=evidence,
        initial_ext=initial_ext,
        reviewed_ext=reviewed_ext,
        final_ext=final_ext,
        has_preview=has_preview,
        safe_json=_safe_json,
    )


@main_bp.route("/invoices/<int:invoice_id>/monitor")
@login_required
def agent_monitor(invoice_id: int):
    """Visual Agent Activity Monitor timeline for a specific invoice."""
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice:
        abort(404)
    return render_template(
        "monitor.html",
        user=g.current_user,
        active_nav="monitor",
        invoice=invoice,
        safe_json=_safe_json,
    )


@main_bp.route("/monitor")
@login_required
def monitor_latest():
    """Agent Activity Monitor landing on the most recent invoice or empty state."""
    latest = Invoice.query.order_by(Invoice.created_at.desc()).first()
    recent_list = Invoice.query.order_by(Invoice.created_at.desc()).limit(15).all()
    return render_template(
        "monitor.html",
        user=g.current_user,
        active_nav="monitor",
        invoice=latest,
        recent_list=recent_list,
        safe_json=_safe_json,
    )


@main_bp.route("/history")
@login_required
def history_page():
    """PPT-matched Invoice History page with search, filter, sort, and KPI summary cards."""
    search = request.args.get("q", "").strip()
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    vendor = request.args.get("vendor", "").strip()
    status = request.args.get("status", "ALL").strip()
    sort_by = request.args.get("sort", "newest").strip()

    query = Invoice.query
    if search:
        like = f"%{search}%"
        query = query.filter(
            (Invoice.vendor_name.ilike(like))
            | (Invoice.invoice_number.ilike(like))
            | (Invoice.invoice_uid.ilike(like))
        )
    if date_from:
        query = query.filter(Invoice.invoice_date >= date_from)
    if date_to:
        query = query.filter(Invoice.invoice_date <= date_to)
    if vendor:
        query = query.filter(Invoice.vendor_name.ilike(f"%{vendor}%"))
    if status and status.upper() != "ALL":
        query = query.filter(Invoice.status == status.upper())

    if sort_by == "amount_desc":
        query = query.order_by(Invoice.grand_total.desc())
    elif sort_by == "amount_asc":
        query = query.order_by(Invoice.grand_total.asc())
    else:
        query = query.order_by(Invoice.created_at.desc())

    invoices = query.all()

    all_invoices = Invoice.query.all()
    total_count = len(all_invoices)
    approved_count = sum(1 for i in all_invoices if i.status == "APPROVED")
    avg_time = round(sum(float(i.processing_time_sec or 0.0) for i in all_invoices) / total_count, 2) if total_count else 0.0
    success_rate = int(round((approved_count / total_count) * 100)) if total_count else 0
    avg_iter = round(sum(int(i.loop_iterations or 1) for i in all_invoices) / total_count, 1) if total_count else 0.0

    return render_template(
        "history.html",
        user=g.current_user,
        active_nav="history",
        invoices=invoices,
        stats={
            "total": total_count,
            "avg_time": avg_time,
            "success_rate": success_rate,
            "avg_iter": avg_iter,
        },
        filters={
            "q": search,
            "date_from": date_from,
            "date_to": date_to,
            "vendor": vendor,
            "status": status,
            "sort": sort_by,
        },
    )


@main_bp.route("/review")
@login_required
def review_queue():
    """Human-in-the-loop review queue for NEEDS_REVIEW and REJECTED invoices."""
    pending = (
        Invoice.query.filter(Invoice.status.in_(["NEEDS_REVIEW", "REJECTED"]))
        .order_by(Invoice.created_at.desc())
        .all()
    )
    selected_id = request.args.get("invoice_id", type=int)
    selected_invoice = db.session.get(Invoice, selected_id) if selected_id else (pending[0] if pending else None)
    history_logs = (
        ProcessingHistory.query.filter_by(invoice_id=selected_invoice.id).order_by(ProcessingHistory.created_at.desc()).all()
        if selected_invoice
        else []
    )
    return render_template(
        "review.html",
        user=g.current_user,
        active_nav="review",
        pending_invoices=pending,
        selected_invoice=selected_invoice,
        history_logs=history_logs,
        safe_json=_safe_json,
    )


@main_bp.route("/vendors")
@login_required
def vendors_page():
    """Vendor Master management and extracted-vs-registered comparison."""
    vendors = Vendor.query.order_by(Vendor.name.asc()).all()
    vendor_stats = {}
    for v in vendors:
        invs = v.invoices.all()
        vendor_stats[v.id] = {
            "count": len(invs),
            "spend": round(sum(float(i.grand_total or 0.0) for i in invs), 2),
        }
    return render_template(
        "vendors.html",
        user=g.current_user,
        active_nav="vendors",
        vendors=vendors,
        vendor_stats=vendor_stats,
    )


@main_bp.route("/reports")
@login_required
def reports_page():
    """Reports & Export center (CSV, Excel, PDF, date-wise & vendor-wise filters)."""
    date_from = request.args.get("date_from", "").strip()
    date_to = request.args.get("date_to", "").strip()
    vendor = request.args.get("vendor", "").strip()
    status = request.args.get("status", "ALL").strip()

    filtered = filter_invoices(date_from or None, date_to or None, vendor or None, status or None)
    vendor_summary = {}
    for inv in filtered:
        vname = inv.vendor_name or "Unknown Vendor"
        entry = vendor_summary.setdefault(vname, {"count": 0, "tax": 0.0, "total": 0.0})
        entry["count"] += 1
        entry["tax"] += float(inv.tax_amount or 0.0)
        entry["total"] += float(inv.grand_total or 0.0)

    return render_template(
        "reports.html",
        user=g.current_user,
        active_nav="reports",
        invoices=filtered,
        vendor_summary=sorted(vendor_summary.items(), key=lambda x: x[1]["total"], reverse=True),
        filters={"date_from": date_from, "date_to": date_to, "vendor": vendor, "status": status},
    )


@main_bp.route("/evaluation")
@login_required
def evaluation_page():
    """Evaluation metrics dashboard executing against labeled test_invoices."""
    return render_template(
        "evaluation.html",
        user=g.current_user,
        active_nav="evaluation",
    )


@main_bp.route("/files/preview/<invoice_uid>")
@login_required
def serve_preview(invoice_uid: str):
    """Authorized serving of invoice PNG preview image."""
    invoice = Invoice.query.filter_by(invoice_uid=invoice_uid).first()
    if not invoice:
        abort(404)
    preview_path = Path(current_app.config["PROCESSED_FOLDER"]) / f"{invoice.invoice_uid}_preview.png"
    if not preview_path.exists():
        abort(404)
    return send_file(preview_path, mimetype="image/png")


@main_bp.route("/files/original/<int:invoice_id>")
@login_required
def serve_original_file(invoice_id: int):
    """Authorized serving of the stored invoice document."""
    invoice = db.session.get(Invoice, invoice_id)
    if not invoice:
        abort(404)
    path = Path(invoice.stored_file_path)
    if not path.exists():
        abort(404)
    return send_file(path, download_name=invoice.file_name)
