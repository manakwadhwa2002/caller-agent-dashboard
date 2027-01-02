"""Follow-ups, WhatsApp, growth plans, password emails and browser calls. Nothing real is sent."""

import io
import re
from datetime import timedelta

import pytest
from conftest import Client
from pypdf import PdfReader
from reportlab.pdfgen.canvas import Canvas
from sqlalchemy import func, select, update

from app import calling, growth_plan, mailer, main, whatsapp
from app.db import Contact, Entry, Job, Lead, LoginFailure, Message, PasswordLink, PhoneNumber, Talk, User, now

FORM = "form-0001"


@pytest.fixture
def lead(db):
    def make(phone="+919800000001", account_id=1, contact=None, **more):
        count = db.scalar(select(func.count()).select_from(Lead))
        values = {
            "status": "hot", "agent_status": "hot", "intent": "details_requested",
            "whatsapp_consent": True, "whatsapp_number": phone,
        }  # fmt: skip
        row = Lead(account_id=account_id, call_id=f"c{count}", ended_at=now(), phone=phone,
                   contact_id=contact.id if contact else None, **values | more)  # fmt: skip
        db.add(row)
        db.commit()
        return row

    return make


@pytest.fixture
def calls_on(monkeypatch):
    monkeypatch.setattr(main, "call_settings", calling.Settings(enabled=True, start_hour=0, end_hour=24))


@pytest.fixture
def meta(monkeypatch):
    """A pretend WhatsApp. .errors gives the error for a phone number."""

    class Meta:
        def __init__(self):
            self.sent, self.errors, self.files = [], {}, []

        def send(self, kind, phone, words, pdf_id="", pdf_name=""):
            if error := self.errors.get(phone):
                raise error
            self.sent.append((kind, phone, words, pdf_name))
            return f"wamid.{len(self.sent)}"

        def upload(self, pdf, name):
            self.files.append(pdf)
            return "file-1"

    meta = Meta()
    monkeypatch.setattr(whatsapp, "send", meta.send)
    monkeypatch.setattr(whatsapp, "upload_pdf", meta.upload)
    monkeypatch.setattr(whatsapp, "ready", lambda kind: True)
    return meta


# --- Calling leads again


def test_call_leads_again(db, account, other, add, credit, lead, calls_on):
    credit()
    known = add()
    ids = [
        lead(contact=known).id, lead(contact=known).id,  # two calls with the same person
        lead("+919800000002").id,  # rang us, so we haven't got their agreement
        lead("+919800000003", intent="do_not_contact").id,
        lead("+919800000004", contact=add("+919800000004", do_not_contact=True)).id,
        lead("").id,
    ]  # fmt: skip
    assert other.post("/api/leads/call", json={"leads": ids, "agreed": True}).json() == {"queued": 0, "skipped": 0}
    assert account.post("/api/leads/call", json={"leads": ids}).json() == {"queued": 1, "skipped": 3}
    reply = account.post("/api/leads/call", json={"leads": ids, "agreed": True}).json()
    assert reply == {"queued": 1, "skipped": 3}  # the first is already in line
    assert set(db.scalars(select(Job.phone))) == {"+919800000001", "+919800000002"}
    made = db.scalar(select(Contact).where(Contact.phone == "+919800000002"))
    assert made.agreed and db.get(Lead, ids[2], populate_existing=True).contact_id == made.id


def test_refused_call_changes_nothing(db, account, lead, credit):
    credit()
    assert account.post("/api/leads/call", json={"leads": [lead().id], "agreed": True}).status_code == 400
    assert db.scalar(select(func.count()).select_from(Contact)) == 0


def test_agent_hears_about_the_earlier_call(db, account, agent, add, credit, lead, calls_on):
    credit()
    contact = add()
    lead(contact=contact, summary="Worried about maths.")
    account.post("/api/leads/call", json={"leads": [1]})
    job = db.scalar(select(Job))
    job.call_id = "again"
    db.commit()
    assert agent.get("/api/agent/caller", params={"call_id": "again"}).json()["earlier"] == "Worried about maths."


def test_mark_as_followed_up(account, other, lead):
    ids = [lead().id, lead().id]
    assert other.post("/api/leads/done", json={"leads": ids}).json() == {"changed": 0}
    assert account.post("/api/leads/done", json={"leads": ids}).json() == {"changed": 2}
    assert all(row["followed_up"] for row in account.get("/api/leads").json()["rows"])


