# QuantumTrade v1.6 — Assistant and Developer Instructions

## Project identity

This repository is QuantumTrade. Keep work scoped to the standalone QuantumTrade project. Do not import requirements, architecture, milestones, or implementation assumptions from unrelated projects.

The current product direction is a self-hosted, local-first, AI-assisted cryptocurrency spot trading platform. Older broad multi-broker plans are historical requirements material, not automatic commitments.

## Source-of-truth hierarchy

When sources disagree, use this order:

1. The exact checked-out source tree and its Git state.
2. Repository-local instructions and tests in that same tree.
3. Current, explicitly approved QuantumTrade product and safety decisions.
4. Historical QuantumTrade plans, used only as requirements history.
5. External examples and general assumptions.

Never claim a feature exists because a plan, README, archive index, or roadmap says it is complete. Verify the implementation.

## v1.6 engineering constraints (reconciled with source, 2026-11-21)

Verified against the checkout; the original instruction file is preserved in `history/original-v1.6-root-docs/CLAUDE.md`.

- Python: `pyproject.toml` requires >=3.11 (ruff/mypy target 3.11); repo instructions say 3.12; the audit suite ran on 3.12.3.
- Dependencies: engine/API are standard-library-only. **The CLI needs `click`, which is not declared** (66 CLI tests depend on it). `pydantic` is declared but unused. Add no new dependencies without an explicit decision.
- `Decimal` for monetary calculations (display code in `status.py`/CLI uses `float()` for output only).
- Preserve `core/**` unless project instructions are explicitly changed.
- Tests: use `python run_tests.py` (custom runner; a root `pytest.py` shim stands in for pytest). Test pattern: plain `class TestX:` with `def test_*`, no `unittest.TestCase`, no `setup_method`. Last recorded run: 1204 passed, 1 failed (CLI `average_price` bug), 1205 total.
- One shared `BotSession` owns the strategy loop (`paper_trade.py`, `live_trade.py`, API session routes).
- Binance minimum order notional is $5.50 (`application/trading_service.py`).
- Never start `live_trade.py` automatically; human confirmation is required. API "live" mode currently targets Binance testnet only.
- Entry points: `bin/qt_server.py` (REST + WebSocket), `paper_trade.py`, `live_trade.py`, `qt.py` (CLI), `status.py`, `compare_strategies.py`, `run_tests.py`.

Re-check the actual checkout before relying on these constraints.

## Safety rules

- Trading remains disabled by default.
- No live order submission, broker/exchange calls, or production deployment unless separately and explicitly authorized.
- SAF-01 is a confirmed, reproduced critical blocker: after a BotSession halt, REST order submission is still accepted. Findings SAF-01…SAF-12 are in `docs/07-audit/QUANTUMTRADE_V1_6_SAFETY_AUDIT.md`; keep them OPEN until independently shown fixed.
- All order-entry paths must eventually enforce one consistent authorization and risk boundary.
- Unknown exchange outcomes must remain unknown until reconciled; never infer success or failure.
- Do not weaken risk controls to make tests pass.
- Do not use floating-point values for money where the project requires Decimal.
- No strategy, AI model, or agent may bypass deterministic risk and execution controls.

## Change discipline

- Inspect Git status, branch, HEAD, untracked files, and diffs before editing.
- Preserve user changes, ignored files, worktrees, stashes, and archive overlays.
- Do not reset, clean, rebase, force-push, or discard changes as a convenience.
- Prefer small, reviewable changes with focused regression tests.
- Do not modify `core/**` without an explicit, documented decision.
- Keep documentation claims linked to source paths and test evidence.
- Separate observed behavior, intended behavior, and future proposals.

## Validation

- Use the repository's prescribed test runner.
- Separate offline/unit tests from tests that contact external services.
- Do not report a test count as passing unless the exact invocation completed and its exit status and output were captured.
- A test pass is not a live-readiness certification.
- Record skipped, timed-out, flaky, and externally dependent tests explicitly.

## AI/ML policy

AI/ML components are research and decision-support tools initially. They may propose hypotheses, features, forecasts, or parameter candidates. They may not independently authorize or submit live orders.

## Documentation policy

Maintain one canonical product scope, architecture overview, implementation status, safety policy, validation policy, and roadmap. Move superseded plans to history rather than merging contradictory claims into current documentation.
