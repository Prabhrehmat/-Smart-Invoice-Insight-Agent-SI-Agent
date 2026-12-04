"""Database initialization and default seeding helpers."""

from werkzeug.security import generate_password_hash
from backend.models.schema import db, User, Vendor


def normalize_vendor_name(name: str) -> str:
    """Normalize vendor name for consistent matching and deduplication."""
    if not name:
        return ""
    cleaned = "".join(ch.lower() if ch.isalnum() or ch.isspace() else " " for ch in name)
    return " ".join(cleaned.split())


def init_db(app) -> None:
    """Create database tables and seed baseline users and sample verified vendors."""
    with app.app_context():
        db.create_all()
        seed_default_users()
        seed_default_vendors()


def seed_default_users() -> None:
    """Create default demo users if the users table is empty."""
    if User.query.count() > 0:
        return

    default_users = [
        User(
            username="admin",
            email="admin@agentic-invoice.local",
            full_name="System Administrator",
            password_hash=generate_password_hash("admin123"),
            role="admin",
        ),
        User(
            username="reviewer",
            email="reviewer@agentic-invoice.local",
            full_name="Finance Reviewer",
            password_hash=generate_password_hash("reviewer123"),
            role="reviewer",
        ),
        User(
            username="viewer",
            email="viewer@agentic-invoice.local",
            full_name="Audit Viewer",
            password_hash=generate_password_hash("viewer123"),
            role="viewer",
        ),
    ]
    db.session.add_all(default_users)
    db.session.commit()


def seed_default_vendors() -> None:
    """Seed verified reference vendors for master matching and anomaly comparison."""
    if Vendor.query.count() > 0:
        return

    sample_vendors = [
        Vendor(
            name="GlobalParts Manufacturing",
            normalized_name=normalize_vendor_name("GlobalParts Manufacturing"),
            gstin="27AABCG1234F1Z5",
            address="Plot 42, Industrial Estate, Pune, Maharashtra",
            email="billing@globalparts.com",
            phone="+91-20-4012-8800",
            default_currency="USD",
            payment_terms="Net 30",
            is_verified=True,
        ),
        Vendor(
            name="QuickFix Services",
            normalized_name=normalize_vendor_name("QuickFix Services"),
            gstin="29AAACQ4455K1Z2",
            address="88 Tech Park Road, Bengaluru, Karnataka",
            email="accounts@quickfix.io",
            phone="+91-80-2211-9000",
            default_currency="USD",
            payment_terms="Net 15",
            is_verified=True,
        ),
        Vendor(
            name="Tech Supply Incorporated",
            normalized_name=normalize_vendor_name("Tech Supply Incorporated"),
            gstin="07AABCT9988L1Z9",
            address="140 Cyber Hub, Gurugram, Haryana",
            email="ar@techsupply.com",
            phone="+91-124-550-7100",
            default_currency="USD",
            payment_terms="Net 30",
            is_verified=True,
        ),
    ]
    db.session.add_all(sample_vendors)
    db.session.commit()
