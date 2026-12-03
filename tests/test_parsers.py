"""Tests for the Duke, PSNC, Raleigh Water and Truist parsers.

All account numbers, names and addresses below are made up.
"""
from __future__ import annotations

import importlib
from typing import Any

import pytest

from custom_components.utilities_email_tracker import parsers
from custom_components.utilities_email_tracker.parsers import extract_bills
from custom_components.utilities_email_tracker.parsers.duke_energy import (
    parse_duke_energy,
)
from custom_components.utilities_email_tracker.parsers.ewa_bahrain import (
    parse_ewa_bahrain,
)
from custom_components.utilities_email_tracker.parsers.psnc_energy import (
    parse_psnc_energy,
)
from custom_components.utilities_email_tracker.parsers.raleigh_water import (
    parse_raleigh_water,
)
from custom_components.utilities_email_tracker.parsers.truist_mortgage import (
    parse_truist_mortgage,
)

SCHEMA_KEYS = {
    "id",
    "provider",
    "subject",
    "received",
    "amount_due",
    "amount_due_value",
    "due_date",
    "due_date_iso",
    "status",
    "snippet",
    "from_address",
    "account_number",
    "billing_date",
    "billing_date_iso",
}


def make_email(body: str, subject: str = "Your bill", **extra: Any) -> dict[str, Any]:
    email: dict[str, Any] = {
        "uid": 7,
        "message_id": "<msg@example.com>",
        "from": None,
        "from_address": "billing@example.com",
        "subject": subject,
        "body": body,
        "date": "2026-11-03T15:00:00",
    }
    email.update(extra)
    return email


# Duke Energy


def test_duke_html_bill() -> None:
    body = (
        "<html><body><p>Duke Energy</p><table><tr><td>Account Number: 9100-2200</td></tr>"
        "<tr><td>Billing Date: Oct 20, 2199</td></tr>"
        "<tr><td>Amount Due: $1,234.56</td></tr>"
        "<tr><td>Due Date: 11/15/2199</td></tr></table><br/></body></html>"
    )
    bill = parse_duke_energy(make_email(body, **{"from": "Duke Energy"}))
    assert bill is not None
    assert SCHEMA_KEYS <= bill.keys()
    assert bill["amount_due"] == "$1,234.56"
    assert bill["amount_due_value"] == 1234.56
    assert bill["account_number"] == "9100-2200"
    assert bill["billing_date"] == "Oct 20, 2199"
    assert bill["billing_date_iso"] == "2199-10-20"
    assert bill["due_date_iso"] == "2199-11-15"
    assert bill["status"] == "due"
    assert bill["from"] == "Duke Energy"


def test_duke_overdue_and_unparseable_dates() -> None:
    overdue = parse_duke_energy(
        make_email("Duke Energy Amount Due: 50.00 Due Date: January 2, 2020")
    )
    assert overdue is not None
    assert overdue["status"] == "overdue"
    assert overdue["amount_due"] == "$50.00"
    assert "from" not in overdue

    odd_date = parse_duke_energy(make_email("Duke Energy Due Date: whenever"))
    assert odd_date is not None
    assert odd_date["due_date"] == "whenever"
    assert odd_date["due_date_iso"] is None
    assert odd_date["status"] == "due"


def test_duke_ignores_other_mail() -> None:
    assert parse_duke_energy(make_email("Your package shipped")) is None
    assert parse_duke_energy(make_email("", subject="Duke Energy newsletter")) is None
    assert parse_duke_energy(make_email("Duke Energy outage map: café")) is None


# PSNC Energy


PSNC_BODY = (
    "<div>PSNC Energy</div>"
    "<p>Account Ending In: ****1234</p>"
    "<p>Amount to Be Drafted: $87.10</p>"
    "<p>Date of Bank Draft: December 1, 2199</p>"
    "<p>Service Address: 1 Example St</p>"
)


def test_psnc_bank_draft_bill() -> None:
    bill = parse_psnc_energy(make_email(PSNC_BODY, **{"from": "PSNC Energy"}))
    assert bill is not None
    assert SCHEMA_KEYS <= bill.keys()
    assert bill["provider"] == "PSNC Energy"
    assert bill["account_number"] == "****1234"
    assert bill["amount_due_value"] == 87.10
    assert bill["due_date"] == "December 1, 2199"
    assert bill["due_date_iso"] == "2199-12-01"
    assert bill["status"] == "due"
    assert bill["billing_date"] is None
    assert bill["from"] == "PSNC Energy"


