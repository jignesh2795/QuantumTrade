# Source Provenance and Archive Reconciliation

## v1.6 identity

The primary implementation archive was previously identified as:

- Branch: `v1.6`
- HEAD: `8fae47794f6770f9d45497759733dfd95fc326aa`
- Commit subject: `v1.6 step 10: release audit, version 1.6.0 bump, doc sweep, CLI fixes + 3 tests`

The ZIP and RAR are snapshots of the same embedded Git commit, not separate releases. Their working-tree overlays differ and must not be silently combined.

A prior comparison reported that the ZIP and RAR share the same nine modified tracked paths relative to HEAD, while `.github/copilot-instructions.md` differs between the two snapshots. The ZIP also had an ignored/untracked paper log absent from the RAR. Preserve each archive independently.

## Licensing and publication

The prior archive review reported no root `LICENSE` and no configured Git remote. Commit author identity and historical attribution require reconciliation. No code should be represented as cleared for public MIT publication until ownership, contributor permissions, third-party dependencies, and license obligations are reviewed.

## This package's limits

The current task environment contains the uploaded `quantumtrade-docsall.zip` and `.rar` documentation bundles, plus prior audit records. It does not contain the original `quantumtrade.zip` or `quantumtrade.rar` implementation bytes in the active working directory.

Therefore this deliverable is a **documentation modernization overlay**, not a rebuilt full v1.6 source archive. It does not include source code, alter Git state, or claim fresh tests.
