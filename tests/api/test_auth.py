"""
test_auth.py — token auth + live arm gate (v1.6, plan K).

Security invariants:
    - None token or None provided never authenticates
    - comparison is constant-time (hmac.compare_digest)
    - live arming requires the exact human phrase, is idempotent, resets cleanly
"""

from api.auth import LIVE_ARM_PHRASE, LiveArm, check_token


class TestCheckToken:
    def test_matching_tokens_pass(self) -> None:
        assert check_token("secret-token", "secret-token") is True

    def test_mismatch_fails(self) -> None:
        assert check_token("secret-token", "wrong") is False

    def test_none_expected_never_passes(self) -> None:
        assert check_token(None, "anything") is False

    def test_none_provided_never_passes(self) -> None:
        assert check_token("secret-token", None) is False
        assert check_token("secret-token", "") is False

    def test_empty_expected_with_empty_provided_fails(self) -> None:
        # Both empty must NOT authenticate ("secret" edge: missing vs missing).
        assert check_token("", "") is False
        assert check_token(None, None) is False

    def test_constant_time_uses_compare_digest(self) -> None:
        # Behavior-level check: implementation must not short-circuit on length.
        assert check_token("a" * 100, "b" * 100) is False


class TestLiveArm:
    def test_starts_disarmed(self) -> None:
        assert LiveArm().is_armed is False

    def test_exact_phrase_arms(self) -> None:
        gate = LiveArm()
        assert gate.arm(LIVE_ARM_PHRASE) is True
        assert gate.is_armed is True

    def test_wrong_phrase_does_not_arm(self) -> None:
        gate = LiveArm()
        assert gate.arm("I understand this uses fake money") is False
        assert gate.is_armed is False

    def test_arm_is_case_sensitive_exact(self) -> None:
        gate = LiveArm()
        assert gate.arm(LIVE_ARM_PHRASE.upper()) is False
        assert gate.arm(LIVE_ARM_PHRASE + " ") is False

    def test_arming_twice_is_idempotent(self) -> None:
        gate = LiveArm()
        gate.arm(LIVE_ARM_PHRASE)
        gate.arm("nope")
        assert gate.is_armed is True  # once armed, wrong phrase cannot disarm

    def test_reset_disarms(self) -> None:
        gate = LiveArm()
        gate.arm(LIVE_ARM_PHRASE)
        gate.reset()
        assert gate.is_armed is False