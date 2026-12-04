"""Evaluation module measuring real extraction, validation, reviewer, duplicate, and latency metrics."""

import json
import time
from pathlib import Path
from typing import Any, Dict, List

from backend.agents.duplicate_agent import DuplicateDetectionAgent
from backend.agents.extractor_agent import ExtractorAgent
from backend.agents.ocr_agent import OCRAgent
from backend.agents.reviewer_agent import ReviewerAgent
from backend.agents.validation_agent import ValidationAgent
from backend.config import Config
from backend.database import normalize_vendor_name
from backend.services.confidence_service import compute_field_confidences
from backend.utils.file_security import compute_sha256


EVAL_FIELDS = ["vendor_name", "invoice_number", "invoice_date", "tax_amount", "grand_total"]


def _values_match(field: str, pred: Any, truth: Any) -> bool:
    if truth is None:
        return pred is None
    if pred is None:
        return False
    if field in {"tax_amount", "grand_total", "subtotal"}:
        try:
            return abs(float(pred) - float(truth)) <= 0.50
        except (TypeError, ValueError):
            return False
    if field == "vendor_name":
        return normalize_vendor_name(str(pred)) == normalize_vendor_name(str(truth))
    return str(pred).strip().lower() == str(truth).strip().lower()


def run_evaluation_suite(test_dir: Path) -> Dict[str, Any]:
    """Execute the multi-agent pipeline on labeled test invoices and compute real metrics."""
    gt_path = test_dir / "ground_truth.json"
    if not gt_path.exists():
        return {
            "error": "No ground_truth.json found in data/test_invoices/.",
            "total_invoices": 0,
            "samples": [],
        }

    with open(gt_path, "r", encoding="utf-8") as f:
        dataset = json.load(f)

    ocr_agent = OCRAgent(Config.TESSERACT_CMD, Config.PROCESSED_FOLDER / "eval_previews")
    extractor = ExtractorAgent(Config.OPENAI_API_KEY, Config.OPENAI_EXTRACTOR_MODEL, Config.ALLOW_DEMO_FALLBACK)
    validator = ValidationAgent(Config.ROUNDING_TOLERANCE)
    reviewer = ReviewerAgent(
        Config.OPENAI_API_KEY,
        Config.OPENAI_REVIEWER_MODEL,
        Config.ALLOW_DEMO_FALLBACK,
        Config.ROUNDING_TOLERANCE,
    )

    total_fields = 0
    correct_fields = 0
    per_field_hits = {f: {"correct": 0, "total": 0} for f in EVAL_FIELDS}
    exact_invoice_matches = 0
    ocr_times_ms: List[float] = []
    agent_times_ms: List[float] = []
    end_to_end_times_ms: List[float] = []
    reviewer_triggered = 0
    reviewer_corrected = 0
    validation_flagged_cases = 0
    expected_error_cases = 0

    dup_tp = dup_fp = dup_fn = 0
    seen_hashes = set()
    seen_vendor_inv = set()

    sample_results = []

    for idx, entry in enumerate(dataset, start=1):
        fname = entry["file_name"]
        fpath = test_dir / fname
        if not fpath.exists():
            continue

        ext = fpath.suffix.lstrip(".").lower()
        t_all = time.perf_counter()

        ocr_res, ocr_rec = ocr_agent.process(fpath, ext, f"EVAL-{idx}")
        ocr_times_ms.append(ocr_rec.duration_ms)
        agent_times_ms.append(ocr_rec.duration_ms)

        ocr_text = ocr_res.get("ocr_text", "")
        initial_ext, mode, ext_rec = extractor.extract(ocr_text)
        agent_times_ms.append(ext_rec.duration_ms)

        val_res, val_rec = validator.validate(initial_ext, iteration=1, stage="initial", ocr_text=ocr_text)
        agent_times_ms.append(val_rec.duration_ms)

        if entry.get("expect_validation_error"):
            expected_error_cases += 1
            if val_res["error_count"] > 0:
                validation_flagged_cases += 1

        final_ext = initial_ext
        final_val = val_res
        conf = compute_field_confidences(final_ext, ocr_text, ocr_res.get("ocr_quality_score", 0.0), val_res["issues"])
        low_conf = [k for k, v in conf["fields"].items() if v["score"] < Config.CONFIDENCE_THRESHOLD]

        if val_res["error_count"] > 0 or low_conf:
            reviewer_triggered += 1
            rev_ext, corrections, rev_rec = reviewer.review(ocr_text, initial_ext, val_res["issues"], low_conf, iteration=1)
            agent_times_ms.append(rev_rec.duration_ms)
            re_val, re_val_rec = validator.validate(rev_ext, iteration=1, stage="reviewed", ocr_text=ocr_text)
            agent_times_ms.append(re_val_rec.duration_ms)
            if corrections:
                reviewer_corrected += 1
            if re_val["critical_count"] <= val_res["critical_count"]:
                final_ext = rev_ext
                final_val = re_val

        # Duplicate check against earlier test set entries
        fhash = compute_sha256(fpath)
        v_key = (
            normalize_vendor_name(final_ext.get("vendor_name") or ""),
            (final_ext.get("invoice_number") or "").strip().lower(),
        )
        pred_dup = (fhash in seen_hashes) or (all(v_key) and v_key in seen_vendor_inv)
        seen_hashes.add(fhash)
        if all(v_key):
            seen_vendor_inv.add(v_key)

        truth_dup = bool(entry.get("is_duplicate", False))
        if pred_dup and truth_dup:
            dup_tp += 1
        elif pred_dup and not truth_dup:
            dup_fp += 1
        elif not pred_dup and truth_dup:
            dup_fn += 1

        truth = entry.get("ground_truth", {})
        all_fields_ok = True
        field_comparison = {}
        for f in EVAL_FIELDS:
            total_fields += 1
            per_field_hits[f]["total"] += 1
            ok = _values_match(f, final_ext.get(f), truth.get(f))
            if ok:
                correct_fields += 1
                per_field_hits[f]["correct"] += 1
            else:
                all_fields_ok = False
            field_comparison[f] = {"predicted": final_ext.get(f), "expected": truth.get(f), "match": ok}

        if all_fields_ok:
            exact_invoice_matches += 1

        total_ms = (time.perf_counter() - t_all) * 1000.0
        end_to_end_times_ms.append(total_ms)

        sample_results.append({
            "file_name": fname,
            "scenario": entry.get("scenario", "standard"),
            "mode": mode,
            "exact_match": all_fields_ok,
            "validation_errors_initial": val_res["error_count"],
            "validation_errors_final": final_val["error_count"],
            "predicted_duplicate": pred_dup,
            "expected_duplicate": truth_dup,
            "duration_ms": round(total_ms, 1),
            "fields": field_comparison,
        })

    n = len(sample_results)
    dup_precision = round(dup_tp / (dup_tp + dup_fp), 3) if (dup_tp + dup_fp) > 0 else 1.0
    dup_recall = round(dup_tp / (dup_tp + dup_fn), 3) if (dup_tp + dup_fn) > 0 else 1.0

    return {
        "total_invoices": n,
        "field_level_accuracy_pct": round((correct_fields / total_fields) * 100, 1) if total_fields else 0.0,
        "invoice_exact_match_pct": round((exact_invoice_matches / n) * 100, 1) if n else 0.0,
        "avg_ocr_time_ms": round(sum(ocr_times_ms) / len(ocr_times_ms), 1) if ocr_times_ms else 0.0,
        "avg_agent_time_ms": round(sum(agent_times_ms) / len(agent_times_ms), 1) if agent_times_ms else 0.0,
        "avg_end_to_end_ms": round(sum(end_to_end_times_ms) / len(end_to_end_times_ms), 1) if end_to_end_times_ms else 0.0,
        "reviewer_correction_rate_pct": round((reviewer_corrected / reviewer_triggered) * 100, 1) if reviewer_triggered else 0.0,
        "validation_detection_rate_pct": round((validation_flagged_cases / expected_error_cases) * 100, 1) if expected_error_cases else 100.0,
        "duplicate_precision": dup_precision,
        "duplicate_recall": dup_recall,
        "per_field_accuracy": {
            f: round((v["correct"] / v["total"]) * 100, 1) if v["total"] else 0.0
            for f, v in per_field_hits.items()
        },
        "samples": sample_results,
    }
