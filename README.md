# Agentic AI-Based Invoice Extraction & Financial Automation System

**With Extractor + Reviewer Models, Multi-Agent Validation Loop, Duplicate & Anomaly Detection, and Enterprise Analytics**

## Architecture Overview

This project implements an 8-agent autonomous financial processing pipeline:

1. **OCR / Document Processing Agent (`backend/agents/ocr_agent.py`)** — Extracts text from PDFs (PyMuPDF text layer + rendered OCR fallback) and JPG/JPEG/PNG images (Pillow preprocessing + Tesseract OCR), computes OCR quality score, and saves a preview image.
2. **Extraction Agent (`backend/agents/extractor_agent.py`)** — Uses OpenAI `gpt-4o-mini` (or clearly labeled deterministic OCR fallback when `OPENAI_API_KEY` is unset) to extract 13 structured fields, line items, and source evidence without fabricating missing data.
3. **Validation Agent (`backend/agents/validation_agent.py`)** — Deterministic financial, date, GSTIN, currency, and line-item arithmetic checks with configurable rounding tolerance.
4. **Reviewer Agent (`backend/agents/reviewer_agent.py`)** — Receives raw OCR text, initial JSON, validation issues, and low-confidence fields; performs bounded self-correction (`MAX_REVIEW_RETRIES`).
5. **Duplicate Detection Agent (`backend/agents/duplicate_agent.py`)** — Detects exact SHA-256 hash matches, vendor + invoice number duplicates, and vendor + date + amount matches.
6. **Anomaly Detection Agent (`backend/agents/fraud_agent.py`)** — Scores suspicious patterns (high amounts, >30% tax rates, cross-vendor invoice number reuse, vendor master GSTIN mismatches, spend spikes).
7. **Decision Agent (`backend/agents/decision_agent.py`)** — Autonomously decides `APPROVED`, `NEEDS_REVIEW`, or `REJECTED` using validation, multi-signal confidence, duplicates, and anomaly risk.
8. **Storage Agent (`backend/agents/storage_agent.py`)** — Persists all 9 relational tables via SQLAlchemy (SQLite default, PostgreSQL compatible) and syncs structured CSV exports.

## Quick Start (Windows)

```powershell
# 1. Copy environment template
copy .env.example .env
# Optional: set OPENAI_API_KEY in .env (runs in Demo Fallback Mode if omitted)

# 2. Install dependencies
pip install -r requirements.txt

# 3. Generate sample test invoices
python -m backend.evaluation.generate_test_invoices

# 4. Run the Flask server
python run.py
```

Open `http://127.0.0.1:5000` in your browser.

### Default Demo Accounts
- **Admin:** `admin` / `admin123`
- **Reviewer:** `reviewer` / `reviewer123`
- **Viewer:** `viewer` / `viewer123`

## Running Tests & Evaluation

```powershell
pytest -v
```
