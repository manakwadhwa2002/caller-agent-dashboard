"""Outgoing calls: dashboard queue -> Plivo -> the voice agent (which uses Sarvam).

Plivo rings the parent and, when they answer, asks AGENT_URL what to do. That is the voice
agent. This file only decides who is called and when, and reads the result from Plivo.

Nothing is dialled unless CALLS_ENABLED=1 in .env.
"""

import base64
import json
import logging
import os
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .db import NO_CALLS, ONE_AT_A_TIME, Account, Contact, Job, Lead, Lease, PhoneNumber, balance, charge_call, now

log = logging.getLogger("calling")
IST = timezone(timedelta(hours=5, minutes=30))
GIVE_UP = timedelta(minutes=15)


class NotPlaced(Exception):
    """Plivo clearly refused, so no call was made."""


@dataclass
class Settings:
    enabled: bool = False
    auth_id: str = field(default="", repr=False)
    auth_token: str = field(default="", repr=False)
    number: str = ""  # the first phone number; the rest come from Plivo
    agent_url: str = ""
    start_hour: int = 10
    end_hour: int = 19
    max_live: int = 1
    max_seconds: int = 330
    any_time: frozenset[int] = frozenset()  # demo accounts that may call at any hour

    @classmethod
    def from_env(cls):
        settings = cls(
            enabled=os.getenv("CALLS_ENABLED", "0") == "1",
            auth_id=os.getenv("PLIVO_AUTH_ID", ""),
            auth_token=os.getenv("PLIVO_AUTH_TOKEN", ""),
            number=os.getenv("PLIVO_NUMBER", ""),
            agent_url=os.getenv("AGENT_URL", ""),
            start_hour=int(os.getenv("CALL_START_HOUR", "10")),
            end_hour=int(os.getenv("CALL_END_HOUR", "19")),
            max_live=int(os.getenv("MAX_LIVE_CALLS", "1")),
            any_time=frozenset(int(i) for i in os.getenv("ANY_TIME_ACCOUNTS", "").split(",") if i.strip()),
        )
        needed = ["PLIVO_AUTH_ID", "PLIVO_AUTH_TOKEN", "PLIVO_NUMBER", "AGENT_URL"]
        missing = [name for name in needed if not os.getenv(name)]
        if settings.enabled and missing:
            raise SystemExit(f"CALLS_ENABLED=1 also needs {', '.join(missing)} in .env")
        return settings

    def usual_hours(self, account_id: int) -> tuple[int, int]:
        """In minutes after midnight, in India."""
        return (0, 24 * 60) if account_id in self.any_time else (self.start_hour * 60, self.end_hour * 60)

    def hours(self, account: Account) -> tuple[int, int]:
        """What an admin chose for this account, or the usual hours."""
        if account.call_from is None or account.call_until is None:
            return self.usual_hours(account.id)
        return account.call_from, account.call_until

    def open_now(self, account: Account) -> bool:
        start, end = self.hours(account)
        clock = datetime.now(IST)
        return start <= clock.hour * 60 + clock.minute < end


class Plivo:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.account = f"https://api.plivo.com/v1/Account/{settings.auth_id}"
        self.base = f"{self.account}/Call/"

    def _send(self, url: str, body: dict | None = None) -> dict:
        login = f"{self.settings.auth_id}:{self.settings.auth_token}".encode()
        request = urllib.request.Request(
            url,
            data=json.dumps(body).encode() if body else None,
            headers={
                "Authorization": f"Basic {base64.b64encode(login).decode()}",
                "Content-Type": "application/json",
            },
        )
        with urllib.request.urlopen(request, timeout=20) as response:
            return json.loads(response.read())

    def numbers(self) -> list[dict]:
        """Our phone numbers that can make calls."""
        return [n for n in self._send(f"{self.account}/Number/?limit=20")["objects"] if n.get("voice_enabled")]

    def call(self, phone: str, ours: str) -> str:
        """Ring a parent from one of our numbers. Returns Plivo's call id."""
        body = {
            "from": ours.lstrip("+"),
            "to": phone.lstrip("+"),
            "answer_url": self.settings.agent_url,
            "answer_method": "POST",
            "ring_timeout": 40,
            "time_limit": self.settings.max_seconds,
        }
        try:
            reply = self._send(self.base, body)
        except urllib.error.HTTPError as error:
            if error.code < 500:
                raise NotPlaced(f"Plivo refused the call ({error.code})") from error
            raise
        call_id = reply["request_uuid"]
        return call_id[0] if isinstance(call_id, list) else call_id

    def result(self, call_id: str) -> dict | None:
        """The finished call's record, or None while it is still going on."""
        try:
            return self._send(f"{self.base}{call_id}/")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                return None
            raise


