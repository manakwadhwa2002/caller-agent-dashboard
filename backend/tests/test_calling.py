"""The calling queue, with a pretend Plivo. Nothing here can dial a real number."""

from datetime import timedelta
from threading import Barrier, Thread

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from test_api import CALL

from app import calling, main
from app.db import Account, Job, PhoneNumber, balance, now

ALWAYS = calling.Settings(enabled=True, start_hour=0, end_hour=24)


class FakePlivo:
    def __init__(self):
        self.rang, self.results, self.error = [], {}, None

    def call(self, phone, ours):
        self.used = ours
        self.rang.append(phone)
        if self.error:
            raise self.error
        return f"call-{len(self.rang)}"

    def result(self, call_id):
        return self.results.get(call_id)


@pytest.fixture
def plivo(monkeypatch):
    monkeypatch.setattr(main, "call_settings", ALWAYS)
    return FakePlivo()


def start(client, *ids):
    return client.post("/api/calls/start", json={"contacts": ids} if ids else {"everyone": True})


def state(db, contact):
    db.refresh(contact)
    return contact.call_state


def test_a_call_from_start_to_finish(db, account, agent, add, credit, plivo):
    credit(100)
    first, second = add(details={"child_name": "Aarav"}), add("+919800000002")
    assert start(account).json() == {"queued": 2}
    assert start(account).json() == {"queued": 0}  # already in line
    calling.tick(db, plivo, ALWAYS)
    assert plivo.rang == ["+919800000001"]  # one at a time
    calling.tick(db, plivo, ALWAYS)
    assert len(plivo.rang) == 1
    since = lambda: [c["talking_since"] for c in account.get("/api/contacts").json()["rows"]]  # noqa: E731
    assert since() == [None, None]  # ringing
    assert agent.get("/api/agent/caller", params={"call_id": "call-1"}).json()["child_name"] == "Aarav"
    picked_up = since()
    assert picked_up[1] and not picked_up[0]  # talking
    agent.get("/api/agent/caller", params={"call_id": "call-1"})
    assert since() == picked_up  # asked twice, still from when they picked up

    # The agent's summary can arrive before Plivo's record. The parent is charged once, from the record.
    body = {"call_id": "call-1", "ended_at": "2026-12-29T10:00:00Z", "status": "warm", "score": 40,
            "duration_seconds": 500, "transcript": [{"speaker": "caller", "text": "ok"}]}  # fmt: skip
    agent.post("/api/agent/calls", json=body)
    assert balance(db, 1) == 10_000
    plivo.results["call-1"] = {"bill_duration": 95, "hangup_cause_name": "Normal Hangup"}
    calling.tick(db, plivo, ALWAYS)
    assert state(db, first) == "talked" and balance(db, 1) == 9_600
    lead = account.get("/api/leads/1").json()
    assert (lead["seconds"], lead["credits"], lead["name"]) == (95, 4, "Asha")

    assert state(db, second) == "calling"
    plivo.results["call-2"] = {"bill_duration": 0, "hangup_cause_name": "No Answer"}
    calling.tick(db, plivo, ALWAYS)
    assert state(db, second) == "no_answer" and balance(db, 1) == 9_600
    assert start(account).json() == {"queued": 0}  # "all new" leaves out people already tried
    assert start(account, second.id).json() == {"queued": 1}


def test_who_is_never_called(db, account, other, add, credit, plivo):
    credit(100)
    ids = [
        add("+919800000001", agreed=False).id, add("+919800000002", do_not_contact=True).id,
        add("+919800000003", account_id=2).id,
    ]  # fmt: skip
    assert start(account, *ids).json() == {"queued": 0}
    assert start(other).status_code == 400  # calling not switched on for account B
    changed = add("+919800000004")
    start(account, changed.id)
    changed.do_not_contact = True  # asked us to stop while waiting in line
    db.commit()
    calling.tick(db, plivo, ALWAYS)
    assert plivo.rang == []


