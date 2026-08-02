"""Tests for the EWA Bahrain parser.

EWA_PDF_TEXT mirrors the structure pypdf extracts from a real EWA bill,
including the jumbled summary-table cells ("10.140 BDElectricity"), with all
personal values redacted.
"""
from custom_components.utilities_email_tracker.parsers import extract_bills
from custom_components.utilities_email_tracker.parsers.duke_energy import parse_duke_energy
from custom_components.utilities_email_tracker.parsers.ewa_bahrain import parse_ewa_bahrain

EWA_PDF_TEXT = """
Invoice No.: 123456789012345678
Issue Date: 15/07/2199
Subsidized
Account Number: 1234567890
JOHN DOE
Villa: 1, ROAD 1, EXAMPLE 0000
Your July bill is .17.090 BD
0.000 BD
Thank you for paying your EWA invoices on time!
Previous Balance
Water 2.950 BD
Municipality Fees
10.140 BDElectricity
4.000 BD
Sanitary Fees 0.000 BD
Amount Due
(July bill + Previous Balance) 17.090 BD
Due Date 01/08/2199
Water 2.950 BD
Service supply No. 67.000 (m3)
Meter number: 11H000000000
Consumption: 67.000
Electricity 10.140 BD
Service supply No. 3048 (kWh)
Meter number: KSG000000
Consumption: 3048
VAT Inclusive
EWA VAT NO.: 100002000030000
"""


def _email(body: str) -> dict:
    return {
        "uid": 1,
        "message_id": "<ewa@example.com>",
        "from": "EWA",
        "from_address": "noreply@ewa.bh",
        "subject": "Your EWA bill",
        "body": body,
        "date": "2026-08-01T00:00:00",
    }


def test_returns_one_bill_per_service():
    bills = parse_ewa_bahrain(_email(EWA_PDF_TEXT))

    assert isinstance(bills, list)
    assert [bill["provider"] for bill in bills] == [
        "EWA Bahrain Electricity",
        "EWA Bahrain Water",
    ]

    electricity, water = bills
    assert electricity["amount_due"] == "10.140 BD"
    assert electricity["amount_due_value"] == 10.14
    assert water["amount_due"] == "2.950 BD"
    assert water["amount_due_value"] == 2.95

    # Unique ids so the coordinator's dedupe keeps both
    assert electricity["id"] != water["id"]

    for bill in bills:
        assert bill["account_number"] == "1234567890"
        # DD/MM/YYYY: 01/08 is August 1st, not January 8th
        assert bill["due_date_iso"] == "2199-08-01"
        assert bill["billing_date_iso"] == "2199-07-15"
        assert bill["status"] == "due"
        assert len(bill["snippet"]) <= 240


def test_bill_schema_matches_other_parsers():
    """Every EWA item must have the same shape as other parsers' bills."""
    duke_bill = parse_duke_energy(
        _email("Duke Energy Account Number: 1234-5678 Amount Due: $50.00 Due Date: August 15, 2199")
        | {"subject": "Duke Energy bill"}
    )
    for bill in parse_ewa_bahrain(_email(EWA_PDF_TEXT)):
        assert set(bill.keys()) == set(duke_bill.keys())


def test_service_amounts_ignore_jumbled_summary_cells():
    electricity = parse_ewa_bahrain(_email(EWA_PDF_TEXT))[0]
    # The jumbled summary reads "10.140 BDElectricity 4.000 BD"; the amount
    # must come from the detail section, not the adjacent fee cell.
    assert electricity["amount_due"] == "10.140 BD"


def test_falls_back_to_single_bill_without_service_sections():
    text = (
        "Account Number: 1234567890 "
        "Amount Due (July bill + Previous Balance) 17.090 BD "
        "Due Date 01/08/2199 EWA VAT NO.: 100002000030000"
    )
    bill = parse_ewa_bahrain(_email(text))

    assert isinstance(bill, dict)
    assert bill["provider"] == "EWA Bahrain"
    assert bill["amount_due"] == "17.090 BD"
    assert bill["amount_due_value"] == 17.09


def test_ignores_non_ewa_email():
    assert parse_ewa_bahrain(_email("Duke Energy Amount Due: $50.00")) is None


def test_registered_in_extract_bills():
    bills = extract_bills([_email(EWA_PDF_TEXT)])
    assert [bill["provider"] for bill in bills] == [
        "EWA Bahrain Electricity",
        "EWA Bahrain Water",
    ]
