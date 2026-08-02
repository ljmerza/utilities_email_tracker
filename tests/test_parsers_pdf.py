"""End-to-end: PDF-only email through extraction and an existing parser."""
from custom_components.utilities_email_tracker.parsers import extract_bills
from custom_components.utilities_email_tracker.pdf import extract_pdf_texts

from tests.pdf_fixtures import make_attachment, make_pdf_bytes


def test_duke_bill_extracted_from_pdf_only_email():
    pdf_text = extract_pdf_texts(
        [
            make_attachment(
                make_pdf_bytes(
                    "Duke Energy Account Number: 1234-5678 "
                    "Amount Due: $123.45 Due Date: August 15, 2199"
                )
            )
        ]
    )
    email = {
        "uid": 1,
        "message_id": "<m1@example.com>",
        "from": "Duke Energy",
        "from_address": "billing@duke-energy.com",
        "subject": "Your bill is ready",
        "body": pdf_text,  # coordinator behavior: body was empty, PDF text appended
        "date": "2026-08-01T00:00:00",
    }

    bills = extract_bills([email])

    assert len(bills) == 1
    assert bills[0]["provider"] == "Duke Energy"
    assert bills[0]["amount_due_value"] == 123.45
    assert bills[0]["account_number"] == "1234-5678"
    assert bills[0]["due_date_iso"] == "2199-08-15"
    assert len(bills[0]["snippet"]) <= 240
