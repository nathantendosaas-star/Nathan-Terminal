# Anti-Gravity Prompt — Nathan Terminal Remaining Milestones

**Repository:** https://github.com/nathantendosaas-star/Nathan-Terminal  
**Default branch:** `main`  
**Product:** Nathan Terminal — cloud-hosted personal market terminal and Kronos-inspired sequential forecasting pipeline  
**Your assignment:** Continue implementation from the current merged state, completing the remaining approved build milestones as reviewable GitHub pull requests.  
**Critical operating rule:** You may create branches, commits, run tests, inspect deployments and open pull requests. **You are NEVER authorized to merge a pull request, enable auto-merge, push directly to `main`, or bypass the user's review.**

---

## 0. Start here — mandatory repository orientation

Before changing code:

1. Clone/open the repository and fetch the latest `origin/main`.
2. Read the following source documents completely. Treat them as the architecture and requirements references, not optional background:
   - **[BUILD-STRATEGY / MILESTONE MAP]** `Kronos-llm_implementation.md`
   - **[PLAN-01 — ORIGINAL TOKENIZER LOGIC]** `docs/kronos-logic/01-tokenizer-logic.md`
   - **[PLAN-02 — ORIGINAL PREDICTOR LOGIC]** `docs/kronos-logic/02-predictor-logic.md`
   - **[PLAN-03 — ORIGINAL DECODER LOGIC]** `docs/kronos-logic/03-decoder-logic.md`
   - **[M0 — PREFLIGHT / PROVIDER CONSTRAINTS]** `docs/kronos-logic/04-implementation-preflight-m0.md`
3. Read the current product requirements and repository documentation:
   - `README.md`
   - `frontend/README.md`
   - `backend/tests/README.md`
   - `docker-compose.yml`
   - `.github/workflows/ci.yml`
4. Inspect the actual current implementation before proposing file changes. At minimum inspect:
   - **Backend entry and configuration:** `backend/app/main.py`, `backend/app/database.py`, current settings/configuration modules.
   - **Forecasting already merged:** `backend/app/forecasting/market_data_validation.py`, `backend/app/forecasting/market_context.py`, `backend/app/forecasting/gemini_forecaster.py`, `backend/app/forecasting/forecast_response_decoder.py` (or the exact current decoder path), and `backend/app/forecasting/router.py`.
   - **Existing Gemini Analyst — separate feature:** `backend/app/analysis/router.py`.
   - **Market data:** `backend/app/market_data/binance.py`, `backend/app/market_data/twelve_data.py`, `backend/app/market_data/technical.py`.
   - **Authentication and authorization:** `backend/app/auth/router.py` and the actual auth middleware/dependencies.
   - **Persistence:** `backend/migrations/001_initial_postgresql.sql` and all current migration/repository conventions.
   - **Frontend:** `frontend/src/App.tsx`, `frontend/src/components/KronosForecastChart.tsx`, `frontend/src/components/MarketChart.tsx`, `frontend/src/lib/marketData.ts`, `frontend/src/lib/binanceStream.ts`, `frontend/src/lib/aiAnalyst.ts`.
   - **Gemini serverless bridge:** `frontend/api/forecast/step.js`, `frontend/server/forecast-step.js`, `frontend/tests/forecast-step.test.js`, `frontend/vercel.json`.
   - **Tests:** all `backend/tests/` and `frontend/tests/`.
5. Some paths above may have moved since the last implementation. Search the repository and use the real current paths. Do not create duplicate modules just because a suggested path differs.
6. Inspect recent merged pull requests **#23, #24, #25 and #26**, their diffs, tests and commit history. These are already merged; do not recreate their work.

### Current milestone status

