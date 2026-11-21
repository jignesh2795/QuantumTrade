"""
report.py — Generate an HTML backtest report with equity curves.

Runs all strategies through the backtester and produces a self-contained
HTML file you can open in any browser. No external dependencies needed —
everything is rendered with inline SVG and CSS.

Features:
  - Ranked summary table (Sharpe, Return, Max Drawdown, Win Rate)
  - Interactive equity curve chart showing all strategies
  - Colour-coded by performance (green = profitable, red = losing)
  - Price chart of the underlying asset
  - Exportable — single file, no server needed

Usage:
    python report.py                              # uses data/BTCUSDT_1h.csv
    python report.py --csv path/to/data.csv       # custom data
    python report.py --out my_report.html         # custom output path
    python report.py --top 10                     # show only top 10 strategies
    python report.py --candles 2000               # limit candle count

Output:
    reports/backtest_YYYY-MM-DD_HH-MM.html
"""

import argparse
import json
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

from compare_strategies import build_strategies, build_fresh_pipeline
from core.analytics.performance_metrics import calculate_metrics
from modules.data.loader import generate_synthetic_snapshots, load_csv
from _version import __version__

# ─── Data collection ──────────────────────────────────────────────────────────

def run_all_strategies(snapshots, initial_balance=Decimal("14")):
    """Run every strategy and return results with equity curves."""
    strategies = build_strategies("BTCUSDT")
    results = []

    print(f"Running {len(strategies)} strategies on {len(snapshots)} candles...")

    # Build price series from snapshots (for the background price chart)
    price_series = [float(s.last_trade_price) for s in snapshots]

    for strategy in strategies:
        runner = build_fresh_pipeline(initial_balance, strategy)
        result = runner.run(snapshots)
        metrics = calculate_metrics(result)

        # Normalise equity curve to percentage of starting balance
        curve = [float(v) for v in result.equity_curve]

        results.append({
            "name":          strategy.strategy_id,
            "return_pct":    float(result.return_pct),
            "pnl":           float(result.total_pnl),
            "trades":        result.trades,
            "max_dd":        float(metrics.max_drawdown_pct) if metrics.max_drawdown_pct else 0,
            "sharpe":        float(metrics.sharpe_ratio) if metrics.sharpe_ratio else 0,
            "win_rate":      float(metrics.win_rate_pct) if metrics.win_rate_pct else 0,
            "profit_factor": float(metrics.profit_factor) if metrics.profit_factor else 0,
            "end_balance":   float(result.end_balance),
            "equity_curve":  curve,
        })

    results.sort(key=lambda r: r["sharpe"], reverse=True)
    return results, price_series


# ─── HTML generation ─────────────────────────────────────────────────────────

def _color_for(sharpe: float) -> str:
    """Return a CSS colour string based on Sharpe ratio."""
    if sharpe > 0.1:
        return "#22c55e"   # bright green
    elif sharpe > 0:
        return "#86efac"   # light green
    elif sharpe > -0.05:
        return "#fbbf24"   # amber
    else:
        return "#ef4444"   # red


def _hsl_for(index: int, total: int) -> str:
    """Distinct hue for each equity curve line."""
    hue = int(index * 360 / max(total, 1)) % 360
    return f"hsl({hue},70%,50%)"


def _pct_bar(value: float, max_abs: float = 25.0, width: int = 80) -> str:
    """Render a simple text progress bar for return%."""
    if max_abs == 0:
        max_abs = 1
    filled = int(min(abs(value), max_abs) / max_abs * width)
    if value >= 0:
        return "█" * filled + "░" * (width - filled)
    else:
        return "▓" * filled + "░" * (width - filled)