OPEN = ("queued", "calling")

# Who hung up
ENDED = {
    "person": "They hung up",
    "agent": "The agent ended the call",
    "silence": "The agent ended the call, as nobody was speaking",
    "limit": "It reached the longest call length",
    "fault": "A problem on our side ended the call",
    "line": "The call got disconnected",
}
OURS = {"agent", "silence", "limit", "fault"}


def plivo_ended(record: dict) -> str:
    """What Plivo's record says: they hung up, we did, or the line went."""
    source = str(record.get("hangup_source") or "").lower()
    if not source:
        return ""
    return {"callee": "person", "caller": "person", "api request": "agent"}.get(source, "line")


def who_ended(plivo: str, agent: str) -> str:
    """Plivo knows best whether it was them or us, and the agent knows why it was us."""
    if plivo == "person" or agent not in ENDED:
        return plivo
    return agent if agent in OURS or not plivo else plivo


def callable_contacts(account_id: int):
    """Parents who agreed, didn't ask us to stop, and aren't already in line."""
    return select(Contact).where(
        Contact.account_id == account_id,
        Contact.agreed,
        ~Contact.do_not_contact,
        Contact.call_state.not_in(OPEN),
    )


def line_up(db: Session, number: PhoneNumber, contacts: list[Contact], who: str) -> int:
    """Calls these people from one of the account's numbers, with that number's agent."""
    for contact in contacts:
        db.add(
            Job(account_id=number.account_id, contact_id=contact.id, number_id=number.id, phone=contact.phone,
                requested_by=who)
        )  # fmt: skip
        contact.call_state = "queued"
    return len(contacts)


def cancel_queued(db: Session, account_id: int, contact_id: int | None = None, number_id: int | None = None) -> int:
    query = select(Job).where(Job.account_id == account_id, Job.status == "queued")
    if contact_id:
        query = query.where(Job.contact_id == contact_id)
    if number_id:
        query = query.where(Job.number_id == number_id)
    jobs = db.scalars(query).all()
    for job in jobs:
        _finish(db, job, "cancelled")
    return len(jobs)


def _finish(db: Session, job: Job, status: str, detail: str = ""):
    job.status, job.detail = status, detail[:200]
    if job.contact:
        if status == "cancelled":  # go back to what happened last time, if anything
            last = select(Job.status).where(
                Job.contact_id == job.contact_id, Job.id != job.id, Job.status != "cancelled"
            )
            job.contact.call_state = db.scalar(last.order_by(Job.id.desc()).limit(1)) or ""
        else:
            job.contact.call_state = status


def _check_results(db: Session, plivo):
    for job in db.scalars(select(Job).where(Job.status == "calling")).all():
        too_old = now() - job.started_at > GIVE_UP
        if not job.call_id:
            if too_old:  # the server stopped while dialling
                _finish(db, job, "failed", "We couldn't confirm this call. Check before retrying.")
                db.commit()
            continue
        try:
            record = plivo.result(job.call_id)
        except Exception as error:
            log.warning("Job %s: could not read the result: %s", job.id, type(error).__name__)
            continue
        if record is None:
            if too_old:
                _finish(db, job, "failed", "Plivo sent no result for this call.")
                db.commit()
            continue
        seconds = int(record.get("bill_duration") or 0)
        job.duration_seconds = seconds
        job.ended_by = plivo_ended(record) if seconds else ""
        if seconds > 0:
            who = (job.contact and job.contact.name) or job.phone
            units = charge_call(db, job.account_id, job.call_id, seconds, f"Call to {who}")
            lead = db.scalar(select(Lead).where(Lead.account_id == job.account_id, Lead.call_id == job.call_id))
            if lead:
                lead.duration_seconds, lead.units = seconds, units
                lead.ended_by = who_ended(job.ended_by, lead.ended_by)
            _finish(db, job, "talked")
        else:
            _finish(db, job, "no_answer", str(record.get("hangup_cause_name") or ""))
        db.commit()


