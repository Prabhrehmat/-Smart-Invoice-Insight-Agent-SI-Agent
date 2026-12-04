"""H. Storage Agent.

Persists invoices, line items, vendor links, agent logs, validation results,
duplicate records, anomaly records, and audit history atomically to SQLAlchemy
and updates the structured CSV export file.
"""

import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.exc import IntegrityError

from backend.agents import AgentExecutionRecord, now_iso
from backend.database import normalize_vendor_name
from backend.models.schema import (
    AgentExecutionLog,
    AnomalyRecord,
    DuplicateRecord,
    Invoice,
    InvoiceLineItem,
    ProcessingHistory,
    ValidationResult,
    Vendor,
    db,
)


class StorageAgent:
    """Persists complete invoice processing outcomes to the relational DB and CSV."""

    name = "Storage Agent"

    def __init__(self, export_dir: Path) -> None:
        self.export_dir = export_dir

    def _sync_csv_export(self) -> Path:
        """Regenerate structured CSV file from all stored invoices."""
        self.export_dir.mkdir(parents=True, exist_ok=True)
        csv_path = self.export_dir / "invoices.csv"
        invoices = Invoice.query.order_by(Invoice.created_at.desc()).all()

        headers = [
            "id",
            "invoice_uid",
            "vendor_name",
            "vendor_gstin",
            "invoice_number",
            "invoice_date",
            "due_date",
            "currency",
            "subtotal",
            "tax_amount",
            "discount",
            "grand_total",
            "status",
            "confidence_overall",
            "loop_iterations",
            "processing_time_sec",
            "anomaly_risk_score",
            "is_duplicate",
            "processing_mode",
            "file_name",
            "created_at",
        ]
        with open(csv_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=headers)
            writer.writeheader()
            for inv in invoices:
                writer.writerow({
                    "id": inv.id,
                    "invoice_uid": inv.invoice_uid,
                    "vendor_name": inv.vendor_name or "",
                    "vendor_gstin": inv.vendor_gstin or "",
                    "invoice_number": inv.invoice_number or "",
                    "invoice_date": inv.invoice_date or "",
                    "due_date": inv.due_date or "",
                    "currency": inv.currency or "USD",
                    "subtotal": inv.subtotal if inv.subtotal is not None else "",
                    "tax_amount": inv.tax_amount if inv.tax_amount is not None else "",
                    "discount": inv.discount if inv.discount is not None else 0.0,
                    "grand_total": inv.grand_total if inv.grand_total is not None else "",
                    "status": inv.status,
                    "confidence_overall": round((inv.confidence_overall or 0.0) * 100, 1),
                    "loop_iterations": inv.loop_iterations,
                    "processing_time_sec": round(inv.processing_time_sec or 0.0, 2),
                    "anomaly_risk_score": round(inv.anomaly_risk_score or 0.0, 1),
                    "is_duplicate": inv.is_duplicate,
                    "processing_mode": inv.processing_mode,
                    "file_name": inv.file_name,
                    "created_at": inv.created_at.isoformat() if inv.created_at else "",
                })
        return csv_path

    def save(
        self,
        invoice_uid: str,
        file_info: Dict[str, Any],
        ocr_result: Dict[str, Any],
        initial_extraction: Dict[str, Any],
        reviewed_extraction: Optional[Dict[str, Any]],
        final_extraction: Dict[str, Any],
        confidence_report: Dict[str, Any],
        validation_history: List[Dict[str, Any]],
        duplicate_result: Dict[str, Any],
        anomaly_result: Dict[str, Any],
        decision_result: Dict[str, Any],
        agent_records: List[AgentExecutionRecord],
        loop_iterations: int,
        reviewer_applied: bool,
        processing_mode: str,
        total_elapsed_sec: float,
        uploaded_by: Optional[int] = None,
    ) -> Tuple[Invoice, AgentExecutionRecord]:
        """Persist invoice and all related audit records in one database transaction."""
        started_at = now_iso()
        t0 = time.perf_counter()

        # Prevent accidental duplicate DB insert on identical file_hash
        existing_same_hash = Invoice.query.filter_by(file_hash=file_info["file_hash"]).first()
        effective_hash = file_info["file_hash"]
        if existing_same_hash is not None:
            # Keep unique constraint satisfied while storing a rejected/duplicate audit record
            effective_hash = f"{file_info['file_hash'][:48]}_dup_{invoice_uid[:11]}"

        vendor_name = final_extraction.get("vendor_name")
        vendor_id = None
        if vendor_name:
            norm = normalize_vendor_name(vendor_name)
            vendor = Vendor.query.filter_by(normalized_name=norm).first()
            if not vendor:
                vendor = Vendor(
                    name=vendor_name,
                    normalized_name=norm,
                    gstin=final_extraction.get("vendor_gstin"),
                    address=final_extraction.get("vendor_address"),
                    default_currency=final_extraction.get("currency") or "USD",
                    payment_terms=final_extraction.get("payment_terms"),
                    is_verified=False,
                )
                db.session.add(vendor)
                db.session.flush()
            vendor_id = vendor.id

        invoice = Invoice(
            invoice_uid=invoice_uid,
            vendor_id=vendor_id,
            vendor_name=vendor_name,
            vendor_address=final_extraction.get("vendor_address"),
            vendor_gstin=final_extraction.get("vendor_gstin"),
            invoice_number=final_extraction.get("invoice_number"),
            invoice_date=final_extraction.get("invoice_date"),
            due_date=final_extraction.get("due_date"),
            currency=final_extraction.get("currency") or "USD",
            subtotal=final_extraction.get("subtotal"),
            tax_amount=final_extraction.get("tax_amount"),
            discount=final_extraction.get("discount") or 0.0,
            grand_total=final_extraction.get("grand_total"),
            payment_terms=final_extraction.get("payment_terms"),
            file_name=file_info["file_name"],
            stored_file_path=str(file_info["stored_file_path"]),
            file_hash=effective_hash,
            file_type=file_info["file_type"],
            ocr_text=ocr_result.get("ocr_text", ""),
            ocr_quality_score=ocr_result.get("ocr_quality_score", 0.0),
            status=decision_result["decision"],
            decision_reason=decision_result["reason"],
            confidence_overall=confidence_report.get("overall", 0.0),
            field_confidences_json=json.dumps(confidence_report),
            evidence_json=json.dumps(final_extraction.get("evidence") or {}),
            initial_extraction_json=json.dumps(initial_extraction),
            reviewed_extraction_json=json.dumps(reviewed_extraction) if reviewed_extraction else None,
            final_extraction_json=json.dumps(final_extraction),
            loop_iterations=loop_iterations,
            reviewer_applied=reviewer_applied,
            processing_mode=processing_mode,
            processing_time_sec=round(total_elapsed_sec, 3),
            anomaly_risk_score=anomaly_result.get("risk_score", 0.0),
            is_duplicate=duplicate_result.get("is_duplicate", False),
            uploaded_by=uploaded_by,
        )
        db.session.add(invoice)
        db.session.flush()

        # Line items
        for idx, item in enumerate(final_extraction.get("line_items") or [], start=1):
            db.session.add(
                InvoiceLineItem(
                    invoice_id=invoice.id,
                    line_no=idx,
                    description=item.get("description", "Item"),
                    quantity=float(item.get("quantity") or 1.0),
                    unit_price=float(item.get("unit_price") or 0.0),
                    tax_rate=item.get("tax_rate"),
                    line_total=float(item.get("line_total") or 0.0),
                    confidence=confidence_report.get("overall", 0.8),
                )
            )

        # Validation results
        for val_res in validation_history:
            db.session.add(
                ValidationResult(
                    invoice_id=invoice.id,
                    iteration=val_res.get("iteration", 1),
                    stage=val_res.get("stage", "initial"),
                    is_valid=val_res.get("is_valid", False),
                    error_count=val_res.get("critical_count", 0),
                    warning_count=val_res.get("warning_count", 0),
                    issues_json=json.dumps(val_res.get("issues", [])),
                    checks_json=json.dumps(val_res.get("checks", {})),
                )
            )

        # Duplicate records
        for dup in duplicate_result.get("matches") or []:
            db.session.add(
                DuplicateRecord(
                    invoice_id=invoice.id,
                    matched_invoice_id=dup["matched_invoice_id"],
                    match_type=dup["match_type"],
                    similarity_score=dup.get("similarity_score", 1.0),
                    details=dup.get("details", ""),
                )
            )

        # Anomaly record
        db.session.add(
            AnomalyRecord(
                invoice_id=invoice.id,
                risk_score=anomaly_result.get("risk_score", 0.0),
                risk_level=anomaly_result.get("risk_level", "LOW"),
                triggered_rules_json=json.dumps(anomaly_result.get("triggered_rules", [])),
                explanation=anomaly_result.get("explanation", ""),
            )
        )

        # Processing history
        db.session.add(
            ProcessingHistory(
                invoice_id=invoice.id,
                actor_id=uploaded_by,
                action="AUTO_PROCESSED",
                previous_status=None,
                new_status=decision_result["decision"],
                changes_json=json.dumps({
                    "loop_iterations": loop_iterations,
                    "reviewer_applied": reviewer_applied,
                    "processing_mode": processing_mode,
                }),
                notes=decision_result["reason"],
            )
        )

        # Record Storage Agent step itself before flushing logs
        duration_ms = (time.perf_counter() - t0) * 1000.0
        ended_at = now_iso()
        storage_record = AgentExecutionRecord(
            agent_name=self.name,
            status="DONE",
            started_at=started_at,
            ended_at=ended_at,
            duration_ms=duration_ms,
            summary=f"Saved invoice #{invoice.id} ({invoice.invoice_uid}), {len(final_extraction.get('line_items') or [])} line items, and CSV export.",
            output={"invoice_id": invoice.id, "invoice_uid": invoice.invoice_uid},
        )
        all_logs = agent_records + [storage_record]

        for step_idx, rec in enumerate(all_logs, start=1):
            db.session.add(
                AgentExecutionLog(
                    invoice_id=invoice.id,
                    step_order=step_idx,
                    iteration=rec.iteration,
                    agent_name=rec.agent_name,
                    status=rec.status,
                    started_at=rec.started_at,
                    ended_at=rec.ended_at,
                    duration_ms=rec.duration_ms,
                    summary=rec.summary,
                    issues_json=json.dumps(rec.issues),
                    corrections_json=json.dumps(rec.corrections),
                    output_json=json.dumps(rec.output, default=str),
                )
            )

        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            raise

        self._sync_csv_export()
        return invoice, storage_record
