"""D. Reviewer Agent.

Re-examines original OCR text, initial extracted JSON, validation issues, and
low-confidence fields to correct evidence-supported mistakes without inventing data.
"""

import copy
import json
import re
import time
from typing import Any, Dict, List, Tuple

from openai import OpenAI

from backend.agents import AgentExecutionRecord, now_iso
from backend.agents.extractor_agent import _detect_currency, _normalize_date, sanitize_extraction_payload


REVIEWER_SYSTEM_PROMPT = """You are a senior financial Reviewer AI Agent auditing an invoice extraction.
You will receive:
1. Original raw OCR invoice text
2. Current extracted JSON
3. Validation issues and low-confidence fields

STRICT RULES:
1. Re-examine the OCR text carefully to fix formatting errors, misread labels (e.g. Subtotal vs Grand Total), OCR character errors, or missing fields that ARE visibly present in the OCR text.
2. NEVER invent, fabricate, or hallucinate values that lack evidence in the OCR text.
3. If an issue cannot be resolved from the OCR text, leave the field as-is or null.
4. Return ONLY valid JSON with two keys:
{
  "corrected_extraction": { ...full extraction object matching input schema... },
  "corrections": [
    {
      "field": string,
      "old_value": any,
      "new_value": any,
      "reason": string
    }
  ]
}"""


