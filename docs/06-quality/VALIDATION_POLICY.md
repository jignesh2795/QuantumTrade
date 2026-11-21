# Validation and Release Evidence Policy

## Test execution

- Use the repository-prescribed custom `run_tests.py` runner after confirming its current behavior.
- Separate deterministic offline tests from tests that contact external exchanges or networks.
- Record exact command, environment, source revision, start/end time, exit code, pass/fail/skip counts, and logs.
- A timeout is not a pass.
- A partial run is not a full-suite pass.
- Historical reports are not current test evidence.

## Required validation layers

1. Static checks and import checks.
2. Unit tests for pure logic and Decimal arithmetic.
3. Component tests for strategy, risk, data, and adapter contracts.
4. Integration tests using deterministic fakes/fixtures.
5. API tests for every order-entry route.
6. Recovery and idempotency tests.
7. Paper-mode end-to-end tests.
8. Independent safety review.

## Release gates

- No unresolved critical execution safety defect.
- No destructive or unreviewed changes to preserved user state.
- Reproducible test evidence.
- Documentation matches implementation.
- License and provenance review complete before publication.
- Live execution remains separately disabled until explicitly approved.
