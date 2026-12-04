"""Generate realistic test PDF & PNG invoices + ground_truth.json for evaluation and testing."""

import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import LETTER
from reportlab.pdfgen import canvas

from backend.config import Config


def _make_pdf(path: Path, lines: list[str]) -> None:
    c = canvas.Canvas(str(path), pagesize=LETTER)
    y = 740
    for idx, line in enumerate(lines):
        if idx == 0:
            c.setFont("Helvetica-Bold", 15)
        elif line.startswith("---"):
            c.setFont("Helvetica", 10)
        else:
            c.setFont("Helvetica", 11)
        c.drawString(56, y, line)
        y -= 22
    c.save()


def _make_scanned_png(path: Path) -> None:
    img = Image.new("RGB", (1200, 820), color=(248, 248, 245))
    draw = ImageDraw.Draw(img)
    try:
        font = ImageFont.truetype("C:/Windows/Fonts/arial.ttf", 22)
    except OSError:
        font = ImageFont.load_default()
    lines = [
        "Tech Supply Incorporated",
        "Address: 140 Cyber Hub, Gurugram, Haryana",
        "GSTIN: 07AABCT9988L1Z9",
        "TAX INVOICE",
        "Invoice Number: INV-2024-1847",
        "Invoice Date: 2024-05-14",
        "Due Date: 2024-06-13",
        "Payment Terms: Net 30",
        "Mechanical Keyboard Bundle      2   100.00   200.00",
        "USB-C Docking Station           1   100.00   100.00",
        "Subtotal: $300.00",
        "Tax Amount: $30.00",
        "Grand Total: $330.00",
    ]
    y = 45
    for ln in lines:
        draw.text((55, y), ln, fill=(25, 25, 30), font=font)
        y += 50
    # Simulate mild scan blur
    img = img.filter(ImageFilter.GaussianBlur(radius=0.5))
    img.save(str(path), format="PNG")