@pytest.mark.parametrize("settings", [
    calling.Settings(enabled=False, start_hour=0, end_hour=24),
    calling.Settings(enabled=True, start_hour=0, end_hour=0),
])  # fmt: skip
def test_no_calls_when_off_or_out_of_hours(db, account, add, credit, plivo, settings):
    credit(100)
    add()
    start(account)
    calling.tick(db, plivo, settings)
    assert plivo.rang == []


def test_switched_off_server_refuses_to_line_up(account, add, credit):
    credit(100)
    add()
    assert start(account).status_code == 400


def test_low_credits_limit_calls(db, account, add, credit, plivo):
    first, second, third = add(), add("+919800000002"), add("+919800000003")
    credit(4)
    low = start(account, first.id)
    assert low.status_code == 400 and "below 5 credits" in low.json()["detail"]
    credit(5)  # 9 credits: one person at a time
    assert start(account).status_code == 400 and start(account, first.id, second.id).status_code == 400
    assert start(account, first.id).json() == {"queued": 1}
    assert start(account, second.id).status_code == 400  # the first is still in line
    credit(1)  # 10 credits: no limit
    assert start(account, second.id, third.id).json() == {"queued": 2}

    # Credits ran low with people in line: they wait, then go one at a time
    two_lines = calling.Settings(enabled=True, start_hour=0, end_hour=24, max_live=2)
    credit(-6)
    calling.tick(db, plivo, two_lines)
    assert plivo.rang == [] and state(db, first) == "queued"
    credit(3)
    calling.tick(db, plivo, two_lines)
    assert len(plivo.rang) == 1
    credit(50)
    calling.tick(db, plivo, two_lines)
    assert len(plivo.rang) == 2


def test_pausing_or_clearing_empties_the_line(db, account, admin, add, credit, plivo):
    credit(100)
    row = add()
    start(account)
    assert account.post("/api/calls/cancel").json() == {"cancelled": 1}
    assert state(db, row) == ""
    start(account)
    admin.patch("/api/admin/accounts/1", json={"active": True, "can_call": False})
    calling.tick(db, plivo, ALWAYS)
    assert plivo.rang == [] and state(db, row) == ""


def test_refused_call_fails_and_stops_the_round(db, account, add, credit, plivo):
    credit(100)
    first, second = add(), add("+919800000002")
    start(account)
    plivo.error = calling.NotPlaced("Plivo refused the call (401)")
    calling.tick(db, plivo, ALWAYS)
    assert len(plivo.rang) == 1 and state(db, first) == "failed" and state(db, second) == "queued"


def test_unclear_answer_is_never_dialled_twice(db, account, add, credit, plivo):
    credit(100)
    row = add()
    start(account)
    plivo.error = TimeoutError()
    calling.tick(db, plivo, ALWAYS)
    calling.tick(db, plivo, ALWAYS)
    assert len(plivo.rang) == 1 and state(db, row) == "calling"
    db.scalar(select(Job)).started_at = now() - timedelta(minutes=16)
    db.commit()
    calling.tick(db, plivo, ALWAYS)
    assert len(plivo.rang) == 1 and state(db, row) == "failed"


def together(*actions):
    gate = Barrier(len(actions))

    def run(action):
        gate.wait()
        action()

    threads = [Thread(target=run, args=(a,)) for a in actions]
    [t.start() for t in threads]
    [t.join() for t in threads]


def test_two_people_and_two_servers_at_once(db, account, admin, add, credit, plivo):
    credit(100)
    add()
    together(*[lambda c=c: c() for c in (
        lambda: start(account), lambda: start(account), lambda: admin.post("/api/admin/accounts/1/calls"),
    )])  # fmt: skip
    assert len(db.scalars(select(Job)).all()) == 1

    def server():
        with Session(main.engine) as own:
            calling.tick(own, plivo, ALWAYS)

    together(server, server, server)
    assert len(plivo.rang) == 1


