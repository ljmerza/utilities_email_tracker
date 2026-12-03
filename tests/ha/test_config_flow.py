"""Tests for the Utilities Email Tracker config, reauth, reconfigure and options flows."""
from __future__ import annotations

from datetime import timedelta
from typing import Any
from unittest.mock import ANY, MagicMock

from aioimaplib import AioImapException, Response
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.config_entries import SOURCE_USER
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData

from custom_components.utilities_email_tracker.const import (
    CONF_DAYS_OLD,
    CONF_EMAIL,
    CONF_EMAIL_FOLDER,
    CONF_IMAP_PORT,
    CONF_IMAP_SERVER,
    CONF_MAX_MESSAGES,
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_USE_SSL,
    DOMAIN,
)

from .conftest import ENTRY_DATA, reset_imap

USER_INPUT = {
    CONF_EMAIL: "Bills@Example.com",
    CONF_PASSWORD: "app-password",
    CONF_IMAP_SERVER: "imap.example.com",
    CONF_IMAP_PORT: 993,
    CONF_USE_SSL: True,
    CONF_DAYS_OLD: 30,
}


async def test_user_flow_creates_entry(
    hass: HomeAssistant, mock_imap: MagicMock
) -> None:
    """A working login creates an entry keyed on the lowercased address."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    assert result["errors"] == {}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Bills@Example.com"
    # Only what's needed to connect goes in data, days old is an option.
    data = dict(USER_INPUT)
    days_old = data.pop(CONF_DAYS_OLD)
    assert result["data"] == data
    assert result["options"] == {CONF_DAYS_OLD: days_old}
    assert result["result"].unique_id == "bills@example.com"
    mock_imap.ssl_cls.assert_called_with(
        "imap.example.com", 993, timeout=10, ssl_context=ANY
    )
    mock_imap.plain_cls.assert_not_called()
    # Once to validate, once when the new entry sets up.
    assert mock_imap.login.call_count == 2
    mock_imap.login.assert_called_with('"Bills@Example.com"', "app-password")
    mock_imap.examine.assert_called_with('"INBOX"')
    assert mock_imap.logout.call_count == 2


@pytest.mark.parametrize(
    ("method", "failure", "error"),
    [
        (
            "login",
            {"return_value": Response("NO", [b"[AUTHENTICATIONFAILED] Invalid credentials"])},
            "invalid_auth",
        ),
        (
            "login",
            {"return_value": Response("NO", [b"[UNAVAILABLE] Temporary failure"])},
            "cannot_connect",
        ),
        (
            "login",
            {"return_value": Response("BAD", [b"[PRIVACYREQUIRED] LOGIN disabled"])},
            "cannot_connect",
        ),
        ("login", {"side_effect": AioImapException("command LOGIN illegal")}, "cannot_connect"),
        ("login", {"side_effect": TimeoutError()}, "cannot_connect"),
        (
            "examine",
            {"return_value": Response("NO", [b"[NONEXISTENT] Unknown Mailbox"])},
            "cannot_connect",
        ),
        (
            "wait_hello_from_server",
            {"side_effect": ConnectionRefusedError("connection refused")},
            "cannot_connect",
        ),
        ("login", {"side_effect": RuntimeError("boom")}, "unknown"),
    ],
)
async def test_user_flow_errors_then_recovers(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    method: str,
    failure: dict[str, Any],
    error: str,
) -> None:
    """Connection and login failures show a form error and the user can retry."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    original = getattr(mock_imap, method).side_effect
    getattr(mock_imap, method).configure_mock(**failure)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    if method == "wait_hello_from_server":
        mock_imap.wait_hello_from_server.side_effect = original
    else:
        reset_imap(mock_imap, method)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], dict(USER_INPUT)
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The same mailbox, in any case, can only be added once."""
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**USER_INPUT, CONF_EMAIL: "BILLS@example.COM"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    mock_imap.login.assert_not_called()


# One case per error the reauth and reconfigure forms can show.
FLOW_ERRORS = pytest.mark.parametrize(
    ("failure", "error"),
    [
        (
            {"return_value": Response("NO", [b"[AUTHENTICATIONFAILED] Invalid credentials"])},
            "invalid_auth",
        ),
        ({"side_effect": AioImapException("unreachable")}, "cannot_connect"),
        ({"side_effect": RuntimeError("boom")}, "unknown"),
    ],
)


@FLOW_ERRORS
async def test_reauth_flow(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    failure: dict[str, Any],
    error: str,
) -> None:
    """A rejected password can be replaced after any error, then the entry reloads."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reauth_confirm"
    assert result["description_placeholders"]["email"] == "Bills@Example.com"

    mock_imap.login.configure_mock(**failure)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "still-wrong"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    reset_imap(mock_imap, "login")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_PASSWORD: "new-password"}
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "new-password"
    assert mock_config_entry.data[CONF_EMAIL] == "Bills@Example.com"
    assert mock_config_entry.unique_id == "bills@example.com"
    mock_imap.login.assert_called_with('"Bills@Example.com"', "new-password")


