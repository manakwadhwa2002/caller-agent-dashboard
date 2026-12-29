"""API for the call agent dashboard. The website in ../frontend is its only client,
apart from /api/agent, which the voice agent uses.

Run: uvicorn app.main:app --port 8100
"""

import hmac
import os
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from pydantic import AwareDatetime, BaseModel, Field
from sqlalchemy import case, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from . import calling, excel, scoring, security
from .db import (
    Account,
    Contact,
    Entry,
    Job,
    Lead,
    Plan,
    Upload,
    User,
    balance,
    charge_call,
    make_engine,
    now,
)
from .kinds import KINDS, kind_json

AGENT_TOKEN = os.getenv("AGENT_TOKEN", "")
# Websites allowed to use this API, separated by commas.
SITES = [s.strip().rstrip("/") for s in os.getenv("SITES", "http://localhost:5180").split(",") if s.strip()]
IST = timezone(timedelta(hours=5, minutes=30))
PAGE = 50
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

engine = make_engine()
call_settings = calling.Settings.from_env()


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
    "": "Not clear",
}
CONCERN = {
    "stress": "Exam stress",
    "digital": "Phone and screens",
    "revision": "Preparation",
    "other": "Something else",
    "": "Not clear",
}
# Searchable, whatever the account type.
DETAILS = [Contact.details[key].astext for key in sorted({f.key for k in KINDS.values() for f in k.fields})]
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
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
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
    return units / 2


# --- Logging in --------------------------------------------------------------------------


@app.get("/healthz")
def health():
    return {"ok": True}


