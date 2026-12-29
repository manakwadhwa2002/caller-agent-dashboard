"""Tables and the database connection.

DATABASE_URL points at Postgres: local now, Supabase later. The tables live in their own
"app" schema, which Supabase's public data API doesn't expose.
Credits are stored as whole "units": 1 unit = 30 seconds = half a credit.
"""

import os
from datetime import datetime, timezone

from dotenv import load_dotenv
from sqlalchemy import (
    JSON,
    ForeignKey,
    Index,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, relationship

load_dotenv()

UNIT_SECONDS = 30


def now() -> datetime:
    """UTC without a timezone, as every time is stored in UTC."""
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


class Base(DeclarativeBase):
    metadata = MetaData(schema="app")


class Account(Base):
    __tablename__ = "accounts"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(20), default="school")  # its agent, see kinds.py
    contact_name: Mapped[str] = mapped_column(String(80), default="")
    phone: Mapped[str] = mapped_column(String(20), default="")
    active: Mapped[bool] = mapped_column(default=True)
    can_call: Mapped[bool] = mapped_column(default=False)  # an admin turns this on
    created_at: Mapped[datetime] = mapped_column(default=now)


class User(Base):
    """account_id is empty for an admin."""

    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(200), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    must_change_password: Mapped[bool] = mapped_column(default=False)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    account: Mapped[Account | None] = relationship()

    @property
    def is_admin(self) -> bool:
        return self.account_id is None


class PhoneNumber(Base):
    """One of our phone numbers. The account it is linked to gets its calls and calls out from it."""

    __tablename__ = "phone_numbers"
    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(20), unique=True)  # +91...
    # False when Plivo sends its calls somewhere other than our voice agent
    ready: Mapped[bool] = mapped_column(default=True)
    account_id: Mapped[int | None] = mapped_column(ForeignKey("app.accounts.id"), unique=True)


class LoginSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("app.users.id"), index=True)
    expires_at: Mapped[datetime]


class Plan(Base):
    __tablename__ = "plans"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    price_rupees: Mapped[int]
    units: Mapped[int]
    active: Mapped[bool] = mapped_column(default=True)


class Entry(Base):
    """One wallet movement. A balance is always the sum of these rows."""

    __tablename__ = "wallet_entries"
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    kind: Mapped[str] = mapped_column(String(12))  # topup, adjustment or call
    units: Mapped[int]
    amount_rupees: Mapped[int] = mapped_column(default=0)
    note: Mapped[str] = mapped_column(String(200), default="")
    reference: Mapped[str] = mapped_column(String(80), default="")
    created_by: Mapped[str] = mapped_column(String(200), default="")
    # Stops a double click or a repeated webhook from counting twice.
    request_id: Mapped[str] = mapped_column(String(140), unique=True)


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
    phone: Mapped[str] = mapped_column(String(15))
    status: Mapped[str] = mapped_column(String(12), default="queued", index=True)
    detail: Mapped[str] = mapped_column(String(200), default="")
    call_id: Mapped[str | None] = mapped_column(String(100), unique=True)
    requested_by: Mapped[str] = mapped_column(String(200), default="")
    created_at: Mapped[datetime] = mapped_column(default=now)
    started_at: Mapped[datetime | None]
    duration_seconds: Mapped[int] = mapped_column(default=0)


class Lead(Base):
    """One finished call and what the parent said."""

    __tablename__ = "leads"
    __table_args__ = (UniqueConstraint("account_id", "call_id"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    contact_id: Mapped[int | None] = mapped_column(ForeignKey("app.contacts.id", ondelete="SET NULL"), index=True)
    contact: Mapped[Contact | None] = relationship()
    call_id: Mapped[str] = mapped_column(String(100))
    ended_at: Mapped[datetime] = mapped_column(index=True)
    phone: Mapped[str] = mapped_column(String(20), default="")
    duration_seconds: Mapped[int] = mapped_column(default=0)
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
    account_id: Mapped[int] = mapped_column(ForeignKey("app.accounts.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(default=now)
    created_by: Mapped[str] = mapped_column(String(200), default="")
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    started: Mapped[bool] = mapped_column(default=False)


def make_engine(url: str | None = None):
    url = url or os.getenv("DATABASE_URL") or "postgresql://localhost/caller_agent"
    # Supabase gives postgres:// or postgresql:// addresses; name the driver we use.
    url = "postgresql+psycopg://" + url.split("://", 1)[1]
    engine = create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        connect_args={"prepare_threshold": None},  # needed by Supabase's connection pooler
    )
    with engine.begin() as connection:
        connection.execute(text("CREATE SCHEMA IF NOT EXISTS app"))
    Base.metadata.create_all(engine)
    with engine.begin() as connection:  # for databases made before growth plans
        connection.execute(text("ALTER TABLE app.leads ADD COLUMN IF NOT EXISTS plan JSONB"))
    return engine


def number_of(db: Session, account_id: int) -> PhoneNumber | None:
    return db.scalar(select(PhoneNumber).where(PhoneNumber.account_id == account_id))


def balance(db: Session, account_id: int) -> int:
    """Wallet balance in units."""
    query = select(func.coalesce(func.sum(Entry.units), 0)).where(Entry.account_id == account_id)
    return int(db.scalar(query))


def charge_call(db: Session, account_id: int, call_id: str, seconds: int, note: str) -> int:
    """Take credits for a call once, however often this runs. Returns the units taken."""
    request_id = f"call:{account_id}:{call_id}"
    taken = db.scalar(select(Entry).where(Entry.request_id == request_id))
    if taken:
        return -taken.units
    units = -(-seconds // UNIT_SECONDS)  # every started half minute
    if units > 0:
        db.add(
            Entry(
                account_id=account_id,
                kind="call",
                units=-units,
                note=note,
                created_by="call agent",
                request_id=request_id,
            )
        )
        db.flush()
    return max(units, 0)
