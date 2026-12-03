"""Tests for Utilities Email Tracker diagnostics."""
from __future__ import annotations

from unittest.mock import MagicMock

from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from homeassistant.core import HomeAssistant

from ..test_parsers import PSNC_BODY, RALEIGH_BODY
from .test_init import DUKE_BODY, make_message, serve, setup_entry

REDACTED = "**REDACTED**"


async def test_diagnostics_redacts_account_details(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """Credentials and anything identifying the account are redacted."""
    serve(mock_imap, {1: make_message(DUKE_BODY)})
    await setup_entry(hass, mock_config_entry)

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )

    assert diagnostics["entry"]["data"]["email"] == REDACTED
    assert diagnostics["entry"]["data"]["password"] == REDACTED
    assert diagnostics["entry"]["data"]["imap_server"] == "imap.example.com"
    assert diagnostics["entry"]["options"] == {}
    assert diagnostics["last_update_success"] is True

    bill = diagnostics["data"]["bills"][0]
    for key in ("account_number", "from", "from_address", "id", "snippet", "subject"):
        assert bill[key] == REDACTED
    assert bill["provider"] == "Duke Energy"
    assert bill["amount_due_value"] == 123.45
    assert diagnostics["data"]["count"] == 1
    assert diagnostics["data"]["summary"]["by_provider"] == {"Duke Energy": 1}
    assert "app-password" not in str(diagnostics)
    assert "1234-5678" not in str(diagnostics)


async def test_diagnostics_redacts_name_and_address(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    mock_imap: MagicMock,
    mock_config_entry: MockConfigEntry,
) -> None:
    """The customer name and service address some parsers pull out are redacted."""
    serve(
        mock_imap,
        {
            1: make_message(
                "See below.", html=RALEIGH_BODY, message_id="<raleigh@example.com>"
            ),
            2: make_message(
                "See below.",
                html=PSNC_BODY.replace("1 Example St", "2 Sample Rd"),
                message_id="<psnc@example.com>",
            ),
        },
    )
    await setup_entry(hass, mock_config_entry)

    diagnostics = await get_diagnostics_for_config_entry(
        hass, hass_client, mock_config_entry
    )

    bills = {bill["provider"]: bill for bill in diagnostics["data"]["bills"]}
    raleigh = bills["City of Raleigh Water"]
    assert raleigh["customer_name"] == REDACTED
    assert raleigh["service_address"] == REDACTED
    assert bills["PSNC Energy"]["service_address"] == REDACTED
    assert "Jane Doe" not in str(diagnostics)
    assert "Example St" not in str(diagnostics)
    assert "Sample Rd" not in str(diagnostics)
