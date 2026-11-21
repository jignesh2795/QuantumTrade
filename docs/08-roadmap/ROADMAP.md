# QuantumTrade Roadmap

This roadmap is a proposed sequence. It does not claim that any milestone has started or completed.

## M0 — Baseline and documentation

- Confirm exact source tree, branch, commit, and working-tree overlay.
- Preserve ZIP and RAR overlays separately.
- Establish canonical product scope.
- Reconcile README, CLAUDE.md, architecture, roadmap, and status claims.
- Record license and provenance questions.

**Exit:** one consistent, evidence-backed documentation baseline.

## M1 — Execution safety

- Map every order-entry route.
- ~~Reproduce the daily-loss halt / REST submission inconsistency in paper mode.~~ **Done 2026-11-21** (SAF-01, see safety audit). Remaining M1 items are unstarted; see `docs/07-audit/QUANTUMTRADE_V1_6_IMPLEMENTATION_BACKLOG.md` P0-1…P0-4.
- Design one authoritative authorization boundary.
- Add regression tests for halt, emergency stop, restart, duplicate orders, and unknown outcomes.
- Independently review the remediation.

**Exit:** all order-entry paths fail closed under halt and invalid state.

## M2 — Research and backtesting quality

- Generate a source-backed strategy inventory.
- Validate fees, spread, slippage, precision, and minimum-notional handling.
- Add dataset provenance and reproducibility metadata.
- Add out-of-sample and walk-forward evaluation.

**Exit:** repeatable research results with explicit assumptions and evidence.

## M3 — Exchange boundary

- Formalize the current venue adapter contract.
- Cover venue filters, precision, rate limits, order states, and error semantics.
- Add deterministic contract tests.
- Defer additional venues until the first adapter is stable.

**Exit:** one adapter contract with tested behavior and no hidden venue assumptions.

## M4 — AI/ML research

- Establish baseline models and evaluation datasets.
- Add experiment tracking and leakage checks.
- Evaluate optimization and regime classification.
- Keep all model outputs advisory.

**Exit:** measured research value; no model can bypass deterministic controls.

## M5 — Operator experience

- Improve CLI and operational visibility.
- Consider dashboard/API work only after core safety and research gates.
- Add audit logs, alerts, and recovery guidance.

## M6 — Live eligibility assessment

- Security, operational, and safety review.
- Extended paper trading with reconciliation.
- Explicit operator approval and separate live enablement.
- No automatic transition from paper to live.
