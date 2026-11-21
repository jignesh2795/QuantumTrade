# Source Provenance and Archive Reconciliation

## v1.6 identity (verified 2026-11-21)

- Branch `v1.6`, HEAD `8fae47794f6770f9d45497759733dfd95fc326aa`, subject `v1.6 step 10: release audit, version 1.6.0 bump, doc sweep, CLI fixes + 3 tests`.
- Branches `main`, `v1.6`; tag `v1.5.1`; 12 commits; no remote; no stash; no root `LICENSE`.
- Underlying documentation-overlay source archive: `QuantumTrade_v1.6_Updated.zip`, 3,384,788 bytes, SHA-256 `2627fd3458ba1862267565ec50f24819830842df4685e94ba57fde37ee016661`.
- Audit package received for review: `QuantumTrade_v1_6_Audited.zip`, 3,453,002 bytes, SHA-256 `065fa47818a521d21124dd8fb971a8e4b7957d6afb2394ef8d3dc358ec0e1578`; ZIP integrity passed (1,454 entries).

## Working-tree overlay

Ten tracked files are modified and one is deleted relative to HEAD in the reviewed audit package. Eight modified files are CRLF-only line-ending changes (no logic change); the other two modified tracked files are the modernized `README.md` and `CLAUDE.md`; `.github/copilot-instructions.md` is deleted. The original `README.md` backup is byte-identical to HEAD; the original `CLAUDE.md` backup equals HEAD modulo CRLF. The earlier count of nine modified tracked paths (eight CRLF-only plus `CLAUDE.md`) describes the original `quantumtrade.zip` source archive before the README modernization; it must not be applied to this later documentation-overlay package. The RAR is not included in this archive, so a ZIP/RAR comparison was not part of this package audit and remains **UNKNOWN here**. Preserve each archive independently.

## Licensing and publication

No root `LICENSE`, no Git remote. Commit authorship requires reconciliation. Nothing is cleared for public publication until ownership, contributors, dependencies and license obligations are reviewed.

## Package scope

This archive contains source plus documentation overlay. The audit added `docs/07-audit/` and made documentation-only edits; no application code, Git metadata, or original backups were modified.
