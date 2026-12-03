"""Fixtures for the Home Assistant integration tests."""
from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from aioimaplib import NONAUTH, STARTED, Response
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
    )


def fetch_response(messages: dict[int, bytes | None]) -> Response:
    """Build the UID FETCH BODY.PEEK[] response aioimaplib hands back.

    A None message is a FETCH line without a body, like a flag update.
    """
    lines: list[bytes | bytearray] = []
    for seq, (uid, raw) in enumerate(messages.items(), start=1):
        if raw is None:
            lines.append(f"{seq} FETCH (UID {uid} FLAGS (\\Seen))".encode())
            continue
        lines.append(f"{seq} FETCH (UID {uid} BODY[] {{{len(raw)}}}".encode())
        lines.append(bytearray(raw))
        lines.append(b")")
    lines.append(b"Fetch completed (0.001 + 0.000 secs).")
    return Response("OK", lines)


def search_response(uids: list[int]) -> Response:
    """Build the UID SEARCH response aioimaplib hands back."""
    return Response(
        "OK",
        [" ".join(map(str, uids)).encode(), b"Search completed (0.001 secs)."],
    )


DEFAULT_RESPONSES: dict[str, Response] = {
    "login": Response("OK", [b"CAPABILITY IMAP4rev1 IDLE", b"Logged in"]),
    "examine": Response("OK", [b"2 EXISTS", b"[READ-ONLY] Examine completed"]),
    "uid_search": search_response([]),
    "uid": fetch_response({}),
    "logout": Response("OK", [b"BYE Logging out", b"Logout completed"]),
}


def reset_imap(client: MagicMock, method: str) -> None:
    """Put one mocked IMAP command back to answering OK."""
    getattr(client, method).configure_mock(
        side_effect=None, return_value=DEFAULT_RESPONSES[method]
    )


@pytest.fixture
def mock_imap() -> Generator[MagicMock]:
    """Patch aioimaplib's IMAP4_SSL and IMAP4 with one mocked client.

    The class mocks are on the client as ssl_cls and plain_cls.
    """
    client = MagicMock()
    client.protocol.state = STARTED
    client.protocol.transport = MagicMock()
    client.protocol.transport.is_closing.return_value = False
    client.protocol.pending_sync_command = None
    client.protocol.pending_async_commands = {}

    async def wait_hello_from_server() -> None:
        client.protocol.state = NONAUTH

    client.wait_hello_from_server = AsyncMock(side_effect=wait_hello_from_server)
    for method, response in DEFAULT_RESPONSES.items():
        setattr(client, method, AsyncMock(return_value=response))

    with (
        patch(
            "custom_components.utilities_email_tracker.coordinator.IMAP4_SSL",
            return_value=client,
        ) as ssl_cls,
        patch(
            "custom_components.utilities_email_tracker.coordinator.IMAP4",
            return_value=client,
        ) as plain_cls,
    ):
        client.ssl_cls = ssl_cls
        client.plain_cls = plain_cls
        yield client