def generate_html(results, price_series, snapshots,
                  top_n: int | None = None,
                  csv_path: str | None = None,
                  initial_balance: float = 14.0) -> str:
    """Generate a complete standalone HTML report."""

    if top_n:
        display_results = results[:top_n]
    else:
        display_results = results

    n_candles = len(price_series)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    data_source = csv_path or "synthetic data"

    # Date range from snapshots
    date_range = ""
    if snapshots:
        try:
            d0 = snapshots[0].timestamp.strftime("%Y-%m-%d")
            d1 = snapshots[-1].timestamp.strftime("%Y-%m-%d")
            date_range = f"{d0} → {d1}"
        except Exception:
            pass

    best = results[0] if results else {}
    best_name = best.get("name", "—")

    # ── Table rows ──────────────────────────────────────────────────────────
    table_rows = ""
    for i, r in enumerate(display_results):
        color = _color_for(r["sharpe"])
        rank_emoji = "🥇" if i == 0 else ("🥈" if i == 1 else ("🥉" if i == 2 else f"#{i+1}"))
        pnl_sign = "+" if r["pnl"] >= 0 else ""
        ret_sign  = "+" if r["return_pct"] >= 0 else ""
        table_rows += f"""
        <tr class="strategy-row" data-name="{r['name']}">
          <td class="rank">{rank_emoji}</td>
          <td class="name"><span class="dot" style="background:{_hsl_for(i, len(display_results))}"></span>{r['name']}</td>
          <td class="num" style="color:{color}">{ret_sign}{r['return_pct']:.2f}%</td>
          <td class="num" style="color:{color}">{pnl_sign}${r['pnl']:.4f}</td>
          <td class="num">{r['trades']}</td>
          <td class="num" style="color:{'#ef4444' if r['max_dd'] > 10 else '#f59e0b' if r['max_dd'] > 5 else '#22c55e'}">{r['max_dd']:.2f}%</td>
          <td class="num" style="color:{color}">{r['sharpe']:.3f}</td>
          <td class="num">{r['win_rate']:.1f}%</td>
          <td class="num">{r['profit_factor']:.2f}</td>
        </tr>"""

    # ── Chart data ──────────────────────────────────────────────────────────
    # Downsample equity curves to max 500 points for browser performance
    def downsample(arr, target=500):
        if len(arr) <= target:
            return arr
        step = len(arr) / target
        return [arr[int(i * step)] for i in range(target)]

    chart_datasets = []
    for i, r in enumerate(display_results):
        curve = downsample(r["equity_curve"])
        chart_datasets.append({
            "name":   r["name"],
            "data":   curve,
            "color":  _hsl_for(i, len(display_results)),
            "return": r["return_pct"],
        })

    price_down = downsample(price_series)
    # Normalise price to starting value (so it fits on same scale as equity)
    if price_down and price_down[0] > 0:
        p0 = price_down[0]
        price_norm = [p / p0 * initial_balance for p in price_down]
    else:
        price_norm = price_down

    chart_data_json = json.dumps({
        "datasets": chart_datasets,
        "price":    price_norm,
        "initial_balance": initial_balance,
    })

    # ── Inline chart JS (pure canvas, no external library) ──────────────────
    chart_js = """
    const DATA = """ + chart_data_json + """;

    function drawChart() {
        const canvas = document.getElementById('equityChart');
        const ctx = canvas.getContext('2d');
        const W = canvas.width, H = canvas.height;
        const PAD = { top: 30, right: 20, bottom: 50, left: 70 };
        const plotW = W - PAD.left - PAD.right;
        const plotH = H - PAD.top - PAD.bottom;

        ctx.clearRect(0, 0, W, H);
        ctx.fillStyle = '#0f172a';
        ctx.fillRect(0, 0, W, H);

        // Gather all values to find scale
        let allVals = [...DATA.price];
        DATA.datasets.forEach(d => allVals = allVals.concat(d.data));
        const minV = Math.min(...allVals.filter(v => isFinite(v)));
        const maxV = Math.max(...allVals.filter(v => isFinite(v)));
        const range = maxV - minV || 1;

        const toX = (i, len) => PAD.left + (i / (len - 1)) * plotW;
        const toY = (v)       => PAD.top + plotH - ((v - minV) / range) * plotH;

        // Grid lines
        ctx.strokeStyle = '#1e293b';
        ctx.lineWidth = 1;
        for (let j = 0; j <= 5; j++) {
            const y = PAD.top + (j / 5) * plotH;
            ctx.beginPath(); ctx.moveTo(PAD.left, y); ctx.lineTo(PAD.left + plotW, y);
            ctx.stroke();
            const val = maxV - (j / 5) * range;
            ctx.fillStyle = '#64748b'; ctx.font = '11px monospace';
            ctx.textAlign = 'right';
            ctx.fillText('$' + val.toFixed(2), PAD.left - 6, y + 4);
        }

        // X axis ticks
        const xSteps = 8;
        for (let j = 0; j <= xSteps; j++) {
            const x = PAD.left + (j / xSteps) * plotW;
            ctx.strokeStyle = '#1e293b';
            ctx.beginPath(); ctx.moveTo(x, PAD.top); ctx.lineTo(x, PAD.top + plotH);
            ctx.stroke();
            const idx = Math.floor((j / xSteps) * (DATA.price.length - 1));
            ctx.fillStyle = '#64748b'; ctx.font = '10px monospace';
            ctx.textAlign = 'center';
            ctx.fillText('T+' + idx, x, PAD.top + plotH + 18);
        }

        // Price line (background reference)
        if (DATA.price.length > 1) {
            ctx.strokeStyle = 'rgba(100,116,139,0.4)';
            ctx.lineWidth = 1.5;
            ctx.setLineDash([4, 4]);
            ctx.beginPath();
            DATA.price.forEach((v, i) => {
                const x = toX(i, DATA.price.length), y = toY(v);
                i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
            });
            ctx.stroke();
            ctx.setLineDash([]);
        }

        // Starting balance reference line
        const y0 = toY(DATA.initial_balance);
        ctx.strokeStyle = 'rgba(255,255,255,0.15)';
        ctx.lineWidth = 1;
        ctx.setLineDash([2, 6]);
        ctx.beginPath(); ctx.moveTo(PAD.left, y0); ctx.lineTo(PAD.left + plotW, y0);
        ctx.stroke();
        ctx.setLineDash([]);

        // Strategy equity curves
        DATA.datasets.forEach(ds => {
            if (!ds.data || ds.data.length < 2) return;
            ctx.strokeStyle = ds.color;
            ctx.lineWidth = ds.return > 0 ? 2 : 1.2;
            ctx.globalAlpha = ds.return > 0 ? 0.9 : 0.4;
            ctx.beginPath();
            ds.data.forEach((v, i) => {
                const x = toX(i, ds.data.length), y = toY(v);
                i === 0 ? ctx.moveTo(x, y) : ctx.lineTo(x, y);
            });
            ctx.stroke();
        });
        ctx.globalAlpha = 1.0;

        // Axis labels
        ctx.fillStyle = '#94a3b8'; ctx.font = 'bold 12px sans-serif';
        ctx.textAlign = 'center';
        ctx.fillText('Equity Curve — Balance over Time', W / 2, 18);
        ctx.font = '11px sans-serif';
        ctx.save();
        ctx.translate(15, PAD.top + plotH / 2);
        ctx.rotate(-Math.PI / 2);
        ctx.fillText('Balance (USDT)', 0, 0);
        ctx.restore();
        ctx.fillText('Candle Index →', PAD.left + plotW / 2, H - 8);
    }

    window.addEventListener('load', drawChart);
    window.addEventListener('resize', () => {
        const c = document.getElementById('equityChart');
        c.width = c.parentElement.clientWidth;
        drawChart();
    });
    """

    # ── Full HTML ──────────────────────────────────────────────────────────
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>QuantumTrade Backtest Report</title>
<style>
  :root {{
    --bg:       #0f172a;
    --surface:  #1e293b;
    --border:   #334155;
    --text:     #e2e8f0;
    --muted:    #64748b;
    --green:    #22c55e;
    --red:      #ef4444;
    --amber:    #f59e0b;
    --blue:     #3b82f6;
  }}
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ background: var(--bg); color: var(--text); font-family: 'Inter', system-ui, sans-serif; font-size: 14px; padding: 20px; }}
  h1 {{ font-size: 22px; font-weight: 700; color: #f1f5f9; margin-bottom: 4px; }}
  .subtitle {{ color: var(--muted); font-size: 12px; margin-bottom: 24px; }}
  .grid-top {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin-bottom: 24px; }}
  .card {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; }}
  .card-label {{ font-size: 11px; text-transform: uppercase; letter-spacing: 1px; color: var(--muted); margin-bottom: 6px; }}
  .card-value {{ font-size: 24px; font-weight: 700; }}
  .card-sub {{ font-size: 11px; color: var(--muted); margin-top: 4px; }}
  .green {{ color: var(--green); }}
  .red   {{ color: var(--red); }}
  .amber {{ color: var(--amber); }}

  /* Chart */
  .chart-wrap {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 16px; margin-bottom: 24px; }}
  canvas {{ display: block; width: 100%; border-radius: 6px; }}

  /* Table */
  .table-wrap {{ background: var(--surface); border: 1px solid var(--border); border-radius: 10px; overflow: hidden; margin-bottom: 24px; }}
  .table-header {{ padding: 14px 20px; border-bottom: 1px solid var(--border); display: flex; align-items: center; gap: 12px; }}
  .table-header h2 {{ font-size: 15px; font-weight: 600; }}
  .badge {{ background: var(--border); border-radius: 6px; padding: 2px 8px; font-size: 11px; color: var(--muted); }}
  table {{ width: 100%; border-collapse: collapse; }}
  th {{ padding: 10px 12px; text-align: left; font-size: 11px; text-transform: uppercase; letter-spacing: 0.5px; color: var(--muted); background: var(--bg); border-bottom: 1px solid var(--border); }}
  td {{ padding: 10px 12px; border-bottom: 1px solid var(--border); }}
  tr:last-child td {{ border-bottom: none; }}
  tr:hover td {{ background: rgba(255,255,255,0.03); }}
  td.num {{ font-family: 'Courier New', monospace; font-size: 13px; }}
  td.rank {{ font-size: 16px; width: 40px; }}
  td.name {{ font-weight: 500; }}
  .dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; margin-right: 6px; vertical-align: middle; }}

  /* Footer */
  .footer {{ text-align: center; color: var(--muted); font-size: 11px; padding: 12px; }}
