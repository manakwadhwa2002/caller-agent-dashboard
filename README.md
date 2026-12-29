# Caller Agent dashboard

Customers add contacts, start calls and see their leads. Admins create accounts and top up wallets.

- `frontend/`: the website (React). Pushing to `main` tests everything and publishes it to GitHub Pages.
- `backend/`: the API (FastAPI) and the call queue. Needs Postgres.
- The voice agent is a separate project. Plivo carries the call and Sarvam does the talking.

## Run it on your computer

```bash
createdb caller_agent
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
cp .env.example .env
.venv/bin/python -m app.cli admin you@example.com     # asks for a password
.venv/bin/uvicorn app.main:app --port 8100
```

```bash
cd frontend
npm install
npm run dev      # http://localhost:5180, admin login at /#/admin
```

To look around with invented data, create a database whose name ends in `_demo`, set `DATABASE_URL` to it
and run `python -m app.cli demo`. It prints the logins.

## Tests

```bash
createdb caller_agent_test
cd backend && .venv/bin/python -m pytest
```

The tests use a pretend Plivo, so they never call anyone.

## Credits

1 credit is 1 minute of talking, charged per started half minute. For calls we place, the length comes from
Plivo's own record. A balance is always the sum of the wallet history.

## Account types

`backend/app/kinds.py` lists them. Each has its own contact form, Excel template and download. A type can only
make calls once the voice agent has a script for it (`has_script`). Only the school type has one today.

## Making real calls

Off by default. In `backend/.env`, set `CALLS_ENABLED=1`, the Plivo values, `AGENT_URL` and `AGENT_TOKEN`. Put
the same token in the voice agent's `.env` as `DASHBOARD_TOKEN`, with `DASHBOARD_URL` set to this API. Then an
admin switches on "Can make calls" for the account.

A person is called only if they agreed, haven't asked us to stop, and it's within calling hours. If Plivo's
answer is unclear, we never dial again by ourselves.

## Going online

- **Website:** set the repository variable `API_URL` to the backend's public address, then push to `main`.
- **Database:** put Supabase's connection address in `DATABASE_URL`. The tables go in their own `app` schema.
- **Backend:** `backend/Dockerfile` runs on Google Cloud Run. Set `CALL_WORKER=0` and have Cloud Scheduler
  `POST /api/agent/tick` every minute with `Authorization: Bearer AGENT_TOKEN`.

Tables are created on first start, but later changes to them aren't applied to an existing database. Add
migrations (Alembic) before changing tables that hold real data.