# --- WhatsApp


def test_whatsapp_goes_once_to_people_who_agreed(db, account, other, add, lead, meta):
    ids = [
        lead(contact=add()).id, lead().id, lead("+919800000002").id,
        lead("+919800000003", whatsapp_consent=False).id,
        lead("+919800000004").id,
    ]  # fmt: skip
    add("+919800000004", do_not_contact=True)  # said so in another call
    body = {"leads": ids, "details": "Session\non Sunday", "form_id": FORM}
    assert other.post("/api/leads/whatsapp", json=body).json()["sent"] == 0
    reply = account.post("/api/leads/whatsapp", json=body).json()
    assert (reply["sent"], reply["skipped"]) == (2, 3)
    assert sorted(m[1] for m in meta.sent) == ["+919800000001", "+919800000002"]
    assert meta.sent[0][2][1:] == ["Account A", "Session on Sunday"]
    assert account.post("/api/leads/whatsapp", json=body).json()["sent"] == 0  # a double click
    assert len(meta.sent) == 2
    rows = {row["id"]: row["messaged"] for row in account.get("/api/leads").json()["rows"]}
    assert sum(rows.values()) == 2


def test_whatsapp_failures_are_told_apart(db, account, lead, meta):
    ids = [lead(f"+91980000000{n}").id for n in (1, 2, 3)]
    meta.errors = {
        "+919800000001": whatsapp.NotSent("Not on WhatsApp", everyone=False),
        "+919800000002": TimeoutError(),
    }
    reply = account.post("/api/leads/whatsapp", json={"leads": ids, "details": "Hi", "form_id": FORM}).json()
    assert (reply["sent"], reply["failed"], reply["unclear"]) == (1, 1, 1)
    meta.errors = dict.fromkeys(["+919800000001"], whatsapp.NotSent("Template not found", everyone=True))
    many = [ids[0]] * 1 + [lead("+919800000001").id]
    reply = account.post("/api/leads/whatsapp", json={"leads": many, "details": "Hi", "form_id": "form-0002"}).json()
    assert reply["problem"] == "Template not found"
    assert set(db.scalars(select(Message.status))) == {"sent", "failed", "unclear"}


def test_whatsapp_stays_off_until_set_up(account, lead):
    body = {"leads": [lead().id], "details": "Hi", "form_id": FORM}
    assert account.post("/api/leads/whatsapp", json=body).status_code == 400
    assert not account.get("/api/leads").json()["follow_up"]["whatsapp"]


def test_template_message_has_the_shape_meta_wants(monkeypatch):
    posted = []
    monkeypatch.setattr(whatsapp, "_post", lambda *args: posted.append(args) or {"messages": [{"id": "x"}], "id": "f"})
    whatsapp.send("plan", "+919800000001", ["A\n B", "C"], "f", "p.pdf")
    path, body, _ = posted[0]
    assert path == "messages" and b'"to": "919800000001"' in body and b'"text": "A B"' in body
    assert body.index(b'"header"') < body.index(b'"body"')
    whatsapp.upload_pdf(b"%PDF", 'x"\r\ny.pdf')
    path, body, kind = posted[1]
    edge = kind.split("boundary=")[1].encode()
    assert path == "media" and body.count(edge) == 4 and body.endswith(b"--\r\n") and b'filename="xy.pdf"' in body


# --- Growth plans


@pytest.fixture
def growth(db, monkeypatch, tmp_path):
    """Account A sells growth plans. A blank page stands in for the private design."""
    db.scalar(select(PhoneNumber)).agent = "growth"
    db.commit()
    blank = Canvas(str(tmp_path / "design.pdf"), pagesize=(810, 1146))
    blank.showPage()
    blank.save()
    monkeypatch.setattr(growth_plan, "PDF", tmp_path / "design.pdf")


def finished(**more):
    return {
        "call_id": "g1", "ended_at": "2026-12-29T10:00:00Z", "caller": "9800000001", "status": "hot",
        "intent": "details_requested", "pain_point": "admissions", "whatsapp_consent": True,
        "school_name": "Heard School", "admissions": 90, "duration_seconds": 45,
        "transcript": [{"speaker": "caller", "text": "yes"}],
    } | more  # fmt: skip