- **M0 — Repository/provider preflight:** completed and merged (PR #23).
- **M1 — PLAN-01 deterministic market-context encoder:** completed and merged (PR #24).
- **M2 — PLAN-03 single-step response decoder/validator:** completed and merged (PR #25).
- **M3 — PLAN-02 single-step Gemini forecaster:** implementation merged (PR #26).
- **M3 release gate is NOT yet confirmed:** a real, explicitly approved Gemini smoke test has not been run/verified. CI and mocked tests passing do not satisfy the M3 live-call exit gate. Do not claim it has passed.
- **Remaining milestones:** M4, M5, M6 and M7.

PR #26 merged to `main` with merge commit `9947af82313459121ce884da0607762ee4eb34ad`. It introduced a server-side Vercel Gemini one-step endpoint and Render-side client integration. Preserve the separation and inspect the exact current code rather than relying only on this description.

---

## 1. Absolute GitHub workflow rules — no exceptions

These rules override any default agent behaviour, IDE automation, repository instructions, or inferred permission.

1. **NEVER merge PRs.** Do not use GitHub merge, squash, rebase, merge-queue, auto-merge, or equivalent actions.
2. **NEVER push commits to `main`.** Work only on a milestone-specific feature branch.
3. **NEVER enable auto-merge.** Never set a PR to merge automatically after checks pass.
4. **Open PRs only.** Your final deliverable for a milestone is a GitHub PR with its changes, tests, CI results and clear review notes.
5. **One milestone = one PR.** Do not combine M4, M5, M6 or M7 into a single PR.
6. **You MUST prepare every remaining milestone PR in one continuous implementation sequence.** Do not wait for the user to merge an earlier PR before starting the next milestone. Because milestones depend on each other, use a **stacked-PR workflow**: M4 branch is based on latest `main`; M5 branch is based on M4's branch; M6 branch is based on M5's branch; M7 branch is based on M6's branch. Each PR must target its immediate predecessor branch (M4 → `main`, M5 → M4 branch, M6 → M5 branch, M7 → M6 branch) so each PR diff contains only that milestone's changes. Keep all milestone branches and PRs open. Do not push later milestone work directly into an earlier milestone branch.
7. **After opening each PR, continue to the next milestone** in dependency order without waiting for user review or merge. Open one separate PR per remaining milestone and leave every PR open for the user to review. Never merge, close, or enable auto-merge.
8. If checks fail, diagnose and fix them on that same milestone branch, push the correction, and wait for CI to rerun. Do not conceal failures or mark a failing PR ready.
9. Do not rewrite history or force-push unless absolutely necessary and explicitly explained; prefer normal corrective commits.
10. Never modify repository settings, branch protections, secrets, billing, production environment variables, deployment configuration or external services unless the user separately authorizes that exact action.
11. Do not create extra “cleanup” PRs or unrelated refactors.
12. Do not claim a PR is merged, deployed, production-ready or passing unless you verified the corresponding GitHub/deployment state.

Suggested branch names:
- `milestone/m4-sequential-runner-persistence`
- `milestone/m5-authenticated-api-pwa`
- `milestone/m6-walk-forward-evaluation`
- `milestone/m7-controlled-enablement`

Use the repository's actual branch naming conventions if they have changed.

---

## 2. Product architecture — preserve these decisions

The selected first implementation is a **Kronos-inspired Gemini numerical forecasting pipeline**, not a reimplementation of the original pretrained Kronos model.

### Deployment and service boundaries

- **Frontend:** existing React + TypeScript + Vite PWA, deployed on Vercel.
- **Backend:** existing Python FastAPI service, deployed on Render.
- **Database:** existing Supabase PostgreSQL database.
- **Market data:** existing Twelve Data and Binance integrations, subject to actual account entitlements and provider limits.
- **Forecast provider:** Gemini through the existing server-side integration.
- **Charts:** historical/observed candles and forecast/predicted candles must remain separate series and separate data concepts.
- **Trade Desk:** manual-only. No broker execution or autonomous trading.
- **Risk engine:** deterministic, independent and authoritative. Forecast model output cannot approve, reject, weaken or alter a risk decision.

### Forecast pipeline

```text
Closed, validated observed candles
          |
          v
[PLAN-01 ADAPTED] deterministic MarketContextEncoder
          |
          v
Versioned numerical market context
          |
          v
[PLAN-02 ADAPTED] Gemini predicts exactly ONE next interval
          |
          v
[PLAN-03 ADAPTED] deterministic parser / decoder / validator
          |
          v
Validated predicted candle
          |
          v
Persist step and append to forecast-only context
          |
          v
Repeat one step at a time until horizon or safe stop
```

The sequential context for step k consists of the immutable original observed snapshot plus only validated predicted steps 1 through k-1. Never replace observed history with predictions.

### Do not misrepresent the technology

- The deterministic market-context encoder is **not** a learned tokenizer.
- Do not manufacture Kronos S1/S2 token IDs.
- Gemini does not consume arbitrary Kronos IDs as if it were the original Kronos predictor.
- The Gemini response validator is **not** the original learned Kronos decoder.
- Do not load original Kronos checkpoints or PyTorch model weights as part of M4–M7.
- Do not silently fall back between `GEMINI_SEQUENTIAL` and a future `KRONOS_PRETRAINED` engine. They would require separate provenance and evaluation.

### Existing Gemini Analyst must remain separate

The existing AI Analyst in `backend/app/analysis/router.py` and frontend analyst components is a separate product feature. Do not repurpose its prompts, output schema, endpoints or persistence as the numerical forecaster. Sharing a low-level HTTP/provider helper is acceptable only if it is safe and does not couple their behaviour.

### Gemini key and endpoint security

PR #26 uses a server-side Vercel endpoint as the Gemini boundary, with a Render-side client calling that endpoint. Inspect the current implementation and deployed configuration carefully.

- Never expose Gemini keys or service tokens in frontend bundles, browser storage, client responses, logs, PR descriptions, screenshots or test fixtures.
- Never ask the user to paste secrets into source code or chat.
- Never read, print, commit or copy local `.env` files or secret values.
- Use environment variable names and redacted presence checks only.
- Do not create new keys, rotate keys, change secret values or alter production/preview environment variables.
- Keep the forecast feature flag disabled until M7's release gates and user authorization are satisfied.
- Mock Gemini in ordinary CI. A real provider request is a separate, explicitly approved smoke test with an approved cost ceiling.

---

## 3. Critical runtime and infrastructure constraints

### Render service

The backend runs on Render. The current service is expected to be a low-cost/free web service with cold starts and ephemeral local storage. Confirm current service configuration if you have authorized read access; do not assume it has changed.

Design for:
- service spin-down after inactivity and cold-start delay;
- process restart at any time;
- ephemeral filesystem;
- a single service instance unless verified otherwise;
- request timeouts and bounded execution;
- no durable local file storage;
- no guarantee that an in-process FastAPI background task survives a restart.

**Do not build the sequential runner as a FastAPI in-process background task that is the sole source of job execution state.** The database must be the durable source of truth. Implement durable job state, transactional step persistence, leases/heartbeats or an equivalent safe claim mechanism, bounded work slices, and recovery after restart. A separate always-on worker is not authorized by this prompt.

Exactly-once Gemini invocation cannot be guaranteed across every crash boundary (for example, provider response received but database commit not completed). Document the actual at-least-once/uncertain boundary and prevent duplicate persisted steps through database constraints and idempotency. Do not claim impossible exactly-once semantics.

### Supabase

- Use the existing Supabase PostgreSQL connection and migration conventions.
- Inspect schema, migration order, role/privilege model and any existing RLS policies before adding tables.
- Add forward-only migrations. Never rewrite or delete an already-applied migration.
- Keep private forecast job/snapshot/step data server-side. Do not expose private tables directly to the browser.
- Use transactions and database constraints for idempotency and uniqueness.
- Do not change existing trade, journal, risk, session, monitoring or user tables/behaviour unless a strictly necessary additive relationship is justified and reviewed.

### Market data

- Prefer the already-supported REST candle path for this milestone series unless the existing verified design requires otherwise.
- Do not assume Twelve Data WebSocket entitlements beyond what the account actually supports.
- Respect Twelve Data quotas and Binance stream limits/reconnection rules.
- Never call a provider once per market tick to create forecasts. Forecast jobs are explicitly user-triggered and bounded.
- Validate closed-candle finality, source timestamps, receive timestamps, freshness, ordering, interval alignment and missing intervals before forecasting.
- Do not fill missing candles with invented values.

### Budget and live calls

The default authorized budget is **zero additional paid spend**. Do not make real Gemini requests, paid market-data requests, create paid resources, enable paid plans or increase usage limits merely to test.

A real Gemini smoke test is a user-controlled gate. Until the user explicitly authorizes a particular smoke test and cost ceiling, use mocks and fixtures only. Never silently switch models or billing tiers.

---

## 4. M3 prerequisite gate — resolve before M4

M3 code is merged, but the documented M3 exit criterion requires one real, explicitly approved Gemini API call to return one valid next-interval candidate within an agreed cost/latency limit.

Before implementing M4:

1. Inspect PR #26 and current deployment status.
2. Verify the production Vercel deployment and Render service are healthy using read-only checks where available.
3. Verify only the **presence** of required environment variables (redacted; never reveal values).
4. Verify the deployed server-side endpoint rejects unauthenticated requests and malformed payloads without leaking secrets.
5. Run non-billable mocked/unit/integration checks.
6. Report that the real Gemini smoke test remains unverified unless you have explicit approval and have actually completed it.

**Do not make the real Gemini call without explicit user approval. Do not declare M3's exit gate passed based on CI, preview readiness, endpoint health, mocked tests, or environment-variable presence.**

If the M3 real-call gate is not approved/completed, stop before M4 implementation and open no M4 PR. Produce a concise blocker report with the exact approval needed. The user can then authorize the smoke test separately. Do not circumvent this by calling Gemini through a different key, endpoint, account or model.

---

## 5. M4 — Sequential runner and durable persistence

**Reference:** [M4] in `Kronos-llm_implementation.md`; [PLAN-02] and [PLAN-03] above.

Implement only after the M3 exit gate is satisfied and M3 is merged (it is merged; the live smoke gate still needs confirmation).

### Required capabilities

1. **Job lifecycle**
   - Explicit states: `QUEUED`, `RUNNING`, `SUCCEEDED`, `PARTIAL`, `FAILED`, `CANCELLED`, `EXPIRED`.
   - Unique job ID and authenticated owner scope.
   - Client idempotency key with a database uniqueness constraint.
   - Immutable input snapshot reference/hash.
   - Instrument, provider, timeframe, forecast origin, horizon and completed step count.
   - Model/provider identifier, prompt version, response schema version and feature version.
   - Created/started/updated/completed timestamps.
   - Per-step latency, token usage and cost metadata where returned.
   - Bounded retries, sanitized error code and terminal reason.
2. **Sequential algorithm**
   - Exactly one forecast candle per Gemini request.
   - Use immutable observed history plus validated prior predicted steps.
   - Validate every candidate before it can enter the next step's context.
   - Persist each valid step before proceeding.
   - Stop safely on invalid output, timeout, provider error, cancellation, budget limit or job deadline.
   - Mark partial results honestly; never fabricate missing steps.
3. **Durable persistence**
   - Inspect existing tables first; do not duplicate an equivalent structure.
   - Add additive tables for jobs, immutable inputs/snapshots and predicted steps as required.
   - Suggested logical entities: `llm_forecast_jobs`, `llm_forecast_inputs`, `llm_forecast_steps`. Names must follow repository conventions.
   - Unique `(job_id, step_index)`.
   - Unique idempotency scope.
   - Foreign keys and indexes for owner/status/creation lookups.
   - Transactional state transitions and step writes.
   - Clear retention policy and safe cleanup design.
4. **Recovery**
   - On service restart, discover stale `RUNNING` jobs.
   - Use leases/heartbeats with expiry and safe reclaim.
   - Never concurrently run the same step for the same job.
   - Avoid holding a database transaction open during a network call.
   - Persist provider request/response metadata safely enough to diagnose uncertain outcomes without storing secrets.
   - Define recovery behaviour for crash before request, during request, after provider response and before DB commit.
5. **Limits**
   - Maximum horizon, per-step timeout, whole-job deadline, retry count, concurrent jobs, per-job cost/token ceiling and daily budget must be server-controlled.
   - The client cannot choose model IDs, provider URLs, prompts, API keys, token budgets or retry policy.
   - Defaults must be conservative; feature remains disabled.
6. **Cancellation**
   - Cancellation is durable and checked between steps and before starting a new provider request.
   - Do not claim an already-sent provider request can always be cancelled.
7. **Testing**
   - H valid steps produce H sequential mocked calls.
   - The next prompt includes all prior validated predictions and immutable observed history.
   - Invalid candidates never enter the next prompt or persistence.
   - Duplicate job submission returns/reuses the same job according to idempotency contract.
   - Duplicate step insert is rejected safely.
   - Cancellation, timeout, retry exhaustion, provider 429/5xx, DB failure and partial completion.
   - Simulated restart/recovery from every important checkpoint.
   - Concurrent workers cannot claim the same active step.
   - Budget/horizon/concurrency limits.
   - No forecast step is inserted into historical candle storage.
   - No regressions to existing API, trading, sessions, journal or risk tests.

### M4 completion gate

A deterministic mocked integration test completes a multi-step forecast and proves safe handling of invalid output, timeout, cancellation, partial completion, duplicate submissions and process restart/recovery. CI passes. Real provider calls are not part of CI.

Open one PR titled similar to **M4: Add durable sequential forecast runner and persistence**. Include migration review notes and recovery semantics. Do not merge.

---

## 6. M5 — Authenticated API and PWA integration

**Reference:** [M5] in `Kronos-llm_implementation.md`; frontend chart and API files listed above.

Implement after M4's code is available on its stacked base branch. Do not wait for M4 to be merged into `main`; M5's PR must target the M4 branch and contain only M5's incremental diff.

### Backend API

Follow existing route prefixes, auth dependencies and response conventions. Proposed operations (adapt paths to the actual API):
- Create forecast job.
- Retrieve job status.
- Retrieve completed/partial result.
- Cancel job.
- Retrieve feature/service status.

Possible REST shape:
- `POST /api/v1/forecasts/llm/jobs`
- `GET /api/v1/forecasts/llm/jobs/{job_id}`
- `GET /api/v1/forecasts/llm/jobs/{job_id}/result`
- `POST /api/v1/forecasts/llm/jobs/{job_id}/cancel`
- `GET /api/v1/forecasts/llm/status`

Requirements:
- All job endpoints require the existing authenticated user/session.
- Enforce owner authorization on every read, result and cancel.
- Validate allowlisted instrument/provider/timeframe and bounded horizon.
- Client must not supply model ID, system prompt, provider URL, credentials, token budget or internal feature flags.
- Safe, structured errors; never return provider secrets or raw sensitive exception details.
- Job creation must be idempotent.
- Route handlers delegate to service/repository layers; no Gemini orchestration or long-running sequential loop inside the HTTP request.
- Do not weaken or replace the existing authentication model.

### PWA

- Add typed API client and a job-state hook/service following current frontend conventions.
- Explicit user action starts a job; do not auto-start on page load or every quote update.
- Show queued/running progress, completed, partial, failed, cancelled and expired states.
- Poll with bounded backoff and stop polling on terminal state/unmount.
- Recover the latest active/recent job after page refresh without creating a duplicate.
- Prevent double-submit.
- Provide cancellation.
- Display forecast origin, instrument, timeframe, horizon, model provenance and experimental status.
- Keep forecast output visibly distinct from historical candles.
- Never append predictions to historical market data or historical database tables.
- Preserve current chart behaviour and avoid adding TradingView as part of this milestone.
- Handle unavailable backend/cold start/stale state honestly.

### M5 tests and end-to-end validation

- Backend auth, owner isolation, create/status/result/cancel, idempotency, invalid input and safe errors.
- Frontend job-state, polling/backoff, refresh recovery, duplicate prevention, cancellation and chart-series separation.
- Contract tests between frontend and backend.
- Full local Docker Compose end-to-end test with mocked provider and PostgreSQL.
- Deployed staging/preview E2E verification after CI, where deployment access is authorized. Distinguish local, preview and production test results.
- Verify no key or service token appears in browser devtools, JS bundles, network responses or logs.
- Verify all pre-existing flows still work.

### M5 completion gate

Authenticated staging flow works end-to-end, including refresh recovery, with no secret exposure or regression. Feature flag remains off by default. Open one PR titled similar to **M5: Add authenticated forecast jobs API and PWA integration**. Do not merge.

---

## 7. M6 — Walk-forward evaluation

**Reference:** [M6] in `Kronos-llm_implementation.md`.

Implement after M5's code is available on its stacked base branch. Do not wait for M5 to be merged into `main`; M6's PR must target the M5 branch and contain only M6's incremental diff.

### Evaluation principles

- Forecast quality must be measured against actual later outcomes; fluent explanations or model-reported confidence are not evidence of skill.
- Use chronological walk-forward evaluation. Never randomly shuffle time-series rows.
- At each forecast origin, construct features and prompts using only information available at that origin.
- Attach actual outcomes only after the target interval has elapsed.
- Preserve the original immutable input snapshot and forecast provenance.
- Prevent any future candle, future normalization statistic, or later correction from leaking into the historical forecast input.
- Evaluation must be reproducible and must not make live Gemini/provider calls by default.

### Baselines

At minimum compare against:
1. Last close carried forward.
2. Zero-return forecast.
3. Recent mean/median return.
4. Simple range/volatility baseline.

### Metrics

Calculate and document:
- close MAE and RMSE;
- open/high/low error;
- return error;
- directional accuracy with a clearly defined neutral band;
- range/volatility error;
- invalid response rate;
- completed-horizon rate;
- per-step and total latency;
- token usage and estimated/actual cost per forecast where available;
- results segmented by asset, timeframe, volatility regime and horizon step.

Define metric formulas, units, sample sizes, missing-data treatment, aggregation and confidence intervals where appropriate. Do not cherry-pick assets/timeframes or remove failed forecasts without reporting them.

### Required tests and report

- Metric calculations on hand-computed fixtures.
- Horizon/target alignment.
- No-future-leakage tests.
- Baseline calculations.
- Missing/invalid actual outcome handling.
- Reproducibility for identical saved inputs.
- Evaluation must not mutate original jobs or observed snapshots.
- Generate a clear machine-readable result plus a human-readable report, including limitations and sample counts.
- Explicitly state if Gemini does not outperform the baselines.

### M6 completion gate

A reproducible chronological walk-forward report exists, compares all required baselines, and supports an explicit release decision. Do not describe the model as profitable or production-grade merely because the evaluation code runs. Open one PR titled similar to **M6: Add reproducible walk-forward forecast evaluation**. Do not merge.

---

## 8. M7 — Controlled enablement

**Reference:** [M7] in `Kronos-llm_implementation.md`.

Implement after M6's code is available on its stacked base branch. Do not wait for M6 to be merged into `main`; M7's PR must target the M6 branch and contain only M7's incremental diff. The M6 evaluation report must still be produced and reviewed as part of the release decision. M7 is not permission to turn on the feature automatically.

### Release controls

- User-triggered jobs only initially.
- Short, server-enforced forecast horizon.
- Low concurrency.
- Explicit per-job and daily spend/token caps.
- Server-side kill switch.
- Feature flag defaults OFF in every environment.
- No background forecasts on every incoming market tick.
- No autonomous trading or broker integration.
- No Gemini influence over the risk engine.
- Monitoring for request count, job completion, partial/failed rates, invalid outputs, latency, token usage, estimated cost, retries and provider errors.
- Alert thresholds and rollback procedure.
- Clear UI labelling that forecasts are experimental and not guaranteed.
- Document how to disable the feature immediately without redeploying if a server-side flag/config path exists.
- Rollback must not delete historical data or corrupt jobs.
- Enablement must be staged and explicitly user-authorized.

### Release gate

Before any enablement, present:
- M6 evaluation findings and limitations;
- exact model/provider and environment;
- maximum horizon/concurrency;
- cost ceiling and expected usage;
- monitoring and alert coverage;
- kill-switch test;
- rollback test;
- outstanding risks.

**Do not enable the feature flag, change production secrets, change billing, or perform a production rollout without the user's explicit approval.** The M7 PR may implement safe controls and keep them OFF. The user makes the release decision after reviewing the PR.

Open one PR titled similar to **M7: Add controlled forecast enablement and release safeguards**. Do not merge.

---

## 9. CI, testing and deployment verification — required for every milestone

For each milestone PR:

1. Run the most targeted unit tests during development.
2. Run the complete backend test suite using the repository's PostgreSQL test setup.
3. Run frontend tests, typecheck and production build.
4. Validate Docker Compose configuration and build/run the relevant services.
5. Run migration checks against a disposable/test database; never run destructive migrations against production.
6. Run security checks for accidental secrets, frontend environment leakage, unsafe logging and untrusted model output.
7. Run the GitHub Actions CI workflow and inspect every job/check. Fix failures on the same branch.
8. Where relevant, run full local end-to-end flows with mocked Gemini and deterministic market fixtures.
9. Verify deployed preview/staging behaviour only when the deployment is available and authorized. Do not confuse a successful preview build with a successful end-to-end runtime test.
10. Do not send live Gemini requests in CI.
11. Report tests that could not be run and why. Never invent a pass.
12. Preserve existing tests; do not delete, skip or weaken tests just to get CI green.

The user explicitly wants end-to-end validation beyond CI. For the PWA/API milestone, test the deployed web app and deployed backend in a controlled non-production or preview environment with mocked provider behaviour where possible. Report exact URLs/environment names only if verified. A deployed UI loading successfully is not proof that the forecast job works end-to-end.

---

## 10. Non-negotiable safety, correctness and scope constraints

1. No future-data leakage in features, normalization, prompts, evaluation or tests.
2. No invalid candle may enter sequential context.
3. Predicted candles must never be written as observed historical candles.
4. Gemini output cannot approve, reject or modify a risk decision.
5. Deterministic risk engine remains independent and authoritative.
6. Trade Desk remains manual-only; no broker execution.
7. No model-generated SQL, URLs, code execution or arbitrary tool calls.
8. API keys and service tokens remain server-side.
9. User requests are authenticated, authorized and bounded.
10. Horizon, retries, concurrency, token usage, job duration and spend are capped.
11. CI uses mocked Gemini/provider responses by default.
12. Real API smoke tests require explicit user approval and an approved budget.
13. Forecast feature flag remains OFF until release gates pass and user authorizes enablement.
14. Partial/failed forecasts are labelled honestly.
15. Every forecast is traceable to input snapshot, model, prompt, schema, feature version and per-step validation.
16. Forecast quality is compared against baselines; explanations and self-reported confidence are not accuracy metrics.
17. Do not change unrelated Gemini Analyst, risk, journal, session, monitoring, authentication or market-data functionality.
18. Do not add a new dependency or external service without demonstrating need, security implications and runtime/cost impact.
19. Do not store secrets in code, docs, test fixtures, issue comments or PR descriptions.
20. One milestone per PR. Stack dependent PRs so all remaining milestone PRs can be open simultaneously. The user reviews and merges them in dependency order.

---

## 11. Required PR format

Every milestone PR must include:

- **Milestone:** M4/M5/M6/M7 and title.
- **Objective:** what this milestone delivers.
- **Scope:** exact changes and paths.
- **Architecture:** how it fits the current architecture.
- **Migration details:** tables, indexes, constraints, RLS/privileges, rollback considerations, if applicable.
- **Security:** auth/ownership, secrets, input validation, logging.
- **Cost controls:** model calls, quotas, horizon, retries, spend.
- **Tests:** commands run and exact pass/fail counts.
- **CI:** links/status of all workflow runs and checks.
- **E2E:** local/preview/deployed tests, environment, exact result, and any limitations.
- **Known limitations:** unresolved issues and explicit blockers.
- **Exit-gate checklist:** each item marked PASS, FAIL or NOT RUN with evidence.
- **Manual review checklist:** what the user should inspect before merging.

Use a clear milestone label and link the relevant source documents in the PR body. Do not say “ready” if any required check is failing or the milestone exit gate is not met. If the PR is useful but has an unmet gate, make that blocker unmistakable.

---

## 12. How to proceed — open every remaining milestone PR

Follow this sequence exactly:

1. **Orientation and M3 gate audit.** Inspect current `main`, PR #26, deployment health and the real-smoke-test status. Do not make paid calls or reveal secrets.
2. The M3 live Gemini smoke test remains a separate release gate. **Do not make a real Gemini call without explicit user approval and an approved cost ceiling.** However, its unverified status does not prevent implementation and review of the remaining code milestones using mocks only. Clearly mark the M3 live-call gate as NOT RUN / BLOCKED in the relevant PRs and do not claim production readiness or enable the feature.
3. Implement **M4**, run tests/CI, and open its PR against `main`.
4. Without waiting for M4 to be merged, implement **M5** on a branch based on the M4 branch. Open its PR targeting the M4 branch.
5. Without waiting for M5 to be merged, implement **M6** on a branch based on the M5 branch. Open its PR targeting the M5 branch.
6. Without waiting for M6 to be merged, implement **M7** on a branch based on the M6 branch. Open its PR targeting the M6 branch.
7. **Leave all four PRs open simultaneously** for the user to review. Do not merge, close, auto-merge, or delete their branches. Do not push any changes directly to `main`.
8. Preserve one milestone per PR. Each stacked PR must show only its own milestone's diff by using the immediate predecessor branch as its base. Do not flatten all changes into one PR.
9. If a milestone has a genuine technical blocker that prevents safe implementation, do not fake completion. Open the PR only if it contains a useful, reviewable partial implementation; clearly label unmet requirements and dependencies. Otherwise report the blocker and continue with later milestones only if their code can be implemented safely on the appropriate stacked branch without pretending the blocked functionality exists.
10. After all possible PRs are opened, give the user a consolidated list with each PR number, URL, branch, base branch, milestone summary, CI status, E2E status, exit-gate status and any outstanding blocker.
11. Never interpret “continue”, “next”, or passing CI as permission to merge. The user alone reviews and merges each PR in order.

### Stacked PR maintenance after review

When the user merges a milestone PR, update the next PR's base branch to `main` (or the new merged base) and verify its diff still contains only its own milestone. Rebase/retarget subsequent stacked PRs in dependency order only as needed, preserving commits and review history. Do not merge anything yourself.

### Final instruction

You are an implementation agent, not the release approver. Build carefully, inspect the actual code, preserve the existing product, test thoroughly, document honestly and open reviewable milestone PRs. **The user alone decides when any PR is merged and when any feature is enabled. Never merge anything.**
