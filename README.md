# Nathan Terminal

A cloud-hosted personal financial intelligence terminal with TradingView charts, cached provider OHLCV for quantitative analysis, Gemini-assisted research and forecasting, instrument-specific news, and a deterministic risk engine with a manual-only Trade Desk.

## Current capabilities

- [x] React + TypeScript + Vite frontend and FastAPI backend
- [x] Binance crypto and Twelve Data traditional-market OHLCV adapters
- [x] RSI, MACD, EMA/SMA, ATR, swing support/resistance, and market-structure calculations
- [x] TradingView Advanced Chart embed for interactive live charting
- [ ] Persistent seven-day OHLCV cache by provider, symbol, and timeframe (implementation in progress)
- [x] Gemini sequential forecasting pipeline (requires server-side configuration and explicit enablement)
- [x] Gemini chart analysis using selected-market OHLCV and calculated indicators
- [x] Gemini general Market Chat with price history, technical context, and instrument-specific RSS news
- [x] Deterministic risk validation and manual trade journal
- [x] Instrument-specific Google News RSS event search (earnings, workforce, products, regulation, deals, leadership)
- [x] Snapshot-driven trade monitoring with persisted, deduplicated stop-loss / take-profit alerts
- [x] PWA Web Push phone notifications with per-device subscription and retry tracking
- [x] Gemini trade-thesis reassessment with evidence history and deduplicated alerts

## Run locally

The backend requires a PostgreSQL database. Set `DATABASE_URL` and `DATABASE_SCHEMA=app` before starting the API. Apply `backend/migrations/001_initial_postgresql.sql` once to your database.

### Backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000
```

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Vite proxies `/api/*` and `/health` to `http://localhost:8000` in development. For a separately hosted API, set `VITE_API_BASE_URL` in the frontend build environment.

## Password protection

The app supports browser-based first-time password setup. Open the HTTPS site and create a password of at least 12 characters; the backend hashes it with scrypt and stores the hash and signing secret in Supabase PostgreSQL. See [DEPLOYMENT.md](DEPLOYMENT.md#single-owner-password-protection).

## Docker deployment

The repository includes a Docker Compose deployment with a multi-stage frontend image, Nginx reverse proxy, FastAPI container, health checks, and a persistent Hugging Face cache volume and external Supabase PostgreSQL storage.

```bash
cp .env.example .env
# Edit .env and add only the provider keys you need.
docker compose up --build -d
docker compose ps
```

Open `http://localhost:8080` by default. See [DEPLOYMENT.md](DEPLOYMENT.md) for configuration, secrets, backups, HTTPS, health checks, Kronos runtime requirements, and production security considerations.

## Market data

The backend supports two read-only market-data providers:

- Binance public spot klines for crypto; no API key is required.
- Twelve Data time series for supported stocks, forex, ETFs, and other instruments; set `TWELVE_DATA_API_KEY` on the backend.

Select the provider with the `provider` query parameter:

```http
GET /api/v1/markets/BTCUSDT/candles?interval=1h&limit=100&provider=binance
GET /api/v1/markets/AAPL/candles?interval=1h&limit=100&provider=twelvedata
GET /api/v1/markets/EUR%2FUSD/candles?interval=1h&limit=100&provider=twelvedata
```

The API returns normalized UTC OHLCV values and technical analysis. Provider failures are reported explicitly; synthetic fallback prices are not used. TradingView is used for the embedded chart display; its embedded widget is not treated as a supported candle-data API. Backend OHLCV remains the source for indicators, research and forecasts. Market-data caching is being introduced separately. Watchlist quotes and portfolio metrics are being migrated from placeholders to provider-backed and journal-derived values.

## Optional integrations

### Kronos-mini

The forecasting runtime is optional and intentionally excluded from the default Docker image because PyTorch and model weights are substantial. See [backend/README.md](backend/README.md#kronos-mini-forecasting) for the upstream source checkout, runtime dependencies, model configuration, and inference endpoint details.

### Gemini AI Analyst

Set `GEMINI_API_KEY` on the backend to enable the optional research analyst. The key remains server-side. Provider quota, latency, and availability are external dependencies.

## News and monitoring

- `GET /api/v1/news?q=bitcoin&limit=20` retrieves headlines through Google News RSS. Provider availability and source links remain external dependencies.
- `GET /api/v1/monitoring/status` and `GET /api/v1/monitoring/events` expose monitoring status and persisted events.
- `POST /api/v1/monitoring/evaluate` evaluates a timestamped market-price snapshot against open manual trades. Snapshots older than `MONITORING_MAX_SNAPSHOT_AGE_SECONDS` are rejected.
- The Monitoring workspace checks the latest fetched candle only when the user requests an evaluation. This is snapshot-driven, not a continuously running background price watcher.
- Stop-loss / take-profit events are deduplicated per trade and event type. Phone notifications use browser Web Push. Enable them from the Monitoring workspace on each installed device; the backend persists subscriptions and VAPID keys. Failed or not-configured deliveries can be retried, with a five-attempt cap.
- Monitoring never closes trades, edits plans, or submits broker orders. A touched level is an alert for manual review, not proof of execution or a guaranteed fill.

## PWA phone notifications

Install Nathan Terminal from your mobile browser's Install app or Add to Home screen action. Open Monitoring and enable phone notifications, then allow browser permission. Each device is registered separately. Production requires HTTPS; VAPID keys are generated by the backend and stored in Supabase PostgreSQL. Set VAPID_SUBJECT to a valid contact identity.

## Thesis reassessment

The Thesis Review workspace reassesses open trade theses against fresh provider candles, technical indicators, and available Google News headlines. It preserves the original thesis and analysis, records each assessment, and alerts on weakened or invalidated theses. See [backend/README.md](backend/README.md#gemini-trade-thesis-reassessment) for API details and evidence freshness rules. AI review never changes risk approval or executes trades.

## Architecture

- **Frontend:** React, TypeScript, Vite, TradingView Advanced Chart embed, Nginx
- **Backend:** Python, FastAPI, Pydantic, httpx
- **Market data:** Binance public REST API and Twelve Data
- **Forecasting:** sequential Gemini forecasts via private Vercel function
- **AI research:** optional Gemini
- **Trade desk:** deterministic risk engine and PostgreSQL journal

## Safety boundaries

This is a research and decision-support tool, not an automated trading bot. The Trade Desk is manual-only: no broker connection, order placement, or automated execution. AI output is never risk approval; all trade plans must pass deterministic checks. Forecasts and AI outputs are estimates, not guarantees or personalized investment advice.


## Session lifecycle

Market-data polling is session-scoped. The terminal starts with backend OHLCV polling paused; TradingView's embedded chart remains independent. Use **Start 8h session** to activate backend market-data requests for the selected instrument and timeframe. The browser checks session expiry every 15 seconds. Stopping or expiry disables backend candle requests and tears down the Binance WebSocket or polling interval; no provider stream is left running in the backend.

- `GET /api/v1/sessions/current` — current active session or no active session.
- `POST /api/v1/sessions/start` — starts one session with an 8-hour hard maximum; only one active session is allowed.
- `POST /api/v1/sessions/{session_id}/stop` — stops an active session; repeated stop requests are safe.
- `GET /api/v1/sessions/history` — last 50 persisted sessions.
- Session records share the same Supabase PostgreSQL database and private `app` schema as the trade journal and monitoring history. Existing trade journal, monitoring events, and thesis reassessment records are not cleared when a session ends.
- Session expiry is enforced on session API access. The running browser polls status every 15 seconds and clears market polling when expiry is observed. If the browser is closed, it has no active client subscription to clean up.
- Sessions describe the app's REST polling subscriptions; they do not create a continuous server-side WebSocket feed. The terminal is still manual research only and never places broker orders.


### Gemini AI Workspace

Open **AI Workspace** from the left navigation. It has two distinct modes:

- **General Agent** — conversational instrument-aware chat for RSS news summaries, current available candle values, daily price history, technical context, and follow-up questions. Context is fetched when a message is sent; it does not require a running eight-hour market session.
- **Forecast LLM** — the separate experimental sequential Gemini forecasting job. It has its own job lifecycle, horizon control, and result display. It does not share General Agent chat history.

The General Agent and Forecast LLM controls are visible as two mode buttons. Switching modes preserves the separate mode state. Gemini API requests include the terminal's signed bearer token when password protection is enabled.
