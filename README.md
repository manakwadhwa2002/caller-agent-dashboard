# Caller Agent dashboard

Customers add contacts, start calls and see their leads. Admins create accounts and top up wallets.

- `frontend/`: the website (React). Pushing to `main` tests everything and publishes it to GitHub Pages.
- `backend/`: the API (FastAPI) and the call queue. Needs Postgres.
- The voice agent is a separate project. Plivo carries the call and the agent does the talking.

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

1 credit is 1 rupee. Calls take `RUPEES_PER_MINUTE` (2) on the phone and `BROWSER_RUPEES_PER_MINUTE` (1.5) in the
browser, for every started minute, and each is listed in the wallet history. All accounts share one voice service
and one Plivo account; these deductions are what separates them. An admin adds credits under **Recharge**. The table `app.wallet_audit` records every change to a wallet, with the
balance after it. Postgres writes it with a trigger, so changes made by hand are there too, and it can't be edited.
Below 10 credits an account can make one call at a
time, and below 5 none. Incoming calls are still answered. For calls we place, the length comes from
Plivo's own record. A balance is always the sum of the wallet history.

## Account types

`TYPES` in `backend/app/kinds.py`: school, office and other. A type only groups accounts, and gives the contact form
until a number is linked. **Explore** counts the accounts of each type.

## Money at Plivo

Accounts' credits are only our own count. Real calls also need money at Plivo, so `app/funds.py` reads its balance when
an admin opens the dashboard and after every recharge, and warns on every admin page when it is low or empty. The voice
service has no API for its balance, so that one isn't checked yet.

## Lists and emails

Every list comes in pages from `paged()`, which also gives the total. Accounts can be searched and filtered.

Login emails go out in the background, so nobody waits for the mail server. `users.mail_state` holds the result, and
a failed one shows beside the account with **Send again**. "Sent" means the mail server took it. A wrong address can
still bounce later, to the sender's mailbox.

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

## Follow-ups, WhatsApp and growth plans

On **Leads**, tick people (or open one) to have the agent call again, send a WhatsApp message or
mark them as followed up. The agent is told what was said last time.

WhatsApp only lets a business start a chat with a template Meta has approved. Make these two in
WhatsApp Manager (category Marketing, language English), then put their names in `backend/.env`:

`WHATSAPP_DETAILS_TEMPLATE`, blanks: name, business name, details

> Hello {{1}}, this is {{2}}. Thank you for speaking with us. Here are the details you asked for: {{3}}. To ask anything, please call us.

`WHATSAPP_PLAN_TEMPLATE`, with a **document** header, blanks: name, school name

> Hello {{1}}, thank you for speaking with us. Here is the admission growth plan we prepared for {{2}}. To ask anything, please call us.

"Sent" means WhatsApp accepted the message. Delivery and replies aren't tracked yet.

The **School growth agent** makes a plan for each of its leads. Its design is private, so it isn't in
this repository: put the PDF at `backend/private/growth_plan.pdf` (see `app/growth_plan.py`) and
the starting fee in `PLAN_FEE`.

## Password emails

With `SMTP_USER`, `SMTP_PASS` and `SITE_URL` set, a new account is emailed a link to choose a
password (3 days), and "Forgot your password?" sends one too (1 hour). Each link works once.
Without them, the admin gets a temporary password to pass on.

## Talking from the browser

The **Talk** page connects to the voice agent at `TALK_URL` with a pass that works once, within a
minute. It uses credits like any call. If the agent has a different address from the API, build the
website with `VITE_TALK_URL` too.

## Linking agents, numbers and accounts

An admin creates an account first, then opens it to add phone numbers. Each number gets one agent,
an account can have many numbers, and an agent can be on any number of them. The agent on a number
talks on every call to and from it. Unlinking a number frees it for any account and doesn't cancel
it in Plivo. Calls to an unlinked number aren't answered.

**Disable account** stops its login and calls and keeps everything. **Delete account** removes it for good,
frees its numbers and keeps only its wallet audit.

An account with several agents gets one contact form with all their fields, and chooses the agent
when it starts calls or talks from the browser. Each lead remembers which agent took the call.

An account's type (school, office, other) only groups accounts, and picks the contact form until a
number is linked. New agents are made in code: an entry in `AGENTS` in `app/kinds.py` and a conversation in the voice agent. They
then appear in every list. **Get numbers from Plivo** adds the numbers you own. A number is ready
once Plivo sends its calls to the same application as `PLIVO_NUMBER`.
