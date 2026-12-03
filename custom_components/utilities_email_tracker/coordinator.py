"""Data update coordinator for Utilities Email Tracker."""
from __future__ import annotations

import asyncio
import base64
from collections.abc import Mapping
from datetime import date, datetime, timedelta, timezone
import logging
import re
from typing import Any

from aioimaplib import (
    IMAP4,
    IMAP4_SSL,
    NONAUTH,
    SELECTED,
    AioImapException,
    Response,
    quoted,
)
from mailparser import parse_from_bytes

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util.ssl import client_context

from email.utils import parseaddr

from .const import (
    ATTR_BILLS,
    ATTR_COUNT,
    ATTR_LAST_UPDATE,
    ATTR_SUMMARY,
    CONF_DAYS_OLD,
    CONF_EMAIL,
    CONF_EMAIL_FOLDER,
    CONF_IMAP_PORT,
    CONF_IMAP_SERVER,
    CONF_MAX_MESSAGES,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USE_SSL,
    DEFAULT_DAYS_OLD,
    DEFAULT_FOLDER,
    DEFAULT_IMAP_PORT,
    DEFAULT_IMAP_SERVER,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_MAX_MESSAGES,
    DEFAULT_USE_SSL,
    DOMAIN,
    EMAIL_ATTR_ADDRESS,
    EMAIL_ATTR_BODY,
    EMAIL_ATTR_DATE,
    EMAIL_ATTR_FROM,
    EMAIL_ATTR_SUBJECT,
    IMAP_TIMEOUT,
)
from .parsers import extract_bills
from .pdf import extract_pdf_texts

_LOGGER = logging.getLogger(__name__)

type UtilitiesEmailTrackerConfigEntry = ConfigEntry[UtilitiesEmailTrackerCoordinator]


# RFC 5530 response codes that mean "try again later", not "wrong password"
# or "no such folder".
_TRANSIENT_CODES = frozenset({"UNAVAILABLE", "SERVERBUG", "INUSE", "LIMIT"})
# A failed LOGIN with one of these can't be fixed with a new password.
# PRIVACYREQUIRED is the server refusing a password without TLS.
_NOT_CREDENTIALS_CODES = _TRANSIENT_CODES | {"PRIVACYREQUIRED"}
# Upper bound on the goodbye, so a slow server can't hold up a form.
_LOGOUT_TIMEOUT = 2
_RESPONSE_CODE_RE = re.compile(r"\[([A-Z][A-Z0-9-]*)")
# "12 FETCH (UID 345 BODY[] {2048}" starts each message in a FETCH response.
_FETCH_START_RE = re.compile(rb"^\d+ FETCH \(")
_FETCH_UID_RE = re.compile(rb"\bUID (\d+)")
_MONTHS = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def folder_issue_id(entry_id: str) -> str:
    """Return the repair issue id for a config entry's missing folder."""
    return f"folder_not_found_{entry_id}"


def is_rejected_login(response: Response) -> bool:
    """Return True when a failed LOGIN means the credentials are wrong.

    Only a NO counts. Servers also answer NO for temporary trouble on their
    side, like Gmail's [UNAVAILABLE], and NO [PRIVACYREQUIRED] when they won't
    take a password without TLS. BAD means the server didn't take the command
    at all, which is what some send when LOGIN is off without TLS. A new
    password fixes none of those, so they shouldn't start reauth.
    A connection that drops during LOGIN never gets here, it times out.
    """
    return (
        response.result == "NO"
        and _response_code(response) not in _NOT_CREDENTIALS_CODES
    )


class LoginRejectedError(Exception):
    """The mail server rejected the username or password."""


class FolderNotFoundError(Exception):
    """The configured mail folder could not be selected."""


class ImapCommandError(Exception):
    """The mail server failed a command for a reason that may clear up."""


