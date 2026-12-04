"""Reporting and export service generating CSV, Excel (.xlsx), and PDF reports."""

import csv
import io
from datetime import datetime
from typing import Any, Dict, List, Optional

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from backend.models.schema import Invoice


def filter_invoices(
    date_from: Optional[str] = None,
    date_to: Optional[str] = None,
    vendor_name: Optional[str] = None,
    status: Optional[str] = None,
) -> List[Invoice]:
    """Query invoices with optional date range, vendor, and status filters."""
    query = Invoice.query
    if date_from:
        query = query.filter(Invoice.invoice_date >= date_from)
    if date_to:
        query = query.filter(Invoice.invoice_date <= date_to)
    if vendor_name:
        query = query.filter(Invoice.vendor_name.ilike(f"%{vendor_name.strip()}%"))
    if status and status.upper() != "ALL":
        query = query.filter(Invoice.status == status.upper())
    return query.order_by(Invoice.created_at.desc()).all()


def generate_csv_bytes(invoices: List[Invoice]) -> bytes:
    """Serialize invoice records into UTF-8 CSV bytes."""
    buf = io.StringIO()
    headers = [
        "Invoice UID",
        "Vendor Name",
        "Vendor GSTIN",
        "Invoice Number",
        "Invoice Date",
        "Due Date",
        "Currency",
        "Subtotal",
        "Tax Amount",
        "Discount",
        "Grand Total",
        "Status",
        "Confidence (%)",
        "Loop Iterations",
        "Processing Time (s)",
        "Anomaly Risk",
        "Duplicate",
        "Processed At",
    ]
    writer = csv.writer(buf)
    writer.writerow(headers)
    for inv in invoices:
        writer.writerow([
            inv.invoice_uid,
            inv.vendor_name or "",
            inv.vendor_gstin or "",
            inv.invoice_number or "",
            inv.invoice_date or "",
            inv.due_date or "",
            inv.currency or "USD",
            inv.subtotal if inv.subtotal is not None else "",
            inv.tax_amount if inv.tax_amount is not None else "",
            inv.discount if inv.discount is not None else 0.0,
            inv.grand_total if inv.grand_total is not None else "",
            inv.status,
            round((inv.confidence_overall or 0.0) * 100, 1),
            inv.loop_iterations,
            round(inv.processing_time_sec or 0.0, 2),
            round(inv.anomaly_risk_score or 0.0, 1),
            "Yes" if inv.is_duplicate else "No",
            inv.created_at.strftime("%Y-%m-%d %H:%M") if inv.created_at else "",
        ])
    return buf.getvalue().encode("utf-8")


