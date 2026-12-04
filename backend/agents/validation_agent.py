"""C. Validation Agent.

Performs deterministic financial, format, and business-rule validation on
extracted invoice data with configurable rounding tolerance.
"""

import re
import time
from datetime import datetime
from typing import Any, Dict, List, Tuple

from backend.agents import AgentExecutionRecord, now_iso


GSTIN_REGEX = re.compile(r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")
VALID_CURRENCIES = {"USD", "INR", "EUR", "GBP", "CAD", "AUD", "SGD", "JPY", "AED"}


def _is_iso_date(val: Any) -> bool:
    if not val or not isinstance(val, str):
        return False
    try:
        datetime.strptime(val.strip(), "%Y-%m-%d")
        return True
    except ValueError:
        return False


class ValidationAgent:
    """Rule-based validator checking completeness, math, dates, GSTIN, and currencies."""

    name = "Validation Agent"

    def __init__(self, rounding_tolerance: float = 0.50) -> None:
        self.rounding_tolerance = rounding_tolerance

    def validate(
        self,
        extracted: Dict[str, Any],
        iteration: int = 1,
        stage: str = "initial",
        ocr_text: str = "",
    ) -> Tuple[Dict[str, Any], AgentExecutionRecord]:
        """Run all validation rules and return structured validation report + execution log."""
        started_at = now_iso()
        t0 = time.perf_counter()

        issues: List[Dict[str, Any]] = []
        checks: Dict[str, bool] = {}

        # 1. Mandatory fields
        mandatory = ["vendor_name", "invoice_number", "invoice_date", "grand_total"]
        missing = [f for f in mandatory if extracted.get(f) in (None, "")]
        checks["mandatory_fields"] = len(missing) == 0
        for f in missing:
            issues.append({
                "code": f"MISSING_{f.upper()}",
                "field": f,
                "severity": "critical",
                "message": f"Mandatory field '{f}' is missing.",
            })

        # 2. Date formats & ordering
        inv_date = extracted.get("invoice_date")
        due_date = extracted.get("due_date")
        inv_date_ok = _is_iso_date(inv_date) if inv_date else False
        checks["invoice_date_format"] = inv_date_ok
        if inv_date and not inv_date_ok:
            issues.append({
                "code": "INVALID_INVOICE_DATE",
                "field": "invoice_date",
                "severity": "critical",
                "message": f"Invoice date '{inv_date}' is not a valid YYYY-MM-DD date.",
            })

        if due_date:
            due_ok = _is_iso_date(due_date)
            checks["due_date_format"] = due_ok
            if not due_ok:
                issues.append({
                    "code": "INVALID_DUE_DATE",
                    "field": "due_date",
                    "severity": "warning",
                    "message": f"Due date '{due_date}' is not a valid YYYY-MM-DD date.",
                })
            elif inv_date_ok and due_date < inv_date:
                checks["due_after_invoice"] = False
                issues.append({
                    "code": "DUE_DATE_BEFORE_INVOICE",
                    "field": "due_date",
                    "severity": "warning",
                    "message": f"Due date ({due_date}) precedes invoice date ({inv_date}).",
                })
            else:
                checks["due_after_invoice"] = True

        # 3. Numeric validity & non-negative checks
        subtotal = extracted.get("subtotal")
        tax = extracted.get("tax_amount")
        discount = extracted.get("discount") or 0.0
        grand_total = extracted.get("grand_total")

        checks["non_negative_amounts"] = True
        for amt_field, amt_val in (
            ("subtotal", subtotal),
            ("tax_amount", tax),
            ("discount", discount),
            ("grand_total", grand_total),
        ):
            if amt_val is not None:
                try:
                    num = float(amt_val)
                    if num < 0 or (amt_field == "grand_total" and num <= 0):
                        checks["non_negative_amounts"] = False
                        issues.append({
                            "code": f"INVALID_{amt_field.upper()}",
                            "field": amt_field,
                            "severity": "critical",
                            "message": f"Field '{amt_field}' has invalid/negative amount ({num}).",
                        })
                except (TypeError, ValueError):
                    checks["non_negative_amounts"] = False
                    issues.append({
                        "code": f"NON_NUMERIC_{amt_field.upper()}",
                        "field": amt_field,
                        "severity": "critical",
                        "message": f"Field '{amt_field}' is non-numeric.",
                    })

        # 4. Logical check: tax > grand_total
        if tax is not None and grand_total is not None and grand_total > 0:
            if tax > grand_total:
                checks["tax_less_than_total"] = False
                issues.append({
                    "code": "TAX_EXCEEDS_TOTAL",
                    "field": "tax_amount",
                    "severity": "critical",
                    "message": f"Tax amount ({tax:.2f}) cannot exceed grand total ({grand_total:.2f}).",
                })
            else:
                checks["tax_less_than_total"] = True

        # 5. Grand total arithmetic check: subtotal + tax - discount == grand_total
        if subtotal is not None and grand_total is not None:
            effective_tax = tax if tax is not None else 0.0
            expected_total = round(subtotal + effective_tax - discount, 2)
            diff = abs(expected_total - grand_total)
            if diff > self.rounding_tolerance:
                checks["total_math_match"] = False
                issues.append({
                    "code": "GRAND_TOTAL_MISMATCH",
                    "field": "grand_total",
                    "severity": "critical",
                    "message": (
                        f"Subtotal ({subtotal:.2f}) + Tax ({effective_tax:.2f}) - Discount ({discount:.2f}) "
                        f"= {expected_total:.2f}, differs from Grand Total ({grand_total:.2f}) by {diff:.2f}."
                    ),
                })
            else:
                checks["total_math_match"] = True

        # 6. Line item calculations & subtotal sum
        line_items = extracted.get("line_items") or []
        if line_items:
            line_sum = 0.0
            line_math_ok = True
            for idx, item in enumerate(line_items, start=1):
                qty = float(item.get("quantity") or 0.0)
                unit_p = float(item.get("unit_price") or 0.0)
                ltot = float(item.get("line_total") or 0.0)
                expected_line = round(qty * unit_p, 2)
                if abs(expected_line - ltot) > self.rounding_tolerance:
                    line_math_ok = False
                    issues.append({
                        "code": "LINE_ITEM_MATH_ERROR",
                        "field": "line_items",
                        "severity": "warning",
                        "message": (
                            f"Line {idx} ('{item.get('description')}'): {qty} x {unit_p:.2f} = {expected_line:.2f}, "
                            f"but extracted line_total is {ltot:.2f}."
                        ),
                    })
                line_sum += ltot
            checks["line_item_math"] = line_math_ok

            if subtotal is not None and abs(line_sum - subtotal) > self.rounding_tolerance:
                checks["subtotal_matches_lines"] = False
                issues.append({
                    "code": "SUBTOTAL_LINE_SUM_MISMATCH",
                    "field": "subtotal",
                    "severity": "warning",
                    "message": f"Sum of line items ({line_sum:.2f}) differs from subtotal ({subtotal:.2f}).",
                })
            elif subtotal is not None:
                checks["subtotal_matches_lines"] = True

        # 7. GSTIN format when applicable
        gstin = extracted.get("vendor_gstin")
        if gstin:
            gstin_ok = bool(GSTIN_REGEX.match(gstin.strip().upper()))
            checks["gstin_format"] = gstin_ok
            if not gstin_ok:
                issues.append({
                    "code": "INVALID_GSTIN",
                    "field": "vendor_gstin",
                    "severity": "warning",
                    "message": f"GSTIN '{gstin}' does not match standard 15-character format.",
                })

        # 8. Currency check
        currency = (extracted.get("currency") or "").upper()
        currency_ok = currency in VALID_CURRENCIES
        checks["currency_valid"] = currency_ok
        if not currency_ok:
            issues.append({
                "code": "UNKNOWN_CURRENCY",
                "field": "currency",
                "severity": "warning",
                "message": f"Currency '{currency}' is not a standard ISO currency code.",
            })
        elif ocr_text:
            # Check consistency if ₹ and USD conflict
            if "₹" in ocr_text and currency == "USD" and "$" not in ocr_text:
                checks["currency_consistent"] = False
                issues.append({
                    "code": "CURRENCY_CONFLICT",
                    "field": "currency",
                    "severity": "warning",
                    "message": "Document contains INR symbol (₹) but extracted currency is USD.",
                })

        critical_count = sum(1 for i in issues if i["severity"] == "critical")
        warning_count = sum(1 for i in issues if i["severity"] == "warning")
        is_valid = critical_count == 0 and warning_count == 0

        duration_ms = (time.perf_counter() - t0) * 1000.0
        ended_at = now_iso()

        status = "DONE" if is_valid else ("WARNING" if critical_count == 0 else "WARNING")
        summary = (
            f"Validation ({stage}) passed all checks."
            if is_valid
            else f"Validation ({stage}) detected {critical_count} critical issue(s) and {warning_count} warning(s)."
        )

        result_payload = {
            "stage": stage,
            "iteration": iteration,
            "is_valid": is_valid,
            "critical_count": critical_count,
            "warning_count": warning_count,
            "error_count": critical_count + warning_count,
            "issues": issues,
            "checks": checks,
        }

        record = AgentExecutionRecord(
            agent_name=f"{self.name} ({stage})",
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            duration_ms=duration_ms,
            iteration=iteration,
            summary=summary,
            issues=issues,
            output={"is_valid": is_valid, "critical_count": critical_count, "warning_count": warning_count},
        )
        return result_payload, record
