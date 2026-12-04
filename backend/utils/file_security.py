"""Secure file validation, hashing, and safe storage utilities."""

import hashlib
import uuid
from pathlib import Path
from typing import Set, Tuple
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename


def allowed_file(filename: str, allowed_extensions: Set[str]) -> bool:
    """Check whether filename has an allowed extension."""
    if not filename or "." not in filename:
        return False
    ext = filename.rsplit(".", 1)[1].lower()
    return ext in allowed_extensions


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file on disk."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_file_signature(file_path: Path, ext: str) -> bool:
    """Validate magic bytes against declared extension to block spoofed uploads."""
    try:
        with open(file_path, "rb") as f:
            header = f.read(16)
    except OSError:
        return False

    ext = ext.lower()
    if ext == "pdf":
        return header.startswith(b"%PDF")
    if ext in {"jpg", "jpeg"}:
        return header.startswith(b"\xff\xd8\xff")
    if ext == "png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    return False


def save_uploaded_invoice(
    file_storage: FileStorage,
    upload_dir: Path,
    allowed_extensions: Set[str],
    max_bytes: int,
) -> Tuple[Path, str, str, str]:
    """Validate and safely store an uploaded invoice file.

    Returns (saved_path, original_secure_name, ext, sha256_hash).
    Raises ValueError on invalid input.
    """
    if not file_storage or not file_storage.filename:
        raise ValueError("No file provided.")

    clean_name = secure_filename(file_storage.filename)
    if not allowed_file(clean_name, allowed_extensions):
        raise ValueError(
            f"Unsupported file type. Allowed formats: {', '.join(sorted(allowed_extensions)).upper()}."
        )

    ext = clean_name.rsplit(".", 1)[1].lower()
    unique_name = f"{uuid.uuid4().hex[:12]}_{clean_name}"
    upload_dir.mkdir(parents=True, exist_ok=True)
    target_path = upload_dir / unique_name

    file_storage.save(str(target_path))

    size = target_path.stat().st_size
    if size == 0:
        target_path.unlink(missing_ok=True)
        raise ValueError("Uploaded file is empty.")
    if size > max_bytes:
        target_path.unlink(missing_ok=True)
        raise ValueError(f"File exceeds maximum allowed size ({max_bytes // (1024 * 1024)} MB).")

    if not verify_file_signature(target_path, ext):
        target_path.unlink(missing_ok=True)
        raise ValueError("File content does not match its declared PDF/image format.")

    file_hash = compute_sha256(target_path)
    return target_path, clean_name, ext, file_hash
