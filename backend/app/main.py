"""API for the call agent dashboard. The website in ../frontend is its only client,
apart from /api/agent, which the voice agent uses.

Run: uvicorn app.main:app --port 8100
"""

import hmac
import logging
import os
import re
import secrets
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import and_, case, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from . import calling, excel, funds, growth_plan, mailer, scoring, security, whatsapp
from .db import (
    BROWSER_RATE,
    CREDIT,
    NO_CALLS,
    ONE_AT_A_TIME,
    PHONE_RATE,
    Account,
    Contact,
    Entry,
    Job,
    Lead,
    Message,
    OddLine,
    PhoneNumber,
    RechargeEmail,
    Talk,
    Upload,
    User,
    WalletAudit,
    balance,
    charge_call,
    close_account,
    make_engine,
    now,
    numbers_of,
    rates,
)
from .kinds import AGENTS, FORMS, TYPES, Kind, agent_json, form_for, kind_words

AGENT_TOKEN = os.getenv("AGENT_TOKEN", "")
# Websites allowed to use this API, separated by commas.
SITES = [s.strip().rstrip("/") for s in os.getenv("SITES", "http://localhost:5180").split(",") if s.strip()]
IST = timezone(timedelta(hours=5, minutes=30))
PAGE, SHORT_PAGE, ACCOUNTS_PAGE = 50, 10, 20
MAIL_WAIT = timedelta(minutes=2)  # an email still "sending" after this has failed
MAX_TALK_SECONDS = 300
ADMIN_TALK_SECONDS = 300  # a test is paid by us
NOT_CALLABLE = ("do_not_contact", "wrong_number")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Where the website connects for a browser call: the voice agent's address.
TALK_URL = os.getenv("TALK_URL") or os.getenv("AGENT_URL", "").replace("http", "ws", 1).rstrip("/") + "/talk"
log = logging.getLogger("dashboard")

engine = make_engine()
money = funds.Funds()
mail_queue = ThreadPoolExecutor(2, "mail")  # emails take seconds, so nobody waits for them
call_settings = calling.Settings.from_env()


def add_first_number():
    """Puts PLIVO_NUMBER in the list of numbers."""
    if call_settings.number:
        phone = "+" + call_settings.number.lstrip("+")
        with engine.begin() as db:
            db.execute(insert(PhoneNumber).values(phone=phone, ready=True).on_conflict_do_nothing())


add_first_number()


@asynccontextmanager
async def lifespan(app: FastAPI):
    # On Cloud Functions nothing runs between requests, so set CALL_WORKER=0 there.
    run = call_settings.enabled and os.getenv("CALL_WORKER", "1") == "1"
    worker = calling.Worker(engine, call_settings) if run else None
    if worker:
        worker.start()
    yield
    if worker:
        worker.stop()


