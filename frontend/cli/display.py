"""
display.py — ANSI terminal formatting utilities for the QuantumTrade CLI.

Provides Rich-like capabilities (tables, panels, coloured text, progress)
without a network install.  All output adapts to terminal width.

Colour palette:
  GREEN / RED / YELLOW / BLUE / CYAN / MAGENTA — standard 256-ish
  BOLD / DIM / RESET
"""

from __future__ import annotations

import os
import shutil
import sys
from decimal import Decimal
from typing import Any

# ── Colour escapes ────────────────────────────────────────────────────────────
_NO_COLOR = not sys.stdout.isatty() or os.getenv("NO_COLOR")

def _c(code: str) -> str:
    return "" if _NO_COLOR else code

GREEN   = _c("\033[92m")
RED     = _c("\033[91m")
YELLOW  = _c("\033[93m")
BLUE    = _c("\033[94m")
CYAN    = _c("\033[96m")
MAGENTA = _c("\033[95m")
BOLD    = _c("\033[1m")
DIM     = _c("\033[2m")
RESET   = _c("\033[0m")
CLEAR   = _c("\033[2J\033[H")

def col(text: str, colour: str) -> str:
    return f"{colour}{text}{RESET}"

def green(t: str) -> str:  return col(t, GREEN)
def red(t: str) -> str:    return col(t, RED)
def yellow(t: str) -> str: return col(t, YELLOW)
def blue(t: str) -> str:   return col(t, BLUE)
def cyan(t: str) -> str:   return col(t, CYAN)
def bold(t: str) -> str:   return col(t, BOLD)
def dim(t: str) -> str:    return col(t, DIM)

def pct_col(value: float) -> str:
    """Colour-code a percentage: green positive, red negative, dim zero."""
    sign = "+" if value > 0 else ""
    s = f"{sign}{value:.2f}%"
    if value > 0:   return green(s)
    if value < 0:   return red(s)
    return dim(s)

def money(value: Decimal | float, symbol: str = "$") -> str:
    return f"{symbol}{float(value):,.2f}"

def terminal_width() -> int:
    return shutil.get_terminal_size((80, 24)).columns

# ── Panels ───────────────────────────────────────────────────────────────────

def panel(title: str, body: str, width: int | None = None, colour: str = BLUE) -> str:
    """Return a bordered panel with centred title."""
    w = width or min(terminal_width(), 90)
    inner = w - 2
    top    = f"{colour}┌{'─' * inner}┐{RESET}"
    ttl    = f" {bold(title)} "
    pad_l  = (inner - len(title) - 2) // 2
    pad_r  = inner - len(title) - 2 - pad_l
    mid    = f"{colour}│{RESET}{' ' * pad_l}{bold(title)}{' ' * pad_r}{colour}│{RESET}"
    div    = f"{colour}├{'─' * inner}┤{RESET}"
    bottom = f"{colour}└{'─' * inner}┘{RESET}"

    body_lines = []
    for line in body.splitlines():
        stripped = _strip_ansi(line)
        visible_len = len(stripped)
        padding = inner - 1 - visible_len
        padding = max(padding, 0)
        body_lines.append(f"{colour}│{RESET} {line}{' ' * padding}{colour}│{RESET}")

    return "\n".join([top, mid, div] + body_lines + [bottom])


def _strip_ansi(s: str) -> str:
    """Remove ANSI escape codes to measure true visible length."""
    import re
    return re.sub(r"\033\[[0-9;]*m", "", s)


def section(title: str, colour: str = CYAN) -> str:
    w = min(terminal_width(), 90)
    bar = "─" * (w - len(title) - 3)
    return f"\n{colour}{bold(title)}{RESET} {dim(bar)}"


# ── Tables ────────────────────────────────────────────────────────────────────

