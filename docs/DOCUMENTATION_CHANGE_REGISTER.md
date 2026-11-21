# Documentation Modernization Change Register

**Scope:** QuantumTrade v1.6 documentation only.  
**Excluded:** QuantX architecture, requirements, integrations, and work programmes.  
**Change status:** Applied to this generated documentation-updated archive. Original source archive remains preserved separately.

| Document | Proposed action | Reason | Evidence / caution |
|---|---|---|---|
| `README.md` | Replace | Establish one product identity; separate observed v1.6 from target direction | Historical plans overstate UI, AI, broker, and infrastructure capabilities |
| `CLAUDE.md` | Replace carefully | Consolidate source hierarchy, safety, preservation, and validation rules | Reconfirm against exact checkout instructions before applying |
| Architecture overview | Add canonical document | Separate observed modules from target logical boundaries | Do not claim target boundaries already exist |
| Product scope | Add | Retire conflicting broad plans as active commitments | New crypto direction is proposed, not automatically implemented |
| Execution safety | Add / P0 | Record REST/BotSession halt inconsistency and release gate | SAF-01 is demonstrated in an offline paper-mode reproduction; not a live-exchange exploit claim |
| Research/backtesting | Add | Define reproducibility, fees, slippage, data integrity, and OOS checks | Validate each item against actual source before marking implemented |
| AI/ML policy | Add | Keep AI advisory and prevent direct order authority | AI starter archive is not proof of integration |
| Implementation status | Add / update | Replace unqualified completion claims with evidence labels | Recorded run is 1204 passed / 1 failed of 1205; suite is not passing |
| Validation policy | Add | Distinguish complete, partial, timed-out, and external tests | Use repository runner after confirming current state |
| Roadmap | Replace | Sequence safety before feature expansion | Proposed milestones only |
| Changelog | Do not fabricate | Reconstruct from Git history and exact diffs | Requires source archive/checkout |
| API reference | Retain and reconcile | Ensure endpoint and safety descriptions match source | Requires line-by-line source review |
| Strategy docs | Retain and normalize | Build a 17-module source-backed inventory | Module count alone is not quality evidence |
| Deployment docs | Downgrade claims | Local-first scope; no assumed cloud production stack | Confirm actual scripts and dependencies |
| Historical plans | Archive, do not delete | Preserve requirements history without conflicting with current scope | Keep original folder boundaries |

## Application and preservation record

1. Original `README.md` and `CLAUDE.md` are preserved under `history/original-v1.6-root-docs/`.
2. The original source ZIP is unchanged; this is a separately generated archive.
3. No application source files or Git metadata were intentionally changed.
4. Documentation files in this package were added or replaced in the generated archive only.
5. No tests were run as part of the original documentation-overlay packaging operation; the later 2026-11-21 audit run is recorded separately and completed with 1204 passed / 1 failed of 1205.
6. Review the archive diff and run the repository's prescribed validation before treating the documentation as release-approved.

## Audit round — 2026-11-21 (source reconciliation)

| Document | Action | Reason |
|---|---|---|
| `README.md`, `CLAUDE.md` | Corrected | stdlib-only claim incorrect (`click`, unused `pydantic`); Python targets; test status; dropped repo specifics restored; SAF-01 evidence |
| `docs/03-safety/EXECUTION_SAFETY.md` | Corrected | finding reproduced; SAF-02…12 added |
| `docs/02-architecture/SYSTEM_OVERVIEW.md` | Replaced inventory | source-verified architecture |
| `docs/04-trading/...`, `docs/05-ai-ml/...`, `docs/01-foundation/...` | Observed-state sections added | strategies, fees/slippage, empty `ai/`, defaults |
| `docs/06-quality/IMPLEMENTATION_STATUS.md` | Rewritten | recorded test run and evidence register |
| `docs/06-quality/ARCHIVE_AND_TEST_NOTES.md`, `docs/SOURCE_PROVENANCE.md` | Rewritten | outdated ("source not included", "no tests run") |
| `docs/06-quality/VALIDATION_POLICY.md`, `docs/08-roadmap/ROADMAP.md`, `docs/README.md` | Amended | runner caveats; M1 reproduction done; `07-audit/` |
| `docs/07-audit/**` | Added | four reports, manifest CSV, evidence |
| Legacy root docs (`PROJECT_STATUS.md`, `DOCUMENTATION_INDEX.md`, `.cursorrules`, `.windsurfrules`, `POST_V1_5_1_V1_6_IMPLEMENTATION_PLAN.md`) | **Not modified**, flagged stale | historical; preserved |

The earlier statement "no tests were run" applied only to the original overlay step. The later audit run is recorded in `docs/06-quality/IMPLEMENTATION_STATUS.md`; it did not pass because of the known CLI display defect.