async def async_connect(config: Mapping[str, Any], folder: str) -> IMAP4:
    """Connect, log in and select the folder, returning the open client.

    Raises LoginRejectedError, FolderNotFoundError, ImapCommandError, or the
    AioImapException / OSError (timeouts included) aioimaplib raises.
    """
    host = config.get(CONF_IMAP_SERVER, DEFAULT_IMAP_SERVER)
    port = config.get(CONF_IMAP_PORT, DEFAULT_IMAP_PORT)
    use_ssl = config.get(CONF_USE_SSL, DEFAULT_USE_SSL)
    username = str(config[CONF_EMAIL])

    _LOGGER.debug(
        "Connecting to IMAP %s:%s (SSL=%s) for %s", host, port, use_ssl, username
    )
    client: IMAP4
    if use_ssl:
        # HA's prebuilt context, so no certificates get loaded in the event loop.
        client = IMAP4_SSL(
            host, port, timeout=IMAP_TIMEOUT, ssl_context=client_context()
        )
    else:
        client = IMAP4(host, port, timeout=IMAP_TIMEOUT)

    try:
        await _async_wait_hello(client)
        if client.protocol.state == NONAUTH:
            response = await client.login(quoted(username), config[CONF_PASSWORD])
            if response.result != "OK":
                if is_rejected_login(response):
                    raise LoginRejectedError(_response_text(response))
                raise ImapCommandError(f"LOGIN: {_response_text(response)}")

        # EXAMINE opens the folder read-only, so other clients keep their
        # \Recent flags too.
        response = await client.examine(quoted(encode_folder(folder)))
        if response.result != "OK":
            if _response_code(response) in _TRANSIENT_CODES:
                raise ImapCommandError(f"EXAMINE: {_response_text(response)}")
            raise FolderNotFoundError(folder)
        # aioimaplib only moves to SELECTED after select(), and refuses UID
        # commands until it does. EXAMINE leaves the connection in the same
        # state as SELECT on the server's side.
        client.protocol.state = SELECTED
    except BaseException:
        # BaseException so a cancelled setup or unload still closes the socket.
        await async_disconnect(client)
        raise
    return client


async def _async_wait_hello(client: IMAP4) -> None:
    """Wait for the connection to open and the server's greeting, in one timeout.

    aioimaplib 2.0.1 never awaits its own connection task, so a refused
    connection, a failed DNS lookup or a bad TLS handshake waited out the whole
    timeout, came back as a timeout, and asyncio logged "Task exception was
    never retrieved" on top. 2.0.3 awaits it. Awaiting it here first works on
    both, and the real error comes back right away.
    """
    connecting = getattr(client, "_client_task", None)
    async with asyncio.timeout(IMAP_TIMEOUT):
        if isinstance(connecting, asyncio.Future):
            await connecting
        await client.wait_hello_from_server()


async def async_disconnect(client: IMAP4) -> None:
    """Log out and close the connection, ignoring a server that already left.

    LOGOUT is skipped when the connection is already gone, a command never got
    its answer, or the task is being cancelled. aioimaplib would queue it
    behind the stuck command and wait out a second full timeout.
    """
    protocol = client.protocol
    transport = protocol.transport
    task = asyncio.current_task()
    if (
        transport is not None
        and not transport.is_closing()
        and protocol.pending_sync_command is None
        and not protocol.pending_async_commands
        and (task is None or not task.cancelling())
    ):
        try:
            async with asyncio.timeout(_LOGOUT_TIMEOUT):
                await client.logout()
        except (AioImapException, OSError) as err:
            _LOGGER.debug("IMAP logout failed: %r", err)
    if transport is not None:
        transport.close()


async def async_fetch_messages(
    client: IMAP4, days_old: int
) -> list[tuple[int, bytes]]:
    """Return (uid, raw message) for every message in the selected folder since days_old."""
    since = date.today() - timedelta(days=days_old)
    response = await client.uid_search("SINCE", imap_date(since), charset=None)
    if response.result != "OK":
        raise ImapCommandError(f"SEARCH: {_response_text(response)}")

    # The untagged "* SEARCH 1 2 3" lines come before the tagged status line.
    uids = [
        int(token)
        for line in response.lines[:-1]
        for token in bytes(line).split()
        if token.isdigit()
    ]
    _LOGGER.debug("Found %s messages since %s", len(uids), since)
    if not uids:
        return []

    # BODY.PEEK leaves the \Seen flag alone, so nothing gets marked read.
    response = await client.uid("FETCH", ",".join(map(str, uids)), "BODY.PEEK[]")
    if response.result != "OK":
        raise ImapCommandError(f"FETCH: {_response_text(response)}")
    return parse_fetch_response(response.lines)


def parse_fetch_response(lines: list[bytes | bytearray]) -> list[tuple[int, bytes]]:
    """Pull (uid, raw message) pairs out of a UID FETCH ... BODY.PEEK[] response.

    aioimaplib returns each message as a "N FETCH (UID u BODY[] {size}" line,
    the literal as a bytearray, then the closing ")" line. Servers may put UID
    after the body instead, and may send FETCH lines without a body (flag
    updates), which are skipped.
    """
    messages: list[tuple[int, bytes]] = []
    uid: int | None = None
    raw: bytes | None = None

    for line in lines:
        if isinstance(line, bytearray):
            raw = bytes(line)
            continue
        if _FETCH_START_RE.match(line):
            if uid is not None and raw is not None:
                messages.append((uid, raw))
            uid, raw = None, None
        if uid is None and (match := _FETCH_UID_RE.search(line)):
            uid = int(match.group(1))

    if uid is not None and raw is not None:
        messages.append((uid, raw))
    return messages


