"""
test_cli.py — Tests for QuantumTrade CLI interface (Phase 6).

Designed to run with the custom run_tests.py runner (no pytest fixtures).
Uses tempfile and manual module patching instead of monkeypatch/tmp_path.
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))

from click.testing import CliRunner as _CR

def _runner():
    return _CR()


class TestDisplay:
    def test_import(self):
        from frontend.cli.display import GREEN, RED, RESET, bold, pct_col, money, Table, panel
        assert GREEN is not None

    def test_pct_col_positive(self):
        from frontend.cli.display import pct_col, _strip_ansi
        assert "+5.00%" in _strip_ansi(pct_col(5.0))

    def test_pct_col_negative(self):
        from frontend.cli.display import pct_col, _strip_ansi
        assert "-2.50%" in _strip_ansi(pct_col(-2.5))

    def test_pct_col_zero(self):
        from frontend.cli.display import pct_col, _strip_ansi
        assert "0.00%" in _strip_ansi(pct_col(0.0))

    def test_money(self):
        from frontend.cli.display import money
        assert money(14.0)    == "$14.00"
        assert money(1234.56) == "$1,234.56"
        assert money(0.0)     == "$0.00"

    def test_strip_ansi(self):
        from frontend.cli.display import _strip_ansi
        assert _strip_ansi("\033[92mHello\033[0m World") == "Hello World"

    def test_table_renders(self):
        from frontend.cli.display import Table, _strip_ansi
        t = Table("Strategy", "Return", "Trades")
        t.add_row("SMA_12_60", "+1.76%", "6")
        t.add_row("RSI_21_25_70", "+5.18%", "10")
        rendered = _strip_ansi(t.render())
        assert "SMA_12_60"    in rendered
        assert "RSI_21_25_70" in rendered
        assert "Strategy"     in rendered

    def test_table_empty_headers_still_render(self):
        from frontend.cli.display import Table
        t = Table("Col1", "Col2")
        rendered = t.render()
        assert "Col1" in rendered

    def test_panel_renders(self):
        from frontend.cli.display import panel, _strip_ansi
        result = _strip_ansi(panel("Test Title", "Line one\nLine two"))
        assert "Test Title" in result
        assert "Line one"   in result
        assert "Line two"   in result

    def test_section_renders(self):
        from frontend.cli.display import section, _strip_ansi
        assert "My Section" in _strip_ansi(section("My Section"))

    def test_table_title(self):
        from frontend.cli.display import Table, _strip_ansi
        t = Table("A", "B", title="My Table")
        t.add_row("x", "y")
        assert "My Table" in _strip_ansi(t.render())

    def test_bold_dim_wrappers(self):
        from frontend.cli.display import bold, dim, _strip_ansi
        assert _strip_ansi(bold("hello")) == "hello"
        assert _strip_ansi(dim("world"))  == "world"


class TestMainCLI:
    def test_import(self):
        from frontend.cli.main_cli import cli
        assert cli is not None

    def test_version(self):
        from frontend.cli.main_cli import cli
        from _version import __version__
        r = _runner().invoke(cli, ["--version"])
        assert r.exit_code == 0
        assert __version__ in r.output

    def test_help(self):
        from frontend.cli.main_cli import cli
        r = _runner().invoke(cli, ["--help"])
        assert r.exit_code == 0
        for kw in ["strategy", "bot", "mode", "analytics"]:
            assert kw in r.output

    def test_subcommands_registered(self):
        from frontend.cli.main_cli import cli
        names = [c.name for c in cli.commands.values()]
        for expected in ["bot", "strategy", "mode", "analytics", "status", "quickstart", "test"]:
            assert expected in names, f"'{expected}' not in CLI commands"

    def test_bot_help(self):
        from frontend.cli.main_cli import cli
        assert _runner().invoke(cli, ["bot", "--help"]).exit_code == 0

    def test_strategy_help(self):
        from frontend.cli.main_cli import cli
        assert _runner().invoke(cli, ["strategy", "--help"]).exit_code == 0

    def test_mode_help(self):
        from frontend.cli.main_cli import cli
        assert _runner().invoke(cli, ["mode", "--help"]).exit_code == 0

    def test_analytics_help(self):
        from frontend.cli.main_cli import cli
        assert _runner().invoke(cli, ["analytics", "--help"]).exit_code == 0


class TestBotCommands:
    def _ctx(self):
        """Return (module, tmp_path, saved_originals) context manager."""
        return tempfile.TemporaryDirectory()

    def _apply(self, bc, tmp):
        tmp_path = Path(tmp)
        orig = (bc.BOTS_DIR, bc.PIDS_DIR)
        bc.BOTS_DIR = tmp_path / "bots"
        bc.PIDS_DIR = tmp_path / "pids"
        return orig

    def _revert(self, bc, orig):
        bc.BOTS_DIR, bc.PIDS_DIR = orig

    def test_import(self):
        from frontend.cli.bot_commands import bot_group
        assert bot_group is not None

    def test_bot_list_empty(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            try:
                r = _runner().invoke(bc.bot_group, ["list"])
                assert r.exit_code == 0
                assert "no bots" in r.output.lower() or "configure" in r.output.lower()
            finally:
                self._revert(bc, orig)

    def test_bot_create_sma(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            try:
                r = _runner().invoke(bc.bot_group, ["create",
                    "--name", "test_bot", "--strategy", "sma",
                    "--mode", "paper", "--balance", "14.0",
                ], input="12\n60\n")
                assert r.exit_code == 0, f"Output: {r.output}"
                cfg = json.loads((bc.BOTS_DIR / "test_bot.json").read_text())
                assert cfg["name"] == "test_bot"
                assert cfg["params"]["fast"] == 12
                assert cfg["params"]["slow"] == 60
            finally:
                self._revert(bc, orig)

    def test_bot_create_grid(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            try:
                r = _runner().invoke(bc.bot_group, ["create",
                    "--name", "grid_bot", "--strategy", "grid",
                    "--mode", "paper", "--balance", "14.0",
                ], input="1.5\n")
                assert r.exit_code == 0
                cfg = json.loads((bc.BOTS_DIR / "grid_bot.json").read_text())
                assert cfg["params"]["grid_pct"] == 1.5
            finally:
                self._revert(bc, orig)

    def test_bot_create_dca(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            try:
                r = _runner().invoke(bc.bot_group, ["create",
                    "--name", "dca_bot", "--strategy", "dca",
                    "--mode", "paper", "--balance", "14.0",
                ], input="24\n2.0\n")
                assert r.exit_code == 0
                cfg = json.loads((bc.BOTS_DIR / "dca_bot.json").read_text())
                assert cfg["params"]["buy_interval"] == 24
                assert cfg["params"]["profit_pct"] == 2.0
            finally:
                self._revert(bc, orig)

    def test_bot_status_missing(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            try:
                r = _runner().invoke(bc.bot_group, ["status", "nonexistent"])
                assert r.exit_code == 0
                assert "not found" in r.output.lower()
            finally:
                self._revert(bc, orig)

    def test_bot_stop_no_pid(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            try:
                r = _runner().invoke(bc.bot_group, ["stop", "ghost_bot"])
                assert r.exit_code == 0
            finally:
                self._revert(bc, orig)

    def test_bot_create_duplicate(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            bc.BOTS_DIR.mkdir(parents=True, exist_ok=True)
            try:
                (bc.BOTS_DIR / "dup_bot.json").write_text(json.dumps({"name": "dup_bot"}))
                r = _runner().invoke(bc.bot_group, ["create",
                    "--name", "dup_bot", "--strategy", "sma",
                    "--mode", "paper", "--balance", "14.0",
                ], input="12\n60\n")
                assert r.exit_code == 0
                assert "already exists" in r.output.lower()
            finally:
                self._revert(bc, orig)

    def test_bot_list_shows_created(self):
        import frontend.cli.bot_commands as bc
        with self._ctx() as tmp:
            orig = self._apply(bc, tmp)
            bc.BOTS_DIR.mkdir(parents=True, exist_ok=True)
            bc.PIDS_DIR.mkdir(parents=True, exist_ok=True)
            try:
                cfg = {"name": "my_bot", "strategy": "grid", "mode": "paper",
                       "symbol": "BTCUSDT", "balance": 14.0, "params": {"grid_pct": 1.0}}
                (bc.BOTS_DIR / "my_bot.json").write_text(json.dumps(cfg))
                r = _runner().invoke(bc.bot_group, ["list"])
                assert r.exit_code == 0
                assert "my_bot" in r.output
                assert "grid" in r.output
            finally:
                self._revert(bc, orig)

    def test_is_running_bad_pid(self):
        from frontend.cli.bot_commands import _is_running
        assert _is_running(999999999) is False


class TestStrategyCommands:
    def test_import(self):
        from frontend.cli.strategy_commands import strategy_group, STRATEGIES
        assert strategy_group is not None
        assert len(STRATEGIES) == 6

    def test_all_strategy_keys(self):
        from frontend.cli.strategy_commands import STRATEGIES
        assert set(STRATEGIES.keys()) == {"sma", "rsi", "macd", "bollinger", "grid", "dca"}

    def test_each_strategy_has_required_fields(self):
        from frontend.cli.strategy_commands import STRATEGIES
        for key, info in STRATEGIES.items():
            for field in ("name", "description", "params", "risk", "best_for"):
                assert field in info, f"{key} missing '{field}'"

    def test_strategy_list(self):
        from frontend.cli.strategy_commands import strategy_group
        r = _runner().invoke(strategy_group, ["list"])
        assert r.exit_code == 0
        for s in ["sma", "rsi", "grid"]:
            assert s in r.output.lower()

    def test_strategy_list_verbose(self):
        from frontend.cli.strategy_commands import strategy_group
        r = _runner().invoke(strategy_group, ["list", "--verbose"])
        assert r.exit_code == 0
        for key in ["SMA", "RSI", "MACD", "BOLLINGER", "GRID", "DCA"]:
            assert key in r.output

    def test_parse_backtest_output(self):
        from frontend.cli.strategy_commands import _parse_backtest_output
        sample = "  Return:    +1.76%\n  Sharpe:    0.187\n  Max DD:    1.49%\n  Trades:    6"
        m = _parse_backtest_output(sample)
        assert abs(m.get("return_pct", 0) - 1.76) < 0.01
        assert abs(m.get("sharpe", 0) - 0.187) < 0.001
        assert m.get("trades") == 6

    def test_parse_empty_output(self):
        from frontend.cli.strategy_commands import _parse_backtest_output
        assert isinstance(_parse_backtest_output(""), dict)

    def test_strategy_params_have_defaults(self):
        from frontend.cli.strategy_commands import STRATEGIES
        for key, info in STRATEGIES.items():
            for pname, pinfo in info["params"].items():
                assert len(pinfo) == 3, f"{key}.{pname} should be (type, default, desc)"
                _, default, _ = pinfo
                assert default is not None

    def test_risk_values_valid(self):
        from frontend.cli.strategy_commands import STRATEGIES
        valid = {"Low", "Medium", "Medium-High", "High"}
        for key, info in STRATEGIES.items():
            assert info["risk"] in valid, f"{key}.risk = '{info['risk']}' not in {valid}"


class TestModeCommands:
    def _patch(self, mc, tmp_path: Path):
        orig = (mc.DATA_DIR, mc.MODE_FILE, mc.PAPER_DB, mc.LIVE_DB)
        mc.DATA_DIR  = tmp_path
        mc.MODE_FILE = tmp_path / "mode_config.json"
        mc.PAPER_DB  = tmp_path / "paper.db"
        mc.LIVE_DB   = tmp_path / "live.db"
        return orig

    def _restore(self, mc, orig):
        mc.DATA_DIR, mc.MODE_FILE, mc.PAPER_DB, mc.LIVE_DB = orig

    def test_import(self):
        from frontend.cli.mode_commands import mode_group
        assert mode_group is not None

    def test_load_default_config(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                cfg = mc._load_mode_cfg()
                assert cfg["current_mode"] == "backtest"
                assert cfg["paper_frozen"] is False
            finally:
                self._restore(mc, orig)

    def test_save_load_roundtrip(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                cfg = mc._load_mode_cfg()
                cfg["current_mode"] = "paper"
                cfg["paper_frozen"] = True
                mc._save_mode_cfg(cfg)
                reloaded = mc._load_mode_cfg()
                assert reloaded["current_mode"] == "paper"
                assert reloaded["paper_frozen"] is True
            finally:
                self._restore(mc, orig)

    def test_mode_status_shows_backtest(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                r = _runner().invoke(mc.mode_group, ["status"])
                assert r.exit_code == 0
                assert "backtest" in r.output.lower() or "BACKTEST" in r.output
            finally:
                self._restore(mc, orig)

    def test_switch_paper(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                r = _runner().invoke(mc.mode_group, ["switch", "paper"])
                assert r.exit_code == 0
                assert mc._load_mode_cfg()["current_mode"] == "paper"
            finally:
                self._restore(mc, orig)

    def test_switch_records_history(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                _runner().invoke(mc.mode_group, ["switch", "paper"])
                cfg = mc._load_mode_cfg()
                assert len(cfg["history"]) == 1
                assert cfg["history"][0]["from"] == "backtest"
                assert cfg["history"][0]["to"]   == "paper"
            finally:
                self._restore(mc, orig)

    def test_skip_level_blocked(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                r = _runner().invoke(mc.mode_group, ["switch", "live"])
                assert r.exit_code == 0
                assert "Cannot jump" in r.output
                assert mc._load_mode_cfg()["current_mode"] == "backtest"
            finally:
                self._restore(mc, orig)

    def test_force_skip_level(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                r = _runner().invoke(mc.mode_group, ["switch", "live", "--force"])
                assert r.exit_code == 0
                assert mc._load_mode_cfg()["current_mode"] == "live"
            finally:
                self._restore(mc, orig)

    def test_freeze_already_frozen(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                cfg = mc._load_mode_cfg()
                cfg["paper_frozen"] = True
                cfg["frozen_params"] = {"strategy": "rsi", "period": 21}
                mc._save_mode_cfg(cfg)
                r = _runner().invoke(mc.mode_group, ["freeze"])
                assert r.exit_code == 0
                assert "already frozen" in r.output.lower()
            finally:
                self._restore(mc, orig)

    def test_same_mode_noop(self):
        import frontend.cli.mode_commands as mc
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(mc, Path(tmp))
            try:
                r = _runner().invoke(mc.mode_group, ["switch", "backtest"])
                assert r.exit_code == 0
                assert "already" in r.output.lower()
            finally:
                self._restore(mc, orig)

    def test_modes_constant(self):
        from frontend.cli.mode_commands import MODES
        assert MODES == ["backtest", "paper", "live"]


class TestAnalyticsCommands:
    def _patch(self, ac, tmp_path: Path):
        orig = (ac.PAPER_DB, ac.LIVE_DB)
        ac.PAPER_DB = tmp_path / "paper.db"
        ac.LIVE_DB  = tmp_path / "live.db"
        return orig

    def _restore(self, ac, orig):
        ac.PAPER_DB, ac.LIVE_DB = orig

    def test_import(self):
        from frontend.cli.analytics_commands import analytics_group
        assert analytics_group is not None

    def test_balance_no_db(self):
        import frontend.cli.analytics_commands as ac
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(ac, Path(tmp))
            try:
                r = _runner().invoke(ac.analytics_group, ["balance"])
                assert r.exit_code == 0
            finally:
                self._restore(ac, orig)

    def test_trades_no_db(self):
        import frontend.cli.analytics_commands as ac
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(ac, Path(tmp))
            try:
                r = _runner().invoke(ac.analytics_group, ["trades"])
                assert r.exit_code == 0
            finally:
                self._restore(ac, orig)

    def test_performance_no_db(self):
        import frontend.cli.analytics_commands as ac
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(ac, Path(tmp))
            try:
                r = _runner().invoke(ac.analytics_group, ["performance"])
                assert r.exit_code == 0
            finally:
                self._restore(ac, orig)

    def test_summary_no_db(self):
        import frontend.cli.analytics_commands as ac
        with tempfile.TemporaryDirectory() as tmp:
            orig = self._patch(ac, Path(tmp))
            try:
                r = _runner().invoke(ac.analytics_group, ["summary"])
                assert r.exit_code == 0
            finally:
                self._restore(ac, orig)

    def test_fill_pnl_empty(self):
        from frontend.cli.analytics_commands import _fill_pnl
        u, p, lst = _fill_pnl([])
        assert u == 0.0 and p == 0.0 and lst == []

    def test_fill_pnl_profit(self):
        from frontend.cli.analytics_commands import _fill_pnl
        fills = [
            {"metadata": json.dumps({"side": "BUY",  "filled_quantity": "0.001", "price": "40000"}),
             "recorded_at": "2024-01-01T10:00:00"},
            {"metadata": json.dumps({"side": "SELL", "filled_quantity": "0.001", "price": "41000"}),
             "recorded_at": "2024-01-01T12:00:00"},
        ]
        _, _, lst = _fill_pnl(fills)
        assert len(lst) == 1
        assert abs(lst[0]["pnl"] - 1.0) < 0.001
        assert lst[0]["pnl_pct"] > 0

    def test_fill_pnl_loss(self):
        from frontend.cli.analytics_commands import _fill_pnl
        fills = [
            {"metadata": json.dumps({"side": "BUY",  "filled_quantity": "0.001", "price": "42000"}),
             "recorded_at": "2024-01-01T10:00:00"},
            {"metadata": json.dumps({"side": "SELL", "filled_quantity": "0.001", "price": "41000"}),
             "recorded_at": "2024-01-01T12:00:00"},
        ]
        _, _, lst = _fill_pnl(fills)
        assert lst[0]["pnl"] < 0

    def test_fill_pnl_three_pairs(self):
        from frontend.cli.analytics_commands import _fill_pnl
        fills = []
        for i in range(3):
            fills.append({"metadata": json.dumps({"side": "BUY",  "filled_quantity": "0.001", "price": str(40000 + i*100)}),
                          "recorded_at": f"2024-01-0{i+1}T10:00:00"})
            fills.append({"metadata": json.dumps({"side": "SELL", "filled_quantity": "0.001", "price": str(40500 + i*100)}),
                          "recorded_at": f"2024-01-0{i+1}T12:00:00"})
        _, _, lst = _fill_pnl(fills)
        assert len(lst) == 3
        for t in lst:
            assert abs(t["pnl"] - 0.5) < 0.01

    def test_fill_pnl_unpaired_buy(self):
        from frontend.cli.analytics_commands import _fill_pnl
        fills = [
            {"metadata": json.dumps({"side": "BUY",  "filled_quantity": "0.001", "price": "40000"}),
             "recorded_at": "2024-01-01T10:00:00"},
            {"metadata": json.dumps({"side": "SELL", "filled_quantity": "0.001", "price": "41000"}),
             "recorded_at": "2024-01-01T12:00:00"},
            {"metadata": json.dumps({"side": "BUY",  "filled_quantity": "0.001", "price": "41500"}),
             "recorded_at": "2024-01-01T14:00:00"},
        ]
        _, _, lst = _fill_pnl(fills)
        assert len(lst) == 1


class TestCLIIntegration:
    def test_qt_py_help(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "qt.py"), "--help"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=15)
        assert r.returncode == 0
        assert "strategy" in r.stdout.lower()

    def test_qt_strategy_list(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "qt.py"), "strategy", "list"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=15)
        assert r.returncode == 0
        for s in ["sma", "rsi", "grid", "dca"]:
            assert s in r.stdout.lower()

    def test_qt_bot_list(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "qt.py"), "bot", "list"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=15)
        assert r.returncode == 0

    def test_qt_analytics_balance(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "qt.py"), "analytics", "balance"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=15)
        assert r.returncode == 0

    def test_qt_mode_status(self):
        import subprocess
        r = subprocess.run([sys.executable, str(ROOT / "qt.py"), "mode", "status"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=15)
        assert r.returncode == 0

    def test_qt_version(self):
        import subprocess
        from _version import __version__
        r = subprocess.run([sys.executable, str(ROOT / "qt.py"), "--version"],
                           cwd=str(ROOT), capture_output=True, text=True, timeout=15)
        assert r.returncode == 0
        assert __version__ in r.stdout