def test_real_plivo_request(monkeypatch):
    sent = {}

    def fake_send(self, url, body=None):
        sent.update(url=url, **body)
        return {"request_uuid": "u-1"}

    monkeypatch.setattr(calling.Plivo, "_send", fake_send)
    settings = calling.Settings(auth_id="ID", auth_token="t", number="+918000000000", agent_url="https://a.test/")
    assert calling.Plivo(settings).call("+919800000001", "+918000000000") == "u-1"
    assert sent["url"] == "https://api.plivo.com/v1/Account/ID/Call/"
    assert (sent["from"], sent["to"], sent["answer_url"]) == (
        "918000000000",
        "919800000001",
        "https://a.test/",
    )


def test_account_flag_defaults_to_off(db):
    assert db.get(Account, 2).can_call is False


def test_calls_go_out_from_the_chosen_number(db, account, admin, agent, add, credit, plivo):
    credit(100)
    row, second = add(), add("+919800000002")
    links = "/api/admin/accounts/1/numbers"
    assert start(account, row.id).json() == {"queued": 1}
    admin.delete(links + "/1")  # clears its line
    calling.tick(db, plivo, ALWAYS)
    assert plivo.rang == [] and state(db, row) != "queued"
    refused = start(account, row.id)
    assert refused.status_code == 400 and "No phone number" in refused.json()["detail"]

    db.add(PhoneNumber(phone="+918000000002"))
    db.commit()
    admin.post(links, json={"number": 1, "agent": "school"})
    admin.post(links, json={"number": 2, "agent": "growth"})
    assert start(account, row.id).status_code == 400  # two numbers, so say which
    call = lambda who, number: account.post("/api/calls/start", json={"contacts": [who.id], "number": number}).json()  # noqa: E731
    assert call(row, 2) == {"queued": 1} and call(second, 1) == {"queued": 1}
    admin.put(links + "/1", json={"number": 1, "agent": "growth"})  # only its own line is cleared
    assert (state(db, row), state(db, second)) == ("queued", "")
    calling.tick(db, plivo, ALWAYS)
    assert plivo.used == "+918000000002"
    assert agent.get("/api/agent/caller", params={"call_id": "call-1"}).json()["agent"] == "growth"


def test_reading_numbers_from_plivo(admin, monkeypatch):
    settings = calling.Settings(enabled=True, auth_id="a", auth_token="b", number="+918000000001")
    found = [("918000000001", "/app/1/", True), ("918000000002", "/app/1/", True), ("918000000003", None, True),
             ("918000000004", "/app/1/", False)]  # fmt: skip
    reply = {"objects": [{"number": n, "application": a, "voice_enabled": v} for n, a, v in found]}
    monkeypatch.setattr(main, "call_settings", settings)
    monkeypatch.setattr(calling.Plivo, "_send", lambda self, url, body=None: reply)
    for _ in range(2):
        rows = admin.post("/api/admin/numbers/refresh").json()["numbers"]
    assert [(n["phone"][-1], n["ready"], bool(n["account"])) for n in rows] == [
        ("1", True, True), ("2", True, False), ("3", False, False)]  # fmt: skip


def test_front_desk_from_contact_to_lead(db, account, admin, agent, add, credit, plivo):
    credit(100)
    admin.put("/api/admin/accounts/1/numbers/1", json={"number": 1, "agent": "front_desk"})
    assert [f["key"] for f in account.get("/api/me").json()["kind"]["fields"]] == ["company", "requirement", "city"]
    assert account.get("/api/contacts/template").status_code == 200
    add(details={"company": "ABC Foods", "requirement": "Godown shed", "city": "Ambala"})
    start(account)
    calling.tick(db, plivo, ALWAYS)
    known = agent.get("/api/agent/caller", params={"call_id": "call-1"}).json()
    assert (known["agent"], known["outgoing"], known["requirement"], known["city"]) == (
        "front_desk",
        True,
        "Godown shed",
        "Ambala",
    )
    ring = {"call_id": "x", "phone": "919800000001", "ours": known and "918000000001"}
    assert agent.get("/api/agent/caller", params=ring).json()["outgoing"] is False  # they rang us
    call = {"call_id": "call-1", "ended_at": "2026-12-29T10:00:00Z", "status": "hot", "agent": "front_desk", "score": 70,
            "duration_seconds": 61, "pain_point": "shed", "intent": "booking_requested",
            "transcript": [{"speaker": "caller", "text": "shed chahiye"}]}  # fmt: skip
    lead = agent.post("/api/agent/calls", json=call).json()["lead_id"]
    lead = account.get(f"/api/leads/{lead}").json()
    assert lead["next_step"]["title"] == "Confirm the meeting" and "told us what they need" in lead["rationale"]
    assert lead["plan"] is None and lead["kind"]["key"] == "front_desk"