def test_psnc_quoted_printable_and_overdue() -> None:
    body = (
        "Dominion Energy=0AAccount Ending In: 98 76=0A"
        "Amount to Be Drafted: 1,002.00=0ADate of Bank Draft: 01/05/2020"
    )
    bill = parse_psnc_energy(make_email(body))
    assert bill is not None
    assert bill["account_number"] == "98"
    assert bill["amount_due"] == "$1,002.00"
    assert bill["due_date_iso"] == "2020-01-05"
    assert bill["status"] == "overdue"
    assert "from" not in bill


def test_psnc_odd_values() -> None:
    bill = parse_psnc_energy(
        make_email("Dominion Energy\nAccount Ending In: abc\nDate of Bank Draft: soon")
    )
    assert bill is not None
    assert bill["account_number"] is None
    assert bill["due_date"] == "soon"
    assert bill["due_date_iso"] is None
    assert bill["status"] == "due"


def test_psnc_ignores_other_mail() -> None:
    assert parse_psnc_energy(make_email("")) is None
    assert parse_psnc_energy(make_email("Just a note")) is None
    assert parse_psnc_energy(make_email("PSNC Energy safety tips – café")) is None


# City of Raleigh Water


RALEIGH_BODY = (
    "---------- Forwarded message ---------<br>"
    "From: noreply@raleighnc.gov<br>"
    "Subject: City of Raleigh - Your Utility Bill is Available<br>"
    "<table><tr><td>Account:</td><td>0001-2345</td></tr>"
    "<tr><td>Amount Due:</td><td>**$55.10**</td></tr>"
    "<tr><td>Due Date:</td><td>**Dec. 15, 2199</td></tr>"
    "<tr><td>Service Address:</td><td>1 Example St</td></tr>"
    "<tr><td>Customer Name:</td><td>Jane Doe</td></tr></table>"
)


def test_raleigh_forwarded_bill() -> None:
    bill = parse_raleigh_water(make_email(RALEIGH_BODY, subject="Fwd: bill"))
    assert bill is not None
    assert SCHEMA_KEYS - {"from_address"} <= bill.keys()
    assert bill["provider"] == "City of Raleigh Water"
    assert bill["account_number"] == "0001-2345"
    assert bill["amount_due_value"] == 55.10
    assert bill["due_date"] == "Dec. 15, 2199"
    assert bill["due_date_iso"] == "2199-12-15"
    assert bill["status"] == "due"
    assert bill["from"] == "Raleigh Water"
    assert bill["from_address"] == "noreply@raleighnc.gov"
    assert bill["customer_name"] == "Jane Doe"
    assert bill["service_address"].startswith("1 Example St")


def test_raleigh_direct_bill_overdue() -> None:
    body = (
        "City of Raleigh - Your utility bill is available. "
        "Account: 42 Amount Due: 12.00 Due Date: 1/2/20"
    )
    bill = parse_raleigh_water(make_email(body, **{"from": "City of Raleigh"}))
    assert bill is not None
    assert bill["from"] == "City of Raleigh"
    assert bill["from_address"] == "billing@example.com"
    assert bill["due_date_iso"] == "2020-01-02"
    assert bill["status"] == "overdue"


def test_raleigh_odd_values() -> None:
    body = "City of Raleigh - Your utility bill is available. Due Date: later"
    bill = parse_raleigh_water(make_email(body, from_address=None))
    assert bill is not None
    assert bill["due_date"] == "later"
    assert bill["due_date_iso"] is None
    assert bill["status"] == "due"
    assert "from" not in bill
    assert "from_address" not in bill


def test_raleigh_ignores_other_mail() -> None:
    assert parse_raleigh_water(make_email("")) is None
    assert parse_raleigh_water(make_email("Raleigh newsletter")) is None
    trigger_only = "City of Raleigh - Your utility bill is available – café"
    assert parse_raleigh_water(make_email(trigger_only)) is None


# Truist Mortgage


def test_truist_payment_received() -> None:
    body = (
        "<p>Truist Mortgage</p><p>We received your payment of $2,100.00 on "
        "11/01/2026. Your next payment will be due on December 1, 2026</p>"
        "<p>Loan number: 99887766</p>"
    )
    bill = parse_truist_mortgage(make_email(body, **{"from": "Truist"}))
    assert bill is not None
    assert SCHEMA_KEYS <= bill.keys()
    assert bill["provider"] == "Truist Mortgage"
    assert bill["amount_due_value"] == 2100.00
    assert bill["billing_date"] == "11/01/2026"
    assert bill["payment_date_iso"] == "2026-11-01"
    assert bill["due_date_iso"] == "2026-12-01"
    assert bill["account_number"] == "99887766"
    assert bill["status"] == "paid"
    assert bill["from"] == "Truist"


