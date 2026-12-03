"""Tests for setup, polling, errors and repairs of Utilities Email Tracker."""
from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any
from unittest.mock import MagicMock, patch

from imapclient.exceptions import IMAPClientAbortError, IMAPClientError, LoginError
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
    is_rejected_login,
)

from ..pdf_fixtures import make_pdf_bytes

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


def serve(mock_imap: MagicMock, messages: dict[int, dict[bytes, Any]]) -> None:
    """Make the mocked mailbox return these messages."""
    mock_imap.search.return_value = list(messages)
    mock_imap.fetch.return_value = messages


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
    serve(mock_imap, {11: {b"RFC822": make_message(DUKE_BODY)}})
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
            1: {
                b"RFC822": make_message(
                    "plain text only",
                    html=f"<p>{DUKE_BODY}</p>",
                    message_id="<html@example.com>",
                )
            },
            2: {
                b"RFC822": make_message(
                    "See the attached bill.",
                    message_id="<pdf@example.com>",
                    pdf_text=DUKE_BODY,
                    date=None,
                )
            },
            3: {b"FLAGS": ()},
            4: {b"RFC822": make_message("Nothing to see", message_id=None)},
            5: {
                b"RFC822": make_message(
                    "Duke Energy Amount Due: $10.00 Due Date: January 2, 2020",
                    message_id="<late@example.com>",
                )
            },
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
    serve(mock_imap, {1: {b"RFC822": b"broken"}, 2: {b"RFC822": make_message(DUKE_BODY)}})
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
        uid: {
            b"RFC822": make_message(
                DUKE_BODY,
                message_id=f"<{uid}@example.com>" if uid != 4 else "<1@example.com>",
                date=f"Mon, 0{uid} Nov 2026 10:00:00 +0000",
            )
        }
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
    mock_imap.select_folder.assert_called_with("INBOX", readonly=True)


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
    mock_imap.fetch.assert_not_called()


def login_error_from_abort() -> LoginError:
    """Build the LoginError imapclient raises when the socket drops mid-LOGIN."""
    try:
        try:
            raise IMAPClientAbortError("command: LOGIN => socket error: EOF")
        except IMAPClientAbortError as err:
            raise LoginError(str(err))  # what imapclient's login() does
    except LoginError as err:
        return err


@pytest.mark.parametrize(
    "message",
    [
        "b'[AUTHENTICATIONFAILED] Invalid credentials (Failure)'",
        "b'[ALERT] Application-specific password required'",
        "b'LOGIN failed.'",
    ],
)
async def test_auth_failure_starts_reauth(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    message: str,
) -> None:
    """A rejected login at setup puts the entry in reauth."""
    mock_imap.login.side_effect = LoginError(message)
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert len(flows) == 1
    assert flows[0]["context"]["source"] == SOURCE_REAUTH
    assert flows[0]["context"]["entry_id"] == mock_config_entry.entry_id


@pytest.mark.parametrize(
    "make_error",
    [
        lambda: LoginError("b'[UNAVAILABLE] Temporary authentication failure'"),
        lambda: LoginError("b'[SERVERBUG] Internal error occurred'"),
        login_error_from_abort,
    ],
    ids=["unavailable", "serverbug", "aborted"],
)
async def test_temporary_login_failure_retries_setup(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    make_error: Callable[[], LoginError],
) -> None:
    """A login that fails on the server's side retries instead of reauth."""
    mock_imap.login.side_effect = make_error()
    await setup_entry(hass, mock_config_entry)

    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY
    assert hass.config_entries.flow.async_progress() == []


async def test_temporary_login_failure_keeps_polling(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """A temporary login failure after setup marks the sensor unavailable only."""
    serve(mock_imap, {1: {b"RFC822": make_message(DUKE_BODY)}})
    await setup_entry(hass, mock_config_entry)
    coordinator = mock_config_entry.runtime_data

    mock_imap.login.side_effect = LoginError("b'[UNAVAILABLE] Try again later'")
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == STATE_UNAVAILABLE
    assert hass.config_entries.flow.async_progress() == []
    assert str(coordinator.last_exception) == "Could not reach the mail server"

    mock_imap.login.side_effect = None
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY_ID)
    assert state is not None
    assert state.state == "1"


def test_is_rejected_login() -> None:
    assert is_rejected_login(LoginError("b'[AUTHENTICATIONFAILED] nope'"))
    assert is_rejected_login(LoginError("b'[AUTHORIZATIONFAILED] nope'"))
    assert is_rejected_login(LoginError("b'Invalid login'"))
    assert not is_rejected_login(LoginError("b'[UNAVAILABLE] later'"))
    assert not is_rejected_login(LoginError("b'[INUSE] later'"))
    assert not is_rejected_login(LoginError("b'[LIMIT] too many'"))
    assert not is_rejected_login(login_error_from_abort())


@pytest.mark.parametrize(
    "side_effect",
    [OSError("timed out"), IMAPClientError("BYE"), RuntimeError("surprise")],
)
async def test_connection_failure_retries_setup(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    side_effect: Exception,
) -> None:
    """Temporary failures leave the entry retrying."""
    mock_imap.search.side_effect = side_effect
    await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_unreachable_server_retries_setup(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry
) -> None:
    """A server that refuses the connection leaves the entry retrying."""
    with patch(
        "custom_components.utilities_email_tracker.coordinator.IMAPClient",
        side_effect=OSError("connection refused"),
    ):
        await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_aborted_select_is_not_a_missing_folder(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    issue_registry: ir.IssueRegistry,
) -> None:
    """A dropped connection during SELECT doesn't raise the folder repair."""
    mock_imap.select_folder.side_effect = IMAPClientAbortError("socket closed")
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
    serve(mock_imap, {1: {b"RFC822": make_message(DUKE_BODY)}})
    await setup_entry(hass, entry)
    assert entry.state is ConfigEntryState.LOADED

    issue_id = FOLDER_ISSUE.format(entry.entry_id)
    mock_imap.select_folder.side_effect = IMAPClientError(
        "select failed: [NONEXISTENT] Unknown Mailbox: Bills"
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

    mock_imap.select_folder.side_effect = None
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

    mock_imap.select_folder.side_effect = IMAPClientError("[NONEXISTENT]")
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
    mock_imap.select_folder.side_effect = IMAPClientError("[NONEXISTENT]")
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
    mock_imap.logout.side_effect = IMAPClientAbortError("bye")
    serve(mock_imap, {1: {b"RFC822": make_message(DUKE_BODY)}})
    await setup_entry(hass, mock_config_entry)
    assert mock_config_entry.state is ConfigEntryState.LOADED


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
