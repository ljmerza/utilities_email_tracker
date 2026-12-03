"""Tests for setup, polling, errors and repairs of Utilities Email Tracker."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any
from unittest.mock import MagicMock, patch

from aioimaplib import AUTH, AioImapException, Response
from freezegun.api import FrozenDateTimeFactory
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers.icon import async_get_icons
from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)

from custom_components.utilities_email_tracker.const import (
    CONF_DAYS_OLD,
    CONF_EMAIL_FOLDER,
    CONF_MAX_MESSAGES,
    CONF_SCAN_INTERVAL,
    DOMAIN,
)
from custom_components.utilities_email_tracker.coordinator import (
    UtilitiesEmailTrackerCoordinator,
    _format_date,
    _min_iso_date,
    _parse_from,
    encode_folder,
    imap_date,
    is_rejected_login,
    parse_fetch_response,
)

from ..pdf_fixtures import make_pdf_bytes
from .conftest import fetch_response, reset_imap, search_response

ENTITY_ID = "sensor.bills_example_com_utility_bills"
FOLDER_ISSUE = "folder_not_found_{}"


def make_message(
    body: str,
    *,
    subject: str = "Your bill is ready",
    sender: str = "Duke Energy <billing@duke-energy.com>",
    message_id: str | None = "<m1@example.com>",
    date: str | None = "Mon, 03 Nov 2026 10:00:00 -0500",
    html: str | None = None,
    pdf_text: str | None = None,
) -> bytes:
    """Build an RFC822 message the way a mail server would return it."""
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = "bills@example.com"
    msg["Subject"] = subject
    if date:
        msg["Date"] = date
    if message_id:
        msg["Message-ID"] = message_id
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    if pdf_text:
        msg.add_attachment(
            make_pdf_bytes(pdf_text),
            maintype="application",
            subtype="pdf",
            filename="bill.pdf",
        )
    return msg.as_bytes()


DUKE_BODY = (
    "Duke Energy Account Number: 1234-5678 "
    "Amount Due: $123.45 Due Date: August 15, 2199"
)


def serve(mock_imap: MagicMock, messages: dict[int, bytes | None]) -> None:
    """Make the mocked mailbox return these messages, keyed by UID."""
    mock_imap.uid_search.return_value = search_response(list(messages))
    mock_imap.uid.return_value = fetch_response(messages)


async def setup_entry(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """A Duke bill becomes the sensor state and attributes."""
    serve(mock_imap, {11: make_message(DUKE_BODY)})
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    assert isinstance(
        mock_config_entry.runtime_data, UtilitiesEmailTrackerCoordinator
    )

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "1"
    assert state.attributes["friendly_name"] == "Bills@Example.com Utility bills"
    assert state.attributes["count"] == 1
    bill = state.attributes["bills"][0]
    assert bill["provider"] == "Duke Energy"
    assert bill["amount_due_value"] == 123.45
    assert bill["id"] == "<m1@example.com>"
    assert bill["from"] == "Duke Energy"
    assert bill["from_address"] == "billing@duke-energy.com"
    # Same naive-UTC string mail-parser 3 used to produce.
    assert bill["received"] == "2026-11-03T15:00:00"
    assert state.attributes["summary"] == {
        "by_provider": {"Duke Energy": 1},
        "total_amount_due": 123.45,
        "next_due_date": "2199-08-15",
        "overdue_count": 0,
    }
    assert "T" in state.attributes["last_update"]

    entity = entity_registry.async_get(ENTITY_ID)
    assert entity is not None
    assert entity.unique_id == f"{mock_config_entry.entry_id}_utility_bills"
    assert entity.translation_key == "utility_bills"
    icons = await async_get_icons(hass, "entity", integrations={DOMAIN})
    assert icons[DOMAIN]["sensor"]["utility_bills"] == {
        "default": "mdi:file-document-outline"
    }
    device = device_registry.async_get(entity.device_id or "")
    assert device is not None
    assert device.name == "Bills@Example.com"
    assert device.identifiers == {(DOMAIN, mock_config_entry.entry_id)}
    assert device.entry_type is dr.DeviceEntryType.SERVICE
    assert entity.device_id == device.id

    assert await hass.config_entries.async_unload(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.NOT_LOADED


async def test_existing_entity_keeps_its_entity_id(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Installs from before has_entity_name keep the registered entity_id."""
    mock_config_entry.add_to_hass(hass)
    entity_registry.async_get_or_create(
        "sensor",
        DOMAIN,
        f"{mock_config_entry.entry_id}_utility_bills",
        config_entry=mock_config_entry,
        suggested_object_id="bills_example_com_utility_bills_old",
    )
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    assert hass.states.get("sensor.bills_example_com_utility_bills_old") is not None
    assert hass.states.get(ENTITY_ID) is None