</style>
</head>
<body>

<h1>⚡ QuantumTrade Backtest Report</h1>
<p class="subtitle">
  Generated {generated_at} &nbsp;·&nbsp;
  Source: {data_source} &nbsp;·&nbsp;
  {n_candles:,} candles
  {f'&nbsp;·&nbsp; {date_range}' if date_range else ''}
</p>

<!-- Summary cards -->
<div class="grid-top">
  <div class="card">
    <div class="card-label">Best Strategy</div>
    <div class="card-value" style="font-size:16px">{best_name}</div>
    <div class="card-sub">by Sharpe ratio</div>
  </div>
  <div class="card">
    <div class="card-label">Best Return</div>
    <div class="card-value {'green' if best.get('return_pct',0) >= 0 else 'red'}">
      {'+' if best.get('return_pct',0) >= 0 else ''}{best.get('return_pct', 0):.2f}%
    </div>
    <div class="card-sub">over {n_candles:,} candles</div>
  </div>
  <div class="card">
    <div class="card-label">Best Sharpe</div>
    <div class="card-value {'green' if best.get('sharpe',0) >= 0 else 'red'}">
      {best.get('sharpe', 0):.3f}
    </div>
    <div class="card-sub">risk-adjusted return</div>
  </div>
  <div class="card">
    <div class="card-label">Strategies Tested</div>
    <div class="card-value">{len(results)}</div>
    <div class="card-sub">{'showing top ' + str(top_n) if top_n and top_n < len(results) else 'all shown'}</div>
  </div>