def _next_job(db: Session, settings: Settings) -> tuple[Job, str] | None:
    """The oldest call that may be made now, and our number for it. Rules are checked again, as things change."""
    for job in db.scalars(select(Job).where(Job.status == "queued").order_by(Job.id)):
        account = db.get(Account, job.account_id)
        if not settings.open_now(account):
            continue
        contact = job.contact
        if not contact or contact.do_not_contact or not contact.agreed:
            _finish(db, job, "cancelled", "They can no longer be called.")
            continue
        ours = db.get(PhoneNumber, job.number_id) if job.number_id else None
        if not ours or ours.account_id != job.account_id:
            _finish(db, job, "cancelled", "The phone number for this call was removed.")
            continue
        left = balance(db, account.id)
        busy = select(Job.id).where(Job.account_id == account.id, Job.status == "calling").limit(1)
        if left < NO_CALLS or (left < ONE_AT_A_TIME and db.scalar(busy)):
            continue  # stays in line until there are more credits
        if account.active and account.can_call:
            return job, ours.phone
    return None


def _take_turn(db: Session) -> bool:
    """Only one server places calls at a time. The turn runs out by itself after a crash."""
    db.execute(insert(Lease).values(name="dialler", expires_at=now()).on_conflict_do_nothing())
    until = now() + timedelta(minutes=2)
    taken = db.execute(update(Lease).where(Lease.name == "dialler", Lease.expires_at <= now()).values(expires_at=until))
    db.commit()
    return taken.rowcount == 1


def tick(db: Session, plivo, settings: Settings):
    """One round: read finished calls, then place new ones if there is room."""
    if not _take_turn(db):
        return
    try:
        _round(db, plivo, settings)
    finally:
        db.rollback()
        db.execute(update(Lease).where(Lease.name == "dialler").values(expires_at=now()))
        db.commit()


def _round(db: Session, plivo, settings: Settings):
    _check_results(db, plivo)
    while settings.enabled:
        live = db.scalar(select(func.count()).select_from(Job).where(Job.status == "calling"))
        found = _next_job(db, settings) if live < settings.max_live else None
        if not found:
            break
        job, ours = found
        # Saved before dialling: after a crash a parent may be missed, never called twice.
        job.status, job.started_at = "calling", now()
        job.contact.call_state, job.contact.last_called_at = "calling", job.started_at
        db.commit()
        try:
            job.call_id = plivo.call(job.phone, ours)
        except NotPlaced as error:
            _finish(db, job, "failed", str(error))
            db.commit()
            log.error("Job %s: %s", job.id, error)
            break  # likely a setup problem, so don't burn through the whole list
        except Exception as error:
            log.error("Job %s: no clear answer from Plivo: %s", job.id, type(error).__name__)
            break  # may be ringing; _check_results closes it later
        db.commit()
    db.commit()


class Worker:
    """Runs tick() every few seconds. On Cloud Functions, a scheduler calls /api/agent/tick."""

    def __init__(self, engine, settings: Settings):
        self.engine, self.settings = engine, settings
        self.stopping = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping.set()
        self.thread.join(timeout=25)

    def _run(self):
        plivo = Plivo(self.settings)
        while not self.stopping.wait(4):
            try:
                with Session(self.engine) as db:
                    tick(db, plivo, self.settings)
            except Exception:
                log.exception("Calling round failed")