def generate_excel_bytes(invoices: List[Invoice]) -> bytes:
    """Create a multi-sheet styled Excel workbook (Invoices + Vendor Summary)."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Processed Invoices"

    header_fill = PatternFill(start_color="5B5CE6", end_color="5B5CE6", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)

    headers = [
        "Invoice UID",
        "Vendor Name",
        "Invoice #",
        "Date",
        "Currency",
        "Subtotal",
        "Tax",
        "Grand Total",
        "Status",
        "Confidence %",
        "Iterations",
        "Time (s)",
        "Risk Score",
        "Duplicate",
    ]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    vendor_totals: Dict[str, Dict[str, Any]] = {}
    for inv in invoices:
        ws.append([
            inv.invoice_uid,
            inv.vendor_name or "-",
            inv.invoice_number or "-",
            inv.invoice_date or "-",
            inv.currency or "USD",
            inv.subtotal or 0.0,
            inv.tax_amount or 0.0,
            inv.grand_total or 0.0,
            inv.status,
            round((inv.confidence_overall or 0.0) * 100, 1),
            inv.loop_iterations,
            round(inv.processing_time_sec or 0.0, 2),
            round(inv.anomaly_risk_score or 0.0, 1),
            "Yes" if inv.is_duplicate else "No",
        ])
        vname = inv.vendor_name or "Unknown Vendor"
        agg = vendor_totals.setdefault(vname, {"count": 0, "subtotal": 0.0, "tax": 0.0, "total": 0.0})
        agg["count"] += 1
        agg["subtotal"] += float(inv.subtotal or 0.0)
        agg["tax"] += float(inv.tax_amount or 0.0)
        agg["total"] += float(inv.grand_total or 0.0)

    for col in ws.columns:
        max_len = max(len(str(c.value or "")) for c in col)
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 34)

    # Sheet 2: Vendor-wise Expenditure
    ws_v = wb.create_sheet("Vendor Expenditure")
    v_headers = ["Vendor Name", "Invoice Count", "Total Subtotal", "Total Tax", "Total Expenditure"]
    ws_v.append(v_headers)
    for col_idx in range(1, len(v_headers) + 1):
        cell = ws_v.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font

    for vname, agg in sorted(vendor_totals.items(), key=lambda x: x[1]["total"], reverse=True):
        ws_v.append([
            vname,
            agg["count"],
            round(agg["subtotal"], 2),
            round(agg["tax"], 2),
            round(agg["total"], 2),
        ])

    for col in ws_v.columns:
        max_len = max(len(str(c.value or "")) for c in col)
        ws_v.column_dimensions[col[0].column_letter].width = min(max_len + 4, 36)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


def generate_pdf_report_bytes(invoices: List[Invoice], title: str = "Agentic AI Invoice Processing Report") -> bytes:
    """Generate a formatted PDF summary report using ReportLab."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4), leftMargin=28, rightMargin=28, topMargin=28, bottomMargin=28)
    styles = getSampleStyleSheet()
    elements: List[Any] = []

    elements.append(Paragraph(f"<b>{title}</b>", styles["Title"]))
    elements.append(
        Paragraph(
            f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} | Total Records: {len(invoices)}",
            styles["Normal"],
        )
    )
    elements.append(Spacer(1, 14))

    total_spend = sum(float(i.grand_total or 0.0) for i in invoices)
    total_tax = sum(float(i.tax_amount or 0.0) for i in invoices)
    approved_cnt = sum(1 for i in invoices if i.status == "APPROVED")
    review_cnt = sum(1 for i in invoices if i.status == "NEEDS_REVIEW")
    rejected_cnt = sum(1 for i in invoices if i.status == "REJECTED")

    summary_data = [
        ["Total Invoices", "Approved", "Needs Review", "Rejected", "Total Tax", "Total Value"],
        [
            str(len(invoices)),
            str(approved_cnt),
            str(review_cnt),
            str(rejected_cnt),
            f"${total_tax:,.2f}",
            f"${total_spend:,.2f}",
        ],
    ]
    summary_table = Table(summary_data, colWidths=[115, 95, 105, 95, 130, 140])
    summary_table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#5B5CE6")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("ALIGN", (0, 0), (-1, -1), "CENTER"),
        ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
        ("BACKGROUND", (0, 1), (-1, 1), colors.HexColor("#F8FAFC")),
        ("TOPPADDING", (0, 0), (-1, -1), 7),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    elements.append(summary_table)
    elements.append(Spacer(1, 18))

    rows = [["UID", "Vendor", "Invoice #", "Date", "Tax", "Total", "Conf %", "Iter", "Status"]]
    for inv in invoices:
        rows.append([
            inv.invoice_uid,
            (inv.vendor_name or "-")[:28],
            (inv.invoice_number or "-")[:18],
            inv.invoice_date or "-",
            f"{inv.tax_amount:,.2f}" if inv.tax_amount is not None else "-",
            f"{inv.grand_total:,.2f}" if inv.grand_total is not None else "-",
            f"{int(round((inv.confidence_overall or 0) * 100))}%",
            f"{inv.loop_iterations}x",
            inv.status,
        ])

    tbl = Table(rows, colWidths=[85, 165, 95, 75, 65, 75, 50, 35, 85])
    tbl.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8.5),
        ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#E2E8F0")),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
        ("TOPPADDING", (0, 0), (-1, -1), 5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    elements.append(tbl)

    doc.build(elements)
    return buf.getvalue()