</div>

<!-- Equity curve chart -->
<div class="chart-wrap">
  <canvas id="equityChart" height="340"></canvas>
  <p style="text-align:center;color:#475569;font-size:11px;margin-top:8px">
    Dashed grey line = asset price (normalised). Bright/opaque lines = profitable strategies.
  </p>
</div>

<!-- Results table -->
<div class="table-wrap">
  <div class="table-header">
    <h2>Strategy Comparison</h2>
    <span class="badge">Ranked by Sharpe ratio</span>
    <span class="badge">Initial balance: ${initial_balance:.2f} USDT</span>
  </div>
  <table>
    <thead>
      <tr>
        <th>#</th>
        <th>Strategy</th>
        <th>Return %</th>
        <th>P&amp;L ($)</th>
        <th>Trades</th>
        <th>Max Drawdown</th>
        <th>Sharpe</th>
        <th>Win Rate</th>
        <th>Profit Factor</th>
      </tr>
    </thead>
    <tbody>
      {table_rows}
    </tbody>
  </table>
</div>

<div class="footer">
  QuantumTrade v{__version__} &nbsp;·&nbsp; This report is for informational purposes only.
  Past backtest performance does not guarantee future results. Always paper trade before going live.
</div>

<script>
{chart_js}
</script>
</body>
</html>
"""


# ─── CLI ──────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(description="Generate HTML backtest report")
    parser.add_argument("--csv", type=str, default=None,
                        help="CSV data file (default: data/BTCUSDT_1h.csv)")
    parser.add_argument("--candles", type=int, default=None,
                        help="Limit number of candles (default: all)")
    parser.add_argument("--out", type=str, default=None,
                        help="Output path (default: reports/backtest_TIMESTAMP.html)")
    parser.add_argument("--top", type=int, default=None,
                        help="Show only top N strategies in table (default: all)")
    parser.add_argument("--balance", type=float, default=14.0,
                        help="Starting balance in USDT (default: 14)")
    args = parser.parse_args()

    # ── Load data ──────────────────────────────────────────────────────────
    csv_path = args.csv or str(Path(__file__).parent / "data" / "BTCUSDT_1h.csv")
    if Path(csv_path).exists():
        print(f"Loading data from {csv_path}...")
        snapshots = list(load_csv(csv_path, symbol="BTCUSDT",
                                  limit=args.candles if args.candles else None))
        source_label = csv_path
    else:
        candles = args.candles or 1000
        print(f"CSV not found — generating {candles} synthetic candles...")
        snapshots = list(generate_synthetic_snapshots(n=candles))
        source_label = f"synthetic ({candles} candles)"

    print(f"Loaded {len(snapshots)} candles.")

    # ── Run strategies ─────────────────────────────────────────────────────
    initial_balance = Decimal(str(args.balance))
    results, price_series = run_all_strategies(snapshots, initial_balance)

    print(f"\nTop strategies:")
    for r in results[:5]:
        sign = "+" if r["return_pct"] >= 0 else ""
        print(f"  {r['name']:<25}  {sign}{r['return_pct']:.2f}%  Sharpe: {r['sharpe']:.3f}")

    # ── Generate HTML ──────────────────────────────────────────────────────
    html = generate_html(
        results=results,
        price_series=price_series,
        snapshots=snapshots,
        top_n=args.top,
        csv_path=source_label,
        initial_balance=float(initial_balance),
    )

    # ── Write output ───────────────────────────────────────────────────────
    if args.out:
        out_path = Path(args.out)
    else:
        reports_dir = Path(__file__).parent / "reports"
        reports_dir.mkdir(exist_ok=True)
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M")
        out_path = reports_dir / f"backtest_{ts}.html"

    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(html, encoding="utf-8")
    print(f"\n✅ Report written to: {out_path}")
    print(f"   Open in browser: file://{out_path.resolve()}")
    return str(out_path)


if __name__ == "__main__":
    main()
