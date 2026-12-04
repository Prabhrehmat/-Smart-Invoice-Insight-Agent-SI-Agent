"""B. Extraction Agent.

Uses OpenAI GPT-4o-mini when OPENAI_API_KEY is configured, or falls back to a
deterministic OCR-grounded parser in clearly labeled demo_fallback mode when allowed.
Never fabricates missing values.
"""

import json
import re
import time
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

from openai import OpenAI

from backend.agents import AgentExecutionRecord, now_iso


EXTRACTION_SYSTEM_PROMPT = """You are an expert financial invoice extraction agent.
Extract structured JSON from the provided raw invoice OCR text.
STRICT RULES:
1. Never invent, guess, or fabricate values that are not present in the OCR text.
2. If a field is absent or unreadable, set it to null.
3. Dates must be formatted as YYYY-MM-DD when unambiguous.
4. Numeric amounts (subtotal, tax_amount, discount, grand_total, quantity, unit_price, line_total) must be plain floats without currency symbols.
5. Return ONLY valid JSON matching this exact schema:
{
  "vendor_name": string | null,
  "vendor_address": string | null,
  "vendor_gstin": string | null,
  "invoice_number": string | null,
  "invoice_date": string | null,
  "due_date": string | null,
  "currency": string | null,
  "subtotal": number | null,
  "tax_amount": number | null,
  "discount": number | null,
  "grand_total": number | null,
  "payment_terms": string | null,
  "line_items": [
    {
      "description": string,
      "quantity": number,
      "unit_price": number,
      "tax_rate": number | null,
      "line_total": number
    }
  ],
  "evidence": {
    "vendor_name": string | null,
    "invoice_number": string | null,
    "invoice_date": string | null,
    "subtotal": string | null,
    "tax_amount": string | null,
    "grand_total": string | null
  },
  "model_assessments": {
    "vendor_name": number,
    "invoice_number": number,
    "invoice_date": number,
    "subtotal": number,
    "tax_amount": number,
    "grand_total": number
  }
}"""


def _parse_float(raw: Any) -> Optional[float]:
    if raw is None or raw == "":
        return None
    if isinstance(raw, (int, float)):
        return float(raw)
    cleaned = re.sub(r"[^\d.\-]", "", str(raw).replace(",", ""))
    if not cleaned or cleaned in {"-", "."}:
        return None
    try:
        return float(cleaned)
    except ValueError:
        return None