def user_json(user: User) -> dict:
    return {
        "email": user.email, "admin": user.is_admin, "must_change_password": user.must_change_password,
        "account": user.account.name if user.account else None,
        "kind": kind_json(user.account.kind) if user.account else None,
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
        raise HTTPException(403, "This account is paused. Contact us to restart it.")
    security.clear_failures(db, email)
    token = security.start_session(db, user)
    db.commit()
    return {"token": token, "user": user_json(user)}


@app.post("/api/logout")
def log_out(request: Request, db: DB):
    security.end_session(db, token_of(request))
    db.commit()
    return {}


@app.get("/api/me")
def me(user: SignedIn):
    return user_json(user)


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
    return {"token": token, "user": user_json(user)}


# --- Account ------------------------------------------------------------------------------

account = APIRouter(prefix="/api")


def channel(db: Session, lead: Lead) -> str:
    if lead.call_id.startswith("browser-"):
        return "Browser test"
    placed = db.scalar(select(Job.id).where(Job.call_id == lead.call_id))
    return "Outgoing call" if placed else "Incoming call"


def lead_json(lead: Lead, db: Session | None = None) -> dict:
    """With db, everything about the lead. Without, just what a list shows."""
    full = db is not None
    contact = lead.contact
    data = {
        "id": lead.id, "ended_at": stamp(lead.ended_at), "phone": lead.phone, "status": lead.status,
        "score": lead.score, "intent": lead.intent, "concern": lead.pain_point, "summary": lead.summary,
        "name": contact.name if contact else "", "details": contact.details if contact else {},
        "seconds": lead.duration_seconds, "followed_up": lead.followed_up,
    }  # fmt: skip
    if full:
        rules = (lead.intent, lead.pain_point, lead.whatsapp_consent)
        title, how = scoring.next_step(lead.intent, lead.whatsapp_consent, lead.whatsapp_number)
        data |= {
            "rationale": scoring.rationale(*rules),
            "next_step": {"title": title, "how": how},
            "channel": channel(db, lead),
            "contact_notes": contact.notes if contact else "",
            "whatsapp": lead.whatsapp_number if lead.whatsapp_consent else "",
            "do_not_contact": bool(contact and contact.do_not_contact),
            "agent_status": lead.agent_status, "credits": credits(lead.units), "note": lead.note,
            "transcript": lead.transcript,
        }  # fmt: skip
    return data


def count(db: Session, query) -> int:
    return db.scalar(select(func.count()).select_from(query.subquery()))


def status_counts(db: Session, account_id: int) -> dict:
    query = select(Lead.status, func.count()).where(Lead.account_id == account_id).group_by(Lead.status)
    return dict.fromkeys(STATUS, 0) | dict(db.execute(query).all())


def fresh_contacts(account_id: int):
    return calling.callable_contacts(account_id).where(Contact.call_state == "")


def calling_json(account_row: Account) -> dict:
    return {
        "on": call_settings.enabled and account_row.can_call and KINDS[account_row.kind].has_script,
        "open_now": call_settings.open_now(account_row.id),
        "start_hour": call_settings.start_hour, "end_hour": call_settings.end_hour,
    }  # fmt: skip


@account.get("/dashboard")
def dashboard(db: DB, user: AccountUser):
    leads = (
        select(Lead)
        .where(Lead.account_id == user.account_id)
        .options(selectinload(Lead.contact))
        .order_by(Lead.ended_at.desc(), Lead.id.desc())
    )
    return {
        "balance": credits(balance(db, user.account_id)),
        "counts": status_counts(db, user.account_id),
        "recent": [lead_json(lead) for lead in db.scalars(leads.limit(60))],
        "waiting": [
            lead_json(lead) for lead in db.scalars(leads.where(Lead.status == "hot", ~Lead.followed_up).limit(6))
        ],
        "contacts": count(db, select(Contact.id).where(Contact.account_id == user.account_id)),
        "to_call": count(db, fresh_contacts(user.account_id)),
    }


def like(text: str) -> str:
    for special in "\\%_":
        text = text.replace(special, "\\" + special)
    return f"%{text}%"


def lead_query(account_id: int, status: str, q: str, days: int):
    query = (
        select(Lead)
        .where(Lead.account_id == account_id)
        .outerjoin(Lead.contact)
        .options(selectinload(Lead.contact))
        .order_by(Lead.ended_at.desc(), Lead.id.desc())
    )
    if status in STATUS:
        query = query.where(Lead.status == status)
    if q := q.strip():
        fields = (Contact.name, *DETAILS, Lead.phone, Lead.summary)
        query = query.where(or_(*(f.ilike(like(q), escape="\\") for f in fields)))
    if days:
        query = query.where(Lead.ended_at >= now() - timedelta(days=days))
    return query


def paged(db: Session, query, number: int):
    rows = db.scalars(query.limit(PAGE + 1).offset((number - 1) * PAGE)).all()
    return rows[:PAGE], len(rows) > PAGE


Search = Annotated[str, Query(max_length=80)]
Days = Annotated[int, Query(ge=0, le=3650)]
PageNumber = Annotated[int, Query(ge=1, le=10_000)]


@account.get("/leads")
def list_leads(db: DB, user: AccountUser, status: Search = "", q: Search = "", days: Days = 0, p: PageNumber = 1):
    rows, more = paged(db, lead_query(user.account_id, status, q, days), p)
    return {"rows": [lead_json(lead) for lead in rows], "more": more}


@account.get("/leads/download")
def download_leads(db: DB, user: AccountUser, status: Search = "", q: Search = "", days: Days = 0):
    kind = KINDS[user.account.kind]
    rows = []
    for lead in db.scalars(lead_query(user.account_id, status, q, days).limit(20_000)):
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
                "\n".join(said), "\n".join(talk), lead.duration_seconds, lead.units / 2,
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
    rows, more = paged(db, query, p)
    states = select(Contact.call_state, func.count()).where(mine).group_by(Contact.call_state)
    uploads = select(Upload).where(Upload.account_id == user.account_id).order_by(Upload.id.desc())
    return {
        "rows": [contact_json(c) for c in rows], "more": more,
        "states": {state or "new": n for state, n in db.execute(states)},
        "fresh": count(db, fresh_contacts(user.account_id)),
        "balance": credits(balance(db, user.account_id)),
        "calling": calling_json(user.account),
        "uploads": [
            {"id": u.id, "at": stamp(u.created_at), "filename": u.filename, "added": u.added,
             "updated": u.updated, "skipped": u.skipped}
            for u in db.scalars(uploads.limit(5))
        ],
    }  # fmt: skip


@account.get("/contacts/template")
def contacts_template(user: AccountUser):
    return Response(excel.template(KINDS[user.account.kind]), media_type=XLSX)


@account.post("/contacts/upload")
def upload_contacts(db: DB, user: AccountUser, file: Annotated[UploadFile, File()]):
    try:
        good, skipped = excel.read_contacts(file.file.read(excel.MAX_BYTES + 1), KINDS[user.account.kind])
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


def contact_fields(user: User, form: ContactForm) -> dict:
    """The form's values, keeping only the fields this type of account has."""
    details = {}
    for field in KINDS[user.account.kind].fields:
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
    contact = Contact(account_id=user.account_id, phone=phone, **contact_fields(user, form))
    db.add(contact)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "You already have this number. Find it in the list to change it.")
    return contact_json(contact)


