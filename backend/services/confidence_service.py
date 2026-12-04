"""Multi-signal field-level confidence scoring service.

Separates OCR quality, source evidence verification, rule validation outcomes,
and raw LLM assessments instead of treating model-generated scores as calibrated
probabilities.
"""

import re
from typing import Any, Dict, List, Optional


CORE_FIELDS = [
    "vendor_name",
    "vendor_address",
    "vendor_gstin",
    "invoice_number",
    "invoice_date",
    "due_date",
    "currency",
    "subtotal",
    "tax_amount",
    "discount",
    "grand_total",
    "payment_terms",
]


def _normalize_text(val: Any) -> str:
    if val is None:
        return ""
    return re.sub(r"\s+", " ", str(val).strip().lower())


def _compute_evidence_match(field: str, value: Any, evidence: str, ocr_text: str) -> float:
    """Measure how strongly the extracted value is grounded in the OCR text."""
    if value is None or value == "":
        return 0.0
    ocr_norm = _normalize_text(ocr_text)
    if not ocr_norm:
        return 0.1

    val_str = str(value).strip()
    val_norm = _normalize_text(val_str)

    # Numeric fields: check formatted variants in OCR text
    if field in {"subtotal", "tax_amount", "discount", "grand_total"}:
        try:
            num = float(value)
            candidates = {
                f"{num:.2f}",
                f"{num:,.2f}",
                f"{num:.0f}" if num.is_integer() else f"{num:.2f}",
                str(num),
            }
            for cand in candidates:
                if cand.lower() in ocr_norm:
                    return 0.98
            if evidence and _normalize_text(evidence) in ocr_norm:
                return 0.85
            return 0.35
        except (TypeError, ValueError):
            return 0.2

    # Direct match in OCR text
    if val_norm and val_norm in ocr_norm:
        return 0.98

    # Evidence snippet match + token overlap
    score = 0.25
    if evidence:
        ev_norm = _normalize_text(evidence)
        if ev_norm and ev_norm in ocr_norm:
            score = max(score, 0.78)

    tokens = [t for t in re.split(r"[^a-z0-9]+", val_norm) if len(t) >= 2]
    if tokens:
        hits = sum(1 for t in tokens if t in ocr_norm)
        token_ratio = hits / len(tokens)
        score = max(score, 0.3 + 0.65 * token_ratio)

    return round(min(1.0, score), 3)


def compute_field_confidences(
    extracted: Dict[str, Any],
    ocr_text: str,
    ocr_quality: float,
    validation_issues: List[Dict[str, Any]],
    model_assessments: Optional[Dict[str, float]] = None,
) -> Dict[str, Any]:
    """Compute per-field confidence scores and separated indicator breakdowns."""
    model_assessments = model_assessments or {}
    evidence_map = extracted.get("evidence") or {}

    issues_by_field: Dict[str, List[str]] = {}
    for issue in validation_issues:
        f = issue.get("field")
        if f:
            issues_by_field.setdefault(f, []).append(issue.get("severity", "warning"))

    ocr_q = max(0.0, min(1.0, float(ocr_quality or 0.0)))
    field_scores: Dict[str, Dict[str, Any]] = {}
    scored_values: List[float] = []

    for field in CORE_FIELDS:
        value = extracted.get(field)
        if value is None or value == "":
            # Optional empty fields do not penalize overall score unless mandatory
            is_mandatory = field in {"vendor_name", "invoice_number", "invoice_date", "grand_total"}
            if is_mandatory:
                field_scores[field] = {
                    "score": 0.0,
                    "percent": 0,
                    "indicators": {
                        "ocr_quality": round(ocr_q, 3),
                        "evidence_match": 0.0,
                        "validation_signal": 0.0,
                        "model_assessment": 0.0,
                    },
                    "low_confidence": True,
                }
                scored_values.append(0.0)
            continue

        ev_text = str(evidence_map.get(field, "") or "")
        ev_score = _compute_evidence_match(field, value, ev_text, ocr_text)

        severities = issues_by_field.get(field, [])
        if "critical" in severities:
            val_signal = 0.25
        elif "warning" in severities:
            val_signal = 0.65
        else:
            val_signal = 1.0

        raw_model = model_assessments.get(field)
        try:
            model_sig = max(0.0, min(1.0, float(raw_model))) if raw_model is not None else 0.8
        except (TypeError, ValueError):
            model_sig = 0.75

        # Weighted multi-signal score (model assessment only 20% weight)
        composite = (
            0.25 * ocr_q
            + 0.35 * ev_score
            + 0.20 * val_signal
            + 0.20 * model_sig
        )
        composite = round(max(0.0, min(1.0, composite)), 3)

        field_scores[field] = {
            "score": composite,
            "percent": int(round(composite * 100)),
            "indicators": {
                "ocr_quality": round(ocr_q, 3),
                "evidence_match": round(ev_score, 3),
                "validation_signal": round(val_signal, 3),
                "model_assessment": round(model_sig, 3),
            },
            "low_confidence": False,
        }
        scored_values.append(composite)

    overall = round(sum(scored_values) / len(scored_values), 3) if scored_values else 0.0
    return {
        "overall": overall,
        "overall_percent": int(round(overall * 100)),
        "fields": field_scores,
    }
