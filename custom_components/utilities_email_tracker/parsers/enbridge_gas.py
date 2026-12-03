"""Parser for Enbridge Gas billing emails."""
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

IDENTIFIERS = (
    "enbridge gas",
    "enbridge inc",
    "enbridgegas.com",
)

ACCOUNT_RE = re.compile(r"Account:\s*([0-9][0-9*\- ]*)", re.IGNORECASE)
# The eBill notice prints the amount in a bare heading with no label of its
# own; the only unambiguous anchor is the "Payment due" line right below it.
AMOUNT_DUE_RE = re.compile(
    r"\$\s*([0-9,]+(?:\.[0-9]{2})?)\s*Payment\s+due",
    re.IGNORECASE,
)
DUE_DATE_RE = re.compile(r"Payment\s+due:?\s*([A-Za-z0-9.,\-/ ]+)", re.IGNORECASE)
MONTH_NAME_PATTERN = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|"
    r"May|Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
    r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)"
)
# Enbridge prints ISO dates ("2026-09-18"), so that alternative must come
# first or "26-09-18" would be picked up as a DD-MM-YY date.
DATE_FINDER_RE = re.compile(
    rf"(\d{{4}}-\d{{1,2}}-\d{{1,2}}"
    rf"|{MONTH_NAME_PATTERN}\.?\s+\d{{1,2}},?\s+\d{{4}}"
    rf"|\d{{1,2}}[/-]\d{{1,2}}[/-]\d{{2,4}})",
    re.IGNORECASE,
)
STYLE_BLOCK_RE = re.compile(
    r"<(style|script)[^>]*>.*?</\1\s*>", re.IGNORECASE | re.DOTALL
)
HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
# Zero-width / invisible padding used to stretch the preheader text.
INVISIBLE_RE = re.compile(r"[\u034f\u200b-\u200f\u2060\ufeff]")


def parse_enbridge_gas(email: dict[str, Any]) -> dict[str, Any] | None:
    """Extract Enbridge Gas billing details from an email."""
    subject = (email.get(EMAIL_ATTR_SUBJECT) or "").strip()
    body = email.get(EMAIL_ATTR_BODY) or ""

    normalized = _normalize(body)
    combined = f"{subject} {normalized}".lower()

    if not any(identifier in combined for identifier in IDENTIFIERS):
        return None

    account_number = _normalize_account(_search_group(ACCOUNT_RE, normalized))
    amount_display, amount_value = _parse_amount(
        _search_group(AMOUNT_DUE_RE, normalized)
    )
    due_display = _extract_first_date(_search_group(DUE_DATE_RE, normalized))
    due_iso = _parse_date_iso(due_display)

    if not any((account_number, amount_display, due_display)):
        return None

    status = _derive_status(due_iso)

    bill = {
        "id": email.get("message_id") or email.get("uid"),
        "provider": "Enbridge Gas",
        "subject": subject,
        "received": email.get(EMAIL_ATTR_DATE),
        "amount_due": amount_display,
        "amount_due_value": amount_value,
        "due_date": due_display,
        "due_date_iso": due_iso,
        "status": status,
        "snippet": normalized[:DEFAULT_SNIPPET_LENGTH],
        "from_address": email.get(EMAIL_ATTR_ADDRESS),
        ATTR_ACCOUNT_NUMBER: account_number,
        ATTR_BILLING_DATE: None,
        ATTR_BILLING_DATE_ISO: None,
    }

    from_display = email.get(EMAIL_ATTR_FROM)
    if from_display:
        bill[EMAIL_ATTR_FROM] = from_display

    return bill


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

    # Drop CSS/JS bodies and conditional comments before stripping tags, or the
    # snippet fills up with the stylesheet instead of the bill text.
    text = HTML_COMMENT_RE.sub(" ", text)
    text = STYLE_BLOCK_RE.sub(" ", text)

    text = unescape(text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = INVISIBLE_RE.sub("", text)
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


def _parse_amount(value: str | None) -> tuple[str | None, float | None]:
    if not value:
        return None, None

    normalized = value.replace(",", "")
    try:
        amount = float(normalized)
    except ValueError:
        amount = None

    display = value
    if not display.startswith("$"):
        display = f"${display}"
    return display, amount


def _extract_first_date(value: str | None) -> str | None:
    if not value:
        return None

    date_match = DATE_FINDER_RE.search(value)
    if date_match:
        return date_match.group(1).strip()

    cleaned = value.strip()
    return cleaned or None


def _parse_date_iso(value: str | None) -> str | None:
    if not value:
        return None

    cleaned = (
        value.replace("\n", " ")
        .replace("\r", " ")
        .replace("\xa0", " ")
        .replace(".", "")
    )
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    for fmt in (
        "%Y-%m-%d",
        "%B %d, %Y",
        "%b %d, %Y",
        "%B %d %Y",
        "%b %d %Y",
        "%m/%d/%Y",
        "%m/%d/%y",
        "%m-%d-%Y",
        "%m-%d-%y",
    ):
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


def _normalize_account(value: str | None) -> str | None:
    if not value:
        return None

    cleaned = re.sub(r"[^0-9*]", "", value)
    return cleaned or None
