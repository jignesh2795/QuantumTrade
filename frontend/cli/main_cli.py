"""
main_cli.py — QuantumTrade command-line interface.

Entry point for the `qt` command.  Aggregates all sub-commands:
  qt bot          Bot management (create / start / stop / list / status)
  qt strategy     Strategy tools (list / backtest / optimize / compare)
  qt mode         Mode ladder management (backtest → paper → live)
  qt analytics    Performance analytics (balance / performance / trades / summary)
  qt quickstart   Full pipeline in one command
  qt status       Live dashboard (alias for python status.py)

Usage:
  python -m frontend.cli.main_cli --help
  python -m frontend.cli.main_cli bot list
  python -m frontend.cli.main_cli strategy optimize --strategy grid
  python -m frontend.cli.main_cli analytics performance

Or via the qt.py shim at project root:
  python qt.py bot list
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import click

ROOT = Path(__file__).parent.parent.parent
sys.path.insert(0, str(ROOT))

from frontend.cli.display import (
    BOLD, CYAN, DIM, GREEN, RED, RESET, YELLOW,
    bold, cyan, dim, error_msg, info_msg, print_logo,
    section, success_msg, warn_msg,
)
from frontend.cli.bot_commands      import bot_group
from frontend.cli.strategy_commands import strategy_group
from frontend.cli.mode_commands     import mode_group
from frontend.cli.analytics_commands import analytics_group
from _version import __version__

# ── Root group ────────────────────────────────────────────────────────────────

CONTEXT_SETTINGS = dict(help_option_names=["-h", "--help"], max_content_width=100)


@click.group(context_settings=CONTEXT_SETTINGS)
@click.version_option(__version__, prog_name="QuantumTrade")
@click.option("--no-logo", is_flag=True, hidden=True)
@click.pass_context
def cli(ctx, no_logo: bool):
    """QuantumTrade — Automated BTC trading system.

    \b
    Workflow:
      1.  qt strategy optimize          Find best strategy params
      2.  qt strategy backtest -s rsi   Verify on 1yr data
      3.  qt mode switch paper          Begin paper trading
      4.  qt mode freeze -s rsi         Lock params
      5.  qt analytics performance      Check paper results (30 days)
      6.  qt mode validate -s rsi       Confirm live-readiness
      7.  qt mode switch live           Go live 🚀

    \b
    Monitoring:
      qt analytics balance
      qt analytics trades
      qt status
    """
    ctx.ensure_object(dict)
    if not no_logo and ctx.invoked_subcommand not in ("--help", "-h", None):
        pass   # logo shown below only for root `qt` with no args


@cli.result_callback()
def process_result(result, **kwargs):
    pass


# ── Register sub-command groups ───────────────────────────────────────────────

cli.add_command(bot_group)
cli.add_command(strategy_group)
cli.add_command(mode_group)
cli.add_command(analytics_group)


# ── Convenience top-level commands ────────────────────────────────────────────

@cli.command("status")
@click.option("--live",     is_flag=True, help="Show live trading state")
@click.option("--watch",    is_flag=True, help="Auto-refresh every N seconds")
@click.option("--interval", default=10,   help="Refresh interval (seconds)")
@click.option("--log",      default=0,    help="Show N audit log entries")
def qt_status(live: bool, watch: bool, interval: int, log: int):
    """Live dashboard — wallet, positions, fills, session P&L.

    Alias for: python status.py [--live] [--watch]
    """
    cmd = [sys.executable, str(ROOT / "status.py")]
    if live:     cmd.append("--live")
    if watch:    cmd += ["--watch", "--interval", str(interval)]
    if log:      cmd += ["--log", str(log)]
    subprocess.run(cmd, cwd=str(ROOT))


@cli.command("quickstart")
@click.option("--skip-data",  is_flag=True, help="Skip data download (use existing CSV)")
@click.option("--force-data", is_flag=True, help="Force re-download / regenerate data")
@click.option("--seed",       default=42,   help="Random seed for synthetic data")
def qt_quickstart(skip_data: bool, force_data: bool, seed: int):
    """Full pipeline: data → optimize → walk-forward → recommend.

    Equivalent to: python quickstart.py [options]
    """
    cmd = [sys.executable, str(ROOT / "quickstart.py")]
    if skip_data:  cmd.append("--skip-data")
    if force_data: cmd.append("--force-data")
    if seed != 42: cmd += ["--seed", str(seed)]
    subprocess.run(cmd, cwd=str(ROOT))


@cli.command("test")
@click.option("--fast", is_flag=True, help="Skip slow integration tests")
def qt_test(fast: bool):
    """Run the full test suite."""
    cmd = [sys.executable, str(ROOT / "run_tests.py")]
    if fast: cmd.append("--fast")
    subprocess.run(cmd, cwd=str(ROOT))


# ── Invocation ────────────────────────────────────────────────────────────────

def _show_welcome() -> None:
    """Show logo + quick-help when `qt` is invoked with no args."""
    print_logo()
    print(f"  {bold('Commands:')}")
    print(f"  {cyan('qt strategy optimize')}     {dim('Find best strategy parameters')}")
    print(f"  {cyan('qt strategy backtest -s rsi')} {dim('Backtest with specific params')}")
    print(f"  {cyan('qt mode status')}           {dim('Check current trading mode')}")
    print(f"  {cyan('qt analytics balance')}     {dim('Current wallet balance')}")
    print(f"  {cyan('qt analytics performance')} {dim('P&L, Sharpe, drawdown')}")
    print(f"  {cyan('qt bot list')}              {dim('All configured bots')}")
    print(f"  {cyan('qt quickstart')}            {dim('Full pipeline: data → validate → recommend')}")
    print(f"  {cyan('qt status')}                {dim('Live terminal dashboard')}")
    print(f"\n  {dim('Use  qt <command> --help  for details.')}\n")


class _DefaultHelpGroup(click.Group):
    """Show welcome screen when invoked with no arguments."""

    def invoke(self, ctx):
        if not ctx.protected_args and not ctx.args:
            _show_welcome()
            return
        super().invoke(ctx)


# Re-apply the custom group class
cli.__class__ = _DefaultHelpGroup


if __name__ == "__main__":
    cli()