def test_plan_from_call_to_whatsapp(db, account, other, agent, growth, meta):
    assert agent.get("/api/agent/caller", params={"call_id": "g1"}).json()["agent"] == "growth"
    agent.post("/api/agent/calls", json=finished())
    saved = account.get("/api/leads/1").json()
    assert saved["plan"] == {"school": "Heard School", "admissions": 90, "fee": 50000}
    assert saved["next_step"]["title"] == "Send their growth plan"
    form = {"school": "Green  Valley School", "admissions": 1240, "fee": 150000}
    assert other.post("/api/leads/1/plan", json=form).status_code == 404
    assert account.post("/api/leads/1/plan", json=form | {"school": "स्कूल"}).status_code == 400
    assert account.post("/api/leads/1/plan", json=form | {"admissions": 0}).status_code == 422
    assert account.post("/api/leads/1/plan", json=form).json()["plan"]["school"] == "Green Valley School"
    reply = account.get("/api/leads/1/plan.pdf")
    text = PdfReader(io.BytesIO(reply.content)).pages[0].extract_text()
    assert "GREEN VALLEY SCHOOL" in text and "1,240" in text and "₹1,50,000" in text
    assert "Admission_Growth_Plan_Green_Valley_School.pdf" in reply.headers["content-disposition"]
    sent = account.post("/api/leads/1/plan/send", json={"form_id": FORM}).json()
    assert sent["messages"][0]["status"] == "sent"
    account.post("/api/leads/1/plan/send", json={"form_id": FORM})
    assert len(meta.sent) == 1 and meta.sent[0][2] == ["there", "Green Valley School"]


def test_plan_prefers_what_the_contact_list_says(account, agent, growth, add):
    add(details={"school_name": "Listed School", "admissions": "130 "})
    agent.post("/api/agent/calls", json=finished())
    assert account.get("/api/leads/1").json()["plan"] == {"school": "Listed School", "admissions": 130, "fee": 50000}


def test_unfinished_plan_is_not_sent(account, agent, growth, meta):
    agent.post("/api/agent/calls", json=finished(school_name="", admissions=None))
    assert account.get("/api/leads/1/plan.pdf").status_code == 400
    assert account.post("/api/leads/1/plan/send", json={"form_id": FORM}).status_code == 400


def test_plan_needs_whatsapp_consent_and_the_right_account_type(db, account, agent, growth, meta, lead):
    agent.post("/api/agent/calls", json=finished(whatsapp_consent=False))
    assert account.post("/api/leads/1/plan/send", json={"form_id": FORM}).status_code == 400
    db.scalar(select(Lead)).agent = "school"
    db.commit()
    assert account.get("/api/leads/1/plan.pdf").status_code == 404
    assert account.get("/api/leads/1").json()["plan"] is None
    assert meta.sent == []


def test_long_school_name_still_fits():
    long = "Shri Guru Harkrishan International Senior Secondary Public School, Example Nagar"
    lines = growth_plan._wrap(long, growth_plan.REGULAR, 14.6, 543)
    assert " ".join(lines) == long and len(lines) == 2


# --- Password emails


@pytest.fixture
def outbox(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "ready", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda message: sent.append(message) or True)
    return sent


def token_in(message) -> str:
    return re.search(r"#/reset\?token=(\S+)", message.get_body(("plain",)).get_content())[1]


def test_login_email_is_complete():
    for new in (True, False):
        message = mailer.password_email("a&b@x.test", "abc", new)
        plain, page = (message.get_body((kind,)).get_content() for kind in ("plain", "html"))
        assert "#/reset?token=abc" in plain and page.count("#/reset?token=abc") == 1
        assert "a&amp;b@x.test" in page and "<img" not in page and "{" not in page
        assert message["Message-ID"] and message["Date"]


def test_forgotten_password(db, account, outbox):
    nobody = Client(main.app)
    assert nobody.post("/api/password/forgot", json={"email": "who@x.test"}).json() == {}
    assert nobody.post("/api/password/forgot", json={"email": " A@x.test"}).json() == {}
    assert [m["To"] for m in outbox] == ["a@x.test"]
    token = token_in(outbox[0])
    assert db.scalar(select(PasswordLink.token_hash)) != token  # only its hash is kept
    url = "/api/password/reset"
    assert nobody.post(url, json={"token": token, "new": "short"}).status_code == 400
    assert nobody.post(url, json={"token": "wrong", "new": "a longer one"}).status_code == 400
    assert nobody.post(url, json={"token": token, "new": "a longer one"}).json() == {"admin": False}
    assert nobody.post(url, json={"token": token, "new": "another one!"}).status_code == 400  # works once
    assert account.get("/api/me").status_code == 401  # logged out everywhere
    nobody.login("a@x.test", "a longer one")


