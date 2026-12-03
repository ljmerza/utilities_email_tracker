"""Tests for the Enbridge Gas parser.

ENBRIDGE_HTML mirrors the structure of a real "Your Enbridge Gas bill is
ready" eBill notice — stylesheet, MSO conditional comments, zero-width
preheader padding, an unlabelled amount heading above the "Payment due" line,
and an ISO due date — with all personal values redacted.
"""
from custom_components.utilities_email_tracker.parsers import extract_bills
from custom_components.utilities_email_tracker.parsers.duke_energy import parse_duke_energy
from custom_components.utilities_email_tracker.parsers.enbridge_gas import parse_enbridge_gas
from custom_components.utilities_email_tracker.parsers.psnc_energy import parse_psnc_energy

ENBRIDGE_HTML = """<!DOCTYPE html><html lang="en"><head>
<title>Your Enbridge Gas eBill</title>
<style type="text/css">
  table { border-spacing: 0; border-collapse: collapse; }
  .dm-button { background-color: #ffb81c !important; }
  @media screen and (max-width: 599.98px) { .column-wrapper { padding: 0 90px !important; } }
</style></head>
<body>
<div style="display: none;">Your Enbridge Gas bill is scheduled to be paid via Auto Pay.
&zwnj;&nbsp;&#847;&zwnj;&nbsp;&#847;&zwnj;&nbsp;&#847;&zwnj;&nbsp;&#847;</div>
<!--[if mso]><div style="mso-hide: all;">&zwnj;&nbsp;&#847;&zwnj;&nbsp;&#847;</div><![endif]-->
<table><tr><td>
  <p style="font-size: 14px;">This email is intended for JANE DOE</p>
</td></tr><tr><td>
  <p style="font-size: 17px;">Your Enbridge Gas bill is scheduled to be paid via Auto Pay</p>
</td></tr><tr><td>
  <p style="line-height:16pt;">Account: 12345*****</p>
</td></tr><tr><td>
  <h2 style="text-align: center;">$27.89</h2>
  <p style="line-height: 18pt;">Payment due:<br><strong>2199-09-18</strong></p>
</td></tr><tr><td>
  <p>Log in to your account to view your bill details, energy usage and more</p>
</td></tr></table>
<p>&copy; Enbridge Inc. All rights reserved. | Privacy Statement</p>
</body></html>"""

PSNC_TEXT = (
    "Dominion Energy North Carolina "
    "Account Ending In: ****1234 "
    "Service Address: 1 EXAMPLE ST "
    "Amount to Be Drafted: $88.12 "
    "Date of Bank Draft: September 18, 2199"
)


def _email(body: str, **overrides) -> dict:
    email = {
        "uid": 1,
        "message_id": "<enbridge@example.com>",
        "from": "Enbridge Gas",
        "from_address": "eBill.notification@enbridgegas.com",
        "subject": "Your Enbridge Gas bill is ready",
        "body": body,
        "date": "2199-08-26T01:28:54+00:00",
    }
    email.update(overrides)
    return email


def test_parses_ebill_notification():
    bill = parse_enbridge_gas(_email(ENBRIDGE_HTML))

    assert bill is not None
    assert bill["provider"] == "Enbridge Gas"
    assert bill["account_number"] == "12345*****"
    assert bill["amount_due"] == "$27.89"
    assert bill["amount_due_value"] == 27.89
    assert bill["due_date"] == "2199-09-18"
    assert bill["due_date_iso"] == "2199-09-18"
    assert bill["status"] == "due"
    assert bill["billing_date"] is None
    assert bill["billing_date_iso"] is None


def test_amount_is_read_from_the_unlabelled_heading():
    """The amount has no label of its own; only "Payment due" anchors it."""
    bill = parse_enbridge_gas(_email(ENBRIDGE_HTML))
    assert bill["amount_due_value"] == 27.89


def test_iso_due_date_is_not_read_as_day_month_year():
    """"2199-09-18" must not be picked up as the DD-MM-YY date "99-09-18"."""
    bill = parse_enbridge_gas(_email(ENBRIDGE_HTML))
    assert bill["due_date_iso"] == "2199-09-18"


def test_snippet_excludes_stylesheet_and_invisible_padding():
    snippet = parse_enbridge_gas(_email(ENBRIDGE_HTML))["snippet"]

    assert "border-collapse" not in snippet
    assert "mso-hide" not in snippet
    assert "\u200c" not in snippet  # zero-width non-joiner
    assert "\u034f" not in snippet  # combining grapheme joiner
    assert "Account: 12345*****" in snippet
    assert len(snippet) <= 240


def test_handles_quoted_printable_body():
    quoted = ENBRIDGE_HTML.replace("=", "=3D").replace(
        "Account: 12345*****", "Account: 12345***=\n**"
    )
    bill = parse_enbridge_gas(_email(quoted))

    assert bill["account_number"] == "12345*****"
    assert bill["amount_due"] == "$27.89"


def test_overdue_when_due_date_has_passed():
    past = ENBRIDGE_HTML.replace("2199-09-18", "2000-09-18")
    assert parse_enbridge_gas(_email(past))["status"] == "overdue"


def test_bill_schema_matches_other_parsers():
    duke_bill = parse_duke_energy(
        _email(
            "Duke Energy Account Number: 1234-5678 Amount Due: $50.00 Due Date: August 15, 2199",
            subject="Duke Energy bill",
        )
    )
    bill = parse_enbridge_gas(_email(ENBRIDGE_HTML))

    assert set(bill.keys()) == set(duke_bill.keys())


def test_ignores_non_enbridge_email():
    assert parse_enbridge_gas(
        _email("Duke Energy Amount Due: $50.00", subject="Duke Energy bill")
    ) is None


def test_psnc_parser_does_not_also_claim_enbridge_emails():
    """Both parsers matching would emit two bills for one email."""
    assert parse_psnc_energy(_email(ENBRIDGE_HTML)) is None


def test_psnc_parser_still_handles_its_own_layout():
    bill = parse_psnc_energy(_email(PSNC_TEXT, subject="Your bill is ready"))

    assert bill is not None
    assert bill["provider"] == "PSNC Energy"
    assert bill["account_number"] == "****1234"
    assert bill["amount_due"] == "$88.12"
    assert bill["due_date_iso"] == "2199-09-18"


def test_registered_in_extract_bills():
    bills = extract_bills([_email(ENBRIDGE_HTML)])

    assert [bill["provider"] for bill in bills] == ["Enbridge Gas"]


def test_needs_at_least_one_bill_field():
    assert parse_enbridge_gas(_email("", subject="Enbridge Gas newsletter")) is None
    assert parse_enbridge_gas(_email("Enbridge Gas safety tips")) is None


def test_partial_notice():
    account_only = parse_enbridge_gas(_email("Enbridge Gas Account: 1234-56"))
    assert account_only["account_number"] == "123456"
    assert account_only["amount_due"] is None
    assert account_only["due_date"] is None
    assert account_only["status"] == "due"

    odd_date = parse_enbridge_gas(_email("Enbridge Gas Payment due: soon", **{"from": None}))
    assert odd_date["due_date"] == "soon"
    assert odd_date["due_date_iso"] is None
    assert odd_date["status"] == "due"
    assert "from" not in odd_date
