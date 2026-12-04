"""SQLAlchemy relational schema for the 9 core tables (SQLite & PostgreSQL compatible)."""

from datetime import datetime, timezone
from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()


def utcnow() -> datetime:
    """Return timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class TimestampMixin:
    """Standard created_at and updated_at audit columns."""

    created_at = db.Column(db.DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at = db.Column(
        db.DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False
    )


class User(TimestampMixin, db.Model):
    """Application users with role-based access control."""

    __tablename__ = "users"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), unique=True, nullable=False, index=True)
    email = db.Column(db.String(120), unique=True, nullable=False)
    full_name = db.Column(db.String(120), nullable=False)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(32), default="viewer", nullable=False)  # admin | reviewer | viewer
    is_active = db.Column(db.Boolean, default=True, nullable=False)

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "username": self.username,
            "email": self.email,
            "full_name": self.full_name,
            "role": self.role,
            "is_active": self.is_active,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class Vendor(TimestampMixin, db.Model):
    """Vendor master records used for matching, validation, and anomaly checks."""

    __tablename__ = "vendors"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), unique=True, nullable=False, index=True)
    normalized_name = db.Column(db.String(200), unique=True, nullable=False, index=True)
    gstin = db.Column(db.String(32), nullable=True, index=True)
    address = db.Column(db.Text, nullable=True)
    email = db.Column(db.String(120), nullable=True)
    phone = db.Column(db.String(40), nullable=True)
    default_currency = db.Column(db.String(10), default="USD", nullable=False)
    payment_terms = db.Column(db.String(100), nullable=True)
    is_verified = db.Column(db.Boolean, default=False, nullable=False)
    notes = db.Column(db.Text, nullable=True)

    invoices = db.relationship("Invoice", back_populates="vendor", lazy="dynamic")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "normalized_name": self.normalized_name,
            "gstin": self.gstin,
            "address": self.address,
            "email": self.email,
            "phone": self.phone,
            "default_currency": self.default_currency,
            "payment_terms": self.payment_terms,
            "is_verified": self.is_verified,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class Invoice(TimestampMixin, db.Model):
    """Processed invoice record with extraction, review, confidence, and decision state."""

    __tablename__ = "invoices"
    __table_args__ = (
        db.UniqueConstraint("file_hash", name="uq_invoices_file_hash"),
    )

    id = db.Column(db.Integer, primary_key=True)
    invoice_uid = db.Column(db.String(64), unique=True, nullable=False, index=True)
    vendor_id = db.Column(db.Integer, db.ForeignKey("vendors.id"), nullable=True, index=True)

    vendor_name = db.Column(db.String(200), nullable=True, index=True)
    vendor_address = db.Column(db.Text, nullable=True)
    vendor_gstin = db.Column(db.String(32), nullable=True)
    invoice_number = db.Column(db.String(120), nullable=True, index=True)
    invoice_date = db.Column(db.String(32), nullable=True, index=True)
    due_date = db.Column(db.String(32), nullable=True)
    currency = db.Column(db.String(10), default="USD", nullable=False)
    subtotal = db.Column(db.Float, nullable=True)
    tax_amount = db.Column(db.Float, nullable=True)
    discount = db.Column(db.Float, default=0.0, nullable=True)
    grand_total = db.Column(db.Float, nullable=True)
    payment_terms = db.Column(db.String(120), nullable=True)

    file_name = db.Column(db.String(255), nullable=False)
    stored_file_path = db.Column(db.String(500), nullable=False)
    file_hash = db.Column(db.String(64), nullable=False, index=True)
    file_type = db.Column(db.String(20), nullable=False)
    ocr_text = db.Column(db.Text, nullable=True)
    ocr_quality_score = db.Column(db.Float, default=0.0, nullable=False)

    status = db.Column(db.String(32), default="NEEDS_REVIEW", nullable=False, index=True)
    decision_reason = db.Column(db.Text, nullable=True)
    confidence_overall = db.Column(db.Float, default=0.0, nullable=False)
    field_confidences_json = db.Column(db.Text, nullable=True)
    evidence_json = db.Column(db.Text, nullable=True)
    initial_extraction_json = db.Column(db.Text, nullable=True)
    reviewed_extraction_json = db.Column(db.Text, nullable=True)
    final_extraction_json = db.Column(db.Text, nullable=True)

    loop_iterations = db.Column(db.Integer, default=1, nullable=False)
    reviewer_applied = db.Column(db.Boolean, default=False, nullable=False)
    processing_mode = db.Column(db.String(32), default="openai", nullable=False)
    processing_time_sec = db.Column(db.Float, default=0.0, nullable=False)
    anomaly_risk_score = db.Column(db.Float, default=0.0, nullable=False)
    is_duplicate = db.Column(db.Boolean, default=False, nullable=False)

    uploaded_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    reviewed_by = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)

    vendor = db.relationship("Vendor", back_populates="invoices")
    line_items = db.relationship(
        "InvoiceLineItem", back_populates="invoice", cascade="all, delete-orphan", order_by="InvoiceLineItem.line_no"
    )
    agent_logs = db.relationship(
        "AgentExecutionLog", back_populates="invoice", cascade="all, delete-orphan", order_by="AgentExecutionLog.step_order"
    )
    validation_results = db.relationship(
        "ValidationResult", back_populates="invoice", cascade="all, delete-orphan", order_by="ValidationResult.id"
    )
    duplicate_records = db.relationship(
        "DuplicateRecord",
        foreign_keys="DuplicateRecord.invoice_id",
        back_populates="invoice",
        cascade="all, delete-orphan",
    )
    anomaly_records = db.relationship(
        "AnomalyRecord", back_populates="invoice", cascade="all, delete-orphan"
    )
    history_entries = db.relationship(
        "ProcessingHistory", back_populates="invoice", cascade="all, delete-orphan", order_by="ProcessingHistory.created_at.desc()"
    )

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "invoice_uid": self.invoice_uid,
            "vendor_id": self.vendor_id,
            "vendor_name": self.vendor_name,
            "vendor_address": self.vendor_address,
            "vendor_gstin": self.vendor_gstin,
            "invoice_number": self.invoice_number,
            "invoice_date": self.invoice_date,
            "due_date": self.due_date,
            "currency": self.currency,
            "subtotal": self.subtotal,
            "tax_amount": self.tax_amount,
            "discount": self.discount,
            "grand_total": self.grand_total,
            "payment_terms": self.payment_terms,
            "file_name": self.file_name,
            "file_type": self.file_type,
            "ocr_quality_score": self.ocr_quality_score,
            "status": self.status,
            "decision_reason": self.decision_reason,
            "confidence_overall": self.confidence_overall,
            "loop_iterations": self.loop_iterations,
            "reviewer_applied": self.reviewer_applied,
            "processing_mode": self.processing_mode,
            "processing_time_sec": round(self.processing_time_sec or 0.0, 2),
            "anomaly_risk_score": round(self.anomaly_risk_score or 0.0, 1),
            "is_duplicate": self.is_duplicate,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class InvoiceLineItem(TimestampMixin, db.Model):
    """Line items extracted from multi-item invoices."""

    __tablename__ = "invoice_line_items"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    line_no = db.Column(db.Integer, default=1, nullable=False)
    description = db.Column(db.String(500), nullable=False)
    quantity = db.Column(db.Float, default=1.0, nullable=False)
    unit_price = db.Column(db.Float, default=0.0, nullable=False)
    tax_rate = db.Column(db.Float, default=0.0, nullable=True)
    line_total = db.Column(db.Float, default=0.0, nullable=False)
    confidence = db.Column(db.Float, default=0.8, nullable=False)

    invoice = db.relationship("Invoice", back_populates="line_items")

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "line_no": self.line_no,
            "description": self.description,
            "quantity": self.quantity,
            "unit_price": self.unit_price,
            "tax_rate": self.tax_rate,
            "line_total": self.line_total,
            "confidence": self.confidence,
        }


class AgentExecutionLog(TimestampMixin, db.Model):
    """Step-by-step audit log for every agent executed in the workflow."""

    __tablename__ = "agent_execution_logs"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    step_order = db.Column(db.Integer, nullable=False)
    iteration = db.Column(db.Integer, default=1, nullable=False)
    agent_name = db.Column(db.String(80), nullable=False)
    status = db.Column(db.String(32), nullable=False)  # DONE | SKIPPED | FAILED | WARNING
    started_at = db.Column(db.String(40), nullable=False)
    ended_at = db.Column(db.String(40), nullable=False)
    duration_ms = db.Column(db.Float, default=0.0, nullable=False)
    summary = db.Column(db.Text, nullable=True)
    issues_json = db.Column(db.Text, nullable=True)
    corrections_json = db.Column(db.Text, nullable=True)
    output_json = db.Column(db.Text, nullable=True)

    invoice = db.relationship("Invoice", back_populates="agent_logs")


class ValidationResult(TimestampMixin, db.Model):
    """Validation check outcomes before and after the Reviewer Agent."""

    __tablename__ = "validation_results"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    iteration = db.Column(db.Integer, default=1, nullable=False)
    stage = db.Column(db.String(32), nullable=False)  # initial | reviewed
    is_valid = db.Column(db.Boolean, default=False, nullable=False)
    error_count = db.Column(db.Integer, default=0, nullable=False)
    warning_count = db.Column(db.Integer, default=0, nullable=False)
    issues_json = db.Column(db.Text, nullable=True)
    checks_json = db.Column(db.Text, nullable=True)

    invoice = db.relationship("Invoice", back_populates="validation_results")


class DuplicateRecord(TimestampMixin, db.Model):
    """Links suspected duplicate invoices to previously processed records."""

    __tablename__ = "duplicate_records"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    matched_invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    match_type = db.Column(db.String(64), nullable=False)
    similarity_score = db.Column(db.Float, default=1.0, nullable=False)
    details = db.Column(db.Text, nullable=True)

    invoice = db.relationship("Invoice", foreign_keys=[invoice_id], back_populates="duplicate_records")
    matched_invoice = db.relationship("Invoice", foreign_keys=[matched_invoice_id])


class AnomalyRecord(TimestampMixin, db.Model):
    """Potential anomaly and suspicious pattern analysis per invoice."""

    __tablename__ = "anomaly_records"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    risk_score = db.Column(db.Float, default=0.0, nullable=False)
    risk_level = db.Column(db.String(20), default="LOW", nullable=False)
    triggered_rules_json = db.Column(db.Text, nullable=True)
    explanation = db.Column(db.Text, nullable=True)

    invoice = db.relationship("Invoice", back_populates="anomaly_records")


class ProcessingHistory(TimestampMixin, db.Model):
    """Immutable audit trail of automated and human-in-the-loop state changes."""

    __tablename__ = "processing_history"

    id = db.Column(db.Integer, primary_key=True)
    invoice_id = db.Column(db.Integer, db.ForeignKey("invoices.id"), nullable=False, index=True)
    actor_id = db.Column(db.Integer, db.ForeignKey("users.id"), nullable=True)
    action = db.Column(db.String(64), nullable=False)
    previous_status = db.Column(db.String(32), nullable=True)
    new_status = db.Column(db.String(32), nullable=False)
    changes_json = db.Column(db.Text, nullable=True)
    notes = db.Column(db.Text, nullable=True)

    invoice = db.relationship("Invoice", back_populates="history_entries")
    actor = db.relationship("User")
