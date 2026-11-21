"""
tests/test_version.py — Release audit and version verification tests (v1.6 Step 10).

Covers:
    - Canonical version is 1.6.0 across _version.py and pyproject.toml.
    - EventBusBridge subscription lifecycle and idempotency (no duplicate handlers on start/stop/start).
"""

from pathlib import Path
from _version import __version__
from core.events.event_bus import EventBus
from api.websocket.bridge import EventBusBridge
from api.websocket.manager import ConnectionManager


class TestVersionAndReleaseInvariants:
    def test_canonical_version_is_1_6_0(self):
        assert __version__ == "1.6.0"

    def test_pyproject_toml_version_matches(self):
        pyproject_path = Path(__file__).parent.parent / "pyproject.toml"
        assert pyproject_path.exists()
        content = pyproject_path.read_text(encoding="utf-8")
        assert f'version = "{__version__}"' in content

    def test_bridge_lifecycle_restart_does_not_duplicate_subscriptions(self):
        event_bus = EventBus()
        manager = ConnectionManager()
        bridge = EventBusBridge(event_bus, manager)

        # Baseline: initial handlers count for WalletDebited
        initial_count = len(event_bus._handlers.get("WalletDebited", []))

        # First start
        bridge.start()
        assert len(event_bus._handlers.get("WalletDebited", [])) == initial_count + 1

        # Second start (idempotent - no duplicate handlers)
        bridge.start()
        assert len(event_bus._handlers.get("WalletDebited", [])) == initial_count + 1

        # Stop (unsubscribes cleanly)
        bridge.stop()
        assert len(event_bus._handlers.get("WalletDebited", [])) == initial_count

        # Second stop (idempotent)
        bridge.stop()
        assert len(event_bus._handlers.get("WalletDebited", [])) == initial_count

        # Re-start (exactly 1 handler)
        bridge.start()
        assert len(event_bus._handlers.get("WalletDebited", [])) == initial_count + 1
        bridge.stop()
