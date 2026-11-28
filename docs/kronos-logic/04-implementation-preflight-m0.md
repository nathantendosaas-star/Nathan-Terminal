# Kronos-inspired Forecasting — M0 Repository and Provider Preflight

**Date:** 2026-11-28  
**Baseline commit inspected:** `b21b490e8d0c897e75c83e0ae83e171fdd8be76b`  
**Strategy:** `Nathan_Terminal_Kronos_Build_Strategy` v1.0  
**Source baseline:** `Kronos-llm_implementation.md`  
**Status:** Preflight findings recorded; implementation gates remain open.  
**Scope:** Documentation only. No application code, secrets, provider streams, paid inference, migrations, or production settings changed.

## 1. Architecture decision

The first implementation is the **Gemini-first, Kronos-inspired numerical pipeline**:

1. Existing market-data adapters provide canonicalized observed candles.
2. A deterministic Python `MarketContextEncoder` builds versioned numerical context.
3. The existing server-side Gemini integration forecasts exactly one next interval per call.
4. Python strictly parses and validates the numerical response, then assigns trusted timestamps and provenance.
5. Only validated predicted steps are appended to subsequent forecast context.
6. Observed candles and predicted candles remain separate in storage and charts.

This is not original Kronos BSQ tokenization, not the pretrained Kronos Transformer, and not the learned Kronos decoder. Do not create S1/S2 IDs or claim pretrained Kronos compatibility.

The existing optional local Kronos-mini engine remains separate and unchanged. No automatic fallback between engines is permitted.

## 2. Verified repository map

Repository: `nathantendosaas-star/Nathan-Terminal`  
Default branch: `main`  
Repository permissions: admin, maintain, push, pull confirmed.

All required source documents exist on `main`:

- `Kronos-llm_implementation.md`
- `docs/kronos-logic/01-tokenizer-logic.md`
- `docs/kronos-logic/02-predictor-logic.md`
- `docs/kronos-logic/03-decoder-logic.md`

### Existing implementation locations

| Responsibility | Actual path | Preflight finding |
|---|---|---|
| API startup and router registration | `backend/app/main.py` | Existing FastAPI app; forecasting and analysis routers already registered |
| Existing Kronos-mini engine | `backend/app/forecasting/kronos.py` | Optional lazy local model; must remain isolated |
| Existing forecast routes | `backend/app/forecasting/router.py` | Current `/api/v1/forecasts` route is Kronos-mini |
| Gemini Analyst/provider call | `backend/app/analysis/router.py` | Existing HTTPX REST integration and model allowlist |
| Binance REST candles | `backend/app/market_data/binance.py` | Public Spot REST adapter; returns normalized OHLCV records |
| Twelve Data REST candles | `backend/app/market_data/twelve_data.py` | API-key-backed REST adapter; normalizes and sorts records |
| Technical features | `backend/app/market_data/technical.py` | Deterministic indicators; not the proposed versioned feature encoder |
| PostgreSQL connection | `backend/app/database.py` | psycopg 3; private schema/search path |
| Existing migration | `backend/migrations/001_initial_postgresql.sql` | Only current migration; next additive migration should be forward-only |
| Authentication | `backend/app/auth/router.py` and middleware in `backend/app/main.py` | Single-owner password authentication; bearer token currently carries expiry, not a multi-user identity |
| Forecast chart | `frontend/src/components/KronosForecastChart.tsx` | Already renders distinct historical and forecast candlestick series |
| Main chart | `frontend/src/components/MarketChart.tsx` | Historical OHLCV chart |
| Frontend market API/types | `frontend/src/lib/marketData.ts` | Existing forecast types are Kronos-mini-specific |
| Binance browser stream | `frontend/src/lib/binanceStream.ts` | Current Binance stream is opened by the PWA, not coordinated by the backend |
| Frontend app | `frontend/src/App.tsx` | Forecast workspace currently invokes existing Kronos-mini route |
| CI | `.github/workflows/ci.yml` | PostgreSQL 17 backend tests, frontend build, Docker/Compose validation |

### Proposed path mapping for later milestones

The proposed `backend/app/services/forecasting/` paths do not match the current package layout. Avoid creating a second services package solely to match the proposal. The natural location is the existing `backend/app/forecasting/` package, for example:

- `backend/app/forecasting/market_context.py`
- `backend/app/forecasting/market_data_validation.py`
- `backend/app/forecasting/response_decoder.py`
- `backend/app/forecasting/forecast_validator.py`
- `backend/app/forecasting/gemini_forecaster.py`
- `backend/app/forecasting/sequential_runner.py`
- `backend/app/forecasting/prompt_templates.py`

There is currently no `backend/app/schemas/` or `backend/app/repositories/` package in the tree. Before M1/M4, choose whether a small dedicated forecasting schema/repository package is justified; do not duplicate existing models or introduce abstraction without need. If created, keep request/response models separate from persistence records.

The existing market adapters return `time`, `close_time`, OHLC and volume. They do not currently provide a shared canonical candle contract with explicit finality, receive timestamp, source timestamp, amount/turnover, quality flags and missing-interval metadata. Binance REST can include a currently-forming kline; Twelve Data normalization currently substitutes zero for absent volume. The new encoder must validate and represent these cases explicitly rather than treating them as fully closed, complete observations.

