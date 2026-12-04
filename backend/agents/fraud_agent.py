"""F. Fraud and Anomaly Detection Agent.

Evaluates financial patterns, tax ratios, vendor master consistency, and historical
baselines. Uses neutral terminology ("Potential Anomaly" / "Suspicious Pattern")
and never labels an invoice fraudulent without proof.
"""

import time
from typing import Any, Dict, List, Tuple

from backend.agents import AgentExecutionRecord, now_iso
from backend.database import normalize_vendor_name
from backend.models.schema import Invoice, Vendor


class FraudAnomalyAgent:
    """Risk-scoring agent for suspicious financial patterns and vendor mismatches."""

    name = "Anomaly Detection Agent"

    def __init__(self, high_amount_threshold: float = 50000.0, risk_threshold: float = 60.0) -> None:
        self.high_amount_threshold = high_amount_threshold
        self.risk_threshold = risk_threshold

    def analyze(
        self,
        extracted: Dict[str, Any],
        duplicate_result: Dict[str, Any],
    ) -> Tuple[Dict[str, Any], AgentExecutionRecord]:
        """Score anomaly risk (0-100) and explain every triggered rule."""
        started_at = now_iso()
        t0 = time.perf_counter()

        triggered_rules: List[Dict[str, Any]] = []
        risk_score = 0.0

        vendor_name = extracted.get("vendor_name") or ""
        norm_vendor = normalize_vendor_name(vendor_name)
        inv_num = (extracted.get("invoice_number") or "").strip()
        grand_total = extracted.get("grand_total")
        subtotal = extracted.get("subtotal")
        tax_amount = extracted.get("tax_amount")
        gstin = (extracted.get("vendor_gstin") or "").strip().upper()

        # 1. Unusually high total amount vs configurable threshold
        if grand_total is not None and grand_total > self.high_amount_threshold:
            risk_score += 25.0
            triggered_rules.append({
                "rule": "HIGH_INVOICE_AMOUNT",
                "points": 25,
                "label": "Potential Anomaly",
                "explanation": f"Grand total ({grand_total:,.2f}) exceeds configured threshold ({self.high_amount_threshold:,.2f}).",
            })

        # 2. Unexpected tax rate (<0% or >30% of subtotal/base)
        if tax_amount is not None and grand_total is not None and grand_total > 0:
            base = subtotal if (subtotal and subtotal > 0) else max(grand_total - tax_amount, 0.0)
            if base > 0:
                tax_rate = (tax_amount / base) * 100.0
                if tax_rate > 30.0:
                    risk_score += 25.0
                    triggered_rules.append({
                        "rule": "UNEXPECTED_TAX_RATE",
                        "points": 25,
                        "label": "Suspicious Pattern",
                        "explanation": f"Effective tax rate ({tax_rate:.1f}%) exceeds typical 30% ceiling.",
                    })

        # 3. Repeated invoice number across different vendors or dates
        if inv_num:
            same_num_other_vendor = Invoice.query.filter(
                Invoice.invoice_number == inv_num
            ).all()
            cross_vendor = [
                inv for inv in same_num_other_vendor
                if normalize_vendor_name(inv.vendor_name or "") != norm_vendor
            ]
            if cross_vendor:
                risk_score += 20.0
                triggered_rules.append({
                    "rule": "REPEATED_INVOICE_NUMBER_CROSS_VENDOR",
                    "points": 20,
                    "label": "Suspicious Pattern",
                    "explanation": f"Invoice number '{inv_num}' also appears under vendor '{cross_vendor[0].vendor_name}'.",
                })

        # 4. Vendor master mismatch (registered GSTIN vs extracted GSTIN)
        if norm_vendor:
            vendor_rec = Vendor.query.filter_by(normalized_name=norm_vendor).first()
            if vendor_rec and vendor_rec.gstin and gstin and vendor_rec.gstin.upper() != gstin:
                risk_score += 30.0
                triggered_rules.append({
                    "rule": "VENDOR_GSTIN_MISMATCH",
                    "points": 30,
                    "label": "Potential Anomaly",
                    "explanation": (
                        f"Extracted GSTIN ({gstin}) differs from registered master GSTIN "
                        f"({vendor_rec.gstin}) for '{vendor_rec.name}'."
                    ),
                })

            # 5. Unusual spike compared to vendor historical average (>2.5x)
            if grand_total is not None:
                hist_invoices = [
                    inv.grand_total
                    for inv in Invoice.query.filter(Invoice.vendor_name.ilike(vendor_name)).all()
                    if inv.grand_total is not None and inv.grand_total > 0
                ]
                if len(hist_invoices) >= 2:
                    avg_amt = sum(hist_invoices) / len(hist_invoices)
                    if grand_total > avg_amt * 2.5:
                        risk_score += 20.0
                        triggered_rules.append({
                            "rule": "VENDOR_AMOUNT_SPIKE",
                            "points": 20,
                            "label": "Potential Anomaly",
                            "explanation": (
                                f"Amount ({grand_total:,.2f}) is {grand_total / avg_amt:.1f}x higher than "
                                f"vendor historical average ({avg_amt:,.2f})."
                            ),
                        })

        # 6. Large exact round-number invoice pattern (>= 10,000 divisible by 1,000)
        if grand_total is not None and grand_total >= 10000 and abs(grand_total % 1000) < 0.01 and not tax_amount:
            risk_score += 10.0
            triggered_rules.append({
                "rule": "ROUND_AMOUNT_NO_TAX",
                "points": 10,
                "label": "Suspicious Pattern",
                "explanation": f"Large round-number invoice ({grand_total:,.2f}) with zero/missing tax.",
            })

        # 7. Duplicate submission risk uplift
        if duplicate_result.get("is_duplicate"):
            risk_score += 20.0
            triggered_rules.append({
                "rule": "DUPLICATE_SUBMISSION_PATTERN",
                "points": 20,
                "label": "Potential Anomaly",
                "explanation": "Invoice matches an existing record in the database.",
            })

        risk_score = min(100.0, round(risk_score, 1))
        if risk_score >= self.risk_threshold:
            risk_level = "HIGH"
        elif risk_score >= 25.0:
            risk_level = "MEDIUM"
        else:
            risk_level = "LOW"

        explanation = (
            " | ".join(f"[{r['label']}] {r['explanation']}" for r in triggered_rules)
            if triggered_rules
            else "No suspicious financial patterns or anomalies detected."
        )

        duration_ms = (time.perf_counter() - t0) * 1000.0
        ended_at = now_iso()

        status = "WARNING" if triggered_rules else "DONE"
        summary = f"Risk score {risk_score:.0f}/100 ({risk_level}) with {len(triggered_rules)} triggered rule(s)."

        issues = [
            {
                "code": r["rule"],
                "field": "grand_total",
                "severity": "warning" if risk_level != "HIGH" else "critical",
                "message": f"{r['label']}: {r['explanation']}",
            }
            for r in triggered_rules
        ]

        record = AgentExecutionRecord(
            agent_name=self.name,
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            duration_ms=duration_ms,
            summary=summary,
            issues=issues,
            output={
                "risk_score": risk_score,
                "risk_level": risk_level,
                "triggered_rules": triggered_rules,
                "explanation": explanation,
            },
        )
        return {
            "risk_score": risk_score,
            "risk_level": risk_level,
            "triggered_rules": triggered_rules,
            "explanation": explanation,
        }, record
