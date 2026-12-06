"""WP-0 offline test-harness guard verification."""

import subprocess
import sys

from tests.support.offline_network_guard import _is_loopback_host


class TestOfflineNetworkGuard:
    def test_loopback_classification(self):
        assert _is_loopback_host("127.0.0.1")
        assert _is_loopback_host("::1")
        assert _is_loopback_host("localhost")
        assert not _is_loopback_host("example.com")
        assert not _is_loopback_host("8.8.8.8")

    def test_guard_blocks_external_dns_and_tcp_before_network_access(self):
        code = r'''
import errno, socket
from tests.support.offline_network_guard import install_offline_network_guard
install_offline_network_guard()
for lookup in (
    lambda: socket.getaddrinfo("example.com", 443),
    lambda: socket.gethostbyname("example.com"),
    lambda: socket.gethostbyaddr("203.0.113.10"),
):
    try:
        lookup()
        raise SystemExit("external DNS was not blocked")
    except (socket.gaierror, socket.herror):
        pass
sock = socket.socket()
try:
    sock.connect(("203.0.113.10", 443))
    raise SystemExit("non-loopback TCP was not blocked")
except OSError as exc:
    if exc.errno != errno.EACCES:
        raise
finally:
    sock.close()
udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
try:
    udp.sendto(b"x", ("203.0.113.10", 53))
    raise SystemExit("non-loopback UDP was not blocked")
except OSError as exc:
    if exc.errno != errno.EACCES:
        raise
finally:
    udp.close()
'''
        completed = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=False
        )
        assert completed.returncode == 0, completed.stdout + completed.stderr