async def test_message_parsing_edge_cases(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """HTML wins over plain text, PDF text is appended, junk is skipped."""
    serve(
        mock_imap,
        {
            1: make_message(
                    "plain text only",
                    html=f"<p>{DUKE_BODY}</p>",
                    message_id="<html@example.com>",
                ),
            2: make_message(
                    "See the attached bill.",
                    message_id="<pdf@example.com>",
                    pdf_text=DUKE_BODY,
                    date=None,
                ),
            3: None,
            4: make_message("Nothing to see", message_id=None),
            5: make_message(
                    "Duke Energy Amount Due: $10.00 Due Date: January 2, 2020",
                    message_id="<late@example.com>",
                ),
        },
    )
    await setup_entry(hass, mock_config_entry)

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "3"
    ids = {bill["id"] for bill in state.attributes["bills"]}
    assert ids == {"<html@example.com>", "<pdf@example.com>", "<late@example.com>"}
    assert state.attributes["summary"]["overdue_count"] == 1
    assert state.attributes["summary"]["next_due_date"] == "2020-01-02"


async def test_sensor_without_bill_data(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Empty coordinator data still renders a zero count."""
    await setup_entry(hass, mock_config_entry)
    mock_config_entry.runtime_data.async_set_updated_data({})
    await hass.async_block_till_done()

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "0"
    assert state.attributes["bills"] == []
    assert state.attributes["summary"] == {}
    assert state.attributes["count"] == 0
    assert "last_update" not in state.attributes


async def test_unparseable_message_is_skipped(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A message mail-parser chokes on doesn't fail the whole poll."""
    serve(mock_imap, {1: b"broken", 2: make_message(DUKE_BODY)})
    real_parse = __import__("mailparser").parse_from_bytes

    def flaky_parse(raw: bytes) -> Any:
        if raw == b"broken":
            raise ValueError("bad message")
        return real_parse(raw)

    with patch(
        "custom_components.utilities_email_tracker.coordinator.parse_from_bytes",
        side_effect=flaky_parse,
    ):
        await setup_entry(hass, mock_config_entry)

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "1"


async def test_dedupe_and_max_messages(
    hass: HomeAssistant,
    mock_imap: MagicMock,
) -> None:
    """Duplicate ids are dropped and the newest bills are kept."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="bills@example.com",
        data={
            "email": "Bills@Example.com",
            "password": "app-password",
        },
        options={CONF_MAX_MESSAGES: 2},
    )
    messages = {
        uid: make_message(
            DUKE_BODY,
            message_id=f"<{uid}@example.com>" if uid != 4 else "<1@example.com>",
            date=f"Mon, 0{uid} Nov 2026 10:00:00 +0000",
        )
        for uid in (1, 2, 3, 4)
    }
    serve(mock_imap, messages)
    await setup_entry(hass, entry)

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "2"
    assert [bill["id"] for bill in state.attributes["bills"]] == [
        "<3@example.com>",
        "<2@example.com>",
    ]
    assert state.attributes["summary"]["total_amount_due"] == 246.9
    mock_imap.examine.assert_called_with('"INBOX"')


async def test_empty_mailbox(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """No messages means a zero count and an empty summary."""
    await setup_entry(hass, mock_config_entry)

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "0"
    assert state.attributes["bills"] == []
    assert state.attributes["summary"]["total_amount_due"] == 0.0
    mock_imap.uid.assert_not_called()


@pytest.mark.parametrize(
    "status",
    [
        b"[AUTHENTICATIONFAILED] Invalid credentials (Failure)",
        b"[ALERT] Application-specific password required",
        b"LOGIN failed.",
    ],
)
async def test_auth_failure_starts_reauth(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    status: bytes,
) -> None:
    """A rejected login at setup puts the entry in reauth."""
    mock_imap.login.return_value = Response("NO", [status])
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == mock_config_entry.entry_id
    mock_imap.examine.assert_not_called()
    mock_imap.protocol.transport.close.assert_called()


@pytest.mark.parametrize(
    "failure",
    [
        {"return_value": Response("NO", [b"[UNAVAILABLE] Temporary authentication failure"])},
        {"return_value": Response("NO", [b"[SERVERBUG] Internal error occurred"])},
        # Refusing a password without TLS isn't a wrong password.
        {"return_value": Response("NO", [b"[PRIVACYREQUIRED] Use TLS"])},
        {"return_value": Response("BAD", [b"[PRIVACYREQUIRED] LOGIN disabled"])},
        {"return_value": Response("BAD", [b"Command not permitted"])},
        # A connection that drops during LOGIN never answers, so it times out.
        {"side_effect": TimeoutError()},
    ],
    ids=[
        "unavailable",
        "serverbug",
        "privacyrequired",
        "bad-privacyrequired",
        "bad",
        "dropped",
    ],
)
async def test_temporary_login_failure_retries_setup(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    failure: dict[str, Any],
) -> None:
    """A login that fails on the server's side retries instead of reauth."""
    mock_imap.login.configure_mock(**failure)
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.config_entries.flow.async_progress() == []


async def test_temporary_login_failure_keeps_polling(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A temporary login failure after setup marks the sensor unavailable only."""
    serve(mock_imap, {1: make_message(DUKE_BODY)})
    await setup_entry(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data

    mock_imap.login.return_value = Response("NO", [b"[UNAVAILABLE] Try again later"])
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    assert hass.config_entries.flow.async_progress() == []
    assert str(coordinator.last_exception) == "Could not reach the mail server"

    reset_imap(mock_imap, "login")
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "1"


def test_is_rejected_login() -> None:
    def no(*lines: bytes) -> Response:
        return Response("NO", list(lines))

    assert is_rejected_login(no(b"[AUTHENTICATIONFAILED] nope"))
    assert is_rejected_login(no(b"[AUTHORIZATIONFAILED] nope"))
    assert is_rejected_login(no(b"Invalid login"))
    assert is_rejected_login(no())
    assert not is_rejected_login(no(b"[UNAVAILABLE] later"))
    assert not is_rejected_login(no(b"[INUSE] later"))
    assert not is_rejected_login(no(b"[LIMIT] too many"))
    assert not is_rejected_login(no(b"[PRIVACYREQUIRED] Use TLS"))
    assert not is_rejected_login(Response("BAD", [b"LOGIN disabled"]))
    # Only the tagged status line (the last one) counts.
    assert not is_rejected_login(no(b"[ALERT] Heads up", b"[UNAVAILABLE] later"))


@pytest.mark.parametrize(
    ("method", "failure"),
    [
        ("uid_search", {"side_effect": OSError("timed out")}),
        ("uid_search", {"side_effect": AioImapException("command SEARCH illegal")}),
        ("uid_search", {"return_value": Response("BAD", [b"Could not parse command"])}),
        ("uid", {"return_value": Response("NO", [b"[UNAVAILABLE] Try later"])}),
        ("uid_search", {"side_effect": RuntimeError("surprise")}),
    ],
)
async def test_connection_failure_retries_setup(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    method: str,
    failure: dict[str, Any],
) -> None:
    """Temporary failures leave the entry retrying and still log out."""
    serve(mock_imap, {1: make_message(DUKE_BODY)})
    getattr(mock_imap, method).configure_mock(**failure)
    await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    mock_imap.logout.assert_called()


async def test_unreachable_server_retries_setup(
    hass: HomeAssistant, mock_imap: MagicMock, mock_config_entry: MockConfigEntry
) -> None:
    """A server that refuses the connection leaves the entry retrying."""
    mock_imap.wait_hello_from_server.side_effect = ConnectionRefusedError(
        "connection refused"
    )
    # The connection never opened, so there's no transport to close.
    mock_imap.protocol.transport = None
    mock_imap.logout.side_effect = AioImapException("command LOGOUT illegal")
    await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    mock_imap.login.assert_not_called()


async def test_preauthenticated_connection_skips_login(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A server that greets with PREAUTH goes straight to opening the folder."""

    async def preauth() -> None:
        mock_imap.protocol.state = AUTH

    mock_imap.wait_hello_from_server.side_effect = preauth
    serve(mock_imap, {1: make_message(DUKE_BODY)})
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.LOADED
    mock_imap.login.assert_not_called()
    mock_imap.examine.assert_called_with('"INBOX"')


async def test_dropped_examine_is_not_a_missing_folder(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """A connection that drops during EXAMINE doesn't raise the folder repair."""
    mock_imap.examine.side_effect = TimeoutError()
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert issue_registry.async_get_issue(
        DOMAIN, FOLDER_ISSUE.format(mock_config_entry.entry_id)
    ) is None


@pytest.mark.parametrize(
    "status",
    [
        b"[UNAVAILABLE] Mailbox temporarily unavailable",
        b"[SERVERBUG] Internal error occurred",
        b"[INUSE] Mailbox in use",
    ],
)
async def test_temporary_examine_failure_is_not_a_missing_folder(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
    status: bytes,
) -> None:
    """A folder the server can't open right now doesn't raise the folder repair."""
    mock_imap.examine.return_value = Response("NO", [status])
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert issue_registry.async_get_issue(
        DOMAIN, FOLDER_ISSUE.format(mock_config_entry.entry_id)
    ) is None


async def test_missing_folder_raises_and_clears_repair(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    issue_registry: ir.IssueRegistry,
) -> None:
    """A folder that doesn't exist raises a repair that clears once fixed."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="bills@example.com",
        data={"email": "Bills@Example.com", "password": "app-password"},
        options={CONF_EMAIL_FOLDER: "Bills"},
    )
    serve(mock_imap, {1: make_message(DUKE_BODY)})
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    mock_imap.examine.assert_called_with('"Bills"')

    issue_id = FOLDER_ISSUE.format(entry.entry_id)
    mock_imap.examine.return_value = Response(
        "NO", [b"[NONEXISTENT] Unknown Mailbox: Bills (Failure)"]
    )
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    issue = issue_registry.async_get_issue(DOMAIN, issue_id)
    assert issue is not None
    assert issue.translation_key == "folder_not_found"
    assert issue.translation_placeholders == {
        "email": "Bills@Example.com",
        "folder": "Bills",
    }
    assert isinstance(entry.runtime_data.last_exception, Exception)
    assert str(entry.runtime_data.last_exception) == (
        "The mail folder Bills could not be opened"
    )

    reset_imap(mock_imap, "examine")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "1"
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_unload_deletes_repair(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Unloading or disabling the entry doesn't leave its repair behind."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="bills@example.com",
        data={"email": "Bills@Example.com", "password": "app-password"},
        options={CONF_EMAIL_FOLDER: "Bills"},
    )
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    mock_imap.examine.return_value = Response("NO", [b"[NONEXISTENT] Unknown Mailbox"])
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    issue_id = FOLDER_ISSUE.format(entry.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_scan_interval_option(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Polling defaults to 30 minutes and follows the scan interval option."""
    await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.runtime_data.update_interval == timedelta(minutes=30)

    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="other@example.com",
        data={"email": "Other@Example.com", "password": "app-password"},
        options={CONF_SCAN_INTERVAL: 5, CONF_DAYS_OLD: 60},
    )
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED
    assert entry.options == {CONF_SCAN_INTERVAL: 5, CONF_DAYS_OLD: 60}
    assert entry.runtime_data.update_interval == timedelta(minutes=5)


async def test_remove_entry_deletes_repair(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """Deleting the entry takes its repair issue with it."""
    mock_imap.examine.return_value = Response("NO", [b"[NONEXISTENT] Unknown Mailbox"])
    await setup_entry(hass, mock_config_entry)
    issue_id = FOLDER_ISSUE.format(mock_config_entry.entry_id)
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is not None

    await hass.config_entries.async_remove(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert issue_registry.async_get_issue(DOMAIN, issue_id) is None


async def test_logout_failure_is_ignored(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A server that drops the connection on LOGOUT doesn't fail the poll."""
    mock_imap.logout.side_effect = AioImapException("connection lost")
    serve(mock_imap, {1: make_message(DUKE_BODY)})
    await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED
    mock_imap.protocol.transport.close.assert_called()


def test_parse_from() -> None:
    assert _parse_from(None) == (None, None)
    assert _parse_from([]) == (None, None)
    assert _parse_from([("Duke Energy", "billing@duke.com")]) == (
        "Duke Energy",
        "billing@duke.com",
    )
    assert _parse_from(["Raleigh <r@raleighnc.gov>"]) == ("Raleigh", "r@raleighnc.gov")
    assert _parse_from([(" ", " ")]) == (None, None)


def test_format_date() -> None:
    assert _format_date(None) is None
    assert _format_date(datetime(2026, 11, 3, 15, 0)) == "2026-11-03T15:00:00"
    assert (
        _format_date(datetime(2026, 11, 3, 10, 0, tzinfo=timezone(timedelta(hours=-5))))
        == "2026-11-03T15:00:00"
    )
    assert _format_date("2026-11-03 15:00:00") == "2026-11-03T15:00:00"
    assert _format_date("not a date") == "not a date"


def test_min_iso_date() -> None:
    assert _min_iso_date(None, "2026-11-03") == "2026-11-03"
    assert _min_iso_date("2026-11-03", "2026-10-01") == "2026-10-01"
    assert _min_iso_date("2026-10-01", "2026-11-03") == "2026-10-01"
    assert _min_iso_date("2026-10-01", "garbage") == "2026-10-01"


async def test_search_and_fetch_commands(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    freezer: FrozenDateTimeFactory,
) -> None:
    """The lookback window becomes SINCE and messages are fetched without marking them read."""
    freezer.move_to("2026-11-20 12:00:00")
    serve(mock_imap, {7: make_message(DUKE_BODY), 9: make_message("hello")})
    await setup_entry(hass, mock_config_entry)

    mock_imap.uid_search.assert_called_once_with("SINCE", "21-Oct-2026", charset=None)
    mock_imap.uid.assert_called_once_with("FETCH", "7,9", "BODY.PEEK[]")
    mock_imap.logout.assert_called_once()
    mock_imap.protocol.transport.close.assert_called_once()


def test_parse_fetch_response() -> None:
    lines: list[bytes | bytearray] = [
        b"1 FETCH (UID 10 BODY[] {5}",
        bytearray(b"first"),
        b")",
        # Flag update with no body.
        b"2 FETCH (UID 11 FLAGS (\\Seen))",
        # UID after the body.
        b"3 FETCH (BODY[] {6}",
        bytearray(b"second"),
        b" UID 12)",
        # A body with no UID can't be used.
        b"4 FETCH (BODY[] {5}",
        bytearray(b"third"),
        b")",
        b"Fetch completed.",
    ]
    assert parse_fetch_response(lines) == [(10, b"first"), (12, b"second")]
    assert parse_fetch_response([b"Fetch completed."]) == []


def test_encode_folder() -> None:
    assert encode_folder("INBOX") == "INBOX"
    assert encode_folder("[Gmail]/All Mail") == "[Gmail]/All Mail"
    assert encode_folder("Bills & Taxes") == "Bills &- Taxes"
    # The example from RFC 3501, section 5.1.3.
    assert encode_folder("~peter/mail/\u53f0\u5317/\u65e5\u672c\u8a9e") == (
        "~peter/mail/&U,BTFw-/&ZeVnLIqe-"
    )


def test_imap_date() -> None:
    assert imap_date(date(2026, 11, 3)) == "03-Nov-2026"
    assert imap_date(date(2027, 1, 15)) == "15-Jan-2027"
