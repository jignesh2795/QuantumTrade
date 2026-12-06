# QuantumTrade v1.6 — Safety Remediation Policy Decisions

**Status:** RECORDED FOR IMPLEMENTATION · 2026-12-06
**Design reference:** `QuantumTrade_v1_6_Safety_Remediation_Design_v1.md` · §9
**Scope:** WP-0 through WP-4 design decisions; this record does not claim that later work packages are implemented.

These decisions adopt the recommended defaults in the remediation design. They constrain implementation; they are not evidence that the corresponding controls exist in the current source.

| # | Policy | Adopted decision | Implementation dependency |
|---|---|---|---|
| 1 | SELL during halt | Deny all ordinary intents, including SELL. A separately named reduce-only close workflow may be designed later, but must prove reconciled free inventory and cannot increase or reverse exposure. | WP-2 / later close-only design |
| 2 | Position treatment on emergency stop | Cancel known open orders, disarm and stop strategy execution; retain open positions and show them as requiring operator attention. Never liquidate automatically. | WP-4 |
| 3 | Daily-loss reset | No automatic same-day resume. After UTC day rollover, require a fresh equity/balance observation, no unresolved orders, and explicit operator acknowledgement before clearing the daily-loss halt. Persist the daily-start equity and UTC date. | WP-2 / WP-5 |
| 4 | Circuit-breaker reset | Require stable, fresh observations and explicit operator acknowledgement. A newly constructed `BotSession` must not silently reset the persisted price baseline. | WP-2 / WP-5 |
| 5 | Snapshot age and clock skew | Both thresholds must be explicit configuration. No numeric value is approved in this record. Missing, invalid, or non-positive configuration fails closed for order submission. | WP-2; numeric values remain configuration inputs |
| 6 | Unknown-outcome latch scope | Account-wide latch. No new order submission until all unresolved outcomes are reconciled, because spot balances are shared and local available capital may be wrong. | WP-1 / WP-3 |
| 7 | Venue-filter refresh | Venue-filter cache TTL must be an explicit configuration value. Missing, expired, or invalid filters block live submission. No TTL number is invented here. | WP-5 |
| 8 | API live boundary | Preserve current testnet-only wiring. This decision does not authorize mainnet access, real orders, or any live-exchange test. | Existing boundary retained; any change requires separate review |

## Operational interpretation

- A safety halt and a normal stopped lifecycle are distinct states.
- UNKNOWN is never converted to a terminal result without authoritative reconciliation.
- A halt or emergency stop is not a liquidation instruction.
- An explicit operator acknowledgement is necessary but does not by itself prove that market, order, or account state is reconciled.
- The values for snapshot age, clock skew, and venue-filter cache TTL remain unset until the operating mode and polling requirements are measured and separately recorded.

## Implementation boundary

WP-0 and WP-1 provide offline validation infrastructure and durable persistence primitives. They do not yet enforce these policies at the order boundary. WP-2 through WP-5 must implement and independently validate the relevant controls before these decisions can be marked operational.
