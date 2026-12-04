"""G. Decision Agent.

Synthesizes validation results, separated field confidence, reviewer outcome,
duplicate detection, and anomaly risk score into an autonomous final decision:
APPROVED, NEEDS_REVIEW, or REJECTED.
"""

import time
from typing import Any, Dict, List, Tuple

from backend.agents import AgentExecutionRecord, now_iso


class DecisionAgent:
    """Autonomous decision-making agent governing approval vs exception routing."""

    name = "Decision Agent"

    def __init__(self, confidence_threshold: float = 0.75, anomaly_risk_threshold: float = 60.0) -> None:
        self.confidence_threshold = confidence_threshold
        self.anomaly_risk_threshold = anomaly_risk_threshold

    def decide(
        self,
        ocr_success: bool,
        validation_result: Dict[str, Any],
        confidence_report: Dict[str, Any],
        duplicate_result: Dict[str, Any],
        anomaly_result: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], AgentExecutionRecord]:
        """Evaluate all signals and choose APPROVED, NEEDS_REVIEW, or REJECTED."""
        started_at = now_iso()
        t0 = time.perf_counter()

        reasons: List[str] = []
        critical_count = validation_result.get("critical_count", 0)
        warning_count = validation_result.get("warning_count", 0)
        overall_conf = confidence_report.get("overall", 0.0)
        has_exact_hash = duplicate_result.get("has_exact_hash", False)
        is_duplicate = duplicate_result.get("is_duplicate", False)
        risk_score = anomaly_result.get("risk_score", 0.0)

        low_conf_fields = [
            fname
            for fname, fmeta in (confidence_report.get("fields") or {}).items()
            if fmeta.get("score", 0.0) < self.confidence_threshold
            and fname in {"vendor_name", "invoice_number", "invoice_date", "tax_amount", "grand_total"}
        ]

        # Strict safety rules: never auto-approve unresolved critical errors or exact duplicates
        if not ocr_success:
            decision = "REJECTED"
            reasons.append("Document could not be read by OCR engine.")
        elif has_exact_hash:
            decision = "REJECTED"
            reasons.append("Exact duplicate document file already exists in the system.")
        elif critical_count > 0:
            decision = "NEEDS_REVIEW"
            reasons.append(f"{critical_count} unresolved critical validation error(s) require human inspection.")
        elif is_duplicate:
            decision = "NEEDS_REVIEW"
            reasons.append("Potential duplicate metadata match detected against an existing invoice.")
        elif risk_score >= self.anomaly_risk_threshold:
            decision = "NEEDS_REVIEW"
            reasons.append(f"Elevated anomaly risk score ({risk_score:.0f}/100) triggered manual audit.")
        elif low_conf_fields or overall_conf < self.confidence_threshold:
            decision = "NEEDS_REVIEW"
            reasons.append(
                f"Low confidence on field(s): {', '.join(low_conf_fields) or 'overall'} "
                f"(overall {int(overall_conf * 100)}% < {int(self.confidence_threshold * 100)}%)."
            )
        elif warning_count > 0:
            decision = "NEEDS_REVIEW"
            reasons.append(f"{warning_count} validation warning(s) flagged for quick human confirmation.")
        else:
            decision = "APPROVED"
            reasons.append("All validation rules passed, confidence thresholds met, no duplicates or high anomalies.")

        reason_text = " ".join(reasons)
        duration_ms = (time.perf_counter() - t0) * 1000.0
        ended_at = now_iso()

        status = "DONE" if decision == "APPROVED" else "WARNING"
        record = AgentExecutionRecord(
            agent_name=self.name,
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            duration_ms=duration_ms,
            summary=f"Decision: {decision} — {reason_text}",
            output={
                "decision": decision,
                "reason": reason_text,
                "low_confidence_fields": low_conf_fields,
            },
        )
        return {
            "decision": decision,
            "reason": reason_text,
            "low_confidence_fields": low_conf_fields,
        }, record
