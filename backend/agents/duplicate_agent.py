"""E. Duplicate Detection Agent.

Checks historical invoices in the database for:
1. Exact SHA-256 document file hash match
2. Normalized Vendor Name + Invoice Number match
3. Vendor Name + Invoice Date + Grand Total match
"""

import time
from typing import Any, Dict, List, Tuple

from backend.agents import AgentExecutionRecord, now_iso
from backend.database import normalize_vendor_name
from backend.models.schema import Invoice


class DuplicateDetectionAgent:
    """Identifies exact and suspected duplicate invoices across stored records."""

    name = "Duplicate Detection Agent"

    def check(
        self,
        extracted: Dict[str, Any],
        file_hash: str,
        exclude_invoice_id: int = None,
    ) -> Tuple[Dict[str, Any], AgentExecutionRecord]:
        """Search database for matching file hashes or invoice metadata."""
        started_at = now_iso()
        t0 = time.perf_counter()

        matches: List[Dict[str, Any]] = []
        seen_ids = set()

        query = Invoice.query
        if exclude_invoice_id is not None:
            query = query.filter(Invoice.id != exclude_invoice_id)

        existing_invoices = query.all()

        norm_vendor = normalize_vendor_name(extracted.get("vendor_name") or "")
        inv_num = (extracted.get("invoice_number") or "").strip().lower()
        inv_date = (extracted.get("invoice_date") or "").strip()
        grand_total = extracted.get("grand_total")

        for inv in existing_invoices:
            # 1. Exact file hash match
            if file_hash and inv.file_hash == file_hash:
                if inv.id not in seen_ids:
                    seen_ids.add(inv.id)
                    matches.append({
                        "matched_invoice_id": inv.id,
                        "matched_invoice_uid": inv.invoice_uid,
                        "matched_invoice_number": inv.invoice_number,
                        "matched_vendor": inv.vendor_name,
                        "match_type": "exact_hash",
                        "similarity_score": 1.0,
                        "details": f"Exact document SHA-256 hash matches previously processed invoice #{inv.id} ({inv.file_name}).",
                    })
                continue

            other_vendor = normalize_vendor_name(inv.vendor_name or "")
            other_num = (inv.invoice_number or "").strip().lower()

            # 2. Same vendor + same invoice number
            if norm_vendor and inv_num and other_vendor == norm_vendor and other_num == inv_num:
                if inv.id not in seen_ids:
                    seen_ids.add(inv.id)
                    matches.append({
                        "matched_invoice_id": inv.id,
                        "matched_invoice_uid": inv.invoice_uid,
                        "matched_invoice_number": inv.invoice_number,
                        "matched_vendor": inv.vendor_name,
                        "match_type": "vendor_invoice_num",
                        "similarity_score": 0.95,
                        "details": (
                            f"Same vendor '{inv.vendor_name}' and invoice number '{inv.invoice_number}' "
                            f"already recorded on {inv.invoice_date or 'unknown date'}."
                        ),
                    })
                continue

            # 3. Same vendor + date + grand total
            if (
                norm_vendor
                and inv_date
                and grand_total is not None
                and other_vendor == norm_vendor
                and (inv.invoice_date or "") == inv_date
                and inv.grand_total is not None
                and abs(float(inv.grand_total) - float(grand_total)) <= 0.01
            ):
                if inv.id not in seen_ids:
                    seen_ids.add(inv.id)
                    matches.append({
                        "matched_invoice_id": inv.id,
                        "matched_invoice_uid": inv.invoice_uid,
                        "matched_invoice_number": inv.invoice_number,
                        "matched_vendor": inv.vendor_name,
                        "match_type": "amount_date_similarity",
                        "similarity_score": 0.82,
                        "details": (
                            f"Matching vendor, date ({inv_date}), and amount ({grand_total:.2f}) "
                            f"found in invoice #{inv.id} ({inv.invoice_number})."
                        ),
                    })

        is_duplicate = len(matches) > 0
        has_exact_hash = any(m["match_type"] == "exact_hash" for m in matches)

        duration_ms = (time.perf_counter() - t0) * 1000.0
        ended_at = now_iso()

        status = "WARNING" if is_duplicate else "DONE"
        summary = (
            f"Detected {len(matches)} potential duplicate match(es)."
            if is_duplicate
            else "No duplicate invoices found in database."
        )

        issues = [
            {
                "code": f"DUPLICATE_{m['match_type'].upper()}",
                "field": "invoice_number",
                "severity": "critical" if m["match_type"] == "exact_hash" else "warning",
                "message": m["details"],
            }
            for m in matches
        ]

        record = AgentExecutionRecord(
            agent_name=self.name,
            status=status,
            started_at=started_at,
            ended_at=ended_at,
            duration_ms=duration_ms,
            summary=summary,
            issues=issues,
            output={"is_duplicate": is_duplicate, "has_exact_hash": has_exact_hash, "matches": matches},
        )
        return {
            "is_duplicate": is_duplicate,
            "has_exact_hash": has_exact_hash,
            "matches": matches,
        }, record
