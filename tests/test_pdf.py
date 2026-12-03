"""Unit tests for PDF attachment text extraction."""
from email.message import EmailMessage

import mailparser

from custom_components.utilities_email_tracker import pdf
from custom_components.utilities_email_tracker.pdf import extract_pdf_texts

from tests.pdf_fixtures import make_attachment, make_encrypted_pdf_bytes, make_pdf_bytes

BILL_TEXT = "Amount Due: $123.45"


def test_extracts_text_from_pdf_attachment():
    attachment = make_attachment(make_pdf_bytes(BILL_TEXT))
    assert BILL_TEXT in extract_pdf_texts([attachment])


def test_skips_encrypted_pdf():
    attachment = make_attachment(make_encrypted_pdf_bytes(BILL_TEXT))
    assert extract_pdf_texts([attachment]) == ""


def test_skips_corrupt_pdf():
    attachment = make_attachment(b"%PDF-1.4 garbage")
    assert extract_pdf_texts([attachment]) == ""


def test_skips_non_pdf_attachment():
    attachment = make_attachment(b"\x89PNG...", filename="logo.png", content_type="image/png")
    assert extract_pdf_texts([attachment]) == ""


def test_accepts_pdf_by_filename_for_octet_stream():
    attachment = make_attachment(
        make_pdf_bytes(BILL_TEXT),
        filename="Bill.PDF",
        content_type="application/octet-stream",
    )
    assert BILL_TEXT in extract_pdf_texts([attachment])


def test_size_cap_skips_large_pdf(monkeypatch):
    monkeypatch.setattr(pdf, "MAX_PDF_BYTES", 10)
    attachment = make_attachment(make_pdf_bytes(BILL_TEXT))
    assert extract_pdf_texts([attachment]) == ""


def test_extracted_chars_cap(monkeypatch):
    monkeypatch.setattr(pdf, "MAX_EXTRACTED_CHARS", 5)
    attachment = make_attachment(make_pdf_bytes(BILL_TEXT))
    result = extract_pdf_texts([attachment])
    assert result
    assert len(result) <= 5


def test_attachment_count_cap(monkeypatch):
    monkeypatch.setattr(pdf, "MAX_PDF_ATTACHMENTS", 1)
    attachments = [
        make_attachment(make_pdf_bytes("first document")),
        make_attachment(make_pdf_bytes("second document")),
    ]
    result = extract_pdf_texts(attachments)
    assert "first document" in result
    assert "second document" not in result


def test_bytes_payload_used_directly():
    attachment = make_attachment(make_pdf_bytes(BILL_TEXT))
    attachment["payload"] = make_pdf_bytes(BILL_TEXT)
    assert BILL_TEXT in extract_pdf_texts([attachment])


def test_none_and_empty_attachments():
    assert extract_pdf_texts(None) == ""
    assert extract_pdf_texts([]) == ""


def test_mailparser_roundtrip():
    """Prove the decode logic against the real pinned mail-parser."""
    msg = EmailMessage()
    msg["From"] = "billing@example.com"
    msg["To"] = "user@example.com"
    msg["Subject"] = "Your bill"
    msg.set_content("See attached bill.")
    msg.add_attachment(
        make_pdf_bytes(BILL_TEXT),
        maintype="application",
        subtype="pdf",
        filename="bill.pdf",
    )

    mail = mailparser.parse_from_bytes(msg.as_bytes())
    assert mail.attachments
    assert BILL_TEXT in extract_pdf_texts(mail.attachments)


def test_quoted_printable_payload():
    import quopri

    attachment = make_attachment(make_pdf_bytes(BILL_TEXT))
    attachment["content_transfer_encoding"] = "quoted-printable"
    attachment["payload"] = quopri.encodestring(make_pdf_bytes(BILL_TEXT)).decode("ascii")
    assert BILL_TEXT in extract_pdf_texts([attachment])


def test_unencoded_payload_and_missing_payload():
    attachment = make_attachment(make_pdf_bytes(BILL_TEXT))
    attachment["content_transfer_encoding"] = "8bit"
    attachment["binary"] = False
    attachment["payload"] = make_pdf_bytes(BILL_TEXT).decode("latin-1")
    assert BILL_TEXT in extract_pdf_texts([attachment])

    attachment["payload"] = None
    assert extract_pdf_texts([attachment]) == ""


def test_unsupported_encryption_is_skipped(monkeypatch):
    def refuse(self, password):
        raise NotImplementedError("unsupported algorithm")

    monkeypatch.setattr(pdf.PdfReader, "decrypt", refuse)
    attachment = make_attachment(make_encrypted_pdf_bytes(BILL_TEXT))
    assert extract_pdf_texts([attachment]) == ""
