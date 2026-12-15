"""Blocks outbound network access for the whole test suite (wired up in conftest.py)."""

import socket
from typing import NoReturn

import pytest


class NetworkBlockedError(RuntimeError):
    """Raised when code under test tries to open an outbound network connection."""


def _refuse(*_args: object, **_kwargs: object) -> NoReturn:
    raise NetworkBlockedError("outbound network access is blocked in the test suite")


def block_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make every outbound connection attempt raise NetworkBlockedError."""
    monkeypatch.setattr(socket.socket, "connect", _refuse)
    monkeypatch.setattr(socket.socket, "connect_ex", _refuse)
    monkeypatch.setattr(socket, "create_connection", _refuse)
    monkeypatch.setattr(socket, "getaddrinfo", _refuse)
    # UDP sends need no connection, so the send calls are blocked too.
    monkeypatch.setattr(socket.socket, "sendto", _refuse)
    if hasattr(socket.socket, "sendmsg"):  # not on Windows
        monkeypatch.setattr(socket.socket, "sendmsg", _refuse)
