"""
test_config.py — ApiConfig defaults, env parsing, validation (v1.6).

Env parsing is pure (mapping in, config out) — no os.environ mutation.
"""

from decimal import Decimal

from api.config import ApiConfig


class TestApiConfigDefaults:
    def test_defaults(self) -> None:
        cfg = ApiConfig.from_env({})
        assert cfg.host == "127.0.0.1"
        assert cfg.port == 8443
        assert cfg.mode == "paper"
        assert cfg.symbol == "BTCUSDT"
        assert cfg.poll_interval_seconds == 60.0
        assert cfg.token is None
        assert cfg.db_path is None
        assert cfg.log_requests is False
        assert cfg.max_snapshot_age_seconds is None
        assert cfg.max_future_clock_skew_seconds is None

    def test_default_db_paths_follow_runners(self) -> None:
        assert ApiConfig.from_env({}).resolved_db_path().endswith(
            "paper_trading_state.db"
        )
        live = ApiConfig.from_env({"QT_API_MODE": "live", "QT_API_TOKEN": "t"})
        assert live.resolved_db_path().endswith("live_trading_state.db")

    def test_env_overrides(self) -> None:
        cfg = ApiConfig.from_env({
            "QT_API_HOST": "0.0.0.0",
            "QT_API_PORT": "9000",
            "QT_API_SYMBOL": "ETHUSDT",
            "QT_API_POLL_INTERVAL": "30.0",
            "QT_API_WS_HEARTBEAT": "10.0",
            "QT_API_WS_MAX_QUEUE": "50",
            "QT_API_DB_PATH": "C:/tmp/my.db",
            "QT_API_LOG_REQUESTS": "1",
        })
        assert cfg.host == "0.0.0.0"
        assert cfg.port == 9000
        assert cfg.symbol == "ETHUSDT"
        assert cfg.poll_interval_seconds == 30.0
        assert cfg.ws_heartbeat_seconds == 10.0
        assert cfg.ws_max_queue == 50
        assert cfg.resolved_db_path() == "C:/tmp/my.db"
        assert cfg.log_requests is True


class TestApiConfigValidation:
    def test_invalid_mode_rejected(self) -> None:
        try:
            ApiConfig.from_env({"QT_API_MODE": "prod"})
            assert False, "expected ValueError"
        except ValueError as e:
            assert "QT_API_MODE" in str(e)

    def test_mode_case_insensitive(self) -> None:
        cfg = ApiConfig.from_env({"QT_API_MODE": "LIVE", "QT_API_TOKEN": "t"})
        assert cfg.mode == "live"

    def test_live_mode_requires_token(self) -> None:
        try:
            ApiConfig.from_env({"QT_API_MODE": "live"})
            assert False, "expected ValueError"
        except ValueError as e:
            assert "QT_API_TOKEN" in str(e)

    def test_live_mode_accepts_token(self) -> None:
        assert ApiConfig.from_env(
            {"QT_API_MODE": "live", "QT_API_TOKEN": "secret"}
        ).token == "secret"

    def test_port_range_enforced(self) -> None:
        for bad in ("0", "70000", "-1"):
            try:
                ApiConfig.from_env({"QT_API_PORT": bad})
                assert False, f"expected ValueError for port {bad}"
            except ValueError:
                pass

    def test_poll_interval_range_enforced(self) -> None:
        for bad in ("0.5", "7200"):
            try:
                ApiConfig.from_env({"QT_API_POLL_INTERVAL": bad})
                assert False, f"expected ValueError for interval {bad}"
            except ValueError:
                pass

    def test_heartbeat_range_enforced(self) -> None:
        for bad in ("1.0", "600"):
            try:
                ApiConfig.from_env({"QT_API_WS_HEARTBEAT": bad})
                assert False, f"expected ValueError for heartbeat {bad}"
            except ValueError:
                pass

    def test_queue_range_enforced(self) -> None:
        for bad in ("5", "99999"):
            try:
                ApiConfig.from_env({"QT_API_WS_MAX_QUEUE": bad})
                assert False, f"expected ValueError for queue {bad}"
            except ValueError:
                pass

    def test_snapshot_freshness_limits_parse_as_positive_decimals(self) -> None:
        cfg = ApiConfig.from_env({
            "QT_API_MAX_SNAPSHOT_AGE_SECONDS": "12.5",
            "QT_API_MAX_FUTURE_CLOCK_SKEW_SECONDS": "2",
        })
        assert cfg.max_snapshot_age_seconds == Decimal("12.5")
        assert cfg.max_future_clock_skew_seconds == Decimal("2")

    def test_invalid_snapshot_freshness_limits_rejected(self) -> None:
        for key in (
            "QT_API_MAX_SNAPSHOT_AGE_SECONDS",
            "QT_API_MAX_FUTURE_CLOCK_SKEW_SECONDS",
        ):
            for value in ("0", "-1", "NaN", "Infinity", "not-a-number"):
                try:
                    ApiConfig.from_env({key: value})
                    assert False, f"expected ValueError for {key}={value}"
                except ValueError:
                    pass

    def test_non_numeric_port_rejected(self) -> None:
        try:
            ApiConfig.from_env({"QT_API_PORT": "abc"})
            assert False, "expected ValueError"
        except ValueError:
            pass