def test_truist_reminder_without_payment() -> None:
    upcoming = parse_truist_mortgage(
        make_email(
            "Truist mortgage reminder: Total paid $0.00 "
            "Your next payment will be due on 12/01/2199"
        )
    )
    assert upcoming is not None
    assert upcoming["amount_due"] == "$0.00"
    assert upcoming["due_date_iso"] == "2199-12-01"
    assert upcoming["status"] == "due"
    assert "payment_date" not in upcoming
    assert "from" not in upcoming

    overdue = parse_truist_mortgage(
        make_email("Truist mortgage: next payment due on 01/01/2020")
    )
    assert overdue is not None
    assert overdue["status"] == "overdue"

    unknown = parse_truist_mortgage(
        make_email("Truist mortgage: next payment due on someday")
    )
    assert unknown is not None
    assert unknown["due_date"] == "someday"
    assert unknown["status"] == "due"


def test_truist_payment_amount_without_date() -> None:
    bill = parse_truist_mortgage(
        make_email("Truist Mortgage scheduled a payment of $10.00")
    )
    assert bill is not None
    assert bill["amount_due_value"] == 10.00
    assert bill["status"] == "due"


def test_truist_ignores_other_mail() -> None:
    assert parse_truist_mortgage(make_email("")) is None
    assert parse_truist_mortgage(make_email("Truist credit card statement")) is None
    assert parse_truist_mortgage(make_email("Truist mortgage news – café")) is None


# extract_bills


def test_extract_bills_handles_bad_parsers(monkeypatch: Any) -> None:
    def broken(email: dict[str, Any]) -> Any:
        raise ValueError("bug")

    def wrong_type(email: dict[str, Any]) -> Any:
        return "not a bill"

    def many(email: dict[str, Any]) -> Any:
        return [{"id": "a"}, {"id": "b"}]

    monkeypatch.setattr(
        parsers,
        "PARSERS",
        [("broken", broken), ("wrong_type", wrong_type), ("many", many)],
    )
    assert extract_bills([make_email("x")]) == [{"id": "a"}, {"id": "b"}]


# EWA Bahrain edge cases (main cases live in test_ewa_bahrain.py)


def test_ewa_overdue_html_bill() -> None:
    body = (
        "<p>Account Number: 1234567890</p><p>Amount Due 5.000 BD</p>"
        "<p>Due Date 01/02/2020</p><p>EWA VAT NO.: 1</p>"
    )
    bill = parse_ewa_bahrain(make_email(body))
    assert isinstance(bill, dict)
    assert bill["due_date_iso"] == "2020-02-01"
    assert bill["status"] == "overdue"


def test_ewa_impossible_date_and_empty_mail() -> None:
    bill = parse_ewa_bahrain(
        make_email("ewa.bahrain Account Number: 1 Due Date 31/02/2199")
    )
    assert isinstance(bill, dict)
    assert bill["due_date"] == "31/02/2199"
    assert bill["due_date_iso"] is None
    assert bill["status"] == "due"

    assert parse_ewa_bahrain(make_email("", subject="ewa.bahrain")) is None


# Helpers every parser carries its own copy of


PARSER_MODULES = [
    "duke_energy",
    "enbridge_gas",
    "ewa_bahrain",
    "psnc_energy",
    "raleigh_water",
    "truist_mortgage",
]


def _parser_module(name: str) -> Any:
    return importlib.import_module(
        f"custom_components.utilities_email_tracker.parsers.{name}"
    )


@pytest.mark.parametrize("name", PARSER_MODULES)
def test_normalize_handles_odd_quopri_results(
    name: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    module = _parser_module(name)

    monkeypatch.setattr(module.quopri, "decodestring", lambda value: "<p>text</p>")
    assert module._normalize("ignored") == "text"

    def broken(value: Any) -> bytes:
        raise ValueError("not quoted-printable")

    monkeypatch.setattr(module.quopri, "decodestring", broken)
    assert module._normalize(b"<p>raw bytes</p>") == "raw bytes"


@pytest.mark.parametrize("name", PARSER_MODULES)
def test_amount_without_digits(name: str) -> None:
    module = _parser_module(name)
    parse_amount = getattr(module, "_parse_amount", None) or module._parse_amount_bd
    display, value = parse_amount(",")
    assert display is not None
    assert value is None


@pytest.mark.parametrize("name", PARSER_MODULES)
def test_status_with_bad_iso_date(name: str) -> None:
    module = _parser_module(name)
    args = ("not-a-date", None) if name == "truist_mortgage" else ("not-a-date",)
    assert module._derive_status(*args) == "due"
