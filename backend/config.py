"""Application configuration module loaded from environment variables."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _detect_tesseract_cmd() -> str:
    """Return configured Tesseract path or auto-detect standard Windows install."""
    env_cmd = os.getenv("TESSERACT_CMD", "").strip()
    if env_cmd:
        return env_cmd
    win_default = Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe")
    if win_default.exists():
        return str(win_default)
    win_x86 = Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe")
    if win_x86.exists():
        return str(win_x86)
    return "tesseract"


class Config:
    """Centralized configuration for Flask, Database, OCR, LLM, and Agents."""

    BASE_DIR = BASE_DIR
    DATA_DIR = BASE_DIR / "data"
    UPLOAD_FOLDER = DATA_DIR / "uploads"
    PROCESSED_FOLDER = DATA_DIR / "processed"
    EXPORT_FOLDER = DATA_DIR / "exports"
    TEST_INVOICES_FOLDER = DATA_DIR / "test_invoices"

    SECRET_KEY = os.getenv("SECRET_KEY", "dev-agentic-invoice-secret-change-me")
    HOST = os.getenv("HOST", "127.0.0.1")
    PORT = int(os.getenv("PORT", "5000"))

    _db_url = os.getenv("DATABASE_URL", "").strip()
    if not _db_url:
        _db_url = f"sqlite:///{(DATA_DIR / 'invoices.db').as_posix()}"
    elif _db_url.startswith("sqlite:///") and not _db_url.startswith("sqlite:////"):
        rel_part = _db_url.replace("sqlite:///", "", 1)
        if not (len(rel_part) > 1 and rel_part[1] == ":"):
            _db_url = f"sqlite:///{(BASE_DIR / rel_part).as_posix()}"
    SQLALCHEMY_DATABASE_URI = _db_url
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
    OPENAI_EXTRACTOR_MODEL = os.getenv("OPENAI_EXTRACTOR_MODEL", "gpt-4o-mini").strip()
    OPENAI_REVIEWER_MODEL = os.getenv("OPENAI_REVIEWER_MODEL", "gpt-4o-mini").strip()
    ALLOW_DEMO_FALLBACK = os.getenv("ALLOW_DEMO_FALLBACK", "true").lower() == "true"

    TESSERACT_CMD = _detect_tesseract_cmd()

    MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "16"))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024
    ALLOWED_EXTENSIONS = {
        ext.strip().lower()
        for ext in os.getenv("ALLOWED_EXTENSIONS", "pdf,jpg,jpeg,png").split(",")
        if ext.strip()
    }

    ROUNDING_TOLERANCE = float(os.getenv("ROUNDING_TOLERANCE", "0.50"))
    MAX_REVIEW_RETRIES = int(os.getenv("MAX_REVIEW_RETRIES", "2"))
    CONFIDENCE_THRESHOLD = float(os.getenv("CONFIDENCE_THRESHOLD", "0.75"))
    ANOMALY_HIGH_AMOUNT_THRESHOLD = float(os.getenv("ANOMALY_HIGH_AMOUNT_THRESHOLD", "50000.0"))
    ANOMALY_RISK_THRESHOLD = float(os.getenv("ANOMALY_RISK_THRESHOLD", "60.0"))

    @classmethod
    def ensure_directories(cls) -> None:
        """Create required data directories if they do not exist."""
        for folder in (
            cls.DATA_DIR,
            cls.UPLOAD_FOLDER,
            cls.PROCESSED_FOLDER,
            cls.EXPORT_FOLDER,
            cls.TEST_INVOICES_FOLDER,
        ):
            folder.mkdir(parents=True, exist_ok=True)
