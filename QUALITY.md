# Quality checks

The repository CI runs three independent jobs on every pull request targeting `main` and every push to `main`:

1. **Backend tests** — Python 3.12, pinned backend dependencies, and the standard-library unittest suite.
2. **Frontend build** — Node.js 22, TypeScript project build/type-check, and Vite production bundle.
3. **Deployment config** — Docker Compose validates the committed deployment configuration using `.env.example`.

## Run locally

Backend:

```bash
cd backend
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
```

Frontend:

```bash
cd frontend
npm install
npm run build
```

Compose:

```bash
docker compose --env-file .env.example config --quiet
```

The API contract suite uses an isolated PostgreSQL schema and FastAPI's HTTP test client; provider calls are mocked. Session and domain unit suites use isolated test fixtures. Session tests cover the eight-hour deadline, one-active-session rule, stop/history persistence, expiry, and subscription validation. The API contract suite does not contact external market-data providers, Gemini, or a broker. Test-only instrument specifications and quotes are synthetic fixtures and must never be copied into a live Trade Desk configuration.

A green CI run confirms the checked test suite, Docker Compose validation, and API/frontend image builds pass. It does not prove live provider uptime, Gemini quota availability, broker compatibility, trading profitability, or production security. Authenticated production smoke tests remain a separate release check.