def test_reset_link_expires(db, outbox):
    client = Client(main.app)
    client.post("/api/password/forgot", json={"email": "a@x.test"})
    db.scalar(select(PasswordLink)).expires_at = now() - timedelta(seconds=1)
    db.commit()
    body = {"token": token_in(outbox[0]), "new": "a longer one"}
    assert client.post("/api/password/reset", json=body).status_code == 400


def test_reset_emails_are_limited(db, outbox):
    client = Client(main.app)
    codes = [client.post("/api/password/forgot", json={"email": "a@x.test"}).status_code for _ in range(4)]
    assert codes == [200, 200, 200, 429] and len(outbox) == 3
    client.login("a@x.test")  # asking for links doesn't lock the login
    assert db.scalar(select(func.count()).select_from(LoginFailure)) == 3


def test_new_account_gets_an_email(admin, outbox):
    made = admin.post("/api/admin/accounts", json={"type": "school", "name": "C", "email": "c@x.test"}).json()
    assert made["password"] == "" and outbox[0]["Subject"] == "Set up your Caller Agent login"
    client = Client(main.app)
    client.post("/api/password/reset", json={"token": token_in(outbox[0]), "new": "a longer one"})
    assert client.login("c@x.test", "a longer one").get("/api/dashboard").status_code == 200
    assert admin.post("/api/admin/accounts/1/password-link").json() == {"email": "a@x.test"}


def test_nobody_waits_for_the_login_email(db, admin, outbox, monkeypatch):
    waiting = []
    monkeypatch.setattr(main, "mail_queue", type("Later", (), {"submit": lambda self, *work: waiting.append(work)})())
    made = admin.post("/api/admin/accounts", json={"type": "office", "name": "C", "email": "c@x.test"}).json()
    url = f"/api/admin/accounts/{made['id']}"
    state = lambda: admin.get(url).json()["mail"]["state"]  # noqa: E731
    failed = lambda: [a["name"] for a in admin.get("/api/admin/overview?state=email").json()["accounts"]]  # noqa: E731
    assert not outbox and state() == "sending" and failed() == []

    # It fails, which shows beside the account until a new one is sent
    monkeypatch.setattr(mailer, "send", lambda message: False)
    work, *args = waiting.pop()
    work(*args)
    assert state() == "failed" and failed() == ["C"]
    assert admin.get("/api/admin/overview").json()["mail_failed"] == 1
    monkeypatch.setattr(mailer, "send", lambda message: True)
    admin.post(url + "/password-link")
    admin.post(url + "/password-link")
    (first, *old), (work, *args) = waiting
    first(*old)
    assert state() == "sending"  # an older email says nothing about the newest one
    work(*args)
    assert state() == "sent" and failed() == []

    # Stopped halfway, for example by a restart
    db.execute(
        update(User).where(User.email == "c@x.test").values(mail_state="sending", mail_at=now() - timedelta(minutes=3))
    )
    db.commit()
    assert state() == "failed" and failed() == ["C"]
    admin.post(url + "/password")
    assert state() == "" and failed() == []


def test_a_crash_while_sending_counts_as_failed(admin, outbox, monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda message: 1 / 0)
    admin.post("/api/admin/accounts/1/password-link")
    assert admin.get("/api/admin/accounts/1").json()["mail"]["state"] == "failed"


def topup(admin, credits=500, form="form-0001", **more):
    body = {"form_id": form, "action": "add", "credits": credits, "note": ""} | more
    return admin.post("/api/admin/accounts/1/wallet", json=body).json()