@account.patch("/contacts/{contact_id}")
def change_contact(db: DB, user: AccountUser, contact_id: int, form: ContactForm):
    contact = own(db, Contact, contact_id, user)
    for field, value in contact_fields(user, form).items():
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
        raise HTTPException(400, "This parent is in line for a call. Clear the line first.")
    db.delete(contact)
    db.commit()
    return {}


def queue_calls(db: Session, account_row: Account, ids: list[int] | None, who: str) -> dict:
    """ids=None means everyone who hasn't been called yet."""
    if not KINDS[account_row.kind].has_script:
        raise HTTPException(400, "The voice agent can't make this type of call yet.")
    if not (call_settings.enabled and account_row.can_call and account_row.active):
        raise HTTPException(400, "Calling is switched off for this account.")
    if balance(db, account_row.id) <= 0:
        raise HTTPException(400, "The wallet is empty. Add credits to start calling.")
    query = calling.callable_contacts(account_row.id).order_by(Contact.id).with_for_update()
    query = query.where(Contact.call_state == "" if ids is None else Contact.id.in_(ids))
    added = calling.line_up(db, account_row.id, list(db.scalars(query)), who)
    try:
        db.commit()
    except IntegrityError:
        raise HTTPException(409, "Someone else just lined up these calls. Refresh to see them.")
    return {"queued": added}


class StartCalls(BaseModel):
    contacts: list[int] = Field([], max_length=PAGE)
    everyone: bool = False


@account.post("/calls/start")
def start_calls(db: DB, user: AccountUser, form: StartCalls):
    return queue_calls(db, user.account, None if form.everyone else form.contacts, user.email)


@account.post("/calls/cancel")
def cancel_calls(db: DB, user: AccountUser):
    cancelled = calling.cancel_queued(db, user.account_id)
    db.commit()
    return {"cancelled": cancelled}


def entries(db: Session, account_id: int, number: int, admin: bool = False) -> dict:
    query = select(Entry).where(Entry.account_id == account_id).order_by(Entry.id.desc())
    rows, more = paged(db, query, number)
    return {
        "rows": [
            {"id": e.id, "at": stamp(e.created_at), "kind": e.kind, "credits": credits(e.units),
             "rupees": e.amount_rupees, "note": e.note, "reference": e.reference}
            | ({"by": e.created_by} if admin else {})
            for e in rows
        ],
        "more": more,
    }  # fmt: skip


def plan_json(plan: Plan) -> dict:
    return {
        "id": plan.id, "name": plan.name, "rupees": plan.price_rupees,
        "credits": credits(plan.units), "active": plan.active,
    }  # fmt: skip


def active_plans(db: Session) -> list[dict]:
    query = select(Plan).where(Plan.active).order_by(Plan.price_rupees)
    return [plan_json(plan) for plan in db.scalars(query)]


@account.get("/wallet")
def wallet(db: DB, user: AccountUser, p: PageNumber = 1):
    return entries(db, user.account_id, p) | {
        "balance": credits(balance(db, user.account_id)), "plans": active_plans(db),
    }  # fmt: skip


app.include_router(account)

# --- Admin -------------------------------------------------------------------------------

admin = APIRouter(prefix="/api/admin")


def account_json(row: Account) -> dict:
    return {
        "id": row.id, "name": row.name, "kind": kind_json(row.kind),
        "contact_name": row.contact_name, "phone": row.phone,
        "active": row.active, "can_call": row.can_call, "takes_incoming": row.takes_incoming,
        "since": stamp(row.created_at),
    }  # fmt: skip


