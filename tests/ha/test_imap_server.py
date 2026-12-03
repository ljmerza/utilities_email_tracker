"""Run the real aioimaplib client against a scripted IMAP server on localhost.

The other tests mock aioimaplib. These check what it actually hands back for
the commands a poll sends, and how the connection is cleaned up when the
server misbehaves.
"""
from __future__ import annotations

import asyncio
import gc
import socket
import time
from collections.abc import AsyncGenerator, Callable
from datetime import date, timedelta
from typing import Any
from unittest.mock import patch

import pytest
from homeassistant.core import HomeAssistant

from custom_components.utilities_email_tracker.const import (
    CONF_EMAIL,
    CONF_IMAP_PORT,
    CONF_IMAP_SERVER,
    CONF_PASSWORD,
    CONF_USE_SSL,
)
from custom_components.utilities_email_tracker.coordinator import (
    FolderNotFoundError,
    ImapCommandError,
    LoginRejectedError,
    async_connect,
    async_disconnect,
    async_fetch_messages,
    imap_date,
)

from .test_init import DUKE_BODY, make_message

# Reply builders get the command's tag. HANG never answers, DROP hangs up.
Reply = Callable[[bytes], bytes]
HANG = object()
DROP = object()


def ok(untagged: bytes = b"", text: bytes = b"Completed") -> Reply:
    return lambda tag: untagged + tag + b" OK " + text + b"\r\n"


def status(result: bytes, text: bytes) -> Reply:
    return lambda tag: tag + b" " + result + b" " + text + b"\r\n"


