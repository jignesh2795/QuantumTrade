# POST-v1.5.1 — v1.6 Implementation Plan
# QuantumTrade: REST + WebSocket Access Layer

**Version:** 1.6.0 (target)
**Date:** 2026-08-17
**Baseline:** v1.5.1 LOCKED — 788/788 tests, commits `4a24d5d` (code), `0111aad` (docs)
**Status:** 🟡 PLANNING ONLY — no source files modified

> NOTE: `QuantumTrade-Merged-Project-Plan.md` was not found in the repository
> (checked recursively for `*.md`, `*Plan*`, parent directory). This document is
> written against the authoritative on-disk baseline: `VERSION_1_5_1_PLAN.md`,
> `CHANGELOG.md`, `README.md`, `PROJECT_STATUS.md`, `DOCUMENTATION_INDEX.md`,
> `CLAUDE.md`, and the source tree itself. If the merged plan exists elsewhere,
> drop it into the repo and this document will be reconciled against it.

---

## A. Current v1.5.1 Baseline

### A.1 What is actually implemented

| Area | Fact (verified against source) |
|---|---|
| Trading pipeline | `application/trading_service.py` — `TradingEngineService`: `__init__(symbol, initial_balance, mode, clock, db_path, trailing_stop_pct, initial_wallet, initial_positions)`; methods `attach_strategy`, `set_broker`, `start`, `stop`, `process_snapshot(snapshot) -> dict`, `get_wallet()`, `get_positions()`, `get_status() -> dict`, `trade_count`, `reset_trade_count()`, `is_running` |
| Pipeline internals | `process_snapshot` = trailing-stop check → strategy `evaluate` → per intent `_execute_intent` → `OrderManager.process_intent(..., trades_today=self._trade_count, current_market_price=...)` (RiskEngine inside) → `broker.execute_order` → fills → `safety_monitor.record_trade()` + `_trade_count += 1`. Wallet/position/persistence are EventBus-driven (WalletManager/PositionManager/StateStore subscribe). |
| Safety | `adapters/safety/live_safety_monitor.py`: `is_safe_to_trade(snapshot)` (price-move trips breaker, spread does not), `check_daily_loss(balance, current_equity=None)` (UTC day rollover, equity-aware), `record_trade()`, `reset_circuit_breaker()`, `is_circuit_breaker_active()`. Mode configs: live 5%/10/h/1%spread/10%move; paper 10%/20/2%/15%. |
| Where safety lives TODAY | ⚠️ OUTSIDE the service — in the session runners: `paper_trade.py` `_process_tick` (safety → equity daily-loss → ATR sizing → regime switch → `service.process_snapshot`), `live_trade.py` `_process_tick` (day-rollover reset → safety → equity daily-loss → `service.process_snapshot`). `PositionSizer`, `RegimeSwitcher`, `TelegramNotifier` are runner-level. |
| Adapters | `PaperBrokerAdapter` (IMMEDIATE fills, returns None when not executable), `LiveBrokerAdapter(exchange_adapter, event_bus, clock)` (MARKET sync fill; LIMIT poll 30×1 s then cancel; emits internal `OrderFilled` with `fee:"0"`); abstract `BrokerAdapter` ABC. |
| Persistence | `infra/persistence/state_store.py`: single cached connection + `close()`; tables `state_meta`, `wallet`, `positions`, `event_log`; `load()`, `attach(event_bus)`, `save_snapshot(wallet, positions)`, `log_event()`, `get_event_log(limit)`, `clear()`. DBs: `data/paper_trading_state.db`, `data/live_trading_state.db`. |
| Reconciler | `infra/reconciler.py`: `BalanceReconciler(adapter, store).reconcile(base_asset="USDT", symbol="BTCUSDT", auto_correct=True)` → `ReconciliationResult(ok, balance_match, position_match, report, corrected_wallet, corrected_positions)`; exchange wins on divergence; fetch failure refuses. |
| Event system | `EventBus.subscribe/publish` — synchronous, in-memory, multiple handlers, first exception re-raised after all run. `DomainEvent` frozen dataclass with `to_dict()` / `from_dict()` (ISO timestamps; wallet/position payloads already str-serialize Decimals). |
| Events emitted | `OrderApproved`, `OrderRejected`, `OrderSubmitted`, `OrderPartiallyFilled`, `OrderFilled`, `TradeFeeCharged`, `WalletReserved`, `WalletReleased`, `WalletDebited`, `WalletCredited`, `WalletFeeDebited`, `PositionOpened`, `PositionIncreased`, `PositionReduced`, `PositionClosed` (+ capital/portfolio events: `StrategyCapitalApproved/Scaled/Killed`, `PortfolioRebalanced/AllocationReduced/Blocked`, unproduced in the service path). |
| Exchange | `BinanceAdapter` (urllib-only, HMAC-SHA256, RateLimiter ≥0.12 s, retry 3×, circuit breaker 5 fails/60 s, `get_market_snapshot(symbol)` = bookTicker + 24hr ticker). ⚠️ No background polling, no WebSocket client. |
| HTTP/threading precedent | urllib everywhere; `telegram_notifier.py` = `queue.Queue(50)` + daemon thread + 3 s min interval (the established background-loop pattern). `http.server`, `socket`, `threading`, `hashlib`, `base64`, `hmac` are all stdlib. |
| Runners | `paper_trade.py` (POLL_INTERVAL 60 s, warmup CSV → `seed_prices`, `--reset`, dual-output logger, Telegram), `live_trade.py` (reconciler gate, phrase-gate `"I understand this uses real money"`, `--testnet`, daily reset `reset_trade_count()`, `LIVE_DB_PATH`). |
| CLI | `qt.py` → click groups: bot (subprocess spawn + `data/bots/*.json` + PID files), strategy (subprocess research scripts), mode (ladder in `data/mode_config.json`), analytics (StateStore reads, rolling P&L), status (subprocess `status.py`), quickstart, test (`run_tests.py` — latent bug: passes nonexistent `--fast`). No CLI talks to a running bot in-process. |
| Scaffolding | `api/rest/middleware/`, `api/rest/routes/`, `api/websocket/handlers/` exist as EMPTY directories — the intended v1.6 home. |
| Deps (factual) | Declared: `pydantic>=2.0.0` (unused anywhere), dev `pytest/mypy/ruff`, `click` optional (66 tests skip when absent). `requests` is imported NOWHERE (CLAUDE.md's "requests only" is stale). Python `>=3.11` per pyproject. |

### A.2 What is intentionally deprecated (kept, not deleted)

- `adapters/live/live_trading_engine.py`, `adapters/live/market_data_feed.py`, `adapters/live/order_synchronizer.py`, `examples/live_trading_example.py`, `live_trade.py::LiveExecutionAdapter` — all DEPRECATED v1.5.1, superseded by `TradingEngineService` + `LiveBrokerAdapter`.
- Anything else in `core/` is mature and treated as read-only by v1.6 (additive-only changes).

### A.3 Current architecture boundaries

```
CLI (qt.py) ──subprocess──▶ standalone runners paper_trade.py / live_trade.py
                                    │  (build service + safety/sizer/regime glue)
                                    ▼
                     TradingEngineService ──▶ OrderManager→RiskEngine→Execution→Broker
                                    │
                     EventBus ──▶ WalletManager / PositionManager / StateStore
```
The **service is the application boundary**. v1.6 adds a second façade (HTTP/WS) in front of the SAME service; it must not fork the pipeline.

### A.4 Test baseline

- `run_tests.py`: auto-discovers `tests/**/test_*.py` (no registration needed; classes `Test*`, methods `test_*`); `click`-only files skip with warning; exit 0 on all-pass. **788/788 green.** Any v1.6 change must keep ≥788 unconditional + all new tests green.

---

## B. v1.6 Objectives

### B.1 Minimum coherent scope (v1.6 = the "Access Layer")

1. **JSON REST API** over an embedded, API-managed trading session (paper or live) that runs the real pipeline: status, wallet, positions, orders (event-derived), trades, safety/session state, recent event history, market snapshot.
2. **Manual order submission** through the API — `POST /api/v1/orders` feeding a `TradeIntent` into the EXACT existing chain `OrderManager → RiskEngine → Broker → EventBus` (risk rejection returns the `RiskDecision.reason`). This is in scope because an API without order entry is half a trading API — but only via the non-bypassable service path (see K).
3. **Session control**: start / stop / attach-strategy / status of an in-process bot session (embedded `BotSession`, see E.2).
4. **WebSocket layer**: connection manager, subscription model, live streams for market snapshots, wallet/position/order/trade/safety events (EventBus bridge), and periodic bot status; heartbeat, reconnect-safe resubscribe, per-client backpressure.
5. **One shared session runner** (`application/bot_session.py`) extracting the tick-loop glue currently duplicated in `paper_trade.py`/`live_trade.py` (safety checks, equity daily-loss, ATR sizing, regime switching, warmup) so the API does NOT re-implement trading-loop safety (requirement E.1). Runners become thin wrappers; behavior pinned by existing session tests.
6. **Tests** for all of the above (+ regression on the 788 baseline) and docs/versioning to v1.6.

### B.2 Explicit non-goals (v1.7+ or out of scope — see O)

- Binance WebSocket client / real-time exchange stream (v1.6 keeps REST-polled market data as truth).
- KillSwitch/CapitalManager/PortfolioManager wiring into the service (exists in core, unused by service path).
- Multi-bot orchestration, user accounts, TLS termination, OAuth, dashboards, plugins, tax, mobile, AI, Indian brokers.
- Full "API-only live trading without a human gate" — live keeps the confirmation gate (K.4).
- Rewriting analytics (Sharpe etc.) as API endpoints — the CLI's analytics computations are reusable only as data endpoints.

---

## C. REST API Architecture

### C.1 Server technology & boundaries

- **Transport:** `http.server.ThreadingHTTPServer` + a hand-rolled `BaseHTTPRequestHandler` subclass (JSON in/out). One request thread per connection; route dispatch table (no external framework). Consistent with the zero-dependency rule (L).
- **Base path:** `/api/v1` (versioned; `/health` unversioned for probes).
- **Envelope (all responses):**
  ```json
  {"ok": true,  "data": {...}}
  {"ok": false, "error": {"code": "ERR_...", "message": "human text", "details": {...}?}}
  ```
- **Money:** every Decimal serialized as a **string** (`"balance": "49.95"`) — never float. Timestamps ISO-8601 UTC (`Z`). UUIDs as strings. (`DomainEvent.to_dict()` already follows this.)
- **Errors:** code table — `ERR_UNAUTHORIZED` (401), `ERR_NOT_FOUND` (404), `ERR_METHOD_NOT_ALLOWED` (405, envelope), `ERR_VALIDATION` (400), `ERR_SERVICE_NOT_RUNNING` (409, from `process_snapshot`'s RuntimeError), `ERR_SESSION_STATE` (409), `ERR_ORDER_REJECTED` (422, `details.reason` = RiskDecision.reason), `ERR_INTERNAL` (500, message logged, generic body). Handler exceptions are caught in ONE middleware wrapper.

### C.2 Route groups

| Route | Method | Purpose | Backing (service/state) |
|---|---|---|---|
| `/health` | GET | liveness; returns ok + version | static |
| `/api/v1/status` | GET | `service.get_status()` + session counters + safety state | service |
| `/api/v1/market/snapshot` | GET | last polled snapshot (or fetch on demand) | BotSession last snapshot |
| `/api/v1/wallet` | GET | `balance/reserved/available` (strings) | `service.get_wallet()` |
| `/api/v1/positions` | GET | open positions (qty, avg_price, notional, mark P&L vs last price) | `service.get_positions()` |
| `/api/v1/orders` | POST | submit `TradeIntent` (see C.4) → 201 `ExchangeOrder` view or 422 rejection | `service.submit_intent()` |
| `/api/v1/orders` | GET | recent orders reconstructed from `event_log` (OrderSubmitted/Filled/Rejected) | StateStore |
| `/api/v1/trades` | GET | `OrderFilled` events → trade rows (id, ts, side, qty, price, fee) | StateStore `get_event_log` |
| `/api/v1/events` | GET | event history, `?limit&type=` filter (default 100) | StateStore `get_event_log` |
| `/api/v1/safety` | GET | breaker state, daily-loss remaining, spread, hourly trade count, daily trade count | safety_monitor + service |
| `/api/v1/session` | GET | session overview: mode, running, strategy, poll interval, started-at | BotSession |
| `/api/v1/session/start` | POST | start embedded BotSession (`{"symbol","strategy","warmup_csv"?,"clear_state"?}`) | BotSession |
| `/api/v1/session/stop` | POST | graceful stop (save snapshot → service.stop) | BotSession |
| `/api/v1/session/strategy` | POST | attach/replace strategy (validated registry lookup) | `service.attach_strategy` |
| `/api/v1/mode/live/arm` | POST | LIVE-only: arm real-money execution; body must include the exact phrase (K.4) | BotSession + LiveBrokerAdapter |
| `/api/v1/status-cli/…` | — | NOT exposed — dashboard needs only the above; `status.py` remains CLI/keyboard tool | — |

### C.3 Request/response contracts (key ones)

- `GET /api/v1/status` → `{"mode","symbol","is_running","active_strategy","balance","available_balance","reserved","trade_count","trailing_stop_enabled","started_at"}` (all money as strings).
- `POST /api/v1/orders` body:
  ```json
  {"symbol":"BTCUSDT","side":"BUY","order_type":"MARKET","quantity":"0.0005","price":"0"|null}
  ```
  → `data`: `{"status":"FILLED"|"SUBMITTED"|"REJECTED","exchange_order_id",...}` or `error.code=ERR_ORDER_REJECTED` with `details.reason`.
  - MARKET: `price` must be null/0 — fills at polled `last_trade_price` (client cannot fake fill price).
  - LIMIT: `price` accepted; pass-through unchanged; broker semantics intact.
- `POST /api/v1/session/start` — required fields validated; returns 201 + session id (ISO timestamp); 409 if already running.

### C.4 Service integration (single choke point)

- **Additive service method (only change to `application/trading_service.py`):**
  ```python
  def submit_intent(self, intent: TradeIntent, snapshot: MarketSnapshot) -> tuple[bool, Optional[ExchangeOrder], Optional[str]]:
      """Public, risk-gated order entry. Returns (ok/None/exchange_order, rejected_reason)."""
  ```
  Implemented by reusing the existing private `_execute_intent` machinery (trailing-stop peak update on BUY, `record_trade`, `_trade_count` increment) — NO new risk/execution logic anywhere. Requirement E.3: this is the ONLY order-entry API.
- **No other service changes** unless strictly additive (e.g., public `submit_intent` only). `process_snapshot` stays for the strategy path.
- Route handlers are thin: parse → validate → call service/session → serialize. Zero business logic in routers.

### C.5 Authentication / security boundary

- **Auth:** static API token → `QT_API_TOKEN` env var (required in live mode; optional-but-warn in paper). Header `Authorization: Bearer <token>`; constant-time compare (`hmac.compare_digest`).
- **Binding:** default `127.0.0.1`; configurable host requires explicit opt-in with warning banner. No TLS in v1.6 (localhost-bound; TLS termination is v1.7).
- **Live gating:** in `mode="live"`, read endpoints work authenticated; **order/session-action endpoints additionally require `live_armed`** (set once per process via arm endpoint + exact phrase). Never weakens `live_trade.py`'s interactive gate — the standalone runner is untouched.

### C.6 Configuration

`api/config.py` — `ApiConfig` frozen dataclass: `host="127.0.0.1"`, `port=8443`, `token` (env), `mode`, `session=symbol|strategy|poll_interval_seconds(60)|db_path`, `ws_heartbeat_seconds=30`, `ws_max_queue=200`, `log_requests: bool`. Loaded from env `QT_API_*` + defaults; printed on startup; no config file writes.

### C.7 Lifecycle

`api/server.py::ApiServer.start()/stop()`:
1. build `TradingEngineService` (+ `BinanceAdapter` per mode; reconciler in live mode, exactly like `live_trade.py`),
2. start HTTP server thread + WS listener thread,
3. `stop()`: close WS connections (close frame 1001), stop HTTP server, save snapshot, `service.stop()` — same order as the runners' shutdown.

---

## D. WebSocket Architecture

### D.1 Wire protocol (in-house RFC 6455, stdlib-only)

- **Handshake:** upgrade request → validate `Upgrade: websocket`, `Sec-WebSocket-Key` → respond `Sec-WebSocket-Accept = base64(SHA1(key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))`, status 101.
- **Frames:** FIN+opcode; opcodes 0x1 (text), 0x8 (close), 0x9 (ping), 0xA (pong); client frames must be masked (verify + unmask); length forms 7/16/64-bit; server frames unmasked. Max frame 64 KiB (documented); oversized → close 1009.
- **Server-to-client messages:** JSON text frames, one event per frame:
  ```json
  {"topic":"orders","type":"OrderFilled","event_id":"...","timestamp":"...","payload":{...},"metadata":{...}}
  ```
  (`DomainEvent.to_dict()` reused directly.)
- **Client-to-server control:** `{"op":"subscribe","topics":[...]}`, `{"op":"unsubscribe","topics":[...]}`, `{"op":"ping"}`. Topics unknown → `{"op":"error","code":"ERR_UNKNOWN_TOPIC",...}` (frame, not close).

### D.2 Connection manager (`api/websocket/manager.py`)

- `ConnectionManager`: register (socket→Connection), unregister on close, `broadcast(topic, frame)`; thread-safe via `threading.Lock` (matches repo precedent).
- Each `Connection`: bounded **outbox `queue.Queue(maxsize=cfg.ws_max_queue)`** + one writer thread; slow client → queue full → drop-oldest, emit a periodic `{"op":"dropped","count":N,"topic":...}` frame so the client knows it missed data (reconnect/resubscribe can fetch missed `events` via REST `?since=<id>`). Outbox drains with `timeout`; heartbeat writer sends ping every `ws_heartbeat_seconds`; pong timeout (2 intervals) → close 1008.

### D.3 Streams (topics)

| Topic | Producer | Payload cadence |
|---|---|---|
| `market` | BotSession tick loop (polled snapshot) | every poll interval (default 60 s) + on-demand snapshot fetch |
| `status` | service.get_status() + safety state | every poll interval (piggyback) |
| `wallet` | EventBus bridge: WalletReserved/Released/Debited/Credited/FeeDebited | on event |
| `positions` | EventBus bridge: PositionOpened/Increased/Reduced/Closed | on event |
| `orders` | EventBus bridge: OrderApproved/Rejected/Submitted/PartiallyFilled/Filled | on event |
| `trades` | EventBus bridge: OrderFilled (+TradeFeeCharged joined) | on event |
| `safety` | EventBus-less: on breaker trip / daily-loss breach / rate-limit hit (bridge hooks `live_safety_monitor` state each tick) | on state change |
| `session` | BotSession start/stop/strategy-change | on change |

### D.4 Subscription model

- One WS connection, many topics; per-connection topic set; broadcast fan-out filters by topic membership.
- **Reconnect:** server keeps NO durable per-client state. Deterministic reconnect protocol: client reconnects → sends `{"op":"subscribe",...}` then `{"op":"sync","since_event_id":U}` → server replies `{"op":"sync_complete","missed":N}` after replaying missed events from `StateStore.get_event_log` (event_log id is monotonic). Order of events preserved (single EventBus → single bridge thread).

### D.5 EventBus bridge (`api/websocket/bridge.py`)

- Single daemon thread subscribing to ALL production event types (fixed list from A.1) → normalize spelling mismatch (`OrderCanceled` vs `OrderCancelled` — live path emits `OrderCancelled` via wallet manager subscription; bridge normalizes to `OrderCancelled`) → enqueue to manager broadcast. **EventBus is synchronous and re-raises handler exceptions — the bridge handler must catch everything** (no exception may propagate back into `process_snapshot`; gotcha 5 of the interface survey).
- Bridge also emits `session`/`safety` synthetic events pulled from session state on changes.

### D.6 Backpressure / errors

- Per-connection outbox cap (drop-oldest + `dropped` frame), heartbeat + pong timeout, max frame size, close codes: 1000 (normal), 1008 (auth/policy), 1009 (oversize), 1011 (server error), 1013 (try again later — overloaded). Malformed frames → close 1002 (protocol error) with logged reason.
- No cross-client blocking: `broadcast` uses per-connection queues; a stuck client only affects its own queue.

---

## E. Application-Layer Integration

### E.1 Non-negotiable rules

1. The API/WS layer NEVER calls `OrderManager`, `RiskEngine`, `WalletManager` (mutating paths), `PositionManager`, or `ExecutionEngine` directly. Orders enter ONLY via `service.submit_intent()`; market data enters ONLY via session poll → `service.process_snapshot()` / snapshot accessor.
2. The API NEVER re-implements risk, wallet, position, execution, or loop-safety logic. Where a capability (safety checks, ATR sizing, regime switching, warmup, reconciler) must run, it runs in the **shared `BotSession`** (E.2) — the same code the runners use.
3. `TradingEngineService` receives at most ONE additive method: `submit_intent` (C.4). `core/` receives zero changes.

### E.2 `application/bot_session.py` (the one extracted component)

`BotSession` composes what `paper_trade.py`/`live_trade.py` glue today:
- `__init__(service, adapter, symbol, strategy, poll_interval=60, warmup_csv=None, position_sizer=None, regime_switcher=None, notifier=None, logger=None)`
- `start()`: warmup seed → service.start() → poll thread (`get_market_snapshot` → safety (`is_safe_to_trade` → equity `check_daily_loss`) → ATR sizing override → regime feed/attach → `service.process_snapshot`) → Telegram/logger hooks (optional).
- `stop()`: save snapshot → service.stop() → join thread.
- accessors: `last_snapshot`, `safety_state()` (breaker/daily-loss/hourly-trades/daily-trades), `started_at`, `poll_count`.
- Day-rollover trade-count reset unified (paper currently never resets; live resets — BotSession resets on UTC rollover in BOTH modes; behavior change must be pinned by tests before adoption by runners).

**Runner adoption (part of v1.6):** `paper_trade.py` and `live_trade.py` are refactored to construct `BotSession` (behavior pinned by existing `TestPaperSessionPipeline` + new BotSession tests). This is the ONLY modification to locked files beyond additive service/docs — justified as the strict prerequisite for E.1 (no duplicated loop safety).

### E.3 Non-duplication matrix

| Capability | Owned by | v1.6 uses |
|---|---|---|
| Risk (limits, notional, balance) | `core/risk/RiskEngine` (inside OrderManager) | via service only |
| Order lifecycle | `core/order/OrderManager` | via service only |
| Wallet | `core/wallet/WalletManager` | reads via `service.get_wallet()` / WS events |
| Positions | `core/position/PositionManager` | reads via `service.get_positions()` / WS events |
| Execution | `core/execution/ExecutionEngine` (+ brokers) | via service only |
| Loop safety | `LiveSafetyMonitor` + `BotSession` | via BotSession only |
| ATR sizing | `PositionSizer` | BotSession |
| Regime switching | `RegimeSwitcher` | BotSession |
| Persistence | `StateStore` | shared instance (service's) |
| Reconciliation | `BalanceReconciler` | live-mode BotSession startup |

---

## F. CLI Compatibility

### F.1 Exposed through the v1.6 API (re-implemented as thin route handlers over the same components)

| CLI capability | v1.6 route/stream | Notes |
|---|---|---|
| `bot start/stop/status` | `POST /session/start`, `/session/stop`, `GET /session` | v1.6 manages its OWN embedded session; CLI subprocess spawning remains for standalone runs |
| `status.py --watch` (wallet/positions/recent fills) | WS `wallet`/`positions`/`trades`/`status` streams | CLI kept; not replaced |
| `analytics balance` | `GET /wallet` | data endpoint only |

### F.2 Remains CLI-only (no v1.6 API endpoints)

- `strategy list/backtest/optimize/compare` — subprocess research pipelines (`run_backtest.py`, `run_optimizer.py`, walk-forward); not session-scoped.
- `mode switch/freeze/validate` — `data/mode_config.json` governance ladder; a config concern, not a runtime API. (The API's live-arming (C.5) is the runtime counterpart; the two are separate by design.)
- `analytics performance` (Sharpe/drawdown computation) — CLI computation; v1.6 exposes raw trades only.
- `bot create` (interactive config wizard), `quickstart`, `test` — interactive/ops tooling.
- `telegram_notifier.py` CLI helpers.

### F.3 v1.6 incidental CLI fixes (small, safe, pinned by tests)

- `tests/test_cli.py:95-99` asserts stale `"1.4"` in output (now `1.5.1`/`1.6.0`).
- `qt test --fast` passes a non-existent flag to `run_tests.py` (add `--fast` alias with clear semantics or drop the flag).
- `display.py::print_logo` hardcodes "v1.4".

---

## G. Data / Persistence — how consumers obtain state

| Datum | Live source | Persisted source | API surface |
|---|---|---|---|
| Wallet | `service.get_wallet()` | `StateStore.load()` (wallet row) | `GET /wallet` |
| Positions | `service.get_positions()` | `StateStore.load()` | `GET /positions` |
| Orders | event-sourced (no order table): `OrderSubmitted/Approved/Rejected/PartiallyFilled/Filled` rows | `event_log` | `GET /orders` (reconstructed, newest-first, `?limit`) |
| Trades | `OrderFilled` + `TradeFeeCharged` | `event_log` | `GET /trades` |
| Event history | — | `event_log` | `GET /events`, WS `sync` replay |
| Bot/session status | `service.get_status()` + BotSession counters + safety state | not persisted (restart = new session) | `GET /status`, `GET /session`, WS `status`/`session` |
| Market snapshot | last polled in BotSession; else `adapter.get_market_snapshot` | not persisted | `GET /market/snapshot`, WS `market` |

Rules: **runtime reads hit live objects; history reads hit `event_log`** (single writer = StateStore attach). No new tables in v1.6 (schema_version stays 1). Keep adding `log_event`-style audit rows only through existing mechanisms.

---

## H. Market Data

- **Today:** `BinanceAdapter.get_market_snapshot(symbol)` = two public REST calls (bookTicker, 24hr ticker) on demand; runners poll every 60 s; no background feed; RateLimiter 0.12 s; HTTP circuit breaker 5/60 s.
- **v1.6 boundary:** the WebSocket `market` topic is a **server push of the REST-polled data** — the BotSession poll loop becomes the single producer; `MarketSnapshot.to_dict()` is the frame payload. No exchange WebSocket client, no order-book stream, no tick-level data. Poll interval configurable (`session.poll_interval_seconds`, default 60).
- **v1.6.x / v1.7:** a true Binance `wss://stream.binance.com` client (market depth, trade streams) with reconnect logic replaces polling — explicitly deferred (O).

---

## I. File-by-File Implementation Plan

Legend: NEW / MOD (additive or refactor / DOC. `core/` = prohibited (no changes).

### I.1 New files

| # | Path | Purpose | Dependencies | Key interfaces | Tests required |
|---|---|---|---|---|---|
| 1 | `api/config.py` | `ApiConfig` frozen dataclass + env parsing | stdlib | `ApiConfig.from_env()` | config precedence, defaults |
| 2 | `api/serialization.py` | JSON-safe converters: Decimal→str, datetime→ISO, UUID→str; envelope builders `ok(data)`/`err(code,msg,details)` | stdlib | `to_jsonable(obj)`, `ok_response`, `error_response` | money str (no float), nested Decimals, envelope shape |
| 3 | `api/rest/router.py` | path/method → handler table + dispatch | 2, stdlib | `register(method, path, handler)`, `dispatch(method, path) -> (handler, params)` | route matching, 404/405 envelope |
| 4 | `api/rest/handler.py` | `BaseHTTPRequestHandler` subclass: read JSON body, auth check, dispatch, error catch-all, `Content-Type: application/json` | 2,3,(5) | `do_GET/do_POST` | 401 without/with bad token, malformed JSON → 400, handler exception → 500 envelope |
| 5 | `api/auth.py` | token verification (compare_digest), live-armed flag | stdlib | `check_authorization(headers) -> bool`, `arm_live(phrase) -> bool`, `is_live_armed()` | wrong/absent token, constant-time (must not leak), arm phrase exact match, arm reset on stop |
| 6 | `api/rest/routes/status.py` | status/safety/session GET handlers | service, BotSession, serialization | `handle_status()`, `handle_safety()`, `handle_session()` | happy-path contract, service-stopped state |
| 7 | `api/rest/routes/wallet_positions.py` | wallet + positions GET | service, serialization | `handle_wallet()`, `handle_positions()` | exact fields, string Decimals, empty positions |
| 8 | `api/rest/routes/orders.py` | `POST /orders` (submit_intent), `GET /orders` | 2, service, StateStore | `handle_order_submit()`, `handle_order_list()` | happy fill, rejection 422 + reason, market-price enforcement, LIMIT path, event-derived list ordering |
| 9 | `api/rest/routes/market_events.py` | snapshot GET + events GET + trades GET | BotSession, StateStore | `handle_market()`, `handle_events(limit, type)`, `handle_trades()` | snapshot passthrough, type filter, limit bounds |
| 10 | `api/rest/routes/session_control.py` | start/stop/strategy/arm | BotSession, service | `handle_start()` (409 if running), `handle_stop()`, `handle_strategy()`, `handle_arm()` | start/stop transitions, strategy attach validation, arm gating |
| 11 | `api/websocket/frames.py` | RFC 6455 encode/decode (masking, lengths, close/ping/pong) | stdlib (`struct`, `base64`) | `encode_frame(opcode, payload)->bytes`, `decode_frame(reader)->(opcode,payload)`, close-code helpers | handshake accept value (known vectors), masked client frames, 126/127 lengths, fragment rejection, oversize 1009 |
| 12 | `api/websocket/connection.py` | per-connection: handshake, writer thread, outbox, heartbeat, close | 11, stdlib | `Connection(ws_socket, manager)`, `start()`, `send(topic, frame)`, `stop()`, `feed_inbox()` | ping/pong, queue-full drop policy + `dropped` frame, pong timeout close |
| 13 | `api/websocket/manager.py` | registry + broadcast + subscribe/unsubscribe | 11,12 | `register/unregister`, `broadcast(topic, payload)`, `send_sync_replay(events)` | concurrent broadcast, per-topic fan-out, unregister-on-close |
| 14 | `api/websocket/bridge.py` | EventBus subscriber → WS frames; normalizes event names; synthetic safety/session frames; ALL-exception capture | EventBus, manager | `start(event_bus, manager)`, `stop()` | fill→wallet/position/order/trade frames order, exception swallow (bus keeps working), normalization |
| 15 | `api/websocket/ws_server.py` | TCP listener thread: accept → handshake → Connection | 11,12,13 | `start()/stop()`, port bind, auth on handshake (401 close 1008) | bad upgrade → HTTP 400, auth fail → close 1008, handshake success → 101 |
| 16 | `api/server.py` | composes HTTP + WS + BotSession + service; `start()/stop()` | all of api/ | `ApiServer(config)`, `start()`, `stop()`, `urls()` | lifecycle: start→requests work→stop→clean exit, stop idempotent |
| 17 | `api/__init__.py` (+ `api/rest/__init__.py`, `api/websocket/__init__.py`) | package init; prune/absorb the 3 empty scaffold dirs (`middleware/`, `routes/`, `handlers/`) — keep paths if desired, else document removal | — | — | — |
| 18 | `application/bot_session.py` | shared session runner (E.2) | service, adapter, PositionSizer, RegimeSwitcher, StateStore | `BotSession.__init__/start/stop`, `last_snapshot`, `safety_state()`, `poll_count`, `started_at` | poll tick executes intent, safety blocks tick, daily-loss halts, ATR sizing applied, regime switch attaches, day-rollover resets count, warmup seeds |
| 19 | `bin/qt_server.py` | entry point: `python bin/qt_server.py` (env-config) | `api.server` | main() with clean SIGINT shutdown | — (CLI smoke) |

### I.2 Modified files

| # | Path | Change | Tests required |
|---|---|---|---|
| 1 | `application/trading_service.py` | ADD `submit_intent(intent, snapshot) -> (bool, Optional[ExchangeOrder], Optional[str])` — thin public wrapper over existing `_execute_intent` (per B.1/C.4). No behavior change to existing paths. | route-level tests; direct unit: rejection passes reason; fill increments trade_count; works stopped? no — same RuntimeError semantics, documented |
| 2 | `paper_trade.py` | Refactor session to use `BotSession` (E.2) | existing `TestPaperSessionPipeline` must stay green + new BotSession parity tests |
| 3 | `live_trade.py` | Same adoption; live gate/reconciler/telegram wiring preserved | existing live-adjacent tests + BotSession live-mode tests (no real API calls — mock adapter) |
| 4 | `frontend/cli/main_cli.py` | fix `--fast` bug; version via `_version.py` (already) | `tests/test_cli.py` |
| 5 | `tests/test_cli.py` | update stale `"1.4"` assertions → `"1.5.1"`/`"1.6.0"` | itself |
| 6 | `frontend/cli/display.py` | logo version string | — |
| 7 | `_version.py` | `__version__ = "1.6.0"` | import test |
| 8 | `pyproject.toml` | version 1.6.0 (deps unchanged) | — |
| 9 | `CHANGELOG.md`, `README.md`, `PROJECT_STATUS.md`, `DOCUMENTATION_INDEX.md`, `CLAUDE.md`, `.cursorrules`, `.windsurfrules`, `.github/copilot-instructions.md` | v1.6 entry, test count, architecture diagram (API/WS layer), CLI chapter | — |

### I.3 Explicitly untouched

- `core/**` (entirely), `adapters/exchange/**`, `adapters/safety/**`, `adapters/broker_facade.py`, `infra/**`, `modules/**`, `status.py`, `telegram_notifier.py`, `logger.py`, `position_sizer.py`, `regime_switcher.py`, `run_*.py`, `compare_strategies.py`, `download_data.py`, `generate_realistic_data.py`, `qt.py`, `data/**`.

---

## J. Testing Strategy

All new tests in `tests/api/` (`rest/`, `websocket/`, `integration/`) + `tests/application/test_bot_session.py`. Harness: real `ThreadingHTTPServer` + `socket` client on an **ephemeral port** (no mocking of HTTP transport except where noted); `SimulatedClock` injectable where the service permits; `mock.patch` only for `urllib` (market data) and `time.sleep`.

| Concern | Tests | Technique |
|---|---|---|
| REST contracts | every route: status codes, envelope shape, field names, string-money invariants (scan response for `float` in money fields), ISO timestamps | HTTP client against live server |
| Auth/Security | 401 no/malformed token; unknown route 404 envelope; 405 envelope; live mode unarmed → 403 for actions; arm phrase gate | request-level |
| Service integration | `submit_intent` direct: BUY fill (wallet/position updated via bus), rejection (reason passthrough), LIMIT not hit → ok False, trade_count increments, stopped service → RuntimeError | unit + integration |
| Order submission through API | `POST /orders` happy 201; rejected 422 + `details.reason`; MARKET price-forging rejected (400); sessions closed → 409 | integration |
| Risk rejection | notional below $5.50 → 422 `ERR_ORDER_REJECTED` with MIN_NOTIONAL reason; over-budget → position-size reason | integration (RiskEngine untouched — proves no bypass) |
| Wallet/position updates | buy → wallet decremented + position opened (GET + WS frames consistent); partial-fill debit correctness via existing wallet tests | integration |
| WebSocket connection | handshake 101 + computed Accept (RFC test vectors); bad upgrade 400; oversized frame → 1009; masked/unmasked handling | raw socket |
| Subscriptions | subscribe/unsubscribe per topic; unknown topic error frame; fan-out isolation (client A on `wallet` doesn't get `orders`) | two clients |
| Event streaming | emit wallet+position+order events by driving a real paper fill; assert frame sequence + payload parity with `DomainEvent.to_dict()` | integration |
| Disconnect/reconnect | client drops → no exception elsewhere; reconnect + `sync` replay via `event_log` (missed events returned in order, `sync_complete` frame) | raw socket + StateStore seam |
| Error handling | handler exception → 500 envelope (no traceback leak); malformed JSON → 400; EventBus handler exception swallowed by bridge (bus still publishes) | integration |
| Concurrency | N=8 parallel REST clients + 2 WS clients during a fill burst; no deadlock, no lost broadcasts (dropped frames counted), server stays responsive | stress (bounded, ≤5 s) |
| Backpressure | slow reader (no reads) with small `ws_max_queue` → `dropped` frames emitted, fast client unaffected | raw socket |
| BotSession | tick pipeline parity with paper session tests; safety block; daily-loss halt; day-rollover reset; warmup seed; halt↔restart | SimulatedClock-driven, no network |
| Runner adoption | existing `TestPaperSessionPipeline` (plus live-path tests) stay green after refactor | regression |
| Regression | **full `python run_tests.py` — all 788 baseline + new tests green, exit 0** — after every v1.6 commit | run_tests |

Target: ≈ 70–80 new tests → final suite ≈ 860–870 (final number pinned at release audit, NOT a promise of an arbitrary count).

---

## K. Security / Trading-Safety (non-bypassability)

```
API/WS caller
   │  (authed; live: + armed with exact phrase)
   ▼
api/rest → POST /orders                GETs only (read-only views)
   ▼  TradeIntent (validated shape)      ▼
service.submit_intent()  ◄── THE ONLY order-entry path (no other writes exist)
   ▼
OrderManager.process_intent(..., trades_today=service.trade_count, current_market_price=snapshot.last_trade_price)
   ▼
RiskEngine.evaluate() → reject (422 + reason) | approve
   ▼
broker.execute_order(order, snapshot)       # Paper IMMEDIATE / Live real order
   ▼
EventBus → WalletManager / PositionManager / StateStore  (single source of truth)
```

Enforced by:
1. **No mutating endpoints other than `POST /orders` and session start/stop/strategy/arm.** No wallet/position mutation endpoints exist — impossible to forge state.
2. **Market price forced for MARKET** (client-supplied price rejected); LIMIT price only a limit (execution still at/below it, risk checks unchanged).
3. **RiskEngine is called inside OrderManager inside the service** — the API cannot reach execution without passing it. Regression test: rejected intent can never reach the broker (assert `execute_order` mock not called).
4. **Loop safety only via `BotSession`** — the API cannot tick the service without the same safety pre-checks the runners use; breaker/daily-loss/spread/rate checks are non-optional glue in the shared loop.
5. **Live human gate:** (a) standalone `live_trade.py` interactive phrase-gate is untouched; (b) API live mode requires `QT_API_TOKEN` + one-time arm per process via exact phrase `"I understand this uses real money"` — omitted → 403; (c) arm resets on session stop; (d) paper → live mode is NOT switchable at runtime (mode is process-scope, mirroring CLI mode-ladder philosophy).
6. Auth token never logged; `log_requests` redacts `Authorization`; tracebacks sanitized (500 envelope, details logged server-side).

---

## L. Dependencies

**Decision: v1.6 ships with ZERO new dependencies** (project rule: "No new pip dependencies").

- HTTP: `http.server.ThreadingHTTPServer` (stdlib) — single-user, localhost-bound JSON API; no framework features needed.
- WebSocket: in-house RFC 6455 (~300 lines, files 11–15) — deterministic, fully unit-testable with raw sockets; mirrors the repo's existing in-house ethos (BinanceAdapter hand-rolled HMAC client, custom test runner, custom ANSI display).
- Validation: stdlib `json` + hand-written checks (repo already rejects pydantic in practice — declared but unused).

**If (and only if) review rejects in-house WS:** add EXACTLY ONE dependency — `websockets` (pure-Python server+client, no binary deps, MIT) — with the justification: "production-grade RFC 6455, sparing ~300 hand-rolled lines and the fuzz surface; single dev-critical dep; still no framework lock-in." Do NOT accept FastAPI+uvicorn (framework, async stack, breaks the synchronous EventBus design, multiple deps). This decision is a release-gate for the human reviewer.

---

## M. Release Acceptance Criteria (v1.6)

Pass requires ALL:

1. `python run_tests.py` → **all tests pass, exit 0**, count ≥ 788 (every commit; final run at release).
2. REST: every route group in C.2 live and contract-tested; envelope + string-money invariants enforced by tests; auth (401), 404/405 envelopes proven.
3. Order path: `POST /orders` can fill (paper) and can be rejected by RiskEngine with reason surfaced (422); a **proven impossible** bypass: broker not invoked for rejected intents.
4. WS: handshake (RFC vectors), all 7 topics emit on real paper fills, subscribe/unsubscribe, reconnect `sync` replay, heartbeat, backpressure `dropped` frames — all tested; server closes cleanly on `stop()`.
5. `BotSession` extracted; `paper_trade.py`/`live_trade.py` adopted it with existing session tests green; safety checks fire in the API-driven loop exactly as in the CLI loop.
6. Live guardrails: `live_trade.py` gate untouched; API live needs token + phrase arm; arm resets on stop; no runtime paper→live transition.
7. `core/**` shows **zero diff** vs v1.5.1 tag; `application/trading_service.py` diff is additive-only (`submit_intent`).
8. Zero new pip dependencies; `pyproject.toml` dependency list unchanged.
9. Docs: CHANGELOG v1.6.0 entry, README/project docs updated, `_version.py` = 1.6.0, docs mention deprecation of nothing new (no new DEPRECATED markers — the old stack stays as-is).
10. Git: `git tag v1.6.0` from branch; v1.5.1 tag intact on `main` (see N).
11. No v1.7 features implemented (O list untouched).

---

## N. Risks and Migration Strategy

| Risk | Mitigation |
|---|---|
| Duplicated loop safety (E violation) | `BotSession` is THE loop; runners adopt it; tests compare API-driven tick vs runner tick |
| EventBus synchronous exceptions | bridge handler try/except-everything (test proves bus keeps publishing) |
| WS implementation bugs (frame parsing) | RFC test vectors + close-code behavior tests; bounded feature set (no fragmentation, ≤64 KiB) |
| Backpressure deadlock (slow client blocks broadcast) | per-connection queues; drop-oldest policy; stress test |
| `ThreadingHTTPServer` perf ceiling | single-user localhost scope; documented; not a v1.6 blocker |
| Secret leakage (token in logs/URLs) | Authorization header + redaction; never token in query string |
| Runner refactor regression | behavior pinned by existing session tests BEFORE runner adoption; suite must stay green each commit |
| Missing `QuantumTrade-Merged-Project-Plan.md` | documented at top of this plan; reconcile if the file appears |
| Latent bugs found during planning (`qt test --fast`, stale "1.4" assertions) | fixed as incidental items (F.3) with tests |

**Migration / rollback:**
- Straight-line: work on branch `v1.6` from `4a24d5d`/`0111aad`; commit per file group; tag v1.6.0 at acceptance.
- v1.5.1 remains recoverable by `git checkout v1.5.1` (tag to be created now) — zero `core/` changes means even file-level rollback is trivial for the engine.
- Deployment of v1.6 server is opt-in (new entry point `bin/qt_server.py`); existing CLI/runner workflows are untouched, so a day-0 API bug cannot affect running paper/live sessions.

---

## O. Explicitly Deferred to v1.7 or Later

| Item | Why not v1.6 |
|---|---|
| Dashboard / web UI | needs WS client framework + asset pipeline; separate product |
| No-code strategy builder | UI + AST validation of strategy params; not an access-layer feature |
| AI/LLM assistant | out of trading-core scope; integration risk |
| Indian brokers (Zerodha/Kite, etc.) | new `ExchangeAdapter` family + auth flows; sibling release track |
| Plugin system | requires extension ABI + versioning policy |
| Tax reporting | ledger export formats; depends on broker coverage |
| Mobile app | client work; depends on dashboard + real WS infra |
| HTTPS/TLS termination, OAuth, multi-user | localhost single-token is the v1.6 honest boundary |
| Binance WebSocket client (true streaming market data) | exchange-connectivity release (v1.6.x follow-up); v1.6 truth = REST poll → WS push |
| KillSwitch/CapitalManager/PortfolioManager wiring into `TradingEngineService` | core maturity work, not access layer |
| Multi-bot orchestration, API-managed multiple simultaneous sessions | needs process/session registry (v1.6 holds exactly one embedded session) |

---

## Recommended v1.6 Execution Order (concise)

1. **Gate 0:** create `v1.6` branch from `v1.5.1`; tag `v1.5.1` on main now; confirm 788/788.
2. **Foundation:** `api/serialization.py` + `api/config.py` + `api/auth.py` (+ tests).
3. **REST core:** `router.py` + `handler.py` + read routes (status/wallet/positions/events/trades/market) (+ tests).
4. **Service additive:** `submit_intent()` on `TradingEngineService`; `POST /orders` + risk-rejection tests.
5. **BotSession:** extract, test with SimulatedClock, then adopt in runners (suite must stay green at each step).
6. **Session control:** start/stop/strategy/arm routes + lifecycle tests.
7. **WS core:** `frames.py` + handshake tests (RFC vectors).
8. **WS server:** `connection.py` + `manager.py` + `ws_server.py`; heartbeat + backpressure tests.
9. **WS streams:** `bridge.py` + subscriptions + reconnect `sync` replay + integration tests (real fills over WS).
10. **Hardening:** concurrency stress, error-path audit, perf sanity, incidental CLI fixes (F.3).
11. **Release audit:** full suite green ≥788+new, acceptance checklist M, docs/`_version.py`=1.6.0, tag `v1.6.0`, release summary.
12. **STOP** — v1.7 (O) not begun; Binance-WS follow-up tracked separately.

---

## Appendix: Phase A — Baseline Reconciliation (2026-08-17)

Verification performed against the actual repository before any v1.6 code:

| Item | Verdict | Impact on plan |
|---|---|---|
| `QuantumTrade-Merged-Project-Plan.md` | Does not exist anywhere in the workspace (searched `Quantumtrade` tree; only `VERSION_1_5_1_PLAN.md` + this doc are plan files; no ZIP found) | Plan stands on the on-disk baseline; reconcile if the file ever appears |
| `MASTER_SYSTEM_DOCUMENTATION.md` | v1.1-era historical reference (dated Jan 2026); content superseded | Not authoritative; unused as design source |
| v1.5.1 baseline integrity | `git log`: `4a24d5d` + `0111aad`, clean working tree (only this plan doc untracked); 788/788 green | Gate 0: tag `v1.5.1`, branch `v1.6` |
| `api/` scaffolding | Empty dirs on disk, **not tracked by git** | Files under `api/` are pure additions; no conflict |
| `run_tests.py` | Auto-discovers `tests/**/test_*.py`; CLI has NO `--fast` flag | Confirmed latent bug: `qt test --fast` (main_cli.py:125-131) would fail; F.3 stays |
| Stale version assertions | `tests/test_cli.py:99` and `:605` assert `"1.4"` in output | F.3 fix required; trailing-stop regression docstring mention of v1.4.x is historical text (kept) |
| Dependency reality | Repo imports `urllib` only; `requests` imported nowhere; `pydantic` declared-unused; `click` optional; Python ≥3.11 per pyproject | Zero-new-deps decision (L) holds; docs fix already at CLAUDE.md "stdlib + requests only" (worth correcting in v1.6 doc sweep) |
| Service boundary | `TradingEngineService` = the only application boundary; `_execute_intent` is private; `process_snapshot` requires `start()`; safety/ATR/regime glue lives in runners | `submit_intent()` additive method stands; `BotSession` extraction stands (E.2); no `core/` changes |
| Event catalogue | Full list verified (A.1); `OrderCancelled` (LL) has no production emitter; live path emits `OrderFilled` via broker with `fee:"0"`; `DomainEvent.to_dict()` is JSON-ready | WS bridge normalizes names; bridge must be exception-proof (EventBus re-raises after all handlers) |
| Wallet/Position shape | `Wallet` immutable; `Position` has NO `unrealized_pnl` (compute from qty × last price); `market_value` raises NotImplementedError | API marks P&L as computed server-side; string-money rule (C.1) |
| Session counters | paper never resets `trade_count`; live resets on UTC rollover | BotSession unifies (UTC rollover reset in both modes); pinned by tests BEFORE runner adoption |
| Status view | `service.get_status()` exists and returns float balance fields | API/WS serialization converts to string-money; no new service getter needed |

### ZIP reconciliation — `quantumtrade_v1.4.1.zip` (added after plan creation)

| Check | Finding |
|---|---|
| Contents | v1.4.1-era handoff snapshot (`HANDOFF.md`: 795 tests, 4 phases) — **older than the v1.5.1 baseline**; no `application/`, no `_version.py` |
| `core/` identity | `core/wallet/wallet.py`, `core/events/event_bus.py` byte-identical (MD5) to v1.5.1 — same lineage, untouched |
| Test files | 32 in ZIP vs 41 in v1.5.1 |
| `QuantumTrade-Merged-Project-Plan.md` | NOT present in the ZIP either |
| Extra dirs (`ai/`, `backtest/`, `docs/`, `infra/bootstrap`, `infra/config`, `infra/logging`, `modules/registry/`, `adapters/binance|simulated|bridge|feeds`, `tests/ai`, `tests/integration`, `api/`) | **All empty scaffolding** (`__init__.py` only or nothing) — pre-planned future structure, NO implemented code |
| Impact | v1.5.1 remains authoritative. Empty scaffold dirs are NOT features (per B.2). The ZIP's `api/` (0 files) is superseded by the on-disk `api/rest/…`, `api/websocket/…` empty dirs the v1.6 plan populates. No plan adjustments required. |

**Phase B starts from the plan as-is, with the deltas above as the only adjustments outside it.**