app = FastAPI(title="Caller Agent", docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

STATUS = {"hot": "Hot", "warm": "Warm", "cold": "Cold", "needs_review": "Check"}
INTENT = {
    "booking_requested": "Wants to book",
    "details_requested": "Wants details",
    "callback": "Call back later",
    "declined": "Not interested",
    "do_not_contact": "Don't contact again",
    "wrong_number": "Wrong number",
    "hung_up": "Hung up early",
    "": "Not clear",
}
CONCERN = {
    "stress": "Exam stress",
    "digital": "Phone and screens",
    "revision": "Preparation",
    "admissions": "Low admissions",
    "enquiries": "Enquiries not converting",
    "front_office": "Front office",
    "shed": "Shed or PEB",
    "mezzanine": "Mezzanine or racks",
    "cutting": "Cutting or welding work",
    "tank": "Storage tank",
    "fabrication": "Steel fabrication",
    "memory": "Forgets what they study",
    "skills": "Vedic maths, abacus or coding",
    "other": "Something else",
    "": "Not clear",
}
# Searchable, whatever the account type.
DETAILS = {field.key for form in (*AGENTS.values(), *FORMS.values()) for field in form.fields}
DETAILS = [Contact.details[key].astext for key in sorted(DETAILS)]
CALL_STATES = {"queued", "calling", "talked", "no_answer", "failed"}


@app.middleware("http")
async def protect(request: Request, call_next):
    if int(request.headers.get("content-length") or 0) > excel.MAX_BYTES + 100_000:
        return JSONResponse({"detail": "That file is larger than 5 MB."}, status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


# Added last so that even error replies carry the headers a browser needs to read them.
app.add_middleware(
    CORSMiddleware,
    allow_origins=SITES,
    allow_methods=["GET", "POST", "PATCH", "DELETE", "PUT"],
    allow_headers=["Authorization", "Content-Type", "ngrok-skip-browser-warning"],
    max_age=600,
)


@app.exception_handler(RequestValidationError)
async def bad_input(request: Request, error: RequestValidationError):
    where = error.errors()[0]["loc"][-1] if error.errors() else "form"
    return JSONResponse({"detail": f"Check this and try again: {where}."}, status_code=422)


def get_db():
    with Session(engine, expire_on_commit=False) as db:
        yield db


DB = Annotated[Session, Depends(get_db)]


def token_of(request: Request) -> str:
    return request.headers.get("authorization", "").removeprefix("Bearer ")


def signed_in(request: Request, db: DB) -> User:
    user = security.session_user(db, token_of(request))
    if not user:
        raise HTTPException(401, "Please log in again.")
    return user


def current_user(user: Annotated[User, Depends(signed_in)]) -> User:
    if user.must_change_password:
        raise HTTPException(403, "Choose your own password first.")
    return user


def admin_user(user: Annotated[User, Depends(current_user)]) -> User:
    if not user.is_admin:
        raise HTTPException(404, "Not found.")
    return user


def account_user(user: Annotated[User, Depends(current_user)]) -> User:
    if user.is_admin:
        raise HTTPException(404, "Not found.")
    return user


SignedIn = Annotated[User, Depends(signed_in)]
AdminUser = Annotated[User, Depends(admin_user)]
AccountUser = Annotated[User, Depends(account_user)]


def to_ist(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc).astimezone(IST)


def stamp(value: datetime | None) -> str | None:
    return value.isoformat() + "Z" if value else None


def credits(units: int) -> float:
    return units / CREDIT


# --- Logging in --------------------------------------------------------------------------


@app.get("/healthz")
def health():
    return {"ok": True}


def agents_of(db: Session, row: Account) -> list[str]:
    """The agents on its phone numbers."""
    return list(dict.fromkeys(number.agent for number in numbers_of(db, row.id)))


def talks_to(db: Session, row: Account) -> list[str]:
    """The agents it can talk to in the browser: the ones an admin chose, or else the ones on its numbers."""
    return agents_of(db, row) if row.talk_agents is None else [key for key in AGENTS if key in row.talk_agents]


def account_kind(db: Session, row: Account) -> Kind:
    return form_for(agents_of(db, row), row.kind)


def user_json(db: Session, user: User) -> dict:
    return {
        "email": user.email, "admin": user.is_admin, "must_change_password": user.must_change_password,
        "account": user.account.name if user.account else None,
        "kind": kind_words(account_kind(db, user.account)) if user.account else None,
    }  # fmt: skip


class Login(BaseModel):
    email: str = Field(max_length=200)
    password: str = Field(max_length=200)
    admin: bool = False


@app.post("/api/login")
def log_in(db: DB, form: Login):
    email = form.email.strip().lower()
    if security.too_many_failures(db, email):
        raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")
    user = db.scalar(select(User).where(User.email == email))
    right = security.check_password(form.password, user.password_hash if user else security.DUMMY_HASH)
    if not (user and right and user.is_admin == form.admin):
        security.note_failure(db, email)
        db.commit()
        raise HTTPException(401, "That email and password don't match.")
    if user.account and not user.account.active:
        raise HTTPException(403, "This account is disabled. Contact us to turn it back on.")
    security.clear_failures(db, email)
    token = security.start_session(db, user)
    db.commit()
    return {"token": token, "user": user_json(db, user)}


@app.post("/api/logout")
def log_out(request: Request, db: DB):
    security.end_session(db, token_of(request))
    db.commit()
    return {}


@app.get("/api/me")
def me(db: DB, user: SignedIn):
    return user_json(db, user)


class NewPassword(BaseModel):
    current: str = Field(max_length=200)
    new: str = Field(max_length=200)


@app.post("/api/password")
def change_password(db: DB, user: SignedIn, form: NewPassword):
    key = f"password|{user.id}"
    if security.too_many_failures(db, key):
        raise HTTPException(429, "Too many tries. Wait 15 minutes and try again.")
    if not security.check_password(form.current, user.password_hash):
        security.note_failure(db, key)
        db.commit()
        raise HTTPException(400, "Your current password isn't right.")
    if len(form.new) < security.MIN_PASSWORD:
        raise HTTPException(400, f"Use at least {security.MIN_PASSWORD} characters.")
    if form.new == form.current:
        raise HTTPException(400, "Choose a password you haven't used here.")
    user.password_hash, user.must_change_password = security.hash_password(form.new), False
    security.end_all_sessions(db, user)  # signs out other devices
    token = security.start_session(db, user)
    db.commit()
    return {"token": token, "user": user_json(db, user)}


class ForgotPassword(BaseModel):
    email: str = Field(max_length=200)


@app.post("/api/password/forgot")
def forgot_password(db: DB, form: ForgotPassword):
    """Emails a link. The answer is the same whether or not the email has a login."""
    if not mailer.ready():
        raise HTTPException(503, "Reset emails aren't set up yet. Ask your account manager for a new password.")
    email = form.email.strip().lower()
    key = f"forgot|{email}"
    if security.too_many_failures(db, key, limit=3):
        raise HTTPException(429, "We've sent a few links already. Check your spam folder, or try again in 15 minutes.")
    security.note_failure(db, key)
    user = db.scalar(select(User).where(User.email == email))
    if user and (not user.account or user.account.active):
        email_link(db, user, new=False)
    db.commit()
    return {}


class LinkPassword(BaseModel):
    token: str = Field(max_length=100)
    new: str = Field(max_length=200)


@app.post("/api/password/reset")
def reset_with_link(db: DB, form: LinkPassword):
    if len(form.new) < security.MIN_PASSWORD:
        raise HTTPException(400, f"Use at least {security.MIN_PASSWORD} characters.")
    user = security.use_password_link(db, form.token, form.new)
    if not user:
        raise HTTPException(400, "This link has expired or was already used. Ask for a new one.")
    db.commit()
    return {"admin": user.is_admin}


# --- Account ------------------------------------------------------------------------------

account = APIRouter(prefix="/api")


def channel(db: Session, lead: Lead) -> str:
    if lead.call_id.startswith("browser-"):
        return "Browser test"
    if lead.call_id.startswith("web-"):
        return "Browser call"
    placed = db.scalar(select(Job.id).where(Job.call_id == lead.call_id))
    return "Outgoing call" if placed else "Incoming call"


def same_person(lead: Lead):
    """All calls with this lead's person. Without a phone number, only this one."""
    return and_(Lead.account_id == lead.account_id, Lead.phone == lead.phone if lead.phone else Lead.id == lead.id)


GOODBYE = re.compile(r"\b(?:good ?)?bye\b|बाय|अलविदा", re.IGNORECASE)


def ended(lead: Lead) -> str:
    """Who hung up, in words. Empty if we don't know."""
    agent = [line["text"] for line in lead.transcript if line["speaker"] == "agent"]
    if lead.ended_by == "person" and agent and GOODBYE.search(agent[-1]):
        return "They hung up after the goodbye"
    return calling.ENDED.get(lead.ended_by, "")


def history(db: Session, lead: Lead) -> list[dict]:
    """Every call with this person, newest first."""
    calls = db.scalars(select(Lead).where(same_person(lead)).order_by(Lead.ended_at.desc(), Lead.id.desc()).limit(50))
    return [
        {"id": c.id, "ended_at": stamp(c.ended_at), "seconds": c.duration_seconds, "status": c.status,
         "intent": c.intent, "summary": c.summary, "ended": ended(c)}
        for c in calls
    ]  # fmt: skip


def people(*accounts: int):
    """One row per person: the call that stands for them (id), how many there were, and when the last one was.
    That is their latest call, but someone who hung up early keeps what an earlier call found out."""
    who = func.coalesce(func.nullif(Lead.phone, ""), Lead.call_id)
    group = {"partition_by": (Lead.account_id, who)}
    best = ((Lead.intent == "hung_up").asc(), Lead.ended_at.desc(), Lead.id.desc())
    ranked = select(
        Lead.id, who.label("who"), func.count().over(**group).label("calls"),
        func.max(Lead.ended_at).over(**group).label("last"),
        func.row_number().over(**group, order_by=best).label("place"),
    ).where(Lead.account_id.in_(accounts)).subquery()  # fmt: skip
    return select(ranked).where(ranked.c.place == 1).subquery()


def whatsapp_number(lead: Lead) -> str:
    """The number they agreed to get WhatsApp messages on, or nothing."""
    blocked = lead.intent == "do_not_contact" or (lead.contact and lead.contact.do_not_contact)
    return lead.whatsapp_number if lead.whatsapp_consent and not blocked else ""


def lead_json(lead: Lead, db: Session | None = None) -> dict:
    """With db, everything about the lead. Without, just what a list shows."""
    full = db is not None
    contact = lead.contact
    data = {
        "id": lead.id, "ended_at": stamp(lead.ended_at), "phone": lead.phone, "status": lead.status,
        "score": lead.score, "intent": lead.intent, "concern": lead.pain_point, "summary": lead.summary,
        "name": contact.name if contact else "", "details": contact.details if contact else {},
        "seconds": lead.duration_seconds, "followed_up": lead.followed_up, "agent": lead.agent,
        "can_call": bool(lead.phone) and lead.intent not in NOT_CALLABLE and not (contact and contact.do_not_contact),
        "agreed": bool(contact and contact.agreed),
        "can_whatsapp": bool(whatsapp_number(lead)),
    }  # fmt: skip
    if full:
        kind = AGENTS[lead.agent]
        sent = select(Message).where(Message.lead_id == lead.id).order_by(Message.id.desc()).limit(10)
        rules = (lead.intent, lead.pain_point, lead.whatsapp_consent)
        title, how = scoring.next_step(*rules[::2], lead.whatsapp_number, kind.makes_plan, kind.meets)
        data |= {
            "kind": agent_json(lead.agent),
            "rationale": scoring.rationale(*rules),
            "next_step": {"title": title, "how": how},
            "channel": channel(db, lead),
            "contact_notes": contact.notes if contact else "",
            "whatsapp": lead.whatsapp_number if lead.whatsapp_consent else "",
            "do_not_contact": bool(contact and contact.do_not_contact),
            "agent_status": lead.agent_status, "credits": credits(lead.units), "note": lead.note,
            "transcript": lead.transcript, "history": history(db, lead), "ended": ended(lead),
            "plan": lead.plan if kind.makes_plan else None,
            "messages": [
                {"id": m.id, "at": stamp(m.created_at), "kind": m.kind, "status": m.status, "detail": m.detail}
                for m in db.scalars(sent)
            ],
        }  # fmt: skip
    return data


def count(db: Session, query) -> int:
    return db.scalar(select(func.count()).select_from(query.subquery()))


def status_counts(db: Session, account_id: int) -> dict:
    person = people(account_id)
    query = select(Lead.status, func.count()).join(person, person.c.id == Lead.id).group_by(Lead.status)
    return dict.fromkeys(STATUS, 0) | dict(db.execute(query).all())


def fresh_contacts(account_id: int):
    return calling.callable_contacts(account_id).where(Contact.call_state == "")


def too_low(left: int) -> str:
    """Why no call may start with this many units left, or nothing."""
    if left >= NO_CALLS:
        return ""
    return f"Calls stop below {credits(NO_CALLS):g} credits, and you have {credits(left):g}. Top up to call."


def calling_json(db: Session, account_row: Account) -> dict:
    numbers = numbers_of(db, account_row.id)
    start, end = call_settings.hours(account_row)
    off = ""
    if not numbers:
        off = "No phone number is linked to this account. Your account manager can link one."
    elif not (call_settings.enabled and account_row.can_call):
        off = "Calling is switched off. Your account manager can switch it on."
    else:
        off = too_low(balance(db, account_row.id))
    return {
        "on": not off, "off_because": off, "rate": credits(rates(account_row)[0]),
        "one_at_a_time": balance(db, account_row.id) < ONE_AT_A_TIME,
        "numbers": [number_json(number) for number in numbers],
        "open_now": call_settings.open_now(account_row),
        "start_hour": start / 60, "end_hour": end / 60,  # 10.5 is 10:30 am
    }  # fmt: skip


def number_json(number: PhoneNumber) -> dict:
    kind = AGENTS.get(number.agent)
    return {
        "id": number.id, "phone": number.phone, "ready": number.ready, "agent": number.agent,
        "label": kind.label if kind else "", "about": kind.about if kind else "",
    }  # fmt: skip


@account.get("/numbers")
def my_numbers(db: DB, user: AccountUser):
    return [number_json(number) for number in numbers_of(db, user.account_id)]


def calls_today(db: Session, account_id: int) -> dict:
    """Every call since midnight in India: the ones someone talked on, by how they went, and the ones nobody took."""
    midnight = to_ist(now()).replace(hour=0, minute=0, second=0, microsecond=0)
    since = midnight.astimezone(timezone.utc).replace(tzinfo=None)
    talked = select(Lead.status, func.count()).where(Lead.account_id == account_id, Lead.ended_at >= since)
    counts = dict.fromkeys(STATUS, 0) | dict(db.execute(talked.group_by(Lead.status)).all())
    missed = select(Job.id).where(Job.account_id == account_id, Job.status == "no_answer", Job.started_at >= since)
    return {"total": sum(counts.values()), "counts": counts, "missed": count(db, missed)}


@account.get("/dashboard")
def dashboard(db: DB, user: AccountUser):
    person = people(user.account_id)
    leads = (
        select(Lead)
        .where(Lead.account_id == user.account_id)
        .options(selectinload(Lead.contact))
        .order_by(Lead.ended_at.desc(), Lead.id.desc())
    )
    return {
        "balance": credits(balance(db, user.account_id)),
        "counts": status_counts(db, user.account_id),
        "today": calls_today(db, user.account_id),
        "recent": [lead_json(lead) for lead in db.scalars(leads.limit(60))],
        "waiting": [
            lead_json(lead)
            for lead in db.scalars(
                leads.join(person, person.c.id == Lead.id).where(Lead.status == "hot", ~Lead.followed_up).limit(6)
            )
        ],
        "contacts": count(db, select(Contact.id).where(Contact.account_id == user.account_id)),
        "to_call": count(db, fresh_contacts(user.account_id)),
    }


def like(text: str) -> str:
    for special in "\\%_":
        text = text.replace(special, "\\" + special)
    return f"%{text}%"


def lead_query(account_id: int, status: str, q: str, days: int):
    """People, each with how many calls they had and when the last one was."""
    person = people(account_id)
    query = (
        select(Lead, person.c.calls, person.c.last)
        .join(person, person.c.id == Lead.id)
        .outerjoin(Lead.contact)
        .options(selectinload(Lead.contact))
        .order_by(person.c.last.desc(), Lead.id.desc())
    )
    if status in STATUS:
        query = query.where(Lead.status == status)
    if q := q.strip():
        matches = lambda field: field.ilike(like(q), escape="\\")  # noqa: E731
        earlier = select(Lead.phone).where(Lead.account_id == account_id, Lead.phone != "", matches(Lead.summary))
        fields = (Contact.name, *DETAILS, Lead.phone, Lead.summary)
        query = query.where(or_(*map(matches, fields), Lead.phone.in_(earlier)))
    if days:
        query = query.where(person.c.last >= now() - timedelta(days=days))
    return query


def paged(db: Session, query, number: int, size: int = PAGE):
    """One page of rows, and where it is among them all. Past the end gives the last page."""
    total = count(db, query.order_by(None))
    number = min(number, max(1, -(-total // size)))
    rows = db.scalars(query.limit(size).offset((number - 1) * size)).all()
    return rows, {"p": number, "size": size, "total": total}


Search = Annotated[str, Query(max_length=80)]
Days = Annotated[int, Query(ge=0, le=3650)]
PageNumber = Annotated[int, Query(ge=1, le=10_000)]


def lead_page(db: Session, account_id: int, status: str, q: str, days: int, p: int) -> dict:
    query = lead_query(account_id, status, q, days)
    ids, page = paged(db, query.with_only_columns(Lead.id), p)
    rows = db.execute(query.where(Lead.id.in_(ids))).all()
    messaged = select(Message.lead_id).where(Message.lead_id.in_(ids), Message.status == "sent")
    messaged = set(db.scalars(messaged))
    return {
        "rows": [
            lead_json(lead) | {"messaged": lead.id in messaged, "calls": calls, "last_call": stamp(last)}
            for lead, calls, last in rows
        ],
        "page": page,
    }


@account.get("/leads")
def list_leads(db: DB, user: AccountUser, status: Search = "", q: Search = "", days: Days = 0, p: PageNumber = 1):
    return lead_page(db, user.account_id, status, q, days, p) | {
        "follow_up": {
            "calling": calling_json(db, user.account), "balance": credits(balance(db, user.account_id)),
            "whatsapp": whatsapp.ready("details"), "plans": whatsapp.ready("plan"),
        },
    }  # fmt: skip


@account.get("/leads/download")
def download_leads(db: DB, user: AccountUser, status: Search = "", q: Search = "", days: Days = 0):
    """Every call of the people in the list, so no conversation is left out."""
    kind = account_kind(db, user.account)
    rows = []
    found = lead_query(user.account_id, status, q, days).order_by(None).subquery()
    calls = select(Lead).where(
        Lead.account_id == user.account_id,
        or_(Lead.id.in_(select(found.c.id)), Lead.phone.in_(select(found.c.phone).where(found.c.phone != ""))),
    )
    calls = calls.options(selectinload(Lead.contact)).order_by(Lead.ended_at.desc(), Lead.id.desc())
    for lead in db.scalars(calls.limit(20_000)):
        contact = lead.contact
        said = [line["text"] for line in lead.transcript if line["speaker"] == "caller"]
        talk = [
            f"{kind.person.capitalize() if line['speaker'] == 'caller' else 'Agent'}: {line['text']}"
            for line in lead.transcript
        ]
        rows.append(
            [
                to_ist(lead.ended_at).replace(tzinfo=None), STATUS[lead.status], lead.score,
                contact.name if contact else "",
                *(contact.details.get(f.key, "") if contact else "" for f in kind.fields),
                lead.phone, INTENT.get(lead.intent, ""),
                CONCERN.get(lead.pain_point, ""), "Yes" if lead.whatsapp_consent else "No",
                lead.whatsapp_number if lead.whatsapp_consent else "", lead.summary,
                "\n".join(said), "\n".join(talk), lead.duration_seconds, ended(lead), credits(lead.units),
                "Yes" if lead.followed_up else "No", lead.note,
            ]
        )  # fmt: skip
    name = f"leads-{datetime.now(IST):%Y-%m-%d}.xlsx"
    return Response(
        excel.leads_file(rows, kind), media_type=XLSX,
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )  # fmt: skip


def own(db: Session, model, row_id: int, user: User):
    """A row that belongs to this account. Anyone else's looks like it doesn't exist."""
    row = db.get(model, row_id)
    if not row or row.account_id != user.account_id:
        raise HTTPException(404, "Not found.")
    return row


@account.get("/leads/{lead_id}")
def get_lead(db: DB, user: AccountUser, lead_id: int):
    return lead_json(own(db, Lead, lead_id, user), db)


class LeadChange(BaseModel):
    status: Literal["hot", "warm", "cold", "needs_review"]
    note: str = Field("", max_length=1000)
    followed_up: bool = False


@account.patch("/leads/{lead_id}")
def change_lead(db: DB, user: AccountUser, lead_id: int, form: LeadChange):
    lead = own(db, Lead, lead_id, user)
    lead.status, lead.note, lead.followed_up = form.status, form.note.strip(), form.followed_up
    db.commit()
    return lead_json(lead, db)


class Correction(BaseModel):
    intent: Literal[tuple(INTENT)]
    concern: Literal[tuple(CONCERN)]


@account.post("/leads/{lead_id}/rescore")
def rescore(db: DB, user: AccountUser, lead_id: int, form: Correction):
    """Score again from the corrected details, with the same points the agent uses."""
    lead = own(db, Lead, lead_id, user)
    lead.intent, lead.pain_point = form.intent, form.concern
    lead.score, lead.status = scoring.score(form.intent, form.concern, lead.whatsapp_consent)
    if form.intent == "do_not_contact" and lead.contact:
        lead.contact.do_not_contact = True
        calling.cancel_queued(db, lead.account_id, lead.contact.id)
    db.commit()
    return lead_json(lead, db)


# --- Following up: call again, send a WhatsApp message, or mark as done


class PickedLeads(BaseModel):
    leads: list[int] = Field(min_length=1, max_length=PAGE)


def own_leads(db: Session, user: User, ids: list[int]) -> list[Lead]:
    query = select(Lead).where(Lead.account_id == user.account_id, Lead.id.in_(ids))
    return list(db.scalars(query.options(selectinload(Lead.contact)).order_by(Lead.id.desc())))


def contacts_by_phone(db: Session, user: User, phones: set[str]) -> dict[str, Contact]:
    query = select(Contact).where(Contact.account_id == user.account_id, Contact.phone.in_(phones))
    return {contact.phone: contact for contact in db.scalars(query)}


class CallLeads(PickedLeads):
    agreed: bool = False  # the user says these people agreed to another call
    number: int = 0


@account.post("/leads/call")
def call_leads(db: DB, user: AccountUser, form: CallLeads):
    leads = [lead for lead in own_leads(db, user, form.leads) if lead.phone]
    blocked = {lead.phone for lead in leads if lead.intent in NOT_CALLABLE}
    known = contacts_by_phone(db, user, {lead.phone for lead in leads})
    chosen: dict[str, Contact] = {}
    for lead in leads:
        contact = known.get(lead.phone)
        if lead.phone in blocked or (contact and contact.do_not_contact):
            continue
        if not (contact and contact.agreed):
            if not form.agreed:
                continue
            if not contact:  # they rang us, so they aren't in the contacts yet
                contact = known[lead.phone] = Contact(account_id=user.account_id, phone=lead.phone, call_state="talked")
                db.add(contact)
                db.flush()
            contact.agreed = True
        lead.contact_id = lead.contact_id or contact.id
        chosen[lead.phone] = contact
    queued = 0
    if chosen:
        ids = [contact.id for contact in chosen.values()]
        queued = queue_calls(db, user.account, ids, user.email, form.number)["queued"]
    return {"queued": queued, "skipped": len({lead.phone for lead in leads}) - queued}


@account.post("/leads/done")
def leads_done(db: DB, user: AccountUser, form: PickedLeads):
    leads = own_leads(db, user, form.leads)
    for lead in leads:
        lead.followed_up = True
    db.commit()
    return {"changed": len(leads)}


FORM_ID = Field(min_length=8, max_length=60)  # the same form sent twice counts once


def send_messages(db: Session, user: User, kind: str, form_id: str, jobs: list[tuple], pdf: tuple = ()) -> dict:
    """jobs are (lead, words for the template, text to keep). Sends each once and saves what happened."""
    rows = []
    for lead, words, kept in jobs:
        key = f"{form_id}:{lead.id}"
        if db.scalar(select(Message.id).where(Message.request_id == key)):
            continue
        row = Message(account_id=user.account_id, lead_id=lead.id, kind=kind, phone=whatsapp_number(lead),
                      text=kept[:600], requested_by=user.email, request_id=key)  # fmt: skip
        db.add(row)
        rows.append((row, words))
    try:
        db.commit()  # saved before sending, so a crash or double click can't send twice
    except IntegrityError:
        raise HTTPException(409, "These messages are already being sent.")

    stop = []  # set once Meta says nobody would get it

    def deliver(row: Message, words: list[str]) -> tuple[str, str, str]:
        if stop:
            return "failed", stop[0], ""
        try:
            return "sent", "", whatsapp.send(kind, row.phone, words, *pdf)
        except whatsapp.NotSent as error:
            if error.everyone:
                stop.append(str(error))
            return "failed", str(error), ""
        except Exception as error:
            log.error("WhatsApp message %s: no clear answer: %s", row.id, type(error).__name__)
            return "unclear", "WhatsApp gave no clear answer. It may have arrived.", ""

    with ThreadPoolExecutor(5) as pool:
        results = list(pool.map(lambda item: deliver(*item), rows))
    for (row, _), (status, detail, sent_id) in zip(rows, results, strict=True):
        row.status, row.detail, row.whatsapp_id = status, detail, sent_id
    db.commit()
    count_of = [result[0] for result in results].count
    problem = next((detail for status, detail, _ in results if status != "sent"), "")
    return {"sent": count_of("sent"), "failed": count_of("failed"), "unclear": count_of("unclear"), "problem": problem}


class WhatsAppLeads(PickedLeads):
    form_id: str = FORM_ID
    details: str = Field(max_length=500)


@account.post("/leads/whatsapp")
def whatsapp_leads(db: DB, user: AccountUser, form: WhatsAppLeads):
    if not whatsapp.ready("details"):
        raise HTTPException(400, "WhatsApp messages aren't set up yet.")
    details = " ".join(form.details.split())
    if not details:
        raise HTTPException(400, "Write the details to send.")
    leads = own_leads(db, user, form.leads)
    stopped = {
        phone
        for phone, contact in contacts_by_phone(db, user, {whatsapp_number(lead) for lead in leads}).items()
        if contact.do_not_contact
    }
    jobs = {}
    for lead in leads:  # one message for each number, however many calls it had
        number = whatsapp_number(lead)
        if number and number not in stopped and number not in jobs:
            name = (lead.contact and lead.contact.name) or "there"
            jobs[number] = (lead, [name, user.account.name, details], details)
    return send_messages(db, user, "details", form.form_id, list(jobs.values())) | {"skipped": len(leads) - len(jobs)}


class PlanForm(BaseModel):
    school: str = Field(max_length=90)
    admissions: int = Field(ge=1, le=99_999)
    fee: int = Field(ge=1, le=9_999_999)


def plan_lead(db: Session, lead_id: int, user: User) -> Lead:
    lead = own(db, Lead, lead_id, user)
    if not AGENTS[lead.agent].makes_plan:
        raise HTTPException(404, "Not found.")
    return lead


def plan_pdf(lead: Lead) -> tuple[bytes, str]:
    plan = lead.plan or {}
    if not (plan.get("school") and plan.get("admissions") and plan.get("fee")):
        raise HTTPException(400, "Fill in the school's name, admissions and fee, then save.")
    if not growth_plan.PDF.is_file():
        raise HTTPException(503, "The growth plan's design file is missing on the server.")
    letters = "".join(c if c.isascii() and c.isalnum() else " " for c in plan["school"].replace("'", ""))
    return growth_plan.make(**plan), f"Admission_Growth_Plan_{'_'.join(letters.split())}.pdf"


@account.post("/leads/{lead_id}/plan")
def save_plan(db: DB, user: AccountUser, lead_id: int, form: PlanForm):
    lead = plan_lead(db, lead_id, user)
    school = " ".join(form.school.split())
    if not school:
        raise HTTPException(400, "Enter the school's name.")
    if not growth_plan.can_write(school):
        raise HTTPException(400, "Write the school's name in English letters.")
    lead.plan = {"school": school, "admissions": form.admissions, "fee": form.fee}
    db.commit()
    return lead_json(lead, db)


@account.get("/leads/{lead_id}/plan.pdf")
def download_plan(db: DB, user: AccountUser, lead_id: int):
    pdf, name = plan_pdf(plan_lead(db, lead_id, user))
    return Response(pdf, media_type="application/pdf",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})  # fmt: skip


class SendPlan(BaseModel):
    form_id: str = FORM_ID


@account.post("/leads/{lead_id}/plan/send")
def send_plan(db: DB, user: AccountUser, lead_id: int, form: SendPlan):
    lead = plan_lead(db, lead_id, user)
    number = whatsapp_number(lead)
    contact = contacts_by_phone(db, user, {number}).get(number)
    if not number or (contact and contact.do_not_contact):
        raise HTTPException(400, "They haven't agreed to WhatsApp messages on a number we know.")
    if not whatsapp.ready("plan"):
        raise HTTPException(400, "Sending plans on WhatsApp isn't set up yet. Download the PDF and send it yourself.")
    pdf, name = plan_pdf(lead)
    try:
        pdf_id = whatsapp.upload_pdf(pdf, name)
    except whatsapp.NotSent as error:
        raise HTTPException(502, str(error))
    except (OSError, ValueError, KeyError):
        raise HTTPException(502, "Couldn't reach WhatsApp. Nothing was sent. Try again.")
    words = [(lead.contact and lead.contact.name) or "there", lead.plan["school"]]
    result = send_messages(db, user, "plan", form.form_id, [(lead, words, name)], (pdf_id, name))
    if result["problem"]:
        raise HTTPException(502, result["problem"])
    return lead_json(lead, db)


# --- Talking to the agent from the website


@account.get("/talk")
def who_talks(db: DB, user: AccountUser):
    agents = [agent_json(agent) for agent in talks_to(db, user.account)]
    left = balance(db, user.account_id)
    return {
        "balance": credits(left),
        "agents": agents,
        "blocked": too_low(left),
        "rate": credits(rates(user.account)[1]),
    }


class TalkForm(BaseModel):
    agent: str = Field(max_length=20)


@account.post("/talk")
def start_talk(db: DB, user: AccountUser, form: TalkForm):
    """A pass for one browser call. The website hands it to the voice agent, which checks it."""
    if form.agent not in talks_to(db, user.account):
        raise HTTPException(400, "Choose one of your agents.")
    if not TALK_URL.startswith("ws"):
        raise HTTPException(503, "Browser calls aren't set up on the server yet.")
    if low := too_low(balance(db, user.account_id)):
        raise HTTPException(400, low)
    return new_talk(db, user, form.agent, Talk.account_id == user.account_id)


def new_talk(db: Session, user: User, agent: str, same) -> dict:
    recent = select(Talk.call_id).where(same, Talk.created_at > now() - timedelta(minutes=10))
    if count(db, recent) >= 10:
        raise HTTPException(429, "That's a lot of calls in a short time. Try again in 10 minutes.")
    token = secrets.token_urlsafe(32)
    call_id = f"web-{secrets.token_hex(12)}"
    db.add(Talk(call_id=call_id, account_id=user.account_id, created_by=user.email, agent=agent,
                token_hash=security.digest(token)))  # fmt: skip
    db.commit()
    return {"token": token, "url": TALK_URL}


# --- Contacts


def contact_json(contact: Contact) -> dict:
    return {
        "id": contact.id, "name": contact.name, "phone": contact.phone, "details": contact.details,
        "notes": contact.notes, "agreed": contact.agreed, "do_not_contact": contact.do_not_contact,
        "call_state": contact.call_state, "last_called_at": stamp(contact.last_called_at),
    }  # fmt: skip


@account.get("/contacts")
def list_contacts(db: DB, user: AccountUser, state: Search = "", q: Search = "", p: PageNumber = 1):
    mine = Contact.account_id == user.account_id
    query = select(Contact).where(mine).order_by(Contact.id.desc())
    if q := q.strip():
        fields = (Contact.name, *DETAILS, Contact.phone)
        query = query.where(or_(*(f.ilike(like(q), escape="\\") for f in fields)))
    if state == "new":
        query = query.where(Contact.call_state == "")
    elif state in CALL_STATES:
        query = query.where(Contact.call_state == state)
    rows, page = paged(db, query, p)
    live = select(Job.contact_id, Job.answered_at).where(Job.account_id == user.account_id, Job.status == "calling")
    talking = dict(db.execute(live).all())
    states = select(Contact.call_state, func.count()).where(mine).group_by(Contact.call_state)
    uploads = select(Upload).where(Upload.account_id == user.account_id).order_by(Upload.id.desc())
    return {
        "rows": [contact_json(c) | {"talking_since": stamp(talking.get(c.id))} for c in rows], "page": page,
        "states": {state or "new": n for state, n in db.execute(states)},
        "fresh": count(db, fresh_contacts(user.account_id)),
        "balance": credits(balance(db, user.account_id)),
        "calling": calling_json(db, user.account),
        "uploads": [
            {"id": u.id, "at": stamp(u.created_at), "filename": u.filename, "added": u.added,
             "updated": u.updated, "skipped": u.skipped}
            for u in db.scalars(uploads.limit(5))
        ],
    }  # fmt: skip


@account.get("/contacts/template")
def contacts_template(db: DB, user: AccountUser):
    return Response(excel.template(account_kind(db, user.account)), media_type=XLSX)


@account.post("/contacts/upload")
def upload_contacts(db: DB, user: AccountUser, file: Annotated[UploadFile, File()]):
    try:
        good, skipped = excel.read_contacts(file.file.read(excel.MAX_BYTES + 1), account_kind(db, user.account))
    except excel.BadFile as error:
        raise HTTPException(400, str(error))
    name = (file.filename or "contacts.xlsx")[:200]
    upload = Upload(account_id=user.account_id, filename=name, added=0, updated=0, skipped=len(skipped))
    db.add(upload)
    db.flush()
    have = {c.phone: c for c in db.scalars(select(Contact).where(Contact.account_id == user.account_id))}
    for row in good:
        if contact := have.get(row["phone"]):  # an empty cell doesn't wipe what we have
            contact.name = row["name"] or contact.name
            contact.notes = row["notes"] or contact.notes
            contact.details = contact.details | row["details"]
            if row["agreed"] is not None:
                contact.agreed = row["agreed"]
            upload.updated += 1
        else:
            row["agreed"] = bool(row["agreed"])
            db.add(Contact(account_id=user.account_id, upload_id=upload.id, **row))
            upload.added += 1
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Another upload was running at the same time. Try this one again.")
    return {
        "added": upload.added, "updated": upload.updated,
        "skipped": [{"row": number, "why": why} for number, why in skipped],
    }  # fmt: skip


class ContactForm(BaseModel):
    name: str = Field("", max_length=80)
    details: dict[str, str] = Field({}, max_length=20)
    notes: str = Field("", max_length=300)
    agreed: bool = False


class NewContact(ContactForm):
    phone: str = Field(max_length=30)


def contact_fields(db: Session, user: User, form: ContactForm, before: dict | None = None) -> dict:
    """The form's values. What another agent's form saved before is kept, though it isn't shown now."""
    fields = account_kind(db, user.account).fields
    details = {k: v for k, v in (before or {}).items() if k not in {field.key for field in fields}}
    for field in fields:
        value = " ".join(form.details.get(field.key, "").split())
        if len(value) > field.limit:
            raise HTTPException(400, f"{field.label} is too long. Use up to {field.limit} characters.")
        if value:
            details[field.key] = value
    name = " ".join(form.name.split())
    return {"name": name, "details": details, "notes": form.notes.strip(), "agreed": form.agreed}


@account.post("/contacts")
def add_contact(db: DB, user: AccountUser, form: NewContact):
    phone = excel.clean_phone(form.phone)
    if not phone:
        raise HTTPException(400, "Enter a 10-digit mobile number.")
    contact = Contact(account_id=user.account_id, phone=phone, **contact_fields(db, user, form))
    db.add(contact)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "You already have this number. Find it in the list to change it.")
    return contact_json(contact)


@account.patch("/contacts/{contact_id}")
def change_contact(db: DB, user: AccountUser, contact_id: int, form: ContactForm):
    contact = own(db, Contact, contact_id, user)
    for field, value in contact_fields(db, user, form, contact.details).items():
        setattr(contact, field, value)
    db.commit()
    return contact_json(contact)


class Picked(BaseModel):
    contacts: list[int] = Field(max_length=PAGE)


@account.post("/contacts/agreed")
def mark_agreed(db: DB, user: AccountUser, form: Picked):
    changed = db.execute(
        update(Contact)
        .where(Contact.account_id == user.account_id, Contact.id.in_(form.contacts), ~Contact.agreed)
        .values(agreed=True)
    )
    db.commit()
    return {"changed": changed.rowcount}


def _removable(account_id: int):
    """Not called yet, and not someone who asked us to stop."""
    return (
        Contact.account_id == account_id,
        Contact.call_state == "",
        Contact.last_called_at.is_(None),
        ~Contact.do_not_contact,
    )


@account.post("/uploads/{upload_id}/undo")
def undo_upload(db: DB, user: AccountUser, upload_id: int):
    upload = own(db, Upload, upload_id, user)
    contacts = db.scalars(select(Contact).where(Contact.upload_id == upload.id, *_removable(user.account_id))).all()
    for contact in contacts:
        db.delete(contact)
    db.flush()
    db.execute(update(Contact).where(Contact.upload_id == upload.id).values(upload_id=None))
    db.delete(upload)
    db.commit()
    return {"removed": len(contacts)}


@account.delete("/contacts/{contact_id}")
def delete_contact(db: DB, user: AccountUser, contact_id: int):
    contact = own(db, Contact, contact_id, user)
    if contact.do_not_contact:
        raise HTTPException(400, "They asked not to be called. We keep the number so nobody calls it.")
    if contact.call_state in calling.OPEN:
        raise HTTPException(400, "They are in line for a call. Clear the line first.")
    db.delete(contact)
    db.commit()
    return {}


def queue_calls(db: Session, account_row: Account, ids: list[int] | None, who: str, number_id: int = 0) -> dict:
    """ids=None means everyone who hasn't been called yet. number_id is needed when there are several."""
    find_account(db, account_row.id, lock=True)  # so two people can't get past the credit limit together
    if off := calling_json(db, account_row)["off_because"]:
        raise HTTPException(400, off)
    if not account_row.active:
        raise HTTPException(400, "This account is disabled.")
    numbers = numbers_of(db, account_row.id)
    if not number_id and len(numbers) > 1:
        raise HTTPException(400, "Choose which phone number to call from.")
    number = next((n for n in numbers if n.id == number_id or not number_id), None)
    if not number:
        raise HTTPException(400, "That phone number was just changed. Refresh and choose again.")
    query = calling.callable_contacts(account_row.id).order_by(Contact.id).with_for_update()
    query = query.where(Contact.call_state == "" if ids is None else Contact.id.in_(ids))
    contacts = list(db.scalars(query))
    open_now = count(db, select(Job.id).where(Job.account_id == account_row.id, Job.status.in_(calling.OPEN)))
    if contacts and len(contacts) + open_now > 1 and balance(db, account_row.id) < ONE_AT_A_TIME:
        limit = f"{credits(ONE_AT_A_TIME):g} credits"
        raise HTTPException(400, f"Below {limit} you can only call one person at a time. Top up to call more.")
    added = calling.line_up(db, number, contacts, who)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Someone else just lined up these calls. Refresh to see them.")
    return {"queued": added}


class StartCalls(BaseModel):
    contacts: list[int] = Field([], max_length=PAGE)
    everyone: bool = False
    number: int = 0  # which of our numbers calls, by id


@account.post("/calls/start")
def start_calls(db: DB, user: AccountUser, form: StartCalls):
    return queue_calls(db, user.account, None if form.everyone else form.contacts, user.email, form.number)


@account.post("/calls/cancel")
def cancel_calls(db: DB, user: AccountUser):
    cancelled = calling.cancel_queued(db, user.account_id)
    db.commit()
    return {"cancelled": cancelled}


def entries(db: Session, account_id: int, number: int, admin: bool = False) -> dict:
    query = select(Entry).where(Entry.account_id == account_id).order_by(Entry.id.desc())
    rows, page = paged(db, query, number, SHORT_PAGE)
    return {
        "rows": [
            {"id": e.id, "at": stamp(e.created_at), "kind": e.kind, "credits": credits(e.units),
 "note": e.note}
            | ({"by": e.created_by} if admin else {})
            for e in rows
        ],
        "page": page,
    }  # fmt: skip


def month_start() -> datetime:
    first = datetime.now(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return first.astimezone(timezone.utc).replace(tzinfo=None)


def used_this_month(db: Session) -> dict[int, int]:
    """Units each account spent on calls."""
    spent = select(Entry.account_id, func.sum(-Entry.units)).group_by(Entry.account_id)
    spent = spent.where(Entry.kind == "call", Entry.created_at >= month_start())
    return {account_id: int(units) for account_id, units in db.execute(spent)}


@account.get("/wallet")
def wallet(db: DB, user: AccountUser, p: PageNumber = 1):
    return entries(db, user.account_id, p) | {
        "balance": credits(balance(db, user.account_id)), "rate": credits(rates(user.account)[0]),
        "browser_rate": credits(rates(user.account)[1]), "used": credits(used_this_month(db).get(user.account_id, 0)),
    }  # fmt: skip


app.include_router(account)

# --- Admin -------------------------------------------------------------------------------

admin = APIRouter(prefix="/api/admin")


def account_json(row: Account, numbers: list[PhoneNumber]) -> dict:
    return {
        "numbers": [number_json(number) for number in numbers],
        "id": row.id, "name": row.name, "type": TYPES[row.kind],
        "contact_name": row.contact_name, "phone": row.phone,
        "active": row.active, "can_call": row.can_call,
        "since": stamp(row.created_at),
    }  # fmt: skip


def account_states() -> dict:
    """What the accounts can be narrowed to, besides their type."""
    units = select(func.coalesce(func.sum(Entry.units), 0)).where(Entry.account_id == Account.id).scalar_subquery()
    has_number = select(PhoneNumber.id).where(PhoneNumber.account_id == Account.id).exists()
    return {
        "email": select(User.id).where(User.account_id == Account.id, mail_failed()).exists(),
        "low": units < ONE_AT_A_TIME,
        "no_number": ~has_number,
        "disabled": ~Account.active,
        "calling": and_(Account.active, Account.can_call),
    }


def account_query(kind: str, state: str, q: str):
    query = select(Account).order_by(func.lower(Account.name), Account.id)
    if kind in TYPES:
        query = query.where(Account.kind == kind)
    if state in (states := account_states()):
        query = query.where(states[state])
    if q := q.strip():
        has = lambda field, text: field.ilike(like(text), escape="\\")  # noqa: E731
        phone = "".join(q.split())
        login = select(User.id).where(User.account_id == Account.id, has(User.email, q))
        number = select(PhoneNumber.id).where(PhoneNumber.account_id == Account.id, has(PhoneNumber.phone, phone))
        found = (has(Account.name, q), has(Account.contact_name, q), has(func.replace(Account.phone, " ", ""), phone))
        query = query.where(or_(*found, login.exists(), number.exists()))
    return query


@admin.get("/explore")
def explore(db: DB, user: AdminUser):
    """How many accounts of each type there are, and what they use."""
    total = lambda condition: func.sum(case((condition, 1), else_=0))  # noqa: E731
    states = account_states()
    kinds = select(Account.kind, func.count(), total(states["calling"]), total(~Account.active)).group_by(Account.kind)
    kinds = {row[0]: row[1:] for row in db.execute(kinds)}
    per_kind = lambda what, table: dict(  # noqa: E731
        db.execute(select(Account.kind, what).join(table, table.account_id == Account.id).group_by(Account.kind)).all()
    )
    held, calls = per_kind(func.sum(Entry.units), Entry), per_kind(func.count(), Lead)
    spent = case((and_(Entry.kind == "call", Entry.created_at >= month_start()), -Entry.units), else_=0)
    used = per_kind(func.sum(spent), Entry)
    types = []
    for key, label in TYPES.items():
        accounts, can_call, disabled = kinds.get(key, (0, 0, 0))
        types.append(
            {"key": key, "label": label, "accounts": accounts, "calling": int(can_call), "disabled": int(disabled),
             "held": credits(int(held.get(key) or 0)), "used": credits(int(used.get(key) or 0)),
             "calls": calls.get(key, 0)}
        )  # fmt: skip
    needs = {key: count(db, select(Account.id).where(states[key])) for key in ("email", "low", "no_number", "disabled")}
    return {"types": types, "needs": needs}


@admin.get("/overview")
def overview(
    db: DB, user: AdminUser, kind: Annotated[str, Query(alias="type")] = "", state: Search = "", q: Search = "",
    p: PageNumber = 1,
):  # fmt: skip
    found, page = paged(db, account_query(kind, state, q), p, ACCOUNTS_PAGE)
    ids = [row.id for row in found]
    person = people(*ids)
    logins = {login.account_id: login for login in db.scalars(select(User).where(User.account_id.in_(ids)))}
    types = dict(db.execute(select(Account.kind, func.count()).group_by(Account.kind)).all())
    per_account = select(Entry.account_id, func.sum(Entry.units)).group_by(Entry.account_id)
    wallets = dict(db.execute(per_account).all())
    calls = {
        row.account_id: row
        for row in db.execute(
            select(
                Lead.account_id,
                func.sum(person.c.calls).label("calls"),
                func.sum(case((Lead.status == "hot", 1), else_=0)).label("hot"),
                func.max(person.c.last).label("last"),
            )
            .join(person, person.c.id == Lead.id)
            .group_by(Lead.account_id)
        )
    }
    used = used_this_month(db)
    added = select(func.coalesce(func.sum(Entry.units), 0))
    added = added.where(Entry.kind == "topup", Entry.created_at >= month_start())
    jobs = dict(
        db.execute(select(Job.status, func.count()).where(Job.status.in_(calling.OPEN)).group_by(Job.status)).all()
    )
    linked = defaultdict(list)
    for number in db.scalars(select(PhoneNumber).where(PhoneNumber.account_id.in_(ids)).order_by(PhoneNumber.id)):
        linked[number.account_id].append(number)
    rows = []
    for row in found:
        seen = calls.get(row.id)
        rows.append(
            account_json(row, linked[row.id])
            | {
                "used": credits(used.get(row.id, 0)),
                "balance": credits(int(wallets.get(row.id) or 0)),
                "calls": seen.calls if seen else 0,
                "hot": int(seen.hot) if seen else 0,
                "last": stamp(seen.last) if seen else None,
                "mail": mail_json(logins[row.id])["state"],
            }
        )
    return {
        "accounts": rows, "page": page, "types": types,
        "mail_failed": count(db, select(Account.id).where(account_states()["email"])),
        "added": credits(int(db.scalar(added))), "used": credits(sum(used.values())),
        "held": credits(sum(int(v) for v in wallets.values())),
        "live": jobs.get("calling", 0), "waiting": jobs.get("queued", 0),
        "calls_on": call_settings.enabled,
    }  # fmt: skip


def valid_email(email: str) -> bool:
    name, _, domain = email.partition("@")
    return bool(name and "." in domain.strip(".") and " " not in email and email.count("@") == 1)


class NewAccount(BaseModel):
    type: Literal[tuple(TYPES)]
    name: str = Field(max_length=120)
    contact_name: str = Field("", max_length=80)
    phone: str = Field("", max_length=20)
    email: str = Field(max_length=200)


@admin.post("/accounts")
def create_account(db: DB, user: AdminUser, form: NewAccount):
    email = form.email.strip().lower()
    if not form.name.strip():
        raise HTTPException(400, "Enter the account's name.")
    if not valid_email(email):
        raise HTTPException(400, "Enter a full email address, like office@school.in.")
    if db.scalar(select(User.id).where(User.email == email)):
        raise HTTPException(400, "That email already has a login.")
    row = Account(
        name=form.name.strip(),
        kind=form.type,
        contact_name=form.contact_name.strip(),
        phone=form.phone.strip(),
    )
    db.add(row)
    db.flush()
    password = security.temporary_password()
    login = User(email=email, password_hash=security.hash_password(password), must_change_password=True,
                 account_id=row.id)  # fmt: skip
    db.add(login)
    db.commit()
    if not mailer.ready():
        return {"id": row.id, "email": email, "password": password}
    email_link(db, login, new=True)
    return {"id": row.id, "email": email, "password": ""}


def email_link(db: Session, login: User, new: bool):
    """Emails a link to choose a password, in the background. Its result goes to login.mail_state."""
    token = security.password_link(db, login, hours=72 if new else 1)
    login.mail_state = "sending"
    login.mail_at = datetime.now(timezone.utc).replace(tzinfo=None)  # exact, as it tells two emails apart
    db.commit()
    mail_queue.submit(deliver, login.id, login.mail_at, login.email, token, new)


def deliver(user_id: int, started: datetime, email: str, token: str, new: bool):
    try:
        sent = mailer.send(mailer.password_email(email, token, new))
    except Exception:
        log.exception("Login email for user %s failed", user_id)
        sent = False
    with Session(engine) as db:
        same = (User.id == user_id, User.mail_at == started)  # not when a newer email was started since
        db.execute(update(User).where(*same).values(mail_state="sent" if sent else "failed"))
        db.commit()


def mail_failed():
    """The server may have stopped in the middle of sending."""
    stuck = and_(User.mail_state == "sending", User.mail_at < now() - MAIL_WAIT)
    return or_(User.mail_state == "failed", stuck)


def mail_json(login: User) -> dict:
    stuck = login.mail_state == "sending" and login.mail_at < now() - MAIL_WAIT
    return {"state": "failed" if stuck else login.mail_state, "at": stamp(login.mail_at)}


def find_account(db: Session, account_id: int, lock: bool = False) -> Account:
    row = db.get(Account, account_id, with_for_update=lock or None)
    if not row:
        raise HTTPException(404, "Not found.")
    return row


@admin.get("/accounts/{account_id}")
def get_account(db: DB, user: AdminUser, account_id: int, p: PageNumber = 1):
    row = find_account(db, account_id)
    login = db.scalar(select(User).where(User.account_id == row.id))
    jobs = select(Job).where(Job.account_id == row.id).options(selectinload(Job.contact))
    numbers = numbers_of(db, row.id)
    free = select(PhoneNumber).where(PhoneNumber.account_id.is_(None)).order_by(PhoneNumber.id)
    return account_json(row, numbers) | {
        "kind": kind_words(account_kind(db, row)),
        "free": [number_json(number) for number in db.scalars(free)],
        "agents": [agent_json(key) for key in AGENTS],
        "email": login.email, "mail": mail_json(login),
        "balance": credits(balance(db, row.id)),
        "counts": status_counts(db, row.id),
        "contacts": count(db, select(Contact.id).where(Contact.account_id == row.id)),
        "fresh": count(db, fresh_contacts(row.id)),
        "calling": calling_json(db, row) | {"server_on": call_settings.enabled},
        "used": credits(used_this_month(db).get(row.id, 0)),
        "rates": {
            "phone": credits(row.phone_rate) if row.phone_rate else None,
            "browser": credits(row.browser_rate) if row.browser_rate else None,
            "standard_phone": credits(PHONE_RATE), "standard_browser": credits(BROWSER_RATE),
        },
        "hours": {"own": row.call_from is not None, "usual": [m / 60 for m in call_settings.usual_hours(row.id)]},
        "talk": {"own": row.talk_agents is not None, "agents": talks_to(db, row)},
        "entries": entries(db, row.id, p, admin=True),
        "jobs": [
            {"id": j.id, "name": j.contact.name if j.contact else "", "phone": j.phone,
             "status": j.status, "detail": j.detail, "at": stamp(j.started_at or j.created_at),
             "seconds": j.duration_seconds, "talking_since": stamp(j.answered_at),
             "ended": calling.ENDED.get(j.ended_by, "")}
            for j in db.scalars(jobs.order_by(Job.id.desc()).limit(10))
        ],
    }  # fmt: skip


@admin.get("/accounts/{account_id}/leads")
def account_leads(
    db: DB, user: AdminUser, account_id: int, status: Search = "", q: Search = "", days: Days = 0, p: PageNumber = 1
):
    """An account's leads, as it sees them. An admin can look but not change them."""
    row = find_account(db, account_id)
    return lead_page(db, row.id, status, q, days, p) | {
        "account": row.name, "kind": kind_words(account_kind(db, row)),
    }  # fmt: skip


@admin.get("/accounts/{account_id}/leads/{lead_id}")
def account_lead(db: DB, user: AdminUser, account_id: int, lead_id: int):
    lead = db.get(Lead, lead_id)
    if not lead or lead.account_id != account_id:
        raise HTTPException(404, "Not found.")
    return lead_json(lead, db)


class WalletChange(BaseModel):
    form_id: str = Field(min_length=8, max_length=60)  # the same form sent twice counts once
    action: Literal["add", "remove"]
    credits: int = Field(ge=1, le=1_000_000)
    note: str = Field("", max_length=130)


@admin.get("/recharge")
def recharge(db: DB, user: AdminUser, q: Search = "", what: Search = "", p: PageNumber = 1):
    """Who can be recharged, and every change ever made to any wallet."""
    left = select(Entry.account_id, func.sum(Entry.units)).group_by(Entry.account_id)
    left = {account_id: int(units) for account_id, units in db.execute(left)}
    changes = select(WalletAudit).order_by(WalletAudit.id.desc())
    if what:
        changes = changes.where(WalletAudit.kind == what)
    if q := q.strip():
        fields = (WalletAudit.account_name, WalletAudit.note, WalletAudit.changed_by)
        changes = changes.where(or_(*(f.ilike(like(q), escape="\\") for f in fields)))
    rows, page = paged(db, changes, p, SHORT_PAGE)
    mail = recharge_mail(db, [a.entry_id for a in rows if a.kind == "topup" and a.action == "INSERT"])
    return {
        "accounts": [
            {"id": a.id, "name": a.name, "balance": credits(left.get(a.id, 0))}
            for a in db.scalars(select(Account).order_by(Account.name))
        ],
        "rows": [
            {"id": a.id, "at": stamp(a.at), "action": a.action, "account": a.account_name, "kind": a.kind,
             "credits": credits(a.change), "after": credits(a.balance_after), "note": a.note,
             "by": a.changed_by, "source": a.source, "entry": a.entry_id,
             "mail": mail.get(a.entry_id, "") if a.action == "INSERT" else ""}
            for a in rows
        ],
        "page": page,
    }  # fmt: skip


def funds_json(fresh: bool) -> list[dict]:
    return [service | {"at": stamp(service["at"])} for service in money.look(call_settings, fresh)]


@admin.get("/talk")
def who_admin_talks_to(user: AdminUser):
    return {"agents": [agent_json(agent) for agent in AGENTS], "minutes": ADMIN_TALK_SECONDS // 60}


@admin.post("/talk")
def start_admin_talk(db: DB, user: AdminUser, form: TalkForm):
    """A test of any agent. It charges no account and saves no lead."""
    if form.agent not in AGENTS:
        raise HTTPException(400, "Choose an agent.")
    if not TALK_URL.startswith("ws"):
        raise HTTPException(503, "Browser calls aren't set up on the server yet.")
    return new_talk(db, user, form.agent, and_(Talk.account_id.is_(None), Talk.created_by == user.email))


@admin.get("/odd-lines")
def odd_lines(db: DB, user: AdminUser, agent: Search = "", fixed: bool = False, q: Search = "", p: PageNumber = 1):
    """What the agents said that sounded unnatural. Never what the caller said."""
    query = select(OddLine).outerjoin(OddLine.lead).outerjoin(Account, Account.id == Lead.account_id)
    if agent in AGENTS:
        query = query.where(OddLine.agent == agent)
    if q := q.strip():
        query = query.where(or_(*(f.ilike(like(q), escape="\\") for f in (OddLine.said, OddLine.better, Account.name))))
    counts = {state: count(db, query.where(OddLine.fixed == state)) for state in (False, True)}
    query = query.where(OddLine.fixed == fixed).options(selectinload(OddLine.lead))
    rows, page = paged(db, query.order_by(OddLine.at.desc(), OddLine.id), p)
    owners = {row.lead.account_id for row in rows if row.lead}
    names = dict(db.execute(select(Account.id, Account.name).where(Account.id.in_(owners))).all())
    return {
        "rows": [
            {"id": row.id, "said": row.said, "better": row.better, "fixed": row.fixed, "at": stamp(row.at),
             "agent": AGENTS[row.agent].label if row.agent in AGENTS else "",
             "account": names[row.lead.account_id] if row.lead else "",
             "account_id": row.lead.account_id if row.lead else None}
            for row in rows
        ],
        "page": page, "open": counts[False], "fixed": counts[True],
        "agents": [{"key": key, "label": each.label} for key, each in AGENTS.items()],
    }  # fmt: skip


class OddLineChange(BaseModel):
    fixed: bool


@admin.patch("/odd-lines/{line_id}")
def change_odd_line(db: DB, user: AdminUser, line_id: int, form: OddLineChange):
    row = db.get(OddLine, line_id)
    if not row:
        raise HTTPException(404, "This line is no longer here.")
    row.fixed = form.fixed
    db.commit()
    return {"ok": True}


@admin.get("/funds")
def see_funds(user: AdminUser):
    """Whether Plivo still has money. Asks it only when the last answer is old."""
    return funds_json(fresh=False)


@admin.post("/funds")
def check_funds(user: AdminUser):
    return funds_json(fresh=True)


@admin.post("/accounts/{account_id}/wallet")
def change_wallet(db: DB, user: AdminUser, account_id: int, form: WalletChange):
    row = find_account(db, account_id, lock=True)  # one wallet change at a time
    note, units = form.note.strip(), CREDIT * form.credits
    request_id = f"form:{form.form_id}"
    if known := db.scalar(select(Entry.id).where(Entry.request_id == request_id)):
        return {"balance": credits(balance(db, row.id)), "mail": recharge_mail(db, [known]).get(known, "")}
    if form.action == "remove":
        if not note:
            raise HTTPException(400, "Say why you're removing credits. The account will see it.")
        if units > balance(db, row.id):
            raise HTTPException(400, "That's more than the wallet holds.")
        units = -units
    entry = Entry(
        account_id=row.id, kind="adjustment" if units < 0 else "topup", units=units,
        note=note, created_by=user.email, request_id=request_id,
    )  # fmt: skip
    db.add(entry)
    db.flush()
    left = balance(db, row.id)
    db.commit()  # the change is saved whatever happens to the email
    mail = email_recharge(db, entry, row, left) if units > 0 else ""
    return {"balance": credits(left), "mail": mail}


def email_recharge(db: Session, entry: Entry, row: Account, left: int) -> str:
    """Tells the account about a saved recharge, in the background."""
    login = db.scalar(select(User).where(User.account_id == row.id))
    if not login or not mailer.ready():
        return "off"
    started = datetime.now(timezone.utc).replace(tzinfo=None)  # exact, to tell two emails apart
    db.merge(RechargeEmail(entry_id=entry.id, state="sending", at=started))
    day = entry.created_at.replace(tzinfo=timezone.utc).astimezone(IST).strftime("%-d %b %Y")
    words = (login.email, row.name, credits(entry.units), credits(left), day, entry.note)
    db.commit()
    mail_queue.submit(deliver_recharge, entry.id, started, words)
    return "sending"


def deliver_recharge(entry_id: int, started: datetime, words: tuple):
    try:
        sent = mailer.send(mailer.recharge_email(*words))
    except Exception:
        log.exception("Recharge email for wallet entry %s failed", entry_id)
        sent = False
    with Session(engine) as db:
        same = (RechargeEmail.entry_id == entry_id, RechargeEmail.at == started)
        db.execute(update(RechargeEmail).where(*same).values(state="sent" if sent else "failed"))
        db.commit()


def recharge_mail(db: Session, entry_ids: list[int]) -> dict[int, str]:
    rows = db.scalars(select(RechargeEmail).where(RechargeEmail.entry_id.in_(entry_ids)))
    old = now() - MAIL_WAIT  # the server may have stopped in the middle of sending
    return {row.entry_id: "failed" if row.state == "sending" and row.at < old else row.state for row in rows}


@admin.post("/recharge/{entry_id}/email")
def send_recharge_email(db: DB, user: AdminUser, entry_id: int):
    """Again, after it failed. It gives the balance right after that recharge."""
    entry = db.get(Entry, entry_id)
    if not entry or entry.kind != "topup":
        raise HTTPException(404, "This recharge is no longer here.")
    if not mailer.ready():
        raise HTTPException(503, "Email isn't set up on the server.")
    if recharge_mail(db, [entry_id]).get(entry_id) != "failed":
        raise HTTPException(409, "This email was already sent, or is on its way.")
    made = select(WalletAudit.balance_after).where(WalletAudit.entry_id == entry_id, WalletAudit.action == "INSERT")
    left = db.scalar(made)
    return {
        "mail": email_recharge(
            db, entry, find_account(db, entry.account_id), balance(db, entry.account_id) if left is None else left
        )
    }


Rate = Annotated[float | None, Field(ge=0.1, le=100, allow_inf_nan=False)]


class CallHours(BaseModel):
    """In India's time. 10.5 is 10:30 am, and 24 is the end of the day."""

    start: float = Field(ge=0, le=23.5, multiple_of=0.5)
    end: float = Field(ge=0.5, le=24, multiple_of=0.5)


class AccountSettings(BaseModel):
    """Only what is sent is changed."""

    active: bool | None = None
    can_call: bool | None = None
    phone_rate: Rate = None  # credits a minute. Sent empty, it goes back to the standard rate.
    browser_rate: Rate = None
    call_hours: CallHours | None = None  # sent empty, it goes back to the usual hours
    # Sent as null, it goes back to the agents on its numbers. An empty list is none at all.
    talk_agents: list[Literal[tuple(AGENTS)]] | None = Field(None, max_length=50)


@admin.patch("/accounts/{account_id}")
def change_account(db: DB, user: AdminUser, account_id: int, form: AccountSettings):
    row = find_account(db, account_id, lock=True)
    if form.active is not None:
        row.active = form.active
    if form.can_call is not None:
        row.can_call = form.can_call
    for name in {"phone_rate", "browser_rate"} & form.model_fields_set:
        rate = getattr(form, name)
        setattr(row, name, None if rate is None else round(rate * CREDIT))
        log.info("Account %s: %s set to %s by %s", row.id, name, rate, user.email)
    if "call_hours" in form.model_fields_set:
        hours = form.call_hours
        if hours and hours.start >= hours.end:
            raise HTTPException(400, "The last call time must be later than the first.")
        row.call_from, row.call_until = (int(hours.start * 60), int(hours.end * 60)) if hours else (None, None)
        log.info("Account %s: calling hours set to %s by %s", row.id, hours, user.email)
    if "talk_agents" in form.model_fields_set:
        chosen = form.talk_agents
        row.talk_agents = None if chosen is None else [key for key in AGENTS if key in chosen]
        log.info("Account %s: browser agents set to %s by %s", row.id, row.talk_agents, user.email)
    if not (row.active and row.can_call):
        calling.cancel_queued(db, row.id)
    db.commit()
    return account_json(row, numbers_of(db, row.id))


class DeleteAccount(BaseModel):
    name: str = Field(max_length=120)  # typed by the admin, so the wrong account isn't deleted


@admin.delete("/accounts/{account_id}")
def delete_account(db: DB, user: AdminUser, account_id: int, form: DeleteAccount):
    row = find_account(db, account_id, lock=True)
    if form.name.strip().casefold() != row.name.casefold():
        raise HTTPException(400, "That isn't the account's name.")
    lock_numbers(db)
    if db.scalar(select(Job.id).where(Job.account_id == row.id, Job.status == "calling").limit(1)):
        raise HTTPException(409, "A call is going on. Delete the account when it ends.")
    close_account(db, row, user.email)
    db.commit()
    log.info("Account %s was deleted", account_id)
    return {}


# --- Phone numbers: an account can have many. Each has one account and one agent, or neither


class NumberLink(BaseModel):
    number: int
    agent: Literal[tuple(AGENTS)]


def lock_numbers(db: Session) -> dict[int, PhoneNumber]:
    """One change at a time, so a number can't go to two accounts."""
    query = select(PhoneNumber).order_by(PhoneNumber.id).with_for_update()
    return {number.id: number for number in db.scalars(query.execution_options(populate_existing=True))}


def link(db: Session, row: Account, number: PhoneNumber | None, agent: str):
    if not number:
        raise HTTPException(404, "Not found.")
    if number.account_id not in (None, row.id):
        raise HTTPException(409, "Another account has this number now. Choose a different one.")
    if number.account_id is None and not number.ready:
        raise HTTPException(400, "This number isn't set up in Plivo for our agents yet.")
    if number.agent != agent:  # they were lined up for the other agent's conversation
        calling.cancel_queued(db, row.id, number_id=number.id)
    number.account_id, number.agent = row.id, agent


def unlink(db: Session, row: Account, number: PhoneNumber | None):
    if not number or number.account_id != row.id:
        raise HTTPException(404, "Not found.")
    calling.cancel_queued(db, row.id, number_id=number.id)
    number.account_id, number.agent = None, ""


@admin.post("/accounts/{account_id}/numbers")
def add_number(db: DB, user: AdminUser, account_id: int, form: NumberLink):
    row, number = find_account(db, account_id, lock=True), lock_numbers(db).get(form.number)
    if number and number.account_id == row.id:
        raise HTTPException(409, "This account already has that number.")
    link(db, row, number, form.agent)
    db.commit()
    return get_account(db, user, account_id)


@admin.put("/accounts/{account_id}/numbers/{number_id}")
def change_number(db: DB, user: AdminUser, account_id: int, number_id: int, form: NumberLink):
    """Another agent on this number, or a free number in its place."""
    row, numbers = find_account(db, account_id, lock=True), lock_numbers(db)
    if number_id not in numbers or numbers[number_id].account_id != row.id:
        raise HTTPException(404, "Not found.")
    if form.number != number_id:
        if form.number in numbers and numbers[form.number].account_id == row.id:
            raise HTTPException(409, "This account already has that number.")
        unlink(db, row, numbers[number_id])
    link(db, row, numbers.get(form.number), form.agent)
    db.commit()
    return get_account(db, user, account_id)


@admin.delete("/accounts/{account_id}/numbers/{number_id}")
def remove_number(db: DB, user: AdminUser, account_id: int, number_id: int):
    """Back to the free numbers. It stays in Plivo."""
    row = find_account(db, account_id, lock=True)
    unlink(db, row, lock_numbers(db).get(number_id))
    db.commit()
    return get_account(db, user, account_id)


@admin.get("/links")
def links(db: DB, user: AdminUser):
    """Every number and agent, and who has them."""
    query = select(PhoneNumber, Account).outerjoin(Account, Account.id == PhoneNumber.account_id)
    rows = db.execute(query.order_by(PhoneNumber.id)).all()
    return {
        "numbers": [
            number_json(number) | {"account": {"id": row.id, "name": row.name} if row else None} for number, row in rows
        ],
        "agents": [
            agent_json(key) | {"accounts": sorted({row.name for number, row in rows if row and number.agent == key})}
            for key in AGENTS
        ],
        "can_refresh": bool(call_settings.auth_id and call_settings.auth_token),
    }


@admin.post("/numbers/refresh")
def refresh_numbers(db: DB, user: AdminUser):
    """Reads our numbers from Plivo. Changes nothing there."""
    if not (call_settings.auth_id and call_settings.auth_token):
        raise HTTPException(503, "The server has no Plivo login.")
    try:
        found = calling.Plivo(call_settings).numbers()
    except (OSError, ValueError, KeyError):
        raise HTTPException(502, "Couldn't reach Plivo. Try again.")
    first = call_settings.number.lstrip("+")
    agent_app = next((n.get("application") for n in found if n["number"] == first), None)
    for n in found:
        ready = bool(agent_app) and n.get("application") == agent_app
        new = insert(PhoneNumber).values(phone=f"+{n['number']}", ready=ready)
        db.execute(new.on_conflict_do_update(index_elements=["phone"], set_={"ready": ready}))
    db.commit()
    return links(db, user)


@admin.post("/accounts/{account_id}/password")
def reset_password(db: DB, user: AdminUser, account_id: int):
    row = find_account(db, account_id)
    login = db.scalar(select(User).where(User.account_id == row.id))
    password = security.temporary_password()
    login.password_hash, login.must_change_password = security.hash_password(password), True
    login.mail_state = ""  # they get this password instead of an email
    security.end_all_sessions(db, login)
    security.clear_failures(db, login.email)
    db.commit()
    return {"id": row.id, "email": login.email, "password": password}


@admin.post("/accounts/{account_id}/password-link")
def send_password_link(db: DB, user: AdminUser, account_id: int):
    row = find_account(db, account_id)
    login = db.scalar(select(User).where(User.account_id == row.id))
    if not mailer.ready():
        raise HTTPException(503, "Emails aren't set up on the server yet.")
    email_link(db, login, new=login.must_change_password)
    return {"email": login.email}


class AdminCalls(BaseModel):
    number: int = 0


@admin.post("/accounts/{account_id}/calls")
def admin_start_calls(db: DB, user: AdminUser, account_id: int, form: AdminCalls):
    return queue_calls(db, find_account(db, account_id), None, user.email, form.number)


app.include_router(admin)

# --- For the voice agent -----------------------------------------------------------------


def agent_only(request: Request):
    sent = token_of(request)
    if not AGENT_TOKEN or not hmac.compare_digest(sent.encode(), AGENT_TOKEN.encode()):
        raise HTTPException(401, "Wrong or missing AGENT_TOKEN")


def match_call(
    db: Session, call_id: str, phone: str, ours: str = "", account_id: int | None = None
) -> tuple[int | None, str, Contact | None, Job | None]:
    """Which account a call belongs to, which agent talks, and to whom."""
    if job := db.scalar(select(Job).where(Job.call_id == call_id)):
        number = db.get(PhoneNumber, job.number_id) if job.number_id else None
        agent = number.agent if number else ""
        return job.account_id, agent, job.contact, job
    if talk := db.get(Talk, call_id):
        return talk.account_id, talk.agent, None, None
    # An incoming call: the number they rang decides
    numbers = list(db.scalars(select(PhoneNumber)))
    rung = [n for n in numbers if n.phone.lstrip("+") == ours.lstrip("+")]
    if not rung and len(numbers) == 1:  # we weren't told which, but there is only one
        rung = numbers
    agent = rung[0].agent if rung else ""
    row = db.get(Account, account_id or (rung[0].account_id if rung else None) or 0)
    if not row:
        return None, "", None, None
    known = select(Contact).where(Contact.account_id == row.id, Contact.phone == phone)
    return row.id, agent, db.scalar(known), None


@app.get("/api/agent/caller", dependencies=[Depends(agent_only)])
def caller(db: DB, call_id: Search, phone: Search = "", ours: Search = ""):
    """Which agent talks, and what we know about the person. No agent: the number isn't linked,
    or its account is disabled, so don't answer."""
    account_id, agent, contact, job = match_call(db, call_id, excel.clean_phone(phone), ours)
    if account_id and not db.get(Account, account_id).active:
        agent = ""
    if job and job.status == "calling" and not job.answered_at:  # the agent asks this when they pick up
        job.answered_at = now()
        db.commit()
    details = contact.details if contact else {}
    earlier = ""
    if contact and job:  # we are ringing them again, so the agent should know what was said
        last = select(Lead.summary).where(Lead.contact_id == contact.id, Lead.summary != "")
        earlier = db.scalar(last.order_by(Lead.ended_at.desc()).limit(1)) or ""
    return {
        "agent": agent, "account": account_id, "phone": contact.phone if contact else "",
        "parent_name": contact.name if contact else "", "child_name": details.get("child_name", ""),
        "grade": details.get("grade", ""), "relation": details.get("relation", ""),
        "school_name": details.get("school_name", ""), "admissions": details.get("admissions", ""),
        "company": details.get("company", ""), "requirement": details.get("requirement", ""),
        "city": details.get("city", ""), "earlier": earlier, "outgoing": bool(job),
    }  # fmt: skip


class TalkToken(BaseModel):
    token: str = Field(max_length=100)


@app.post("/api/agent/talk", dependencies=[Depends(agent_only)])
def claim_talk(db: DB, form: TalkToken):
    """The voice agent swaps a browser's pass for the call it may make. Works once, for a minute."""
    query = select(Talk).where(Talk.token_hash == security.digest(form.token)).with_for_update()
    talk = db.scalar(query)
    if not talk or talk.started or talk.created_at < now() - timedelta(minutes=1):
        raise HTTPException(404, "This call has expired. Start it again.")
    talk.started = True
    if talk.account_id is None:
        db.commit()
        return {"call_id": talk.call_id, "agent": talk.agent, "account": None, "seconds": ADMIN_TALK_SECONDS}
    row = db.get(Account, talk.account_id)
    left = balance(db, row.id)
    minutes = max(1, left // rates(row)[1]) if left > 0 else 0  # whole minutes, as they are charged
    seconds = min(MAX_TALK_SECONDS, minutes * 60)
    db.commit()
    if not row.active or seconds <= 0:
        raise HTTPException(404, "This account can't make calls right now.")
    return {"call_id": talk.call_id, "agent": talk.agent, "account": row.id, "seconds": seconds}


@app.post("/api/agent/tick", dependencies=[Depends(agent_only)])
def run_calls(db: DB):
    """For a cloud scheduler. On your own computer the built-in worker does this."""
    if call_settings.enabled:
        calling.tick(db, calling.Plivo(call_settings), call_settings)
    return {}


class Line(BaseModel):
    speaker: Literal["agent", "caller"]
    text: str = Field(max_length=5000)


class FoundLine(BaseModel):
    said: str = Field(min_length=1, max_length=500)
    better: str = Field(min_length=1, max_length=500)


class FinishedCall(BaseModel):
    call_id: str = Field(min_length=1, max_length=100)
    ended_at: AwareDatetime
    caller: str = Field("", max_length=30)
    ours: str = Field("", max_length=30)  # which of our numbers they rang
    # Whose call it was and who talked when it began, in case the number changed since
    account: int | None = None
    agent: Literal[("", *AGENTS)] = ""
    duration_seconds: int = Field(0, ge=0, le=14_400)
    ended_by: str = ""
    pain_point: Literal[tuple(key for key in CONCERN if key)] | None = None
    school_name: str = Field("", max_length=300)
    admissions: int | None = None
    intent: str | None = None
    whatsapp_consent: bool = False
    whatsapp_number: str | None = Field(None, max_length=40)
    call_summary: str = Field("", max_length=3000)
    score: int = Field(0, ge=0, le=100)
    status: Literal["hot", "warm", "cold", "needs_review"]
    transcript: list[Line] = Field(max_length=500)
    odd_lines: list[FoundLine] = Field([], max_length=3)


def first_plan(agent: str, contact: Contact | None, call: FinishedCall) -> dict | None:
    """What the growth plan starts with. A person checks it before it is sent."""
    if not AGENTS[agent].makes_plan:
        return None
    details = contact.details if contact else {}
    school = details.get("school_name") or " ".join(call.school_name.split())[:90]
    written = "".join(c for c in details.get("admissions", "") if c.isdigit())
    admissions = int(written) if written else call.admissions or 0
    return {
        "school": school if growth_plan.can_write(school) else "",
        "admissions": admissions if 0 < admissions < 100_000 else 0, "fee": growth_plan.FEE,
    }  # fmt: skip


@app.post("/api/agent/calls", dependencies=[Depends(agent_only)])
def finished_call(db: DB, call: FinishedCall):
    """Safe to send again. The same call may also be charged at this moment by the round that reads Plivo's results."""
    for _ in range(3):
        try:
            return save_call(db, call)
        except IntegrityError:  # the other one was first, so the next try finds what it saved
            db.rollback()
    raise HTTPException(503, "Busy. Send this call again.")


def save_call(db: Session, call: FinishedCall) -> dict:
    talk = db.get(Talk, call.call_id, with_for_update=True)
    if talk and talk.account_id is None:  # an admin's test: only how the agent talked is kept
        new, talk.done = not talk.done, True
        if new:
            lines = [OddLine(agent=talk.agent, said=line.said, better=line.better) for line in call.odd_lines]
            db.add_all(lines)
        db.commit()
        return {"lead_id": None, "new": new}
    phone = excel.clean_phone(call.caller)
    account_id, agent, contact, job = match_call(db, call.call_id, phone, call.ours, call.account)
    agent = call.agent or agent or "school"  # its number may have been unlinked during the call
    if not account_id:
        raise HTTPException(409, "This phone number isn't linked to an account. Link it in the admin dashboard.")
    known = db.scalar(select(Lead.id).where(Lead.account_id == account_id, Lead.call_id == call.call_id))
    if known:
        return {"lead_id": known, "new": False}

    phone = phone or (job.phone if job else "")
    intent = call.intent if call.intent in INTENT else ""
    if intent == "do_not_contact" and phone:  # holds even if this number is uploaded later
        if not contact:
            contact = Contact(account_id=account_id, phone=phone)
            db.add(contact)
            db.flush()
        contact.do_not_contact = True
        calling.cancel_queued(db, account_id, contact.id)

    if intent == "hung_up" and not job:  # they rang us and hung up at once, which isn't charged
        seconds, units = call.duration_seconds, 0
    elif job:  # Plivo's own record decides the length, and may already be in
        seconds, units = job.duration_seconds, 0
        if seconds:
            units = charge_call(db, account_id, call.call_id, seconds, "")
    else:
        seconds = call.duration_seconds
        browser = call.call_id.startswith("web-")
        who = (contact and contact.name) or phone or "a browser"
        units = charge_call(db, account_id, call.call_id, seconds, "Browser call" if browser else f"Call from {who}")
    lead = Lead(
        account_id=account_id, contact_id=contact.id if contact else None, call_id=call.call_id,
        agent=agent,
        ended_at=call.ended_at.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0),
        phone=phone, duration_seconds=seconds, units=units, status=call.status,
        ended_by=calling.who_ended(job.ended_by if job else "", call.ended_by),
        agent_status=call.status, score=call.score, pain_point=call.pain_point or "",
        intent=intent, whatsapp_consent=call.whatsapp_consent,
        whatsapp_number=excel.clean_phone(call.whatsapp_number) or (phone if call.whatsapp_consent else ""),
        plan=first_plan(agent, contact, call),
        summary=call.call_summary, transcript=[line.model_dump() for line in call.transcript],
    )  # fmt: skip
    db.add(lead)
    db.add_all(
        OddLine(lead=lead, agent=agent, at=lead.ended_at, said=line.said, better=line.better) for line in call.odd_lines
    )
    if contact and not job:
        contact.call_state, contact.last_called_at = "talked", lead.ended_at
    db.commit()
    return {"lead_id": lead.id, "new": True}