@admin.get("/overview")
def overview(db: DB, user: AdminUser):
    per_account = select(Entry.account_id, func.sum(Entry.units)).group_by(Entry.account_id)
    wallets = dict(db.execute(per_account).all())
    calls = {
        row.account_id: row
        for row in db.execute(
            select(
                Lead.account_id,
                func.count().label("calls"),
                func.sum(case((Lead.status == "hot", 1), else_=0)).label("hot"),
                func.max(Lead.ended_at).label("last"),
            ).group_by(Lead.account_id)
        )
    }
    month = datetime.now(IST).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month = month.astimezone(timezone.utc).replace(tzinfo=None)
    received = select(func.coalesce(func.sum(Entry.amount_rupees), 0)).where(Entry.created_at >= month)
    used = select(func.coalesce(func.sum(-Entry.units), 0))
    used = used.where(Entry.kind == "call", Entry.created_at >= month)
    jobs = dict(
        db.execute(select(Job.status, func.count()).where(Job.status.in_(calling.OPEN)).group_by(Job.status)).all()
    )
    rows = []
    for row in db.scalars(select(Account).order_by(Account.name)):
        seen = calls.get(row.id)
        rows.append(
            account_json(row)
            | {
                "balance": credits(int(wallets.get(row.id) or 0)),
                "calls": seen.calls if seen else 0,
                "hot": int(seen.hot) if seen else 0,
                "last": stamp(seen.last) if seen else None,
            }
        )
    return {
        "accounts": rows, "received": int(db.scalar(received)), "used": credits(int(db.scalar(used))),
        "held": credits(sum(int(v) for v in wallets.values())),
        "live": jobs.get("calling", 0), "waiting": jobs.get("queued", 0),
        "calls_on": call_settings.enabled,
    }  # fmt: skip


def valid_email(email: str) -> bool:
    name, _, domain = email.partition("@")
    return bool(name and "." in domain.strip(".") and " " not in email and email.count("@") == 1)


class NewAccount(BaseModel):
    kind: Literal[tuple(KINDS)] = "school"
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
        kind=form.kind,
        contact_name=form.contact_name.strip(),
        phone=form.phone.strip(),
    )
    db.add(row)
    db.flush()
    password = security.temporary_password()
    db.add(User(email=email, password_hash=security.hash_password(password), must_change_password=True,
                account_id=row.id))  # fmt: skip
    db.commit()
    return {"id": row.id, "email": email, "password": password}


def find_account(db: Session, account_id: int, lock: bool = False) -> Account:
    row = db.get(Account, account_id, with_for_update=lock or None)
    if not row:
        raise HTTPException(404, "Not found.")
    return row


@admin.get("/accounts/{account_id}")
def get_account(db: DB, user: AdminUser, account_id: int, p: PageNumber = 1):
    row = find_account(db, account_id)
    jobs = select(Job).where(Job.account_id == row.id).options(selectinload(Job.contact))
    return account_json(row) | {
        "email": db.scalar(select(User.email).where(User.account_id == row.id)),
        "balance": credits(balance(db, row.id)),
        "counts": status_counts(db, row.id),
        "contacts": count(db, select(Contact.id).where(Contact.account_id == row.id)),
        "fresh": count(db, fresh_contacts(row.id)),
        "calling": calling_json(row) | {"server_on": call_settings.enabled},
        "plans": active_plans(db),
        "entries": entries(db, row.id, p, admin=True),
        "jobs": [
            {"id": j.id, "name": j.contact.name if j.contact else "", "phone": j.phone,
             "status": j.status, "detail": j.detail, "at": stamp(j.started_at or j.created_at),
             "seconds": j.duration_seconds}
            for j in db.scalars(jobs.order_by(Job.id.desc()).limit(10))
        ],
    }  # fmt: skip


class WalletChange(BaseModel):
    form_id: str = Field(min_length=8, max_length=60)  # the same form sent twice counts once
    action: Literal["plan", "add", "remove"]
    plan: int = 0
    credits: int = Field(0, ge=0, le=1_000_000)
    rupees: int = Field(0, ge=0, le=100_000_000)
    reference: str = Field("", max_length=80)
    note: str = Field("", max_length=130)