def test_who_hung_up(db, account, admin, agent, add, credit, plivo):
    """Plivo knows if it was them or us, the agent knows why. Either may come first."""
    credit(100)
    cases = [  # Plivo's word, the agent's word, agent's last line, what the dashboard says
        ("Callee", "person", "Namaste", "They hung up"),
        ("Callee", "agent", "Thank you, गुडबाय।", "They hung up after the goodbye"),
        ("API Request", "silence", "Hello?", "The agent ended the call, as nobody was speaking"),
        ("API Request", "", "Bye.", "The agent ended the call"),
        ("Carrier", "person", "Namaste", "The call got disconnected"),
        ("Plivo", "limit", "Namaste", "It reached the longest call length"),
        ("", "made up", "Namaste", ""),
    ]
    for n, (source, ours, line, words) in enumerate(cases, 1):
        person = add(name=f"P{n}", phone=f"+9198000010{n:02}")
        start(account, person.id)
        calling.tick(db, plivo, ALWAYS)
        done = {"bill_duration": 9, "hangup_source": source}
        body = CALL | {"call_id": f"call-{n}", "caller": person.phone, "ended_by": ours}
        body["transcript"] = [{"speaker": "agent", "text": line}, {"speaker": "caller", "text": "Hello."}]
        if n % 2:
            plivo.results[f"call-{n}"] = done
            calling.tick(db, plivo, ALWAYS)
        lead = agent.post("/api/agent/calls", json=body).json()["lead_id"]
        plivo.results[f"call-{n}"] = done
        calling.tick(db, plivo, ALWAYS)
        db.expire_all()
        full = account.get(f"/api/leads/{lead}").json()
        assert full["ended"] == full["history"][0]["ended"] == words, (source, ours)
    assert admin.get("/api/admin/accounts/1").json()["jobs"][-1]["ended"] == "They hung up"
    web = agent.post("/api/agent/calls", json=CALL | {"call_id": "in-1", "ended_by": "person"}).json()["lead_id"]
    assert account.get(f"/api/leads/{web}").json()["ended"] == "They hung up"  # they rang us, so only the agent knows


def test_learning_agent_from_contact_to_lead(db, account, admin, agent, add, credit, plivo):
    credit(100)
    admin.put("/api/admin/accounts/1/numbers/1", json={"number": 1, "agent": "learning"})
    person = add(details={"child_name": "Aarav", "grade": "7", "relation": "Mother"})
    start(account, person.id)
    calling.tick(db, plivo, ALWAYS)
    known = agent.get("/api/agent/caller", params={"call_id": "call-1"}).json()
    assert (known["agent"], known["child_name"], known["grade"], known["outgoing"]) == ("learning", "Aarav", "7", True)
    assert known["relation"] == "Mother"
    body = CALL | {"call_id": "call-1", "agent": "learning", "pain_point": "memory", "intent": "details_requested",
                   "whatsapp_consent": True, "score": 70, "status": "hot"}  # fmt: skip
    lead = account.get(f"/api/leads/{agent.post('/api/agent/calls', json=body).json()['lead_id']}").json()
    assert (lead["kind"]["key"], lead["concern"], lead["status"], lead["plan"]) == ("learning", "memory", "hot", None)
    assert "asked for details (+35)" in lead["rationale"] and "70" in lead["rationale"]
    assert lead["next_step"]["title"] == "Share the details they asked for"
    body |= {"call_id": "in-9", "intent": "booking_requested"}  # a day for the free demo, so no payment link
    lead = account.get(f"/api/leads/{agent.post('/api/agent/calls', json=body).json()['lead_id']}").json()
    assert lead["next_step"] == {"title": "Confirm the meeting", "how": "Message or call them with the day and time."}