class Table:
    """Simple columnar table with ANSI formatting.

    Usage::
        t = Table("Strategy", "Return", "Sharpe", "Trades")
        t.add_row("SMA_12_60", green("+1.76%"), "0.187", "6")
        print(t.render())
    """

    def __init__(self, *headers: str, title: str | None = None) -> None:
        self.headers = list(headers)
        self.rows: list[list[str]] = []
        self.title = title

    def add_row(self, *cells: Any) -> None:
        self.rows.append([str(c) for c in cells])

    def render(self) -> str:
        # Compute column widths from visible text
        visible_h = [len(_strip_ansi(h)) for h in self.headers]
        col_widths = list(visible_h)
        for row in self.rows:
            for i, cell in enumerate(row):
                if i < len(col_widths):
                    col_widths[i] = max(col_widths[i], len(_strip_ansi(cell)))

        def fmt_cell(text: str, width: int, right: bool = False) -> str:
            pad = width - len(_strip_ansi(text))
            if right:
                return " " * pad + text
            return text + " " * pad

        sep = f"  {'  '.join('─' * w for w in col_widths)}"
        right_cols = {i for i, h in enumerate(self.headers)
                      if h.strip().lstrip("+-") in ("Return%", "Return", "Sharpe",
                                                     "MaxDD%", "Trades", "Balance",
                                                     "P&L", "P&L%", "Value", "Qty",
                                                     "Count", "Consistency", "Degradation")}

        lines: list[str] = []
        if self.title:
            lines.append(bold(self.title))
        # Header row
        header_cells = [
            fmt_cell(bold(h), col_widths[i], i in right_cols)
            for i, h in enumerate(self.headers)
        ]
        lines.append(f"  {'  '.join(header_cells)}")
        lines.append(sep)
        for row in self.rows:
            padded = row + [""] * (len(self.headers) - len(row))
            cells = [
                fmt_cell(padded[i], col_widths[i], i in right_cols)
                for i in range(len(self.headers))
            ]
            lines.append(f"  {'  '.join(cells)}")

        return "\n".join(lines)


# ── Spinner / progress ────────────────────────────────────────────────────────

def spinner_msg(msg: str) -> None:
    """Print a status line. Overwrites on next call."""
    print(f"\r  {CYAN}⠿{RESET} {msg} …", end="", flush=True)


def done_msg(msg: str) -> None:
    print(f"\r  {GREEN}✔{RESET} {msg}{' ' * 20}")


def error_msg(msg: str) -> None:
    print(f"\n  {RED}✘{RESET} {msg}\n")


def warn_msg(msg: str) -> None:
    print(f"  {YELLOW}⚠{RESET}  {msg}")


def info_msg(msg: str) -> None:
    print(f"  {BLUE}ℹ{RESET}  {msg}")


def success_msg(msg: str) -> None:
    print(f"  {GREEN}✔{RESET}  {msg}")

from _version import __version__

# ── Header banner ─────────────────────────────────────────────────────────────

LOGO = f"""\
{CYAN}{BOLD}
  ██████╗ ██╗   ██╗ █████╗ ███╗   ██╗████████╗██╗   ██╗███╗   ███╗
 ██╔═══██╗██║   ██║██╔══██╗████╗  ██║╚══██╔══╝██║   ██║████╗ ████║
 ██║   ██║██║   ██║███████║██╔██╗ ██║   ██║   ██║   ██║██╔████╔██║
 ██║▄▄ ██║██║   ██║██╔══██║██║╚██╗██║   ██║   ██║   ██║██║╚██╔╝██║
 ╚██████╔╝╚██████╔╝██║  ██║██║ ╚████║   ██║   ╚██████╔╝██║ ╚═╝ ██║
  ╚══▀▀═╝  ╚═════╝ ╚═╝  ╚═╝╚═╝  ╚═══╝   ╚═╝    ╚═════╝ ╚═╝     ╚═╝
{RESET}{DIM}  Automated BTC Trading  |  v{__version__}  |  type  qt --help  to begin{RESET}
"""


def print_logo() -> None:
    print(LOGO)