def test_recharge_email(admin, account, credit, outbox):
    credit(100_000)
    assert topup(admin, note="GPay <b>1</b>") == {"balance": 100_500, "mail": "sending"}
    assert topup(admin)["mail"] == "sent" and len(outbox) == 1  # the same form again sends nothing
    message = outbox[0]
    plain, page = (message.get_body((kind,)).get_content() for kind in ("plain", "html"))
    assert message["To"] == "a@x.test" and "500 credits added" in message["Subject"]
    for text in (plain, page):
        assert "500 credits (₹500)" in text and "1,00,500 credits (₹1,00,500)" in text and "Account A" in text
    assert "GPay &lt;b&gt;1" in page and "{" not in page and "GPay <b>1</b>" in plain
    row = admin.get("/api/admin/recharge").json()["rows"][0]
    assert row["mail"] == "sent" and admin.post(f"/api/admin/recharge/{row['entry']}/email").status_code == 409

    # Credits taken back are not a recharge
    assert topup(admin, 5, "form-0002", action="remove", note="Mistake")["mail"] == "" and len(outbox) == 1
    # The emails go with the account
    assert admin.request("DELETE", "/api/admin/accounts/1", json={"name": "Account A"}).status_code == 200


def test_a_failed_recharge_email_can_be_sent_again(admin, account, outbox, monkeypatch):
    monkeypatch.setattr(mailer, "send", lambda message: False)
    assert topup(admin)["balance"] == 500  # the credits are there either way
    topup(admin, 7, "form-0002")
    row = admin.get("/api/admin/recharge").json()["rows"][1]
    assert row["mail"] == "failed" and row["credits"] == 500
    sent = []
    monkeypatch.setattr(mailer, "send", lambda message: sent.append(message) or True)
    link = f"/api/admin/recharge/{row['entry']}/email"
    assert account.post(link).status_code == 404
    assert admin.post(link).status_code == 200
    assert "New balance: 500 credits" in sent[0].get_body(("plain",)).get_content()  # not 507
    assert admin.get("/api/admin/recharge").json()["rows"][1]["mail"] == "sent"
    assert admin.post("/api/admin/recharge/999/email").status_code == 404


def test_recharging_works_without_email(admin, account):
    assert topup(admin) == {"balance": 500, "mail": "off"}


def test_numbers_in_emails():
    given = (5, 999, 1000, 99999, 100000, 12345678, 97.5)
    assert [mailer.number(n) for n in given] == ["5", "999", "1,000", "99,999", "1,00,000", "1,23,45,678", "97.50"]


def test_password_link_needs_email_set_up(admin):
    assert admin.post("/api/admin/accounts/1/password-link").status_code == 503
    assert Client(main.app).post("/api/password/forgot", json={"email": "a@x.test"}).status_code == 503


# --- Browser calls


def test_browser_call(db, account, agent, credit):
    assert account.post("/api/talk", json={"agent": "school"}).status_code == 400  # empty wallet
    credit(6)
    begun = account.post("/api/talk", json={"agent": "school"}).json()
    assert begun["url"] == "wss://agent.test/talk"
    claimed = agent.post("/api/agent/talk", json={"token": begun["token"]}).json()
    assert (claimed["agent"], claimed["seconds"]) == ("school", 240)  # no longer than the credits last
    assert agent.post("/api/agent/talk", json={"token": begun["token"]}).status_code == 404
    call = {"call_id": claimed["call_id"], "ended_at": "2026-12-29T10:00:00Z", "status": "warm",
            "duration_seconds": 61, "transcript": [{"speaker": "caller", "text": "hello"}]}  # fmt: skip
    agent.post("/api/agent/calls", json=call)
    assert account.get("/api/leads/1").json()["channel"] == "Browser call"
    assert db.scalar(select(Entry.units).where(Entry.kind == "call")) == -300  # 1:01 is 2 minutes
    # The wallet was emptied after they pressed the button
    credit(20)
    token = account.post("/api/talk", json={"agent": "school"}).json()["token"]
    credit(-23)
    assert agent.post("/api/agent/talk", json={"token": token}).status_code == 404


