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

## v1.6 engineering constraints

The previously inspected v1.6 repository instructions specify:

- Python 3.12.
- Standard-library-only dependencies.
- `Decimal` for monetary calculations.
- Preserve `core/**` unless project instructions are explicitly changed.
- Use the repository's custom `run_tests.py`.
- One shared `BotSession` owns the trading execution loop.
- Binance minimum order notional documented as $5.50.
- Never start `live_trade.py` automatically; human confirmation is required.

Re-check the actual checkout before relying on these constraints. Do not silently overwrite differing instructions from an archive overlay.

## Safety rules

- Trading remains disabled by default.
- No live order submission, broker/exchange calls, or production deployment unless separately and explicitly authorized.
- Treat the known REST order-submission versus BotSession halt inconsistency as a critical blocker.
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
