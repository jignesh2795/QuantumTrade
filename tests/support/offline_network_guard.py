"""Opt-in network guard for the QuantumTrade offline test suite.

The guard rejects all DNS resolution and TCP connection attempts to non-loopback
hosts. Install it before test-module imports with ``python run_tests.py --offline``.
"""

from __future__ import annotations

import errno
import ipaddress
import socket
from typing import Any

_INSTALLED = False
_ORIGINALS: dict[str, Any] = {}
_ALLOWED_NAMES = {"localhost", "localhost.localdomain"}


def _is_loopback_host(host: Any) -> bool:
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="ignore")
    if not isinstance(host, str):
        return False
    value = host.strip().lower().rstrip(".")
    if value in _ALLOWED_NAMES:
        return True
    try:
        return ipaddress.ip_address(value.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def install_offline_network_guard() -> None:
    """Patch DNS and socket connection entry points; safe to call repeatedly."""
    global _INSTALLED
    if _INSTALLED:
        return

    _ORIGINALS["getaddrinfo"] = socket.getaddrinfo
    _ORIGINALS["gethostbyname"] = socket.gethostbyname
    _ORIGINALS["gethostbyname_ex"] = socket.gethostbyname_ex
    _ORIGINALS["gethostbyaddr"] = socket.gethostbyaddr
    _ORIGINALS["getnameinfo"] = socket.getnameinfo
    _ORIGINALS["connect"] = socket.socket.connect
    _ORIGINALS["connect_ex"] = socket.socket.connect_ex
    _ORIGINALS["sendto"] = socket.socket.sendto

    def guarded_getaddrinfo(host: Any, *args: Any, **kwargs: Any):
        if not _is_loopback_host(host):
            raise socket.gaierror(
                f"offline test guard blocked DNS resolution for {host!r}"
            )
        return _ORIGINALS["getaddrinfo"](host, *args, **kwargs)

    def guarded_gethostbyname(host: Any):
        if not _is_loopback_host(host):
            raise socket.gaierror(
                f"offline test guard blocked DNS resolution for {host!r}"
            )
        return _ORIGINALS["gethostbyname"](host)

    def guarded_gethostbyname_ex(host: Any):
        if not _is_loopback_host(host):
            raise socket.gaierror(
                f"offline test guard blocked DNS resolution for {host!r}"
            )
        return _ORIGINALS["gethostbyname_ex"](host)

    def guarded_gethostbyaddr(address: Any):
        if not _is_loopback_host(address):
            raise socket.herror(
                f"offline test guard blocked reverse DNS for {address!r}"
            )
        return _ORIGINALS["gethostbyaddr"](address)

    def guarded_getnameinfo(sockaddr: Any, flags: int):
        host = sockaddr[0] if isinstance(sockaddr, tuple) and sockaddr else sockaddr
        if not _is_loopback_host(host):
            raise socket.gaierror(
                f"offline test guard blocked reverse DNS for {host!r}"
            )
        return _ORIGINALS["getnameinfo"](sockaddr, flags)

    def _check_address(address: Any) -> None:
        host = address[0] if isinstance(address, tuple) and address else address
        if not _is_loopback_host(host):
            raise OSError(
                errno.EACCES,
                f"offline test guard blocked non-loopback connection to {host!r}",
            )

    def guarded_connect(sock: socket.socket, address: Any):
        _check_address(address)
        return _ORIGINALS["connect"](sock, address)

    def guarded_connect_ex(sock: socket.socket, address: Any):
        _check_address(address)
        return _ORIGINALS["connect_ex"](sock, address)

    def guarded_sendto(sock: socket.socket, data: bytes, *args: Any):
        address = args[-1] if args else None
        if address is not None:
            _check_address(address)
        return _ORIGINALS["sendto"](sock, data, *args)

    socket.getaddrinfo = guarded_getaddrinfo
    socket.gethostbyname = guarded_gethostbyname
    socket.gethostbyname_ex = guarded_gethostbyname_ex
    socket.gethostbyaddr = guarded_gethostbyaddr
    socket.getnameinfo = guarded_getnameinfo
    socket.socket.connect = guarded_connect
    socket.socket.connect_ex = guarded_connect_ex
    socket.socket.sendto = guarded_sendto
    _INSTALLED = True


def is_offline_guard_installed() -> bool:
    return _INSTALLED