@admin.post("/accounts/{account_id}/wallet")
def change_wallet(db: DB, user: AdminUser, account_id: int, form: WalletChange):
    row = find_account(db, account_id, lock=True)  # one wallet change at a time
    note, units, rupees = form.note.strip(), 2 * form.credits, form.rupees
    if form.action == "plan":
        chosen = db.get(Plan, form.plan)
        if not (chosen and chosen.active):
            raise HTTPException(400, "Choose a plan.")
        units, rupees = chosen.units, chosen.price_rupees
        note = f"{chosen.name} plan" + (f": {note}" if note else "")
    elif not units:
        raise HTTPException(400, "Enter 1 credit or more.")
    request_id = f"form:{form.form_id}"
    if db.scalar(select(Entry.id).where(Entry.request_id == request_id)):
        return {"balance": credits(balance(db, row.id))}
    if form.action == "remove":
        if not note:
            raise HTTPException(400, "Say why you're removing credits. The account will see it.")
        if units > balance(db, row.id):
            raise HTTPException(400, "That's more than the wallet holds.")
        units, rupees = -units, 0
    db.add(
        Entry(
            account_id=row.id, kind="adjustment" if units < 0 else "topup", units=units,
            amount_rupees=rupees, note=note, reference=form.reference.strip(),
            created_by=user.email, request_id=request_id,
        )
    )  # fmt: skip
    db.commit()
    return {"balance": credits(balance(db, row.id))}


class AccountSettings(BaseModel):
    active: bool
    can_call: bool
    takes_incoming: bool


@admin.patch("/accounts/{account_id}")
def change_account(db: DB, user: AdminUser, account_id: int, form: AccountSettings):
    row = find_account(db, account_id)
    if (form.can_call or form.takes_incoming) and not KINDS[row.kind].has_script:
        raise HTTPException(400, "The voice agent has no script for this type of account yet.")
    if form.takes_incoming:  # one phone number, so only one account gets unknown callers
        db.execute(update(Account).values(takes_incoming=False))
    row.active, row.can_call, row.takes_incoming = form.active, form.can_call, form.takes_incoming
    if not (row.active and row.can_call):
        calling.cancel_queued(db, row.id)
    db.commit()
    return account_json(row)


@admin.post("/accounts/{account_id}/password")
def reset_password(db: DB, user: AdminUser, account_id: int):
    row = find_account(db, account_id)
    login = db.scalar(select(User).where(User.account_id == row.id))
    password = security.temporary_password()
    login.password_hash, login.must_change_password = security.hash_password(password), True
    security.end_all_sessions(db, login)
    security.clear_failures(db, login.email)
    db.commit()
    return {"id": row.id, "email": login.email, "password": password}


@admin.post("/accounts/{account_id}/calls")
def admin_start_calls(db: DB, user: AdminUser, account_id: int):
    return queue_calls(db, find_account(db, account_id), None, user.email)


@admin.get("/kinds")
def list_kinds(user: AdminUser):
    return [kind_json(key) for key in KINDS]


@admin.get("/plans")
def list_plans(db: DB, user: AdminUser):
    query = select(Plan).order_by(Plan.active.desc(), Plan.price_rupees)
    return [plan_json(plan) for plan in db.scalars(query)]


class NewPlan(BaseModel):
    name: str = Field(max_length=60)
    rupees: int = Field(ge=1, le=100_000_000)
    credits: int = Field(ge=1, le=1_000_000)


@admin.post("/plans")
def add_plan(db: DB, user: AdminUser, form: NewPlan):
    if not form.name.strip():
        raise HTTPException(400, "Enter a name for the plan.")
    db.add(Plan(name=form.name.strip(), price_rupees=form.rupees, units=2 * form.credits))
    db.commit()
    return list_plans(db, user)


@admin.post("/plans/{plan_id}/toggle")
def toggle_plan(db: DB, user: AdminUser, plan_id: int):
    plan = db.get(Plan, plan_id)
    if not plan:
        raise HTTPException(404, "Not found.")
    plan.active = not plan.active
    db.commit()
    return list_plans(db, user)


app.include_router(admin)

# --- For the voice agent -----------------------------------------------------------------


def agent_only(request: Request):
    sent = token_of(request)
    if not AGENT_TOKEN or not hmac.compare_digest(sent.encode(), AGENT_TOKEN.encode()):
        raise HTTPException(401, "Wrong or missing AGENT_TOKEN")


