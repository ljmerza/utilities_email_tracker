"""Fixtures for the Home Assistant integration tests."""
from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.utilities_email_tracker.const import (
    CONF_DAYS_OLD,
    CONF_EMAIL,
    CONF_EMAIL_FOLDER,
    CONF_IMAP_PORT,
    CONF_IMAP_SERVER,
    CONF_PASSWORD,
    CONF_USE_SSL,
    DOMAIN,
)

ENTRY_DATA: dict[str, Any] = {
    CONF_EMAIL: "Bills@Example.com",
    CONF_PASSWORD: "app-password",
    CONF_IMAP_SERVER: "imap.example.com",
    CONF_IMAP_PORT: 993,
    CONF_USE_SSL: True,
    CONF_EMAIL_FOLDER: "INBOX",
    CONF_DAYS_OLD: 30,
}


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let Home Assistant load the integration from custom_components."""


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """Return a config entry shaped like one created by the config flow."""
    return MockConfigEntry(
        domain=DOMAIN,
        title=ENTRY_DATA[CONF_EMAIL],
        unique_id=ENTRY_DATA[CONF_EMAIL].lower(),
        data=dict(ENTRY_DATA),
        version=1,
        minor_version=2,
    )


@pytest.fixture
def mock_imap() -> Generator[MagicMock]:
    """Patch IMAPClient everywhere the integration opens a connection."""
    client = MagicMock()
    client.search.return_value = []
    client.fetch.return_value = {}
    with (
        patch(
            "custom_components.utilities_email_tracker.coordinator.IMAPClient",
            return_value=client,
        ) as coordinator_cls,
        patch(
            "custom_components.utilities_email_tracker.config_flow.IMAPClient",
            new=coordinator_cls,
        ),
    ):
        yield client
