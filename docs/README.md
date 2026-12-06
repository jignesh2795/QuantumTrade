# Documentation structure and precedence

This directory contains the modernized canonical documentation set for the v1.6 snapshot.

## Canonical current documents

- `01-foundation/PRODUCT_SCOPE.md`
- `02-architecture/SYSTEM_OVERVIEW.md`
- `03-safety/EXECUTION_SAFETY.md`
- `04-trading/RESEARCH_AND_BACKTESTING.md`
- `05-ai-ml/AI_ML_POLICY.md`
- `06-quality/IMPLEMENTATION_STATUS.md`
- `06-quality/VALIDATION_POLICY.md`
- `06-quality/ARCHIVE_AND_TEST_NOTES.md`
- `07-audit/` (reconciliation, safety audit, changelog, backlog, manifest, evidence, remediation design, policy decisions, WP-0/WP-1 implementation record)
- `08-roadmap/ROADMAP.md`

## Historical root-level documents

The original v1.6 root-level documentation files are retained in place to avoid destructive cleanup. The original `README.md` and `CLAUDE.md` are additionally preserved byte-for-byte in `history/original-v1.6-root-docs/`.

Where older root-level plans or status documents conflict with the canonical documents above, treat them as historical claims until independently reconciled with source code, tests, and the current approved product scope. Do not delete or silently merge historical material.

## Evidence labels

- **Observed**: supported by the archived source or a recorded inspection.
- **Reported**: present in prior audit notes but not independently rerun in this packaging step.
- **Proposed**: intended future behavior or roadmap.
- **Unknown**: insufficient current evidence; never treat as passing or implemented.

The root `README.md` and this file use the same labels and canonical list. Last reconciled against source: 2026-11-21.
