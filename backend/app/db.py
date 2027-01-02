"""Tables and the database connection.

DATABASE_URL points at Postgres: local now, Supabase later. The tables live in their own
"app" schema, which Supabase's public data API doesn't expose.
1 credit is 1 rupee, stored in whole "units": 1 unit = 1 paisa = 0.01 credit.
"""

import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from sqlalchemy import (
    JSON,
    CheckConstraint,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    delete,
    func,
    select,
    text,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

load_dotenv()

CREDIT = 100  # units
# What a minute of talking takes from the wallet. Every started minute is charged in full
PHONE_RATE = round(float(os.getenv("RUPEES_PER_MINUTE") or 2) * CREDIT)
BROWSER_RATE = round(float(os.getenv("BROWSER_RUPEES_PER_MINUTE") or 1.5) * CREDIT)
# With fewer credits than this, one call at a time, and then none
ONE_AT_A_TIME, NO_CALLS = 10 * CREDIT, 5 * CREDIT


def now() -> datetime:
    """UTC without a timezone, as every time is stored in UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


class Base(DeclarativeBase):
    metadata = MetaData(schema="app")


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="general")  # its type, a key of TYPES
    contact_name: Mapped[str] = mapped_column(String(80), default="")
    phone: Mapped[str] = mapped_column(String(20), default="")
    active: Mapped[bool] = mapped_column(default=True)
    can_call: Mapped[bool] = mapped_column(default=False)  # an admin turns this on
    # What a minute costs this account, in units, set by an admin. Empty means the standard rate.
    phone_rate: Mapped[int | None]
    browser_rate: Mapped[int | None]
    # When it may call, in minutes after midnight in India. Both empty means the usual hours.
    call_from: Mapped[int | None]
    call_until: Mapped[int | None]
    # The agents it can talk to in the browser, chosen by an admin. NULL means the ones on its numbers.
    talk_agents: Mapped[list | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(default=now)


class User(Base):
    """account_id is empty for an admin."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    must_change_password: Mapped[bool] = mapped_column(default=False)
    mail_state: Mapped[str] = mapped_column(String(10), default="", server_default="")  # sending, sent or failed
    mail_at: Mapped[datetime | None]  # when the last login email was started
    account_id: Mapped[int | None] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    account: Mapped[Account | None] = relationship()

    @property
    def is_admin(self) -> bool:
        return self.account_id is None


class PhoneNumber(Base):
    """One of our phone numbers. Linked to an account, it has one agent, which talks on all its calls."""

    __tablename__ = "phone_numbers"
    __table_args__ = (CheckConstraint("(account_id IS NULL) = (agent = '')", name="linked_with_agent"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)  # +91...
    # False when Plivo sends its calls somewhere other than our voice agent
    ready: Mapped[bool] = mapped_column(default=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    agent: Mapped[str] = mapped_column(String(20), default="", server_default="")  # a key of AGENTS


class LoginSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app.users.id"), index=True)
    expires_at: Mapped[datetime]


class Entry(Base):
    """One wallet movement. A balance is always the sum of these rows."""

    __tablename__ = "wallet_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    kind: Mapped[str] = mapped_column(String(12))  # topup, adjustment or call
    units: Mapped[int]
    note: Mapped[str] = mapped_column(String(200), default="")
    reference: Mapped[str] = mapped_column(String(80), default="", server_default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    # Stops a double click or a repeated webhook from counting twice.
    request_id: Mapped[str] = mapped_column(String(140), unique=True)


class RechargeEmail(Base):
    """The email that tells an account about one recharge: sending, sent or failed."""

    __tablename__ = "recharge_emails"
    entry_id: Mapped[int] = mapped_column(ForeignKey("app.wallet_entries.id", ondelete="CASCADE"), primary_key=True)
    state: Mapped[str] = mapped_column(String(10))
    at: Mapped[datetime]


class WalletAudit(Base):
    """Every change to wallet_entries, whoever made it. Postgres writes these itself, see AUDIT."""

    __tablename__ = "wallet_audit"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)
    action: Mapped[str] = mapped_column(String(6))  # INSERT, UPDATE, DELETE, or CLOSED with the whole account
    entry_id: Mapped[int]
    account_id: Mapped[int] = mapped_column(index=True)  # no foreign key: this outlives the account
    account_name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(12))
    change: Mapped[int]  # units added to or taken from the balance
    balance_after: Mapped[int]
    note: Mapped[str] = mapped_column(String(200))
    changed_by: Mapped[str] = mapped_column(String(200))  # the admin, or "call agent"
    source: Mapped[str] = mapped_column(String(80))  # the program connected to Postgres
    db_user: Mapped[str] = mapped_column(String(80))


# In Postgres itself, so a change made by hand or by another program is recorded too.
AUDIT = """
CREATE OR REPLACE FUNCTION app.audit_wallet() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
    e app.wallet_entries := CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
    delta integer := (CASE WHEN TG_OP = 'DELETE' THEN 0 ELSE NEW.units END)
                   - (CASE WHEN TG_OP = 'INSERT' THEN 0 ELSE OLD.units END);
BEGIN
    IF TG_OP = 'DELETE' AND current_setting('app.closing', true) = e.account_id::text THEN
        RETURN NULL;  -- the whole account goes, which close_account() records as one row
    END IF;
    IF TG_OP = 'UPDATE' AND NEW.account_id <> OLD.account_id THEN
        RAISE EXCEPTION 'A wallet entry cannot move to another account';
    END IF;
    PERFORM pg_advisory_xact_lock(7261, e.account_id);  -- so balance_after is right
    INSERT INTO app.wallet_audit (at, action, entry_id, account_id, account_name, kind, change, balance_after,
                                  note, changed_by, source, db_user)
    VALUES (date_trunc('second', clock_timestamp() AT TIME ZONE 'UTC'), TG_OP, e.id, e.account_id,
            coalesce((SELECT name FROM app.accounts WHERE id = e.account_id), ''), e.kind, delta,
            (SELECT coalesce(sum(units), 0) FROM app.wallet_entries WHERE account_id = e.account_id),
            e.note, e.created_by, left(current_setting('application_name'), 80), left(session_user, 80));
    RETURN NULL;
END $$;
CREATE OR REPLACE TRIGGER wallet_audit AFTER INSERT OR UPDATE OR DELETE ON app.wallet_entries
    FOR EACH ROW EXECUTE FUNCTION app.audit_wallet();
CREATE OR REPLACE FUNCTION app.keep_audit() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'The wallet audit cannot be changed';
END $$;
CREATE OR REPLACE TRIGGER keep_audit BEFORE UPDATE OR DELETE ON app.wallet_audit
    FOR EACH ROW EXECUTE FUNCTION app.keep_audit();
"""


class LoginFailure(Base):
    __tablename__ = "login_failures"
    id: Mapped[int] = mapped_column(primary_key=True)
    key: Mapped[str] = mapped_column(String(210), index=True)
    at: Mapped[datetime] = mapped_column(default=now)


class Lease(Base):
    """Lets one server at a time place calls."""

    __tablename__ = "leases"
    name: Mapped[str] = mapped_column(String(20), primary_key=True)
    expires_at: Mapped[datetime]


class Upload(Base):
    __tablename__ = "uploads"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    filename: Mapped[str] = mapped_column(String(200))
    added: Mapped[int] = mapped_column(default=0)
    updated: Mapped[int] = mapped_column(default=0)
    skipped: Mapped[int] = mapped_column(default=0)


class Contact(Base):
    __tablename__ = "contacts"
    __table_args__ = (UniqueConstraint("account_id", "phone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    upload_id: Mapped[int | None] = mapped_column(ForeignKey("app.uploads.id"), index=True)
    phone: Mapped[str] = mapped_column(String(15))  # +91XXXXXXXXXX
    name: Mapped[str] = mapped_column(String(80), default="")
    details: Mapped[dict] = mapped_column(JSONB, default=dict)  # the account type's own fields
    notes: Mapped[str] = mapped_column(String(300), default="")
    agreed: Mapped[bool] = mapped_column(default=False)
    do_not_contact: Mapped[bool] = mapped_column(default=False)
    # "", queued, calling, talked, no_answer or failed
    call_state: Mapped[str] = mapped_column(String(12), default="", index=True)
    last_called_at: Mapped[datetime | None]
    created_at: Mapped[datetime] = mapped_column(default=now)


class Job(Base):
    """One outgoing call: queued -> calling -> talked, no_answer, failed or cancelled."""

    __tablename__ = "call_jobs"
    __table_args__ = (
        # A parent can only be in line once, even if two people press the button together.
        Index(
            "one_open_call",
            "contact_id",
            unique=True,
            postgresql_where=text("status in ('queued', 'calling')"),
        ),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("app.contacts.id", ondelete="SET NULL"), index=True)
    contact: Mapped[Contact | None] = relationship()
    number_id: Mapped[int | None] = mapped_column(ForeignKey("app.phone_numbers.id"))  # which of ours calls
    phone: Mapped[str] = mapped_column(String(15))
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)
    detail: Mapped[str] = mapped_column(String(200), default="")
    call_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    requested_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    answered_at: Mapped[datetime | None]  # they picked up, so it is no longer ringing
    duration_seconds: Mapped[int] = mapped_column(default=0)
    ended_by: Mapped[str] = mapped_column(String(10), default="", server_default="")  # what Plivo says, see calling.py


class Lead(Base):
    """One finished call and what the parent said."""

    __tablename__ = "leads"
    __table_args__ = (UniqueConstraint("account_id", "call_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("app.contacts.id", ondelete="SET NULL"), index=True)
    contact: Mapped[Contact | None] = relationship()
    call_id: Mapped[str] = mapped_column(String(100))
    agent: Mapped[str] = mapped_column(String(20), default="")  # who talked: a key of AGENTS
    ended_at: Mapped[datetime] = mapped_column(index=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    duration_seconds: Mapped[int] = mapped_column(default=0)
    ended_by: Mapped[str] = mapped_column(String(10), default="", server_default="")  # a key of calling.ENDED
    units: Mapped[int] = mapped_column(default=0)
    status: Mapped[str] = mapped_column(String(15), index=True)  # the account can change it
    agent_status: Mapped[str] = mapped_column(String(15))  # what the call agent decided
    score: Mapped[int] = mapped_column(default=0)
    pain_point: Mapped[str] = mapped_column(String(20), default="")
    intent: Mapped[str] = mapped_column(String(30), default="")
    whatsapp_consent: Mapped[bool] = mapped_column(default=False)
    whatsapp_number: Mapped[str] = mapped_column(String(20), default="")
    summary: Mapped[str] = mapped_column(Text, default="")
    transcript: Mapped[list] = mapped_column(JSON, default=list)
    followed_up: Mapped[bool] = mapped_column(default=False)
    note: Mapped[str] = mapped_column(String(1000), default="")
    # What goes in this school's growth plan: school, admissions and fee
    plan: Mapped[dict | None] = mapped_column(JSONB)


class OddLine(Base):
    """Something an agent said that sounded unnatural, found by the after-call summary."""

    __tablename__ = "odd_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    lead_id: Mapped[int | None] = mapped_column(ForeignKey("app.leads.id", ondelete="CASCADE"), index=True)
    lead: Mapped[Lead | None] = relationship()  # none: an admin's test
    agent: Mapped[str] = mapped_column(String(20), default="", server_default="")
    at: Mapped[datetime] = mapped_column(default=now, server_default=text("timezone('utc', now())"))
    said: Mapped[str] = mapped_column(String(500))
    better: Mapped[str] = mapped_column(String(500))
    fixed: Mapped[bool] = mapped_column(default=False, index=True)


class Message(Base):
    """One WhatsApp message to a lead: sending -> sent, failed or unclear."""

    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    lead_id: Mapped[int] = mapped_column(ForeignKey("app.leads.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    kind: Mapped[str] = mapped_column(String(10))  # details or plan
    phone: Mapped[str] = mapped_column(String(15))
    text: Mapped[str] = mapped_column(String(600), default="")
    status: Mapped[str] = mapped_column(String(10), default="sending")
    detail: Mapped[str] = mapped_column(String(200), default="")
    whatsapp_id: Mapped[str] = mapped_column(String(200), default="")
    requested_by: Mapped[str] = mapped_column(String(200), default="")
    # Stops a double click from sending twice.
    request_id: Mapped[str] = mapped_column(String(140), unique=True)


class PasswordLink(Base):
    """A link from an email that lets someone choose a password once."""

    __tablename__ = "password_links"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app.users.id"), index=True)
    expires_at: Mapped[datetime]


class Talk(Base):
    """A call made from the website instead of a phone. Its token starts it once."""

    __tablename__ = "talks"
    call_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    # Empty when an admin tests an agent: nobody is charged and no lead is saved
    account_id: Mapped[int | None] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    agent: Mapped[str] = mapped_column(String(20), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    started: Mapped[bool] = mapped_column(default=False)
    done: Mapped[bool] = mapped_column(default=False, server_default="false")  # an admin's test that was saved


def _upgrade(connection):
    """For databases made by an earlier version. Safe to run every time."""
    run = lambda sql: connection.execute(text(sql))  # noqa: E731
    run("ALTER TABLE app.leads ADD COLUMN IF NOT EXISTS plan JSONB")
    run("ALTER TABLE app.accounts ADD COLUMN IF NOT EXISTS phone_rate INTEGER")
    run("ALTER TABLE app.call_jobs ADD COLUMN IF NOT EXISTS answered_at TIMESTAMP")
    run("ALTER TABLE app.accounts ADD COLUMN IF NOT EXISTS browser_rate INTEGER")
    run("ALTER TABLE app.accounts ADD COLUMN IF NOT EXISTS call_from INTEGER")
    run("ALTER TABLE app.accounts ADD COLUMN IF NOT EXISTS call_until INTEGER")
    run("ALTER TABLE app.leads ADD COLUMN IF NOT EXISTS ended_by VARCHAR(10) NOT NULL DEFAULT ''")
    run("ALTER TABLE app.call_jobs ADD COLUMN IF NOT EXISTS ended_by VARCHAR(10) NOT NULL DEFAULT ''")
    run("ALTER TABLE app.talks ALTER COLUMN account_id DROP NOT NULL")
    run("ALTER TABLE app.accounts ADD COLUMN IF NOT EXISTS talk_agents JSONB")
    run("ALTER TABLE app.talks ADD COLUMN IF NOT EXISTS done BOOLEAN NOT NULL DEFAULT false")
    run("ALTER TABLE app.odd_lines ALTER COLUMN lead_id DROP NOT NULL")
    run("ALTER TABLE app.odd_lines ADD COLUMN IF NOT EXISTS agent VARCHAR(20) NOT NULL DEFAULT ''")
    run("ALTER TABLE app.odd_lines ADD COLUMN IF NOT EXISTS at TIMESTAMP NOT NULL DEFAULT timezone('utc', now())")
    run("ALTER TABLE app.users ADD COLUMN IF NOT EXISTS mail_state VARCHAR(10) NOT NULL DEFAULT ''")
    run("ALTER TABLE app.users ADD COLUMN IF NOT EXISTS mail_at TIMESTAMP")
    # Agents used to belong to accounts, and an account had one number
    columns = "SELECT count(*) FROM information_schema.columns WHERE table_schema = 'app' "
    if not run(columns + "AND table_name = 'leads' AND column_name = 'agent'").scalar():
        run("ALTER TABLE app.leads ADD COLUMN agent VARCHAR(20) NOT NULL DEFAULT ''")
        run("UPDATE app.leads l SET agent = a.kind FROM app.accounts a WHERE a.id = l.account_id")
        # Credits used to be minutes, stored as half minutes. The number of credits stays the same.
        run("UPDATE app.wallet_entries SET units = units * 50")
        run("UPDATE app.leads SET units = units * 50")
        run("ALTER TABLE app.wallet_entries ALTER COLUMN amount_rupees SET DEFAULT 0")
        run("ALTER TABLE app.talks ADD COLUMN agent VARCHAR(20) NOT NULL DEFAULT ''")
        run("ALTER TABLE app.call_jobs ADD COLUMN number_id INTEGER REFERENCES app.phone_numbers(id)")
        run("ALTER TABLE app.phone_numbers ADD COLUMN agent VARCHAR(20) NOT NULL DEFAULT ''")
        run("ALTER TABLE app.phone_numbers DROP CONSTRAINT IF EXISTS phone_numbers_account_id_key")
        run("UPDATE app.phone_numbers n SET agent = a.kind FROM app.accounts a WHERE a.id = n.account_id")
        run(
            "ALTER TABLE app.phone_numbers ADD CONSTRAINT linked_with_agent CHECK ((account_id IS NULL) = (agent = ''))"
        )
        run("UPDATE app.accounts SET kind = 'school' WHERE kind = 'growth'")
        run("DROP TABLE IF EXISTS app.plans")
    run(AUDIT)
    # What was in the wallets before the audit began
    run(
        "INSERT INTO app.wallet_audit (at, action, entry_id, account_id, account_name, kind, change, balance_after, "
        "note, changed_by, source, db_user) SELECT e.created_at, 'INSERT', e.id, e.account_id, a.name, e.kind, "
        "e.units, sum(e.units) OVER (PARTITION BY e.account_id ORDER BY e.id), e.note, e.created_by, "
        "'before the audit', '' FROM app.wallet_entries e JOIN app.accounts a ON a.id = e.account_id "
        "WHERE NOT EXISTS (SELECT 1 FROM app.wallet_audit) ORDER BY e.id"
    )


def make_engine(url: str | None = None):
    url = url or os.getenv("DATABASE_URL") or "postgresql://localhost/caller_agent"
    # Supabase gives postgres:// or postgresql:// addresses; name the driver we use.
    url = "postgresql+psycopg://" + url.split("://", 1)[1]
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        connect_args={
            "prepare_threshold": None,
            "application_name": "dashboard",
        },  # needed by Supabase's connection pooler
    )
    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS app"))
    Base.metadata.create_all(engine)
    with engine.begin() as connection:
        _upgrade(connection)
    return engine


def close_account(db: Session, account: Account, who: str):
    """Deletes an account and everything in it. The wallet audit stays."""
    left = balance(db, account.id)
    db.execute(select(func.set_config("app.closing", str(account.id), True)))
    db.add(
        WalletAudit(action="CLOSED", entry_id=0, account_id=account.id, account_name=account.name, kind="closed",
                    change=-left, balance_after=0, note="Account deleted", changed_by=who, source="dashboard",
                    db_user="")
    )  # fmt: skip
    users = select(User.id).where(User.account_id == account.id)
    for table in (LoginSession, PasswordLink):
        db.execute(delete(table).where(table.user_id.in_(users)))
    for table in (Message, Lead, Job, Contact, Upload, Talk, Entry, User):
        db.execute(delete(table).where(table.account_id == account.id))
    free = update(PhoneNumber).where(PhoneNumber.account_id == account.id)
    db.execute(free.values(account_id=None, agent=""))
    db.execute(delete(Account).where(Account.id == account.id))


def numbers_of(db: Session, account_id: int) -> list[PhoneNumber]:
    return list(db.scalars(select(PhoneNumber).where(PhoneNumber.account_id == account_id).order_by(PhoneNumber.id)))


def balance(db: Session, account_id: int) -> int:
    """Wallet balance in units."""
    query = select(func.coalesce(func.sum(Entry.units), 0)).where(Entry.account_id == account_id)
    return int(db.scalar(query))


def rates(row: Account) -> tuple[int, int]:
    """What a phone minute and a browser minute cost this account, in units."""
    return row.phone_rate or PHONE_RATE, row.browser_rate or BROWSER_RATE


def charge_call(db: Session, account_id: int, call_id: str, seconds: int, note: str) -> int:
    """Take credits for a call once, however often this runs. Returns the units taken."""
    request_id = f"call:{account_id}:{call_id}"
    taken = db.scalar(select(Entry).where(Entry.request_id == request_id))
    if taken:
        return -taken.units
    phone, browser = rates(db.get(Account, account_id))
    rate = browser if call_id.startswith("web-") else phone
    units = -(-seconds // 60) * rate  # 2:01 counts as 3 minutes
    note = f"{note}, {seconds // 60}:{seconds % 60:02} min at ₹{rate / CREDIT:g} a minute"
    if units > 0:
        db.add(
            Entry(
                account_id=account_id,
                kind="call",
                units=-units,
                note=note[:200],
                created_by="call agent",
                request_id=request_id,
            )
        )
        db.flush()
    return max(units, 0)