def test_admin_talks_to_an_agent(db, admin, account, agent, credit, monkeypatch):
    monkeypatch.setattr(main, "TALK_URL", "wss://agent.test/talk")
    credit(100)
    assert [a["key"] for a in admin.get("/api/admin/talk").json()["agents"]] == [
        "school",
        "growth",
        "front_desk",
        "learning",
    ]
    assert account.post("/api/admin/talk", json={"agent": "school"}).status_code == 404
    assert admin.post("/api/admin/talk", json={"agent": "nobody"}).status_code == 400
    token = admin.post("/api/admin/talk", json={"agent": "growth"}).json()["token"]
    claimed = agent.post("/api/agent/talk", json={"token": token}).json()
    assert (claimed["agent"], claimed["account"], claimed["seconds"]) == ("growth", None, 300)
    assert agent.post("/api/agent/talk", json={"token": token}).status_code == 404
    # Nobody is charged and no lead is saved, but odd lines are kept, once
    call = {"call_id": claimed["call_id"], "ended_at": "2026-12-29T10:00:00Z", "status": "hot", "agent": "growth",
            "duration_seconds": 61, "transcript": [{"speaker": "caller", "text": "hello"}],
            "intent": "do_not_contact", "odd_lines": [{"said": "a", "better": "b"}]}  # fmt: skip
    assert [agent.post("/api/agent/calls", json=call).json()["new"] for _ in range(2)] == [True, False]
    assert not db.scalars(select(Lead)).all() and account.get("/api/wallet").json()["balance"] == 100
    page = admin.get("/api/admin/odd-lines?agent=growth").json()
    assert [(row["said"], row["account"], row["account_id"]) for row in page["rows"]] == [("a", "", None)]
    assert admin.get("/api/admin/odd-lines?q=account").json()["rows"] == []
    codes = [admin.post("/api/admin/talk", json={"agent": "school"}).status_code for _ in range(10)]
    assert codes == [200] * 9 + [429]


def test_browser_pass_expires_and_is_limited(db, account, agent, credit):
    credit()
    token = account.post("/api/talk", json={"agent": "school"}).json()["token"]
    db.scalar(select(Talk)).created_at = now() - timedelta(minutes=2)
    db.commit()
    assert agent.post("/api/agent/talk", json={"token": token}).status_code == 404
    codes = [account.post("/api/talk", json={"agent": "school"}).status_code for _ in range(10)]
    assert codes == [200] * 9 + [429]


def test_admin_chooses_who_an_account_talks_to(db, admin, account, other, agent, credit, monkeypatch):
    monkeypatch.setattr(main, "TALK_URL", "wss://agent.test/talk")
    credit(100)
    path = "/api/admin/accounts/1"
    sees = lambda who=account: [a["key"] for a in who.get("/api/talk").json()["agents"]]  # noqa: E731
    allow = lambda agents: admin.patch(path, json={"talk_agents": agents}).status_code  # noqa: E731
    talk = lambda key: account.post("/api/talk", json={"agent": key})  # noqa: E731
    others, form = sees(other), account.get("/api/me").json()["kind"]
    assert sees() == ["school"] and admin.get(path).json()["talk"] == {"own": False, "agents": ["school"]}
    assert talk("learning").status_code == 400  # not theirs yet

    assert allow(["learning", "growth", "learning"]) == 200  # neither is on a number of theirs
    assert sees() == ["growth", "learning"] and sees(other) == others
    assert admin.get(path).json()["talk"] == {"own": True, "agents": ["growth", "learning"]}
    assert talk("school").status_code == 400  # still on their number, but not for the browser
    claimed = agent.post("/api/agent/talk", json={"token": talk("learning").json()["token"]}).json()
    assert (claimed["agent"], claimed["account"]) == ("learning", 1)
    body = {"call_id": claimed["call_id"], "ended_at": "2026-12-29T10:00:00Z", "status": "warm", "duration_seconds": 30,
            "transcript": [{"speaker": "caller", "text": "hello"}]}  # fmt: skip
    lead = agent.post("/api/agent/calls", json=body).json()["lead_id"]
    assert account.get(f"/api/leads/{lead}").json()["kind"]["key"] == "learning"
    numbers = admin.get(path).json()["numbers"]
    assert [n["agent"] for n in numbers] == ["school"] and account.get("/api/me").json()["kind"] == form

    admin.patch(path, json={"can_call": True})  # another setting leaves the choice alone
    assert sees() == ["growth", "learning"]
    assert allow([]) == 200 and sees() == [] and talk("school").status_code == 400
    assert allow(["nobody"]) == 422 and account.patch(path, json={"talk_agents": None}).status_code in (401, 403, 404)
    assert allow(None) == 200 and sees() == ["school"] and not admin.get(path).json()["talk"]["own"]