@pytest.mark.parametrize("source", ["reauth", "reconfigure"])
async def test_flows_test_the_polled_folder(
    hass: HomeAssistant, mock_imap: MagicMock, source: str
) -> None:
    """Reauth and reconfigure open the folder from the options, not data."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="bills@example.com",
        data=dict(ENTRY_DATA),
        options={CONF_EMAIL_FOLDER: "Bills"},
    )
    entry.add_to_hass(hass)
    if source == "reauth":
        result = await entry.start_reauth_flow(hass)
        user_input: dict[str, Any] = {CONF_PASSWORD: "new-password"}
    else:
        result = await entry.start_reconfigure_flow(hass)
        user_input = {
            CONF_IMAP_SERVER: "imap.example.com",
            CONF_IMAP_PORT: 993,
            CONF_USE_SSL: True,
        }

    mock_imap.examine.return_value = Response(
        "NO", [b"[NONEXISTENT] Unknown Mailbox: Bills"]
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}
    mock_imap.examine.assert_called_with('"Bills"')


@FLOW_ERRORS
async def test_reconfigure_flow(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    failure: dict[str, Any],
    error: str,
) -> None:
    """Server settings can be changed after any error without re-adding the entry."""
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "reconfigure"

    new_settings = {
        CONF_IMAP_SERVER: "outlook.office365.com",
        CONF_IMAP_PORT: 143,
        CONF_USE_SSL: False,
    }
    mock_imap.login.configure_mock(**failure)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], new_settings
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    reset_imap(mock_imap, "login")
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], new_settings
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert mock_config_entry.data == {**ENTRY_DATA, **new_settings}
    assert mock_config_entry.unique_id == "bills@example.com"
    # Use SSL off means a plain IMAP connection, no TLS.
    mock_imap.plain_cls.assert_called_with(
        "outlook.office365.com", 143, timeout=10
    )


@pytest.mark.parametrize("port", [0, 65536, 70000])
async def test_port_out_of_range_is_rejected(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
    port: int,
) -> None:
    """The setup and reconfigure forms reject a port outside 1-65535."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    with pytest.raises(InvalidData) as exc:
        await hass.config_entries.flow.async_configure(
            result["flow_id"], {**USER_INPUT, CONF_IMAP_PORT: port}
        )
    assert CONF_IMAP_PORT in exc.value.schema_errors

    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reconfigure_flow(hass)
    with pytest.raises(InvalidData) as exc:
        await hass.config_entries.flow.async_configure(
            result["flow_id"],
            {
                CONF_IMAP_SERVER: "imap.example.com",
                CONF_IMAP_PORT: port,
                CONF_USE_SSL: True,
            },
        )
    assert CONF_IMAP_PORT in exc.value.schema_errors
    mock_imap.login.assert_not_called()


async def test_options_flow(
    hass: HomeAssistant,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Options save and reload the entry with the new values."""
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "init"
    schema_defaults = {
        str(key): key.default() for key in result["data_schema"].schema
    }
    assert schema_defaults == {
        CONF_DAYS_OLD: 30,
        CONF_EMAIL_FOLDER: "INBOX",
        CONF_SCAN_INTERVAL: 30,
        CONF_MAX_MESSAGES: 100,
    }

    new_options = {
        CONF_DAYS_OLD: 60,
        CONF_EMAIL_FOLDER: "Bills",
        CONF_SCAN_INTERVAL: 15,
        CONF_MAX_MESSAGES: 50,
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], new_options
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == new_options
    assert mock_config_entry.runtime_data.update_interval == timedelta(minutes=15)
    # The reload picked the new folder up.
    mock_imap.examine.assert_called_with('"Bills"')
