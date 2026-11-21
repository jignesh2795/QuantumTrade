# Archive and Test Notes

## Archive handling

- Do not flatten the historical project-copy folders referenced in earlier bundles.
- Do not treat QuantX-derived or cross-project documents as QuantumTrade requirements.
- Do not infer that two archives are identical merely because they share a Git HEAD.
- Preserve working-tree overlays, ignored files and untracked files as separate evidence.
- The reviewed audit package (`QuantumTrade_v1_6_Audited.zip`) contains the full v1.6 source and embedded Git history. Its underlying documentation-overlay source is `QuantumTrade_v1.6_Updated.zip`. Pre-existing tracked differences from HEAD are CRLF-only except for the documentation overlay and a deleted `.github/copilot-instructions.md`. Do not conflate the source-archive hash with the audit-package hash; see `SOURCE_PROVENANCE.md`.

## Test claims

- Recorded run (2026-11-21, isolated copy, Python 3.12.3): `run_tests.py` exit 1, **1204 passed / 1 failed** of 1205. See `IMPLEMENTATION_STATUS.md`.
- The suite is `1139` unconditional plus `66` CLI tests (CLI tests require `click`); 1205 test functions exist in `tests/`.
- Adapter tests use mocked transport (`tests/adapters/exchange/test_binance_adapter.py` patches `urlopen`). With a non-loopback network guard active no test failed because of blocked network. Earlier reports of tests contacting exchanges are UNKNOWN / not reproduced.
- Run tests on a copy: the suite writes logs, SQLite files and bytecode into the tree.
- A root `pytest.py` shim shadows real pytest when run from the repo root.