def match_call(db: Session, call_id: str, phone: str) -> tuple[int | None, Contact | None, Job | None]:
    """Which account a call belongs to, and which parent."""
    if job := db.scalar(select(Job).where(Job.call_id == call_id)):
        return job.account_id, job.contact, job
    linked = db.scalar(select(Account.id).where(Account.takes_incoming))
    if linked:  # our one phone number is linked to this account, so every incoming call is theirs
        known = select(Contact).where(Contact.account_id == linked, Contact.phone == phone)
        return linked, db.scalar(known), None
    if phone:  # not linked to anyone: the account that called them last: the account that called them last
        found = db.scalar(
            select(Contact)
            .where(Contact.phone == phone)
            .order_by(Contact.last_called_at.is_(None), Contact.last_called_at.desc(), Contact.id.desc())
            .limit(1)
        )
        if found:
            return found.account_id, found, None
    return None, None, None


@app.get("/api/agent/caller", dependencies=[Depends(agent_only)])
def caller(db: DB, call_id: Search, phone: Search = ""):
    _, contact, _ = match_call(db, call_id, excel.clean_phone(phone))
    if not contact:
        return {"phone": "", "parent_name": "", "child_name": ""}
    return {
        "phone": contact.phone, "parent_name": contact.name,
        "child_name": contact.details.get("child_name", ""),
    }  # fmt: skip


@app.post("/api/agent/tick", dependencies=[Depends(agent_only)])
def run_calls(db: DB):
    """For a cloud scheduler. On your own computer the built-in worker does this."""
    if call_settings.enabled:
        calling.tick(db, calling.Plivo(call_settings), call_settings)
    return {}


class Line(BaseModel):
    speaker: Literal["agent", "caller"]
    text: str = Field(max_length=5000)


class FinishedCall(BaseModel):
    call_id: str = Field(min_length=1, max_length=100)
    ended_at: AwareDatetime
    caller: str = Field("", max_length=30)
    duration_seconds: int = Field(0, ge=0, le=14_400)
    pain_point: Literal["stress", "digital", "revision", "other"] | None = None
    intent: str | None = None
    whatsapp_consent: bool = False
    whatsapp_number: str | None = Field(None, max_length=40)
    call_summary: str = Field("", max_length=3000)
    score: int = Field(0, ge=0, le=100)
    status: Literal["hot", "warm", "cold", "needs_review"]
    transcript: list[Line] = Field(max_length=500)


@app.post("/api/agent/calls", dependencies=[Depends(agent_only)])
def finished_call(db: DB, call: FinishedCall):
    phone = excel.clean_phone(call.caller)
    account_id, contact, job = match_call(db, call.call_id, phone)
    if not account_id:
        raise HTTPException(409, "No account takes incoming calls. Choose one in the admin dashboard.")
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

    if job:  # Plivo's own record decides the length, and may already be in
        seconds, units = job.duration_seconds, 0
        if seconds:
            units = charge_call(db, account_id, call.call_id, seconds, "")
    else:
        seconds = call.duration_seconds
        who = (contact and contact.name) or phone or "browser test"
        units = charge_call(db, account_id, call.call_id, seconds, f"Call from {who}")
    lead = Lead(
        account_id=account_id, contact_id=contact.id if contact else None, call_id=call.call_id,
        ended_at=call.ended_at.astimezone(timezone.utc).replace(tzinfo=None, microsecond=0),
        phone=phone, duration_seconds=seconds, units=units, status=call.status,
        agent_status=call.status, score=call.score, pain_point=call.pain_point or "",
        intent=intent, whatsapp_consent=call.whatsapp_consent,
        whatsapp_number=excel.clean_phone(call.whatsapp_number) or (phone if call.whatsapp_consent else ""),
        summary=call.call_summary, transcript=[line.model_dump() for line in call.transcript],
    )  # fmt: skip
    db.add(lead)
    if contact and not job:
        contact.call_state, contact.last_called_at = "talked", lead.ended_at
    try:
        db.commit()
    except IntegrityError:
        db.rollback()  # the agent sent the same call twice at once
        return {"lead_id": None, "new": False}
    return {"lead_id": lead.id, "new": True}