## 3. Gemini provider preflight

### Verified

- Existing provider integration is in `backend/app/analysis/router.py`, using HTTPX against Google's `generateContent` REST endpoint.
- Existing default model alias/ID is `gemini-3.8-flash`.
- Existing allowlist also includes `gemini-3.6-flash`.
- Google's current model documentation lists both IDs as stable/available; `gemini-3.8-flash` is the recommended first candidate.
- Gemini 3.8 Flash supports structured outputs / JSON Schema. The provider response must still be parsed and validated by Python.
- The current analyst prompt and analyst purpose must remain separate from the numerical forecasting prompt, schema, endpoint and persistence.
- No Gemini API key value was inspected or copied into this report.

Official references:
- Models: https://ai.google.dev/gemini-api/docs/models
- Gemini 3.8 Flash model card and limits: https://ai.google.dev/gemini-api/docs/models/gemini-3.8-flash
- Structured output: https://ai.google.dev/gemini-api/docs/structured-output
- Pricing: https://ai.google.dev/gemini-api/docs/pricing

### Pricing and account-specific unknowns

Google's published Standard pricing for Gemini 3.8 Flash lists a free tier. Paid-tier token pricing is published as:

| Period | Input / 1M tokens | Output / 1M tokens |
|---|---:|---:|
| Through 2026-12-31 | $0.75 | $3.75 |
| From 2027-01-01 | $1.50 | $7.50 |

Output pricing includes thinking tokens. These published prices are not a forecast cost estimate. The actual project quota, billing status, per-minute limits, and availability of the configured API key were not verified. No live API smoke test was performed.

### Provider decision

Reuse the existing Gemini HTTPX client configuration and server-side `GEMINI_API_KEY`. Do not add a competing SDK/client or new secrets until the existing integration is refactored behind a small internal adapter. Use `gemini-3.8-flash` as the initial server-side model selection; retain the existing model allowlist unless a later reviewed change justifies it. Never accept a model ID or system prompt from the browser.

## 4. Market-data provider preflight

### Twelve Data

The connected Twelve Data account reports an API plan limit of **800 daily credits** and current usage of **1** at the time checked (2026-11-28). This matches Twelve Data's published Basic/free plan: 8 API credits per minute, 800 per day and 8 trial WebSocket credits.

Basic plan documentation lists real-time US equities/ETFs, forex and crypto, but only 8 trial WebSocket credits. Each successful symbol subscription consumes WebSocket credits according to the subscription method. The actual entitlement and symbol-level WebSocket subscription response were not tested. The connected Twelve Data tool exposes REST usage, not the user's WebSocket subscription entitlement.

The current application has a Twelve Data REST adapter only. There is no Twelve Data WebSocket adapter in this repository. Therefore:
- Keep Twelve Data REST as the verified integration path for now.
- Do not claim that the application currently streams Twelve Data data.
- Do not add Twelve Data streaming until the exact symbols, event schema, subscription limits and actual account entitlement have been tested.
- Keep provider-specific parsing in the adapter, not in the feature encoder.

**Licensing note:** the Basic individual plan is for personal/internal use and is not licensed for commercial display to third-party users. Reassess the plan before exposing Twelve Data market data to customers or the public.

References:
- Individual pricing and WebSocket credits: https://twelvedata.com/pricing
- API/WebSocket credits: https://support.twelvedata.com/en/articles/5615854-credits
- WebSocket API docs: https://twelvedata.com/docs

### Binance

The existing frontend uses Binance public Spot Kline WebSocket streams without API credentials. The official Spot WebSocket documentation states:
- A connection is valid for 24 hours.
- Server ping frames are sent every 20 seconds; a pong is required within one minute.
- A connection is limited to 5 incoming messages per second and 1,024 streams.
- A `serverShutdown` event can precede disconnection.

The existing browser adapter reconnects after close with exponential backoff, but it does not explicitly schedule a 24-hour rotation or react to the documented `serverShutdown` event. It is currently a frontend connection, while the cloud implementation baseline assigns provider stream coordination to the backend. Treat the backend coordinator as new work; do not assume it already exists.

Reference: https://developers.binance.com/en/docs/products/spot/web-socket-streams

### Initial market-data decision

For the Gemini-first forecasting milestones, use existing REST candle retrieval as the first source of canonical observed snapshots. Keep Binance public Spot support and Twelve Data REST support behind their existing adapters. The market-context encoder must not parse provider payloads. Backend-managed live stream coordination is a separate M1 concern and must not be simulated by relabeling the current browser stream as a backend service.

## 5. Render, Supabase and job durability

### Current Render service verified

The connected Render workspace contains one service for this repository:

- Service: `Nathan-terminal-api`
- Type: Docker web service
- Repository branch: `main`
- Root directory: `backend/`
- Plan: **Free**
- Instances: **1**
- Auto deploy: enabled on commit
- No separate background worker service was found.