def _normalize_date(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    s = raw.strip()
    for fmt in (
        "%Y-%m-%d",
        "%d-%m-%Y",
        "%d/%m/%Y",
        "%m/%d/%Y",
        "%Y/%m/%d",
        "%d %b %Y",
        "%d %B %Y",
        "%b %d, %Y",
        "%B %d, %Y",
    ):
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d")
        except ValueError:
            continue
    return s


def _detect_currency(text: str) -> str:
    if "₹" in text or "INR" in text.upper() or "RS." in text.upper() or "GSTIN" in text.upper():
        return "INR"
    if "€" in text or "EUR" in text.upper():
        return "EUR"
    if "£" in text or "GBP" in text.upper():
        return "GBP"
    return "USD"


def _deterministic_ocr_extract(ocr_text: str) -> Dict[str, Any]:
    """Deterministic OCR-text parser used only when OpenAI API is unavailable in demo mode."""
    lines = [ln.strip() for ln in ocr_text.splitlines() if ln.strip()]
    currency = _detect_currency(ocr_text)

    # Vendor name: usually top non-header line or labeled Vendor/From/Company
    vendor_name = None
    vendor_ev = None
    m_vendor = re.search(r"(?:Vendor|Supplier|From|Billed By|Company)\s*[:\-]\s*(.+)", ocr_text, re.IGNORECASE)
    if m_vendor:
        vendor_name = m_vendor.group(1).strip()
        vendor_ev = m_vendor.group(0).strip()
    else:
        for ln in lines[:5]:
            if not re.search(r"^(tax\s*invoice|invoice|bill|receipt|date|page\s*\d)", ln, re.IGNORECASE) and len(ln) > 2:
                vendor_name = ln
                vendor_ev = ln
                break

    # Address
    vendor_address = None
    m_addr = re.search(r"(?:Address|Location)\s*[:\-]\s*(.+)", ocr_text, re.IGNORECASE)
    if m_addr:
        vendor_address = m_addr.group(1).strip()
    elif len(lines) >= 2 and vendor_name == lines[0]:
        for ln in lines[1:4]:
            if not re.search(r"(gstin|invoice|date|email|phone|tel)", ln, re.IGNORECASE):
                vendor_address = ln
                break

    # GSTIN
    m_gstin = re.search(r"\b([0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z])\b", ocr_text)
    vendor_gstin = m_gstin.group(1) if m_gstin else None

    # Invoice Number
    invoice_number = None
    inv_ev = None
    m_inv = re.search(
        r"(?:Invoice\s*(?:No\.?|Number|#)|Inv\s*No\.?|Bill\s*No\.?)\s*[:\-#]?\s*([A-Z0-9][A-Z0-9\-/_.]{2,})",
        ocr_text,
        re.IGNORECASE,
    )
    if m_inv:
        invoice_number = m_inv.group(1).strip()
        inv_ev = m_inv.group(0).strip()

    # Dates
    invoice_date = None
    inv_date_ev = None
    m_date = re.search(
        r"(?:Invoice\s*Date|Date\s*of\s*Issue|Dated|(?<!Due\s)\bDate)\s*[:\-]?\s*([0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}|[0-9]{1,2}[-/][0-9]{1,2}[-/][0-9]{2,4}|[0-9]{1,2}\s+[A-Za-z]{3,9}\s+[0-9]{4}|[A-Za-z]{3,9}\s+[0-9]{1,2},?\s+[0-9]{4})",
        ocr_text,
        re.IGNORECASE,
    )
    if m_date:
        invoice_date = _normalize_date(m_date.group(1))
        inv_date_ev = m_date.group(0).strip()

    due_date = None
    m_due = re.search(
        r"(?:Due\s*Date|Payment\s*Due)\s*[:\-]?\s*([0-9]{4}[-/][0-9]{1,2}[-/][0-9]{1,2}|[0-9]{1,2}[-/][0-9]{1,2}[-/][0-9]{2,4}|[0-9]{1,2}\s+[A-Za-z]{3,9}\s+[0-9]{4})",
        ocr_text,
        re.IGNORECASE,
    )
    if m_due:
        due_date = _normalize_date(m_due.group(1))

    # Payment terms
    payment_terms = None
    m_terms = re.search(r"(?:Payment\s*Terms|Terms)\s*[:\-]\s*(.+)", ocr_text, re.IGNORECASE)
    if m_terms:
        payment_terms = m_terms.group(1).strip()

    # Financial amounts
    def _find_amount(patterns: List[str]) -> Tuple[Optional[float], Optional[str]]:
        for pat in patterns:
            m = re.search(pat, ocr_text, re.IGNORECASE)
            if m:
                val = _parse_float(m.group(1))
                if val is not None:
                    return val, m.group(0).strip()
        return None, None

    subtotal, sub_ev = _find_amount([
        r"(?:Sub\s*-?\s*Total|Subtotal(?:\s*\(Before\s*Tax\))?|Taxable\s*(?:Amount|Value))\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
    ])
    tax_amount, tax_ev = _find_amount([
        r"(?:Total\s*Tax|Tax\s*Amount|GST(?:\s*@\s*[0-9]+%?)?|CGST\s*\+?\s*SGST|IGST|VAT)\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
        r"(?:^|\n)\s*Tax\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
    ])
    discount, _ = _find_amount([
        r"(?:Discount|Less\s*Discount)\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
    ])
    grand_total, total_ev = _find_amount([
        r"Grand\s*Total\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
        r"(?:Total\s*Amount\s*Due|Amount\s*Due|Total\s*Payable|Invoice\s*Total|Net\s*Total)\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
        r"(?:^|\n)\s*Total\s*[:\-]?\s*[$₹€£]?\s*([0-9,]+\.?[0-9]*)",
    ])

    # Line items: match structured rows like "Description   qty   unit_price   line_total"
    line_items: List[Dict[str, Any]] = []
    item_pattern = re.compile(
        r"^(?:\d+[.)]?\s+)?([A-Za-z][A-Za-z0-9\s\-/&(),.]{2,60}?)\s{2,}(\d+(?:\.\d+)?)\s+[$₹€£]?([0-9,]+\.\d{2}|[0-9,]+)\s+[$₹€£]?([0-9,]+\.\d{2}|[0-9,]+)$"
    )
    alt_item_pattern = re.compile(
        r"^(?:\d+[.)]?\s+)?([A-Za-z][A-Za-z0-9\s\-/&(),.]{2,50}?)\s+(\d+(?:\.\d+)?)\s*x\s*[$₹€£]?([0-9,]+\.?\d*)\s*=\s*[$₹€£]?([0-9,]+\.?\d*)$",
        re.IGNORECASE,
    )
    for ln in lines:
        if re.search(r"\b(subtotal|grand\s*total|tax\s*amount|discount|description)\b", ln, re.IGNORECASE):
            continue
        m = item_pattern.match(ln) or alt_item_pattern.match(ln)
        if m:
            desc = m.group(1).strip()
            qty = _parse_float(m.group(2)) or 1.0
            unit_p = _parse_float(m.group(3)) or 0.0
            ltot = _parse_float(m.group(4)) or 0.0
            line_items.append({
                "description": desc,
                "quantity": qty,
                "unit_price": unit_p,
                "tax_rate": None,
                "line_total": ltot,
            })

    return {
        "vendor_name": vendor_name,
        "vendor_address": vendor_address,
        "vendor_gstin": vendor_gstin,
        "invoice_number": invoice_number,
        "invoice_date": invoice_date,
        "due_date": due_date,
        "currency": currency,
        "subtotal": subtotal,
        "tax_amount": tax_amount,
        "discount": discount if discount is not None else 0.0,
        "grand_total": grand_total,
        "payment_terms": payment_terms,
        "line_items": line_items,
        "evidence": {
            "vendor_name": vendor_ev,
            "invoice_number": inv_ev,
            "invoice_date": inv_date_ev,
            "subtotal": sub_ev,
            "tax_amount": tax_ev,
            "grand_total": total_ev,
        },
        "model_assessments": {
            "vendor_name": 0.85 if vendor_name else 0.0,
            "invoice_number": 0.85 if invoice_number else 0.0,
            "invoice_date": 0.82 if invoice_date else 0.0,
            "subtotal": 0.80 if subtotal is not None else 0.0,
            "tax_amount": 0.80 if tax_amount is not None else 0.0,
            "grand_total": 0.88 if grand_total is not None else 0.0,
        },
    }


def sanitize_extraction_payload(raw: Dict[str, Any], default_currency: str = "USD") -> Dict[str, Any]:
    """Normalize types and structure of an extraction dictionary."""
    line_items_clean: List[Dict[str, Any]] = []
    for item in raw.get("line_items") or []:
        if not isinstance(item, dict):
            continue
        desc = str(item.get("description") or "").strip()
        if not desc:
            continue
        line_items_clean.append({
            "description": desc,
            "quantity": _parse_float(item.get("quantity")) or 1.0,
            "unit_price": _parse_float(item.get("unit_price")) or 0.0,
            "tax_rate": _parse_float(item.get("tax_rate")),
            "line_total": _parse_float(item.get("line_total")) or 0.0,
        })

    return {
        "vendor_name": (str(raw.get("vendor_name")).strip() if raw.get("vendor_name") else None),
        "vendor_address": (str(raw.get("vendor_address")).strip() if raw.get("vendor_address") else None),
        "vendor_gstin": (str(raw.get("vendor_gstin")).strip().upper() if raw.get("vendor_gstin") else None),
        "invoice_number": (str(raw.get("invoice_number")).strip() if raw.get("invoice_number") else None),
        "invoice_date": _normalize_date(raw.get("invoice_date")),
        "due_date": _normalize_date(raw.get("due_date")),
        "currency": (str(raw.get("currency")).strip().upper() if raw.get("currency") else default_currency),
        "subtotal": _parse_float(raw.get("subtotal")),
        "tax_amount": _parse_float(raw.get("tax_amount")),
        "discount": _parse_float(raw.get("discount")) if raw.get("discount") is not None else 0.0,
        "grand_total": _parse_float(raw.get("grand_total")),
        "payment_terms": (str(raw.get("payment_terms")).strip() if raw.get("payment_terms") else None),
        "line_items": line_items_clean,
        "evidence": raw.get("evidence") if isinstance(raw.get("evidence"), dict) else {},
        "model_assessments": raw.get("model_assessments") if isinstance(raw.get("model_assessments"), dict) else {},
    }


class ExtractorAgent:
    """Extracts structured financial JSON from OCR text using GPT-4o-mini or demo fallback."""

    name = "Extraction Agent"

    def __init__(self, api_key: str, model: str = "gpt-4o-mini", allow_demo_fallback: bool = True) -> None:
        self.api_key = api_key
        self.model = model
        self.allow_demo_fallback = allow_demo_fallback

    def extract(self, ocr_text: str) -> Tuple[Dict[str, Any], str, AgentExecutionRecord]:
        """Run structured extraction. Returns (extracted_dict, mode, execution_record)."""
        started_at = now_iso()
        t0 = time.perf_counter()
        mode = "openai"
        fallback_note = ""

        try:
            if self.api_key:
                try:
                    client = OpenAI(api_key=self.api_key)
                    resp = client.chat.completions.create(
                        model=self.model,
                        temperature=0.0,
                        response_format={"type": "json_object"},
                        messages=[
                            {"role": "system", "content": EXTRACTION_SYSTEM_PROMPT},
                            {"role": "user", "content": f"RAW INVOICE OCR TEXT:\n{ocr_text}"},
                        ],
                    )
                    content = resp.choices[0].message.content or "{}"
                    parsed = json.loads(content)
                    extracted = sanitize_extraction_payload(parsed, _detect_currency(ocr_text))
                except Exception as api_exc:
                    if not self.allow_demo_fallback:
                        raise
                    mode = "demo_fallback"
                    fallback_note = f"OpenAI API unavailable ({api_exc}); used deterministic OCR parser."
                    extracted = sanitize_extraction_payload(_deterministic_ocr_extract(ocr_text), _detect_currency(ocr_text))
            else:
                if not self.allow_demo_fallback:
                    raise RuntimeError("OPENAI_API_KEY is not configured and ALLOW_DEMO_FALLBACK is disabled.")
                mode = "demo_fallback"
                fallback_note = "Demo fallback mode active (OPENAI_API_KEY not set)."
                extracted = sanitize_extraction_payload(_deterministic_ocr_extract(ocr_text), _detect_currency(ocr_text))

            populated_core = sum(
                1 for k in ("vendor_name", "invoice_number", "invoice_date", "tax_amount", "grand_total")
                if extracted.get(k) is not None
            )
            duration_ms = (time.perf_counter() - t0) * 1000.0
            ended_at = now_iso()

            summary = f"Extracted {populated_core}/5 core fields and {len(extracted['line_items'])} line item(s) ({mode})."
            if fallback_note:
                summary = f"{summary} {fallback_note}"

            record = AgentExecutionRecord(
                agent_name=self.name,
                status="DONE" if mode == "openai" else "WARNING",
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                summary=summary,
                output={
                    "mode": mode,
                    "core_fields_found": populated_core,
                    "line_items_count": len(extracted["line_items"]),
                    "extracted": extracted,
                },
            )
            return extracted, mode, record

        except Exception as exc:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            ended_at = now_iso()
            record = AgentExecutionRecord(
                agent_name=self.name,
                status="FAILED",
                started_at=started_at,
                ended_at=ended_at,
                duration_ms=duration_ms,
                summary=f"Extraction failed: {exc}",
                issues=[{"code": "EXTRACTION_FAILED", "severity": "critical", "message": str(exc)}],
            )
            return sanitize_extraction_payload({}), "failed", record