def _deterministic_review(
    ocr_text: str,
    current: Dict[str, Any],
    issues: List[Dict[str, Any]],
    low_conf_fields: List[str],
    rounding_tolerance: float = 0.50,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Evidence-based deterministic review pass over OCR text."""
    updated = copy.deepcopy(current)
    corrections: List[Dict[str, Any]] = []
    issue_codes = {i.get("code") for i in issues}

    def _record_fix(field: str, new_val: Any, reason: str) -> None:
        old_val = updated.get(field)
        if old_val != new_val:
            updated[field] = new_val
            corrections.append({
                "field": field,
                "old_value": old_val,
                "new_value": new_val,
                "reason": reason,
            })

    # 1. Normalize dates if needed
    for dfield in ("invoice_date", "due_date"):
        val = updated.get(dfield)
        if val:
            norm = _normalize_date(str(val))
            if norm and norm != val:
                _record_fix(dfield, norm, f"Normalized {dfield} to ISO YYYY-MM-DD format from OCR evidence.")

    # 2. Currency consistency fix
    if "CURRENCY_CONFLICT" in issue_codes or "UNKNOWN_CURRENCY" in issue_codes:
        detected = _detect_currency(ocr_text)
        if detected != updated.get("currency"):
            _record_fix("currency", detected, f"Aligned currency with symbol/text evidence in OCR ({detected}).")

    # 3. Re-check GSTIN in OCR text if missing or invalid
    if not updated.get("vendor_gstin") or "INVALID_GSTIN" in issue_codes:
        m_g = re.search(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", ocr_text.replace(" ", ""))
        if m_g:
            _record_fix("vendor_gstin", m_g.group(1), "Recovered valid 15-character GSTIN from OCR text.")

    # 4. Re-examine Grand Total / Subtotal / Tax when math mismatch or tax > total
    if "GRAND_TOTAL_MISMATCH" in issue_codes or "TAX_EXCEEDS_TOTAL" in issue_codes or "grand_total" in low_conf_fields:
        m_gt = re.search(
            r"(?:Grand\s*Total|Total\s*Amount\s*Due|Amount\s*Due|Total\s*Payable|Invoice\s*Total)\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
            ocr_text,
            re.IGNORECASE,
        )
        if m_gt:
            cand_gt = float(m_gt.group(1).replace(",", ""))
            if updated.get("grand_total") != cand_gt and cand_gt > 0:
                _record_fix("grand_total", cand_gt, "Corrected grand_total from explicit Grand Total / Amount Due line in OCR.")

    # 5. Reconcile line items if subtotal missing or mismatched
    line_items = updated.get("line_items") or []
    if line_items:
        line_sum = round(sum(float(it.get("line_total") or 0.0) for it in line_items), 2)
        if updated.get("subtotal") is None and line_sum > 0:
            _record_fix("subtotal", line_sum, "Derived subtotal from verified sum of extracted line items.")
        elif (
            "SUBTOTAL_LINE_SUM_MISMATCH" in issue_codes
            and updated.get("grand_total") is not None
            and updated.get("tax_amount") is not None
        ):
            expected_gt = round(line_sum + float(updated["tax_amount"]) - float(updated.get("discount") or 0.0), 2)
            if abs(expected_gt - float(updated["grand_total"])) <= rounding_tolerance:
                _record_fix("subtotal", line_sum, "Aligned subtotal with line-item sum matching grand total.")

    # 6. Derive missing subtotal or tax ONLY if the other two components are grounded and match OCR
    sub = updated.get("subtotal")
    tax = updated.get("tax_amount")
    disc = float(updated.get("discount") or 0.0)
    gt = updated.get("grand_total")
    if sub is None and gt is not None and tax is not None:
        derived_sub = round(gt - tax + disc, 2)
        if derived_sub >= 0 and (f"{derived_sub:.2f}" in ocr_text or f"{derived_sub:,.2f}" in ocr_text):
            _record_fix("subtotal", derived_sub, "Verified subtotal from OCR text matching grand_total - tax + discount.")

    return updated, corrections


class ReviewerAgent:
    """Self-correction agent that resolves validation issues and low-confidence fields."""

    name = "Reviewer Agent"

    def __init__(
        self,
        api_key: str,
        model: str = "gpt-4o-mini",
        allow_demo_fallback: bool = True,
        rounding_tolerance: float = 0.50,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.allow_demo_fallback = allow_demo_fallback
        self.rounding_tolerance = rounding_tolerance

    def review(
        self,
        ocr_text: str,
        current_extraction: Dict[str, Any],
        validation_issues: List[Dict[str, Any]],
        low_confidence_fields: List[str],
        iteration: int = 1,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], AgentExecutionRecord]:
        """Audit and refine extraction. Returns (reviewed_extraction, corrections, record)."""
        started_at = now_iso()
        t0 = time.perf_counter()
        mode_used = "openai"

        try:
            if self.api_key:
                try:
                    client = OpenAI(api_key=self.api_key)
                    payload = {
                        "ocr_text": ocr_text,
                        "current_extraction": current_extraction,
                        "validation_issues": validation_issues,
                        "low_confidence_fields": low_confidence_fields,
                    }
                    resp = client.chat.completions.create(
                        model=self.model,
                        temperature=0.0,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system", "content": REVIEWER_SYSTEM_PROMPT},
                            {"role": "user", "content": json.dumps(payload, indent=2)},
                        ],
                    )
                    parsed = json.loads(resp.choices[0].message.content or "{}")
                    reviewed_raw = parsed.get("corrected_extraction") or current_extraction
                    reviewed = sanitize_extraction_payload(reviewed_raw, current_extraction.get("currency") or "USD")
                    corrections = parsed.get("corrections") or []
                except Exception:
                    if not self.allow_demo_fallback:
                        raise
                    mode_used = "demo_fallback"
                    reviewed, corrections = _deterministic_review(
                        ocr_text, current_extraction, validation_issues, low_conf_fields=low_confidence_fields,
                        rounding_tolerance=self.rounding_tolerance
                    )
            else:
                if not self.allow_demo_fallback:
                    raise RuntimeError("OPENAI_API_KEY missing for ReviewerAgent.")
                mode_used = "demo_fallback"
                reviewed, corrections = _deterministic_review(
                    ocr_text, current_extraction, validation_issues, low_conf_fields=low_confidence_fields,
                    rounding_tolerance=self.rounding_tolerance
                )

            duration_ms = (time.perf_counter() - t0) * 1000.0
            ended_at = now_iso()

            summary = (
                f"Applied {len(corrections)} evidence-backed correction(s) in review pass {iteration} ({mode_used})."
                if corrections
                else f"Review pass {iteration} completed; no further evidence-backed changes found ({mode_used})."
            )
            record = AgentExecutionRecord(
                agent_name=self.name,
                status="DONE",
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                iteration=iteration,
                summary=summary,
                corrections=corrections,
                output={"correction_count": len(corrections), "mode": mode_used},
            )
            return reviewed, corrections, record

        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            ended_at = now_iso()
            record = AgentExecutionRecord(
                agent_name=self.name,
                status="FAILED",
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                iteration=iteration,
                summary=f"Reviewer agent error: {exc}",
                issues=[{"code": "REVIEWER_FAILED", "severity": "warning", "message": str(exc)}],
            )
            return current_extraction, [], record