def generate_dataset(target_dir: Path = Config.TEST_INVOICES_FOLDER) -> Path:
    target_dir.mkdir(parents=True, exist_ok=True)

    # 1. Normal multi-item invoice (QuickFix Services)
    _make_pdf(
        target_dir / "inv_01_quickfix.pdf",
        [
            "QuickFix Services",
            "Address: 88 Tech Park Road, Bengaluru, Karnataka",
            "GSTIN: 29AAACQ4455K1Z2",
            "TAX INVOICE",
            "Invoice Number: 2024-407-08",
            "Invoice Date: 2022-12-08",
            "Due Date: 2022-12-23",
            "Payment Terms: Net 15",
            "------------------------------------------------------------",
            "Server Maintenance Support       2   200.00   400.00",
            "Cloud Backup Setup               1   140.00   140.00",
            "------------------------------------------------------------",
            "Subtotal: $540.00",
            "Tax Amount: $20.00",
            "Grand Total: $560.00",
        ],
    )

    # 2. Normal GSTIN invoice (GlobalParts Manufacturing)
    _make_pdf(
        target_dir / "inv_02_globalparts.pdf",
        [
            "GlobalParts Manufacturing",
            "Address: Plot 42, Industrial Estate, Pune, Maharashtra",
            "GSTIN: 27AABCG1234F1Z5",
            "TAX INVOICE",
            "Invoice Number: GF-2-2023",
            "Invoice Date: 2023-02-22",
            "Due Date: 2023-03-24",
            "Payment Terms: Net 30",
            "------------------------------------------------------------",
            "Precision Bearing Assembly      10   150.00   1500.00",
            "Hydraulic Valve Kit              2   350.00    700.00",
            "------------------------------------------------------------",
            "Subtotal: $2200.00",
            "Tax Amount: $220.00",
            "Grand Total: $2420.00",
        ],
    )

    # 3. Invoice with missing mandatory field (missing Invoice Number)
    _make_pdf(
        target_dir / "inv_03_missing_field.pdf",
        [
            "Apex Logistics Solutions",
            "Address: 12 Harbor Way, Mumbai",
            "TAX INVOICE",
            "Invoice Date: 2025-01-18",
            "------------------------------------------------------------",
            "Freight Handling Charge          1   800.00   800.00",
            "Subtotal: $800.00",
            "Tax Amount: $80.00",
            "Grand Total: $880.00",
        ],
    )

    # 4. Invoice with incorrect total arithmetic (Subtotal 1000 + Tax 100 != Grand Total 1250)
    _make_pdf(
        target_dir / "inv_04_bad_total.pdf",
        [
            "Vertex Industrial Co",
            "Address: 99 Foundry Lane, Chennai",
            "GSTIN: 33AAACV7788M1Z4",
            "TAX INVOICE",
            "Invoice Number: VTX-901",
            "Invoice Date: 2025-02-10",
            "------------------------------------------------------------",
            "CNC Milling Toolset              5   200.00   1000.00",
            "Subtotal: $1000.00",
            "Tax Amount: $100.00",
            "Grand Total: $1250.00",
        ],
    )

    # 5. Duplicate invoice (same vendor + invoice number as inv_01_quickfix)
    _make_pdf(
        target_dir / "inv_05_duplicate_quickfix.pdf",
        [
            "QuickFix Services",
            "Address: 88 Tech Park Road, Bengaluru, Karnataka",
            "GSTIN: 29AAACQ4455K1Z2",
            "TAX INVOICE (REPRINT)",
            "Invoice Number: 2024-407-08",
            "Invoice Date: 2022-12-08",
            "Subtotal: $540.00",
            "Tax Amount: $20.00",
            "Grand Total: $560.00",
        ],
    )

    # 6. Low-quality scanned PNG invoice
    _make_scanned_png(target_dir / "inv_06_scanned_lowq.png")

    # 7. Suspicious financial pattern (High amount $75,000 + 40% tax rate)
    _make_pdf(
        target_dir / "inv_07_suspicious_anomaly.pdf",
        [
            "Nova Consulting Group",
            "Address: 500 Financial Plaza, Delhi",
            "TAX INVOICE",
            "Invoice Number: NCG-777",
            "Invoice Date: 2025-03-05",
            "------------------------------------------------------------",
            "Executive Advisory Retainer      1   53571.43   53571.43",
            "Subtotal: $53571.43",
            "Tax Amount: $21428.57",
            "Grand Total: $75000.00",
        ],
    )

    ground_truth = [
        {
            "file_name": "inv_01_quickfix.pdf",
            "scenario": "normal_multi_item",
            "expect_validation_error": False,
            "is_duplicate": False,
            "ground_truth": {
                "vendor_name": "QuickFix Services",
                "invoice_number": "2024-407-08",
                "invoice_date": "2022-12-08",
                "tax_amount": 20.0,
                "grand_total": 560.0,
            },
        },
        {
            "file_name": "inv_02_globalparts.pdf",
            "scenario": "normal_gstin",
            "expect_validation_error": False,
            "is_duplicate": False,
            "ground_truth": {
                "vendor_name": "GlobalParts Manufacturing",
                "invoice_number": "GF-2-2023",
                "invoice_date": "2023-02-22",
                "tax_amount": 220.0,
                "grand_total": 2420.0,
            },
        },
        {
            "file_name": "inv_03_missing_field.pdf",
            "scenario": "missing_invoice_number",
            "expect_validation_error": True,
            "is_duplicate": False,
            "ground_truth": {
                "vendor_name": "Apex Logistics Solutions",
                "invoice_number": None,
                "invoice_date": "2025-01-18",
                "tax_amount": 80.0,
                "grand_total": 880.0,
            },
        },
        {
            "file_name": "inv_04_bad_total.pdf",
            "scenario": "incorrect_total_math",
            "expect_validation_error": True,
            "is_duplicate": False,
            "ground_truth": {
                "vendor_name": "Vertex Industrial Co",
                "invoice_number": "VTX-901",
                "invoice_date": "2025-02-10",
                "tax_amount": 100.0,
                "grand_total": 1250.0,
            },
        },
        {
            "file_name": "inv_05_duplicate_quickfix.pdf",
            "scenario": "duplicate_invoice",
            "expect_validation_error": False,
            "is_duplicate": True,
            "ground_truth": {
                "vendor_name": "QuickFix Services",
                "invoice_number": "2024-407-08",
                "invoice_date": "2022-12-08",
                "tax_amount": 20.0,
                "grand_total": 560.0,
            },
        },
        {
            "file_name": "inv_06_scanned_lowq.png",
            "scenario": "low_quality_scanned_png",
            "expect_validation_error": False,
            "is_duplicate": False,
            "ground_truth": {
                "vendor_name": "Tech Supply Incorporated",
                "invoice_number": "INV-2024-1847",
                "invoice_date": "2024-05-14",
                "tax_amount": 30.0,
                "grand_total": 330.0,
            },
        },
        {
            "file_name": "inv_07_suspicious_anomaly.pdf",
            "scenario": "suspicious_high_amount_tax",
            "expect_validation_error": False,
            "is_duplicate": False,
            "ground_truth": {
                "vendor_name": "Nova Consulting Group",
                "invoice_number": "NCG-777",
                "invoice_date": "2025-03-05",
                "tax_amount": 21428.57,
                "grand_total": 75000.0,
            },
        },
    ]

    gt_path = target_dir / "ground_truth.json"
    with open(gt_path, "w", encoding="utf-8") as f:
        json.dump(ground_truth, f, indent=2)

    return gt_path


if __name__ == "__main__":
    p = generate_dataset()
    print(f"Generated test invoices and ground truth at {p}")
