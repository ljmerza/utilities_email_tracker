"""Parser for EWA Bahrain (Electricity and Water Authority) PDF bills.

EWA bills arrive as PDF attachments; the coordinator appends the extracted
PDF text to the email body, so this parser only sees plain text. Amounts are
in Bahraini Dinar with three decimal places ("17.090 BD") and dates are
DD/MM/YYYY.
"""
from __future__ import annotations

from datetime import datetime
from html import unescape
import quopri
import re
from typing import Any

from ..const import (
    ATTR_ACCOUNT_NUMBER,
    ATTR_BILLING_DATE,
    ATTR_BILLING_DATE_ISO,
    DEFAULT_SNIPPET_LENGTH,
    EMAIL_ATTR_BODY,
    EMAIL_ATTR_DATE,
    EMAIL_ATTR_FROM,
    EMAIL_ATTR_ADDRESS,
    EMAIL_ATTR_SUBJECT,
)

IDENTIFIERS = ("ewa vat no", "ewa.bahrain")

ACCOUNT_RE = re.compile(r"Account\s+Number:\s*([0-9]+)", re.IGNORECASE)
ISSUE_DATE_RE = re.compile(r"Issue\s+Date:\s*(\d{1,2}/\d{1,2}/\d{4})", re.IGNORECASE)
AMOUNT_DUE_RE = re.compile(
    r"Amount\s+Due\s*(?:\([^)]*\)\s*)?([0-9,]+\.\d{1,3})\s*BD", re.IGNORECASE
)
DUE_DATE_RE = re.compile(r"Due\s+Date\s*:?\s*(\d{1,2}/\d{1,2}/\d{4})", re.IGNORECASE)
# The summary table cells can be jumbled by PDF text extraction, so the
# per-service amounts anchor on the detail section ("... BD Service supply").
ELECTRICITY_RE = re.compile(
    r"Electricity\s+([0-9,]+\.\d{1,3})\s*BD\s+Service\s+supply", re.IGNORECASE
)
WATER_RE = re.compile(
    r"Water\s+([0-9,]+\.\d{1,3})\s*BD\s+Service\s+supply", re.IGNORECASE
)


def parse_ewa_bahrain(email: dict[str, Any]) -> list[dict[str, Any]] | dict[str, Any] | None:
    """Extract EWA Bahrain billing details from an email.

    EWA bills cover two utilities on one invoice, so this returns one
    standardized bill per service (electricity, water) with a shared account
    number, due date, and status. If the per-service amounts can't be found,
    it falls back to a single bill for the invoice total.
    """
    subject = (email.get(EMAIL_ATTR_SUBJECT) or "").strip()
    body = email.get(EMAIL_ATTR_BODY) or ""

    normalized = _normalize(body)
    combined = f"{subject} {normalized}".lower()

    if not any(identifier in combined for identifier in IDENTIFIERS):
        return None

    account_number = _search_group(ACCOUNT_RE, normalized)
    amount_display, amount_value = _parse_amount_bd(_search_group(AMOUNT_DUE_RE, normalized))
    billing_display = _search_group(ISSUE_DATE_RE, normalized)
    billing_iso = _parse_date_iso_dmy(billing_display)
    due_display = _search_group(DUE_DATE_RE, normalized)
    due_iso = _parse_date_iso_dmy(due_display)

    if not any((account_number, amount_display, due_display, billing_display)):
        return None

    base_id = email.get("message_id") or email.get("uid")

    common = {
        "subject": subject,
        "received": email.get(EMAIL_ATTR_DATE),
        "due_date": due_display,
        "due_date_iso": due_iso,
        "status": _derive_status(due_iso),
        "snippet": normalized[:DEFAULT_SNIPPET_LENGTH],
        "from_address": email.get(EMAIL_ATTR_ADDRESS),
        ATTR_ACCOUNT_NUMBER: account_number,
        ATTR_BILLING_DATE: billing_display,
        ATTR_BILLING_DATE_ISO: billing_iso,
    }
    from_display = email.get(EMAIL_ATTR_FROM)
    if from_display:
        common[EMAIL_ATTR_FROM] = from_display

    bills: list[dict[str, Any]] = []
    for service, service_re in (("Electricity", ELECTRICITY_RE), ("Water", WATER_RE)):
        service_display, service_value = _parse_amount_bd(_search_group(service_re, normalized))
        if service_display is None:
            continue
        bills.append(
            {
                "id": f"{base_id}-{service.lower()}" if base_id else None,
                "provider": f"EWA Bahrain {service}",
                "amount_due": service_display,
                "amount_due_value": service_value,
                **common,
            }
        )

    if bills:
        return bills

    return {
        "id": base_id,
        "provider": "EWA Bahrain",
        "amount_due": amount_display,
        "amount_due_value": amount_value,
        **common,
    }


def _normalize(value: str) -> str:
    """Clean the HTML body down to a searchable text block."""
    if not value:
        return ""

    text = value
    try:
        decoded = quopri.decodestring(text)
        if isinstance(decoded, bytes):
            text = decoded.decode("utf-8", "ignore")
        else:
            text = decoded
    except Exception:
        if not isinstance(text, str):
            text = text.decode("utf-8", "ignore")

    text = unescape(text)
    text = re.sub(r"</?(tr|p|div|li|table|tbody|thead|section|article)[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"</?(td|th)[^>]*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\xa0", " ")
    text = text.replace("\r", " ")
    text = text.replace("\n", " ")
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _search_group(pattern: re.Pattern[str], text: str) -> str | None:
    match = pattern.search(text)
    if match:
        value = match.group(1).strip()
        return value or None
    return None


def _parse_amount_bd(value: str | None) -> tuple[str | None, float | None]:
    if not value:
        return None, None

    normalized = value.replace(",", "")
    try:
        amount = float(normalized)
    except ValueError:
        amount = None

    return f"{value} BD", amount


def _parse_date_iso_dmy(value: str | None) -> str | None:
    """Parse EWA's DD/MM/YYYY dates to ISO format."""
    if not value:
        return None

    cleaned = re.sub(r"\s+", " ", value).strip()

    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%d-%m-%Y"):
        try:
            return datetime.strptime(cleaned, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _derive_status(due_iso: str | None) -> str:
    if not due_iso:
        return "due"

    try:
        due_date = datetime.fromisoformat(due_iso).date()
    except ValueError:
        return "due"

    today = datetime.utcnow().date()
    if due_date < today:
        return "overdue"
    return "due"
