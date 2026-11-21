"""
api.auth — token authentication and live-mode arming gate (v1.6).

Security contract (plan K):
    - Token check is constant-time (hmac.compare_digest); None never passes.
    - Live mode requires an explicit per-process arm with the exact human
      confirmation phrase — the API equivalent of live_trade.py's gate.
    - The arm resets on session stop (arm gate instance per ApiServer).
"""

import hmac
from typing import Optional

LIVE_ARM_PHRASE = "I understand this uses real money"


def check_token(expected: Optional[str], provided: Optional[str]) -> bool:
    """Constant-time token comparison. Absent token or expected=None -> False."""
    if not expected or not provided:
        return False
    return hmac.compare_digest(str(expected), str(provided))


class LiveArm:
    """
    Per-process live-trading gate.

    - arming requires the exact confirmation phrase (never weakened);
    - arming twice keeps the gate armed (idempotent);
    - reset() disarms (called on session stop / server shutdown).
    """

    def __init__(self) -> None:
        self._armed = False

    def arm(self, phrase: str) -> bool:
        """Arm if phrase matches exactly. Returns whether gate is armed."""
        if hmac.compare_digest(str(phrase), LIVE_ARM_PHRASE):
            self._armed = True
        return self._armed

    @property
    def is_armed(self) -> bool:
        return self._armed

    def reset(self) -> None:
        self._armed = False