Render's Free web-service documentation states that services spin down after 15 minutes without inbound HTTP/WebSocket traffic, take about one minute to wake, may restart at any time, have ephemeral filesystems, and do not support persistent disks, scaling beyond one instance, or one-off jobs.

The app already uses Supabase PostgreSQL through `backend/app/database.py`; that is the appropriate durable store for forecast jobs, immutable snapshots and per-step records. The Render container filesystem must not be used for job state or durable snapshots.

References:
- Render Free service limits: https://render.com/docs/free
- Render persistent disks: https://render.com/docs/disks

### Durability decision / blocker

The current deployment does **not** provide a durable background worker or managed queue. An in-process FastAPI background task alone is not an acceptable implementation of M4 because a Render restart or spin-down can interrupt it.

M4 must use database-backed job state and per-step checkpoints, idempotent step persistence, bounded leases/heartbeats and restart recovery. The design must be explicit about the failure window between a provider response and its database commit; do not claim exactly-once provider invocation. If robust continuous worker execution is required, a paid Render worker or separately approved queue/service is needed. No paid infrastructure is approved by this preflight.

## 6. Supabase and auth findings

- The application connects directly to Supabase PostgreSQL with psycopg 3.
- The application uses the private `app` schema and does not use browser-side database credentials.
- The current migration convention consists of `backend/migrations/001_initial_postgresql.sql`; add a forward-only next migration only after confirming schema and deployment sequencing.
- Current persistence code is largely implemented in feature routers; no repository package exists yet.
- Current authentication is single-owner password authentication. The bearer token has an expiry claim but no multi-user subject. Forecast authorization must match the current single-owner boundary unless multi-user auth is separately designed and approved.
- Do not alter trade, journal, risk, session, monitoring, auth or thesis tables for forecasting.

## 7. CI and deployment baseline

At the inspected `main` commit, GitHub Actions run #45 completed successfully:
- Backend tests (PostgreSQL): success
- Frontend typecheck and production build: success
- Docker Compose configuration and image builds: success

The Vercel commit status was also reported as successful. This verifies the current CI/deployment check result only; it is not a live provider/model smoke test.

The Render service is configured to auto-deploy from `main`. Its current service configuration is Free, one instance, and Docker-based. The checked-in `DEPLOYMENT.md` describes a Docker Compose deployment, so deployment documentation and the actual connected Render/Vercel arrangement are not fully aligned.

## 8. Proposed conservative initial limits

These are safe implementation defaults for a mocked first release, not evidence of model quality and not approval for paid inference:

| Control | Initial proposal |
|---|---:|
| Observed context | 128 closed candles |
| Maximum forecast horizon | 5 intervals |
| Concurrent forecast jobs | 1 |
| Retry per invalid/transient step | At most 1, separately classified |
| Forecast trigger | Explicit user action only |
| Paid Gemini spend | $0/day and $0/job until separately approved |
| Feature flag | Disabled by default |
| Real-provider tests in CI | Never; mocked only |

The actual input-token budget, daily request allowance and latency limit cannot be finalized until a single-step fixture is measured against the user's actual Gemini project quota. Do not infer quota from the public model context window. If the free quota is unavailable or exhausted, fail closed; do not silently switch to paid billing or another model.

## 9. M0 blockers and exit checklist

| Gate | Result | Required action |
|---|---|---|
| All four strategy/source documents on main | PASS | None |
| Actual repository file map | PASS | Use existing package conventions |
| Existing Gemini integration/model IDs | PASS, account quota unknown | Confirm project quota before live smoke |
| Gemini structured output support | PASS | Implement strict Python validation in M2 |
| Gemini pricing and zero-paid default | PARTIAL | Owner must approve any non-zero paid budget |
| Twelve Data API plan and usage | PASS | Basic/free REST quota observed |
| Twelve Data WebSocket symbol entitlement | NOT VERIFIED | Test exact symbol subscriptions before any WS implementation |
| Binance stream lifecycle | PASS with implementation gap | Handle 24h rotation and serverShutdown in stream work |
| Supabase persistence conventions | PASS | Add forward-only migration in M4 |
| Render restart/background durability | BLOCKED for in-process jobs | Design and test DB-checkpoint recovery; no durable worker exists |
| CI baseline | PASS | Preserve mocked CI |
| Production inference / live stream | NOT RUN | Requires explicit approval and budget |

**M0 status: preflight findings are complete, but M0 is not fully cleared for M1/M3 activation.** The remaining hard gates are the actual Gemini project quota/budget decision, Twelve Data WebSocket entitlement if that stream is required, and a restart-safe job execution design compatible with the current free Render service.

## 10. Explicit non-changes

This preflight did not:
- create forecasting application code or schemas;
- change the Gemini Analyst;
- change the existing Kronos-mini engine;
- change market-data routes or provider connections;
- create or apply a Supabase migration;
- change Render or Vercel configuration;
- invoke Gemini, Binance or Twelve Data live market streams;
- enable a feature flag or authorize paid spend;
- change risk, trade, journal, session, monitoring or thesis behaviour.

The next production-code milestone remains **M1 — deterministic market-context encoder**, after the M0 open gates are resolved. M2 response decoding/validation must precede M3 Gemini prediction, as required by the build strategy.