def encode_folder(name: str) -> str:
    """Encode a folder name in IMAP's modified UTF-7 (RFC 3501, 5.1.3)."""
    encoded: list[str] = []
    pending: list[str] = []

    def flush() -> None:
        if pending:
            utf16 = "".join(pending).encode("utf-16-be")
            chunk = base64.b64encode(utf16).decode("ascii").rstrip("=")
            encoded.append(f"&{chunk.replace('/', ',')}-")
            pending.clear()

    for char in name:
        if 0x20 <= ord(char) <= 0x7E:
            flush()
            encoded.append("&-" if char == "&" else char)
        else:
            pending.append(char)
    flush()
    return "".join(encoded)


def imap_date(value: date) -> str:
    """Format a date for SEARCH SINCE without depending on the locale."""
    return f"{value.day:02d}-{_MONTHS[value.month - 1]}-{value.year}"


def _response_code(response: Response) -> str | None:
    """Return the response code of a tagged response, like "UNAVAILABLE"."""
    match = _RESPONSE_CODE_RE.search(_response_text(response))
    return match.group(1) if match else None


def _response_text(response: Response) -> str:
    """Return the status text of a tagged response, like "[UNAVAILABLE] Try later"."""
    lines = [line for line in response.lines if isinstance(line, bytes)]
    return lines[-1].decode(errors="replace") if lines else ""