class FakeImapServer:
    """Answers each command from a script keyed on the command name."""

    def __init__(self) -> None:
        self.commands: list[str] = []
        self.greet = True
        self.received = asyncio.Event()
        self.client_gone = asyncio.Event()
        self.replies: dict[str, Any] = {
            "CAPABILITY": ok(b"* CAPABILITY IMAP4rev1 IDLE\r\n"),
            "LOGIN": ok(text=b"[CAPABILITY IMAP4rev1 IDLE] Logged in"),
            "EXAMINE": ok(
                b"* 2 EXISTS\r\n* 0 RECENT\r\n* OK [UIDVALIDITY 1] UIDs valid\r\n",
                b"[READ-ONLY] Examine completed",
            ),
            "UID SEARCH": ok(b"* SEARCH\r\n"),
            "LOGOUT": ok(b"* BYE Logging out\r\n"),
        }
        self.port = 0
        self._server: asyncio.Server | None = None

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        assert self._server is not None
        self._server.close()
        await self._server.wait_closed()

    async def _serve(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        if self.greet:
            writer.write(b"* OK IMAP4rev1 Service Ready\r\n")
        try:
            while line := await reader.readline():
                tag, _, command = line.rstrip(b"\r\n").partition(b" ")
                text = command.decode()
                self.commands.append(text)
                self.received.set()
                words = text.split(" ")
                name = " ".join(words[:2] if words[0] == "UID" else words[:1])
                reply = self.replies[name]
                if reply is HANG:
                    continue
                if reply is DROP:
                    break
                writer.write(reply(tag))
                await writer.drain()
                if name == "LOGOUT":
                    break
        finally:
            self.client_gone.set()
            writer.close()

    def config(self) -> dict[str, Any]:
        return {
            CONF_EMAIL: "bills@example.com",
            CONF_PASSWORD: "app-password",
            CONF_IMAP_SERVER: "127.0.0.1",
            CONF_IMAP_PORT: self.port,
            CONF_USE_SSL: False,
        }


@pytest.fixture
async def imap_server(
    hass: HomeAssistant, socket_enabled: None
) -> AsyncGenerator[FakeImapServer]:
    """Start the scripted server. Sockets stay limited to 127.0.0.1."""
    server = FakeImapServer()
    await server.start()
    yield server
    await server.stop()


def wire(raw: bytes) -> bytes:
    """Return a message with the CRLF line endings a server sends."""
    return raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")


async def test_poll_reads_uids_and_bodies(imap_server: FakeImapServer) -> None:
    """SEARCH and FETCH come back as (uid, raw) pairs, with unsolicited lines mixed in."""
    first = wire(make_message(DUKE_BODY))
    # Lines inside a literal that look like server responses stay in the body.
    second = wire(make_message("hello\n* 3 EXPUNGE\nA001 OK done\n)"))
    imap_server.replies["UID SEARCH"] = ok(
        b"* 3 EXISTS\r\n* 1 FETCH (FLAGS (\\Seen))\r\n* SEARCH 7 9\r\n"
    )
    imap_server.replies["UID FETCH"] = ok(
        b"* 1 FETCH (UID 7 BODY[] {%d}\r\n%s)\r\n" % (len(first), first)
        + b"* 5 EXISTS\r\n"
        # UID after the body this time.
        + b"* 2 FETCH (BODY[] {%d}\r\n%s UID 9)\r\n" % (len(second), second)
    )

    client = await async_connect(imap_server.config(), "Factures été")
    try:
        messages = await async_fetch_messages(client, 30)
    finally:
        await async_disconnect(client)

    assert messages == [(7, first), (9, second)]
    since = imap_date(date.today() - timedelta(days=30))
    assert imap_server.commands == [
        "CAPABILITY",
        'LOGIN "bills@example.com" "app-password"',
        'EXAMINE "Factures &AOk-t&AOk-"',
        f"UID SEARCH SINCE {since}",
        "UID FETCH 7,9 BODY.PEEK[]",
        "LOGOUT",
    ]
    await asyncio.wait_for(imap_server.client_gone.wait(), 1)


async def test_empty_folder(imap_server: FakeImapServer) -> None:
    """A SEARCH with no hits doesn't send a FETCH."""
    client = await async_connect(imap_server.config(), "INBOX")
    try:
        assert await async_fetch_messages(client, 30) == []
    finally:
        await async_disconnect(client)
    assert not any(command.startswith("UID FETCH") for command in imap_server.commands)


@pytest.mark.parametrize(
    ("command", "reply", "error"),
    [
        (
            "LOGIN",
            status(b"NO", b"[AUTHENTICATIONFAILED] Invalid credentials"),
            LoginRejectedError,
        ),
        (
            "LOGIN",
            status(b"NO", b"[UNAVAILABLE] Temporary authentication failure"),
            ImapCommandError,
        ),
        ("LOGIN", status(b"BAD", b"[PRIVACYREQUIRED] LOGIN disabled"), ImapCommandError),
        (
            "EXAMINE",
            status(b"NO", b"[NONEXISTENT] Unknown Mailbox: Bills"),
            FolderNotFoundError,
        ),
        ("EXAMINE", status(b"NO", b"[UNAVAILABLE] Try again"), ImapCommandError),
    ],
)
async def test_failed_command_logs_out(
    imap_server: FakeImapServer,
    command: str,
    reply: Reply,
    error: type[Exception],
) -> None:
    """A refused LOGIN or EXAMINE raises the right error and still says goodbye."""
    imap_server.replies[command] = reply
    with pytest.raises(error):
        await async_connect(imap_server.config(), "Bills")
    assert imap_server.commands[-1] == "LOGOUT"
    await asyncio.wait_for(imap_server.client_gone.wait(), 1)


@pytest.mark.parametrize("reply", [HANG, DROP], ids=["hung", "dropped"])
async def test_stuck_command_fails_in_one_timeout(
    imap_server: FakeImapServer, reply: object
) -> None:
    """A server that stops answering costs one timeout, not a second one for LOGOUT."""
    imap_server.replies["EXAMINE"] = reply
    with patch(
        "custom_components.utilities_email_tracker.coordinator.IMAP_TIMEOUT", 0.5
    ):
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            await async_connect(imap_server.config(), "INBOX")
        elapsed = time.monotonic() - start

    assert elapsed < 0.9
    assert "LOGOUT" not in imap_server.commands
    await asyncio.wait_for(imap_server.client_gone.wait(), 1)


async def test_cancel_closes_the_connection(imap_server: FakeImapServer) -> None:
    """Cancelling mid-connect (unload, shutdown, an aborted flow) closes the socket."""
    imap_server.replies["EXAMINE"] = HANG
    task = asyncio.create_task(async_connect(imap_server.config(), "INBOX"))
    while not any(c.startswith("EXAMINE") for c in imap_server.commands):
        imap_server.received.clear()
        await asyncio.wait_for(imap_server.received.wait(), 1)

    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    await asyncio.wait_for(imap_server.client_gone.wait(), 1)
    assert "LOGOUT" not in imap_server.commands


def closed_port() -> int:
    """Return a localhost port nothing listens on."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port: int = sock.getsockname()[1]
    return port


async def test_refused_connection_fails_right_away(
    hass: HomeAssistant, socket_enabled: None
) -> None:
    """A refused connection comes back as itself, not as a timeout later.

    aioimaplib 2.0.1 never awaited its connection task, so this used to wait
    out the whole timeout and leave asyncio logging "Task exception was never
    retrieved".
    """
    loop = asyncio.get_running_loop()
    unhandled: list[dict[str, Any]] = []
    previous = loop.get_exception_handler()
    loop.set_exception_handler(lambda _loop, context: unhandled.append(context))
    config = {
        CONF_EMAIL: "bills@example.com",
        CONF_PASSWORD: "app-password",
        CONF_IMAP_SERVER: "127.0.0.1",
        CONF_IMAP_PORT: closed_port(),
        CONF_USE_SSL: False,
    }
    try:
        start = time.monotonic()
        try:
            await async_connect(config, "INBOX")
        except ConnectionRefusedError:
            pass
        else:
            pytest.fail("connected to a closed port")
        elapsed = time.monotonic() - start
        # The connection task is unreachable now, so a never-retrieved
        # exception would be reported here.
        gc.collect()
    finally:
        loop.set_exception_handler(previous)

    assert elapsed < 2
    assert not unhandled


async def test_server_that_never_greets_times_out(
    imap_server: FakeImapServer,
) -> None:
    """A server that takes the connection but never says hello costs one timeout."""
    imap_server.greet = False
    with patch(
        "custom_components.utilities_email_tracker.coordinator.IMAP_TIMEOUT", 0.5
    ):
        start = time.monotonic()
        with pytest.raises(TimeoutError):
            await async_connect(imap_server.config(), "INBOX")
        elapsed = time.monotonic() - start

    assert elapsed < 0.9
    assert imap_server.commands == []
    await asyncio.wait_for(imap_server.client_gone.wait(), 1)
