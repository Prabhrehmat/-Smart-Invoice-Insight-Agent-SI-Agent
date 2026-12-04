"""Agentic Workflow Orchestrator implementing the conditional self-correcting loop."""

import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

from backend.agents import AgentExecutionRecord
from backend.agents.decision_agent import DecisionAgent
from backend.agents.duplicate_agent import DuplicateDetectionAgent
from backend.agents.extractor_agent import ExtractorAgent
from backend.agents.fraud_agent import FraudAnomalyAgent
from backend.agents.ocr_agent import OCRAgent
from backend.agents.reviewer_agent import ReviewerAgent
from backend.agents.storage_agent import StorageAgent
from backend.agents.validation_agent import ValidationAgent
from backend.config import Config
from backend.services.confidence_service import compute_field_confidences


class AgenticWorkflowOrchestrator:
    """Coordinates all 8 specialized agents with conditional review retries."""

    def __init__(self, config: type[Config] = Config) -> None:
        self.config = config
        self.ocr_agent = OCRAgent(config.TESSERACT_CMD, config.PROCESSED_FOLDER)
        self.extractor_agent = ExtractorAgent(
            api_key=config.OPENAI_API_KEY,
            model=config.OPENAI_EXTRACTOR_MODEL,
            allow_demo_fallback=config.ALLOW_DEMO_FALLBACK,
        )
        self.validation_agent = ValidationAgent(rounding_tolerance=config.ROUNDING_TOLERANCE)
        self.reviewer_agent = ReviewerAgent(
            api_key=config.OPENAI_API_KEY,
            model=config.OPENAI_REVIEWER_MODEL,
            allow_demo_fallback=config.ALLOW_DEMO_FALLBACK,
            rounding_tolerance=config.ROUNDING_TOLERANCE,
        )
        self.duplicate_agent = DuplicateDetectionAgent()
        self.fraud_agent = FraudAnomalyAgent(
            high_amount_threshold=config.ANOMALY_HIGH_AMOUNT_THRESHOLD,
            risk_threshold=config.ANOMALY_RISK_THRESHOLD,
        )
        self.decision_agent = DecisionAgent(
            confidence_threshold=config.CONFIDENCE_THRESHOLD,
            anomaly_risk_threshold=config.ANOMALY_RISK_THRESHOLD,
        )
        self.storage_agent = StorageAgent(config.EXPORT_FOLDER)

    @staticmethod
    def _candidate_score(val_result: Dict[str, Any], conf_report: Dict[str, Any]) -> tuple:
        """Higher is better: fewer critical issues, fewer total issues, higher confidence."""
        return (
            -val_result.get("critical_count", 0),
            -val_result.get("error_count", 0),
            conf_report.get("overall", 0.0),
        )

    def run(
        self,
        file_path: Path,
        file_name: str,
        file_ext: str,
        file_hash: str,
        uploaded_by: Optional[int] = None,
        progress_callback: Optional[Callable[[Dict[str, Any]], None]] = None,
    ) -> Dict[str, Any]:
        """Execute end-to-end multi-agent invoice processing."""
        t_start = time.perf_counter()
        invoice_uid = f"INV-{uuid.uuid4().hex[:10].upper()}"
        agent_records: List[AgentExecutionRecord] = []
        validation_history: List[Dict[str, Any]] = []

        def _emit(step_key: str, label: str, status: str, detail: str = "") -> None:
            if progress_callback:
                progress_callback({
                    "step": step_key,
                    "label": label,
                    "status": status,
                    "detail": detail,
                })

        # Step 1: OCR / Document Processing Agent
        _emit("ocr", "OCR Extraction", "running", "Reading text from invoice document...")
        ocr_result, ocr_rec = self.ocr_agent.process(file_path, file_ext, invoice_uid)
        agent_records.append(ocr_rec)
        _emit("ocr", "OCR Extraction", ocr_rec.status.lower(), ocr_rec.summary)

        ocr_text = ocr_result.get("ocr_text", "")
        ocr_quality = ocr_result.get("ocr_quality_score", 0.0)

        # Step 2: Extraction Agent
        if ocr_result.get("success"):
            _emit("extractor", "Extractor Agent", "running", "Extracting structured JSON fields...")
            initial_extraction, processing_mode, ext_rec = self.extractor_agent.extract(ocr_text)
        else:
            processing_mode = "failed"
            initial_extraction = {}
            ext_rec = AgentExecutionRecord(
                agent_name=self.extractor_agent.name,
                status="SKIPPED",
                started_at=ocr_rec.ended_at,
                ended_at=ocr_rec.ended_at,
                duration_ms=0.0,
                summary="Skipped extraction because OCR produced no text.",
            )
        agent_records.append(ext_rec)
        _emit("extractor", "Extractor Agent", ext_rec.status.lower(), ext_rec.summary)

        # Step 3: Initial Validation Agent
        _emit("validation", "Validation Module", "running", "Validating financial rules and formats...")
        initial_validation, val_rec = self.validation_agent.validate(
            initial_extraction, iteration=1, stage="initial", ocr_text=ocr_text
        )
        validation_history.append(initial_validation)
        agent_records.append(val_rec)
        _emit("validation", "Validation Module", val_rec.status.lower(), val_rec.summary)

        best_extraction = initial_extraction
        best_validation = initial_validation
        best_confidence = compute_field_confidences(
            best_extraction,
            ocr_text,
            ocr_quality,
            best_validation["issues"],
            best_extraction.get("model_assessments"),
        )

        # Step 4: Conditional Reviewer Loop (bounded by MAX_REVIEW_RETRIES)
        low_conf_fields = [
            k for k, v in (best_confidence.get("fields") or {}).items()
            if v.get("score", 0.0) < self.config.CONFIDENCE_THRESHOLD
        ]
        needs_review_loop = ocr_result.get("success") and (
            best_validation["error_count"] > 0 or len(low_conf_fields) > 0
        )

        reviewed_extraction = None
        reviewer_applied = False
        loop_iterations = 1

        if needs_review_loop and self.config.MAX_REVIEW_RETRIES > 0:
            current_candidate = initial_extraction
            current_validation = initial_validation

            for retry_idx in range(1, self.config.MAX_REVIEW_RETRIES + 1):
                loop_iterations = retry_idx + 1
                _emit("reviewer", "Reviewer Agent", "running", f"Self-correction loop pass {retry_idx}...")
                candidate_reviewed, corrections, rev_rec = self.reviewer_agent.review(
                    ocr_text=ocr_text,
                    current_extraction=current_candidate,
                    validation_issues=current_validation["issues"],
                    low_confidence_fields=low_conf_fields,
                    iteration=retry_idx,
                )
                agent_records.append(rev_rec)
                _emit("reviewer", "Reviewer Agent", rev_rec.status.lower(), rev_rec.summary)

                # Re-validate reviewed output
                re_val, re_val_rec = self.validation_agent.validate(
                    candidate_reviewed, iteration=retry_idx, stage="reviewed", ocr_text=ocr_text
                )
                validation_history.append(re_val)
                agent_records.append(re_val_rec)

                re_conf = compute_field_confidences(
                    candidate_reviewed,
                    ocr_text,
                    ocr_quality,
                    re_val["issues"],
                    candidate_reviewed.get("model_assessments"),
                )

                # Compare initial vs reviewed: keep whichever has fewer errors and stronger evidence
                if self._candidate_score(re_val, re_conf) >= self._candidate_score(best_validation, best_confidence):
                    if corrections or self._candidate_score(re_val, re_conf) > self._candidate_score(best_validation, best_confidence):
                        reviewed_extraction = candidate_reviewed
                        reviewer_applied = True
                    best_extraction = candidate_reviewed
                    best_validation = re_val
                    best_confidence = re_conf

                current_candidate = candidate_reviewed
                current_validation = re_val
                low_conf_fields = [
                    k for k, v in (best_confidence.get("fields") or {}).items()
                    if v.get("score", 0.0) < self.config.CONFIDENCE_THRESHOLD
                ]

                if best_validation["error_count"] == 0 and not low_conf_fields:
                    break
                if not corrections:
                    break
        else:
            # Log skipped reviewer cleanly when initial extraction has zero issues
            skip_rec = AgentExecutionRecord(
                agent_name=self.reviewer_agent.name,
                status="SKIPPED",
                started_at=val_rec.ended_at,
                ended_at=val_rec.ended_at,
                duration_ms=0.0,
                iteration=1,
                summary="Skipped Reviewer Agent: initial extraction passed all validation and confidence thresholds.",
            )
            agent_records.append(skip_rec)
            _emit("reviewer", "Reviewer Agent", "skipped", skip_rec.summary)

        # Step 5: Duplicate Detection Agent
        _emit("duplicate", "Duplicate Detection", "running", "Checking database for duplicate invoices...")
        dup_result, dup_rec = self.duplicate_agent.check(best_extraction, file_hash=file_hash)
        agent_records.append(dup_rec)
        _emit("duplicate", "Duplicate Detection", dup_rec.status.lower(), dup_rec.summary)

        # Step 6: Fraud & Anomaly Detection Agent
        _emit("anomaly", "Anomaly Detection", "running", "Scoring financial anomalies and vendor consistency...")
        anomaly_result, anomaly_rec = self.fraud_agent.analyze(best_extraction, dup_result)
        agent_records.append(anomaly_rec)
        _emit("anomaly", "Anomaly Detection", anomaly_rec.status.lower(), anomaly_rec.summary)

        # Step 7: Decision Agent
        _emit("decision", "Decision Agent", "running", "Making final autonomous decision...")
        decision_result, dec_rec = self.decision_agent.decide(
            ocr_success=bool(ocr_result.get("success")),
            validation_result=best_validation,
            confidence_report=best_confidence,
            duplicate_result=dup_result,
            anomaly_result=anomaly_result,
        )
        agent_records.append(dec_rec)
        _emit("decision", "Decision Agent", dec_rec.status.lower(), dec_rec.summary)

        # Step 8: Storage Agent
        _emit("storage", "Storage Module", "running", "Saving to relational database and CSV...")
        total_elapsed_sec = time.perf_counter() - t_start
        invoice, storage_rec = self.storage_agent.save(
            invoice_uid=invoice_uid,
            file_info={
                "file_name": file_name,
                "stored_file_path": file_path,
                "file_hash": file_hash,
                "file_type": file_ext,
            },
            ocr_result=ocr_result,
            initial_extraction=initial_extraction,
            reviewed_extraction=reviewed_extraction,
            final_extraction=best_extraction,
            confidence_report=best_confidence,
            validation_history=validation_history,
            duplicate_result=dup_result,
            anomaly_result=anomaly_result,
            decision_result=decision_result,
            agent_records=agent_records,
            loop_iterations=loop_iterations,
            reviewer_applied=reviewer_applied,
            processing_mode=processing_mode,
            total_elapsed_sec=total_elapsed_sec,
            uploaded_by=uploaded_by,
        )
        _emit("storage", "Storage Module", storage_rec.status.lower(), storage_rec.summary)

        return {
            "invoice_id": invoice.id,
            "invoice_uid": invoice.invoice_uid,
            "status": invoice.status,
            "processing_mode": processing_mode,
            "loop_iterations": loop_iterations,
            "reviewer_applied": reviewer_applied,
            "processing_time_sec": round(invoice.processing_time_sec, 2),
        }