class UtilitiesEmailTrackerCoordinator(DataUpdateCoordinator[dict[str, Any]]):
    """Coordinator responsible for polling email inbox for utility bills."""

    config_entry: UtilitiesEmailTrackerConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        config_entry: UtilitiesEmailTrackerConfigEntry,
    ) -> None:
        self.config = config_entry.data
        self.options = config_entry.options
        self.entry_id = config_entry.entry_id

        scan_interval = self.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)

        super().__init__(
            hass,
            _LOGGER,
            config_entry=config_entry,
            name=f"{DOMAIN}_{self.config.get(CONF_EMAIL)}",
            update_interval=timedelta(minutes=scan_interval),
        )

    async def _async_update_data(self) -> dict[str, Any]:
        """Fetch the latest bills from the mailbox."""
        email = str(self.config.get(CONF_EMAIL))
        folder = str(self.options.get(CONF_EMAIL_FOLDER, DEFAULT_FOLDER))
        try:
            messages = await self._async_fetch_messages()
            # Parsing MIME and reading PDFs is CPU work, keep it off the loop.
            emails = await self.hass.async_add_executor_job(parse_messages, messages)
        except LoginRejectedError as err:
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="invalid_auth",
                translation_placeholders={"email": email},
            ) from err
        except FolderNotFoundError as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                folder_issue_id(self.entry_id),
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key="folder_not_found",
                translation_placeholders={"email": email, "folder": folder},
            )
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="folder_not_found",
                translation_placeholders={"folder": folder},
            ) from err
        except (ImapCommandError, AioImapException, OSError) as err:
            _LOGGER.debug("IMAP error for %s: %r", email, err)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
            ) from err
        except Exception as err:
            _LOGGER.exception("Unexpected error polling %s", email)
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="update_failed",
            ) from err

        ir.async_delete_issue(self.hass, DOMAIN, folder_issue_id(self.entry_id))

        bills = extract_bills(emails)
        limited_bills = self._limit_bills(bills)
        summary = self._build_summary(limited_bills)

        return {
            ATTR_BILLS: limited_bills,
            ATTR_SUMMARY: summary,
            ATTR_COUNT: len(limited_bills),
            # Naive UTC, the format this attribute has always had.
            ATTR_LAST_UPDATE: datetime.now(timezone.utc)
            .replace(tzinfo=None)
            .isoformat(),
        }

    async def _async_fetch_messages(self) -> list[tuple[int, bytes]]:
        """Download the raw messages in the lookback window."""
        folder = str(self.options.get(CONF_EMAIL_FOLDER, DEFAULT_FOLDER))
        days_old = int(
            self.options.get(
                CONF_DAYS_OLD, self.config.get(CONF_DAYS_OLD, DEFAULT_DAYS_OLD)
            )
        )
        client = await async_connect(self.config, folder)
        try:
            return await async_fetch_messages(client, days_old)
        finally:
            await async_disconnect(client)

    def _limit_bills(self, bills: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Limit the number of tracked bills to configured maximum."""
        if not bills:
            return []

        # Deduplicate by message id / uid
        seen = set()
        unique_bills: list[dict[str, Any]] = []
        for bill in bills:
            identifier = bill.get("id")
            if identifier and identifier in seen:
                continue
            if identifier:
                seen.add(identifier)
            unique_bills.append(bill)

        unique_bills.sort(
            key=lambda item: item.get("received") or "",
            reverse=True,
        )

        max_messages = self.options.get(CONF_MAX_MESSAGES, DEFAULT_MAX_MESSAGES)
        if len(unique_bills) <= max_messages:
            return unique_bills
        return unique_bills[:max_messages]

    def _build_summary(self, bills: list[dict[str, Any]]) -> dict[str, Any]:
        """Construct summary metrics for exposed attributes."""
        by_provider: dict[str, int] = {}
        total_amount = 0.0
        next_due: str | None = None
        overdue = 0

        for bill in bills:
            provider = bill.get("provider", "Unknown")
            by_provider[provider] = by_provider.get(provider, 0) + 1

            amount_value = bill.get("amount_due_value")
            if isinstance(amount_value, (int, float)):
                total_amount += float(amount_value)

            due_iso = bill.get("due_date_iso")
            if due_iso:
                next_due = _min_iso_date(next_due, due_iso)

            if bill.get("status") == "overdue":
                overdue += 1

        summary: dict[str, Any] = {
            "by_provider": by_provider,
            "total_amount_due": round(total_amount, 2) if total_amount else 0.0,
            "next_due_date": next_due,
            "overdue_count": overdue,
        }
        return summary


def parse_messages(messages: list[tuple[int, bytes]]) -> list[dict[str, Any]]:
    """Turn raw RFC822 messages into the email dicts the parsers read."""
    emails: list[dict[str, Any]] = []
    for uid, raw in messages:
        try:
            mail = parse_from_bytes(raw)
        except Exception as err:  # pragma: no cover - defensive
            _LOGGER.debug("Failed to parse message %s: %s", uid, err)
            continue

        from_display, from_address = _parse_from(mail.from_)

        body = mail.body or ""
        if hasattr(mail, "text_html") and mail.text_html:
            body = "\n".join(mail.text_html)
        elif hasattr(mail, "text_plain") and mail.text_plain and not body:
            body = "\n".join(mail.text_plain)

        attachment_text = extract_pdf_texts(getattr(mail, "attachments", None))
        if attachment_text:
            body = f"{body}\n\n{attachment_text}".strip()

        emails.append(
            {
                "uid": uid,
                "message_id": getattr(mail, "message_id", None),
                EMAIL_ATTR_FROM: from_display,
                EMAIL_ATTR_ADDRESS: from_address,
                EMAIL_ATTR_SUBJECT: mail.subject,
                EMAIL_ATTR_BODY: body,
                EMAIL_ATTR_DATE: _format_date(mail.date),
            }
        )
    return emails


def _parse_from(from_list: Any) -> tuple[str | None, str | None]:
    """Extract a usable display name and address from mailparser output."""
    if not from_list:
        return None, None

    item = from_list[0]
    if isinstance(item, (list, tuple)) and len(item) == 2:
        display, address = item
    else:
        display, address = parseaddr(str(item))

    display = (display or "").strip() or None
    address = (address or "").strip() or None
    return display, address


def _format_date(raw_date: Any) -> str | None:
    """Convert parsed email date to ISO string."""
    if raw_date is None:
        return None

    if isinstance(raw_date, datetime):
        value: datetime = raw_date
        if value.tzinfo is not None:
            # mail-parser 4 returns aware UTC datetimes; keep the naive UTC
            # string that mail-parser 3 produced so `received` doesn't change.
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        return value.isoformat()

    try:
        parsed = datetime.fromisoformat(str(raw_date))
        return parsed.isoformat()
    except (TypeError, ValueError):
        return str(raw_date)


def _min_iso_date(existing: str | None, candidate: str) -> str:
    """Return the earliest ISO date between existing and candidate."""
    if not existing:
        return candidate

    try:
        existing_date = datetime.fromisoformat(existing).date()
        candidate_date = datetime.fromisoformat(candidate).date()
    except ValueError:
        return existing

    return candidate if candidate_date < existing_date else existing
