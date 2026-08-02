"""PDF attachment text extraction.

This module must not import homeassistant so it stays importable in the
standalone test environment.
"""
from __future__ import annotations

import base64
import io
import logging
import quopri
from typing import Any

from pypdf import PdfReader

_LOGGER = logging.getLogger(__name__)

MAX_PDF_ATTACHMENTS = 3
MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_PDF_PAGES = 10
MAX_EXTRACTED_CHARS = 20_000


def extract_pdf_texts(attachments: list[dict[str, Any]] | None) -> str:
    """Return concatenated text of PDF attachments. Bounded; never raises."""
    if not attachments:
        return ""

    parts: list[str] = []
    processed = 0
    for attachment in attachments:
        if processed >= MAX_PDF_ATTACHMENTS:
            break
        if not isinstance(attachment, dict) or not _is_pdf(attachment):
            continue
        processed += 1

        filename = attachment.get("filename") or "<unnamed>"
        try:
            data = _decode_payload(attachment)
            if data is None:
                continue
            text = _extract_text(data)
        except Exception as err:  # noqa: BLE001 - per-attachment failures are non-fatal
            _LOGGER.debug("Skipping PDF attachment %s: %s", filename, err)
            continue

        if text:
            parts.append(text)

    return "\n".join(parts)[:MAX_EXTRACTED_CHARS]


def _is_pdf(attachment: dict[str, Any]) -> bool:
    content_type = (attachment.get("mail_content_type") or "").lower()
    filename = (attachment.get("filename") or "").lower()
    return content_type == "application/pdf" or filename.endswith(".pdf")


def _decode_payload(attachment: dict[str, Any]) -> bytes | None:
    """Decode a mail-parser attachment payload to raw bytes.

    mail-parser sets binary=True for base64 payloads, but also for
    quoted-printable application/* payloads (still qp text, not base64),
    so the branch must key off the content transfer encoding.
    """
    payload = attachment.get("payload")
    if payload is None:
        return None

    encoding = (attachment.get("content_transfer_encoding") or "").lower()
    if isinstance(payload, bytes):
        data = payload
    elif encoding == "base64" or (attachment.get("binary") and encoding != "quoted-printable"):
        data = base64.b64decode(payload)
    elif encoding == "quoted-printable":
        data = quopri.decodestring(payload.encode("ascii", "ignore"))
    else:
        data = payload.encode("latin-1", "ignore")

    if len(data) > MAX_PDF_BYTES:
        _LOGGER.debug(
            "Skipping PDF attachment %s: %s bytes exceeds limit",
            attachment.get("filename"),
            len(data),
        )
        return None
    return data


def _extract_text(data: bytes) -> str:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                return ""
        except Exception:  # noqa: BLE001 - unsupported encryption
            return ""

    parts: list[str] = []
    total = 0
    for page in reader.pages[:MAX_PDF_PAGES]:
        text = page.extract_text() or ""
        parts.append(text)
        total += len(text)
        if total >= MAX_EXTRACTED_CHARS:
            break
    return "\n".join(parts).strip()
