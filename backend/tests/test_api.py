import io
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta

import pytest
from conftest import PASSWORD, Client
from openpyxl import Workbook, load_workbook
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import excel, kinds, main
from app.db import Account, Contact, Entry, Job, LoginSession, PhoneNumber, User, balance, now

CALL = {
    "call_id": "c1", "ended_at": "2026-12-29T10:00:00+00:00", "caller": "919800000001", "duration_seconds": 61,
    "pain_point": "stress", "intent": "booking_requested", "whatsapp_consent": True, "whatsapp_number": None,
    "call_summary": "=1+1 wants a seat", "score": 95, "status": "hot",
    "transcript": [{"speaker": "agent", "text": "Hi"}, {"speaker": "caller", "text": "Haan\x07 ji"}],
}  # fmt: skip


def sheet(*rows, head=("Parent name", "Phone", "Child name", "Class", "Agreed to be called", "Notes")):
    book = Workbook()
    book.active.title = "Contacts"
    for row in (head, *rows):
        book.active.append(row)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def upload(client, data):
    return client.post("/api/contacts/upload", files={"file": ("p.xlsx", data)})


# --- Logins


def test_each_login_only_accepts_its_own_kind(db):
    client = Client(main.app)
    for email, admin in [("a@x.test", True), ("admin@x.test", False), ("nobody@x.test", False)]:
        reply = client.post("/api/login", json={"email": email, "password": PASSWORD, "admin": admin})
        assert reply.status_code == 401


def test_every_route_needs_the_right_login(account, admin, agent):
    open_routes = {"/healthz", "/api/login", "/api/logout", "/api/password/forgot", "/api/password/reset"}
    shared = {"/api/me", "/api/password"}
    nobody = Client(main.app)
    seen = 0
    for path, methods in main.app.openapi()["paths"].items():
        for method in methods:
            url = path.replace("{", "").replace("}", "")
            for name in ("lead_id", "contact_id", "upload_id", "account_id", "plan_id"):
                url = url.replace(name, "1")
            if path in open_routes:
                continue
            seen += 1
            assert nobody.request(method, url).status_code == 401, path
            if path in shared:
                continue
            if path.startswith("/api/agent"):
                assert account.request(method, url).status_code == 401, path
            elif path.startswith("/api/admin"):
                assert account.request(method, url).status_code == 404, path
                assert agent.request(method, url).status_code == 401, path
            else:
                assert admin.request(method, url).status_code == 404, path
    assert seen > 20


def test_too_many_wrong_passwords_block_even_the_right_one(db):
    client = Client(main.app)
    body = {"email": "a@x.test", "password": "wrong", "admin": False}
    codes = [client.post("/api/login", json=body).status_code for _ in range(16)]
    assert codes == [401] * 15 + [429]
    assert client.post("/api/login", json=body | {"password": PASSWORD}).status_code == 429


def test_logout_expiry_and_paused_account_end_access(db, account, admin):
    second = Client(main.app).login("a@x.test")
    second.post("/api/logout")
    assert second.get("/api/me").status_code == 401
    assert account.get("/api/me").status_code == 200
    off = {"active": False, "can_call": True}
    admin.patch("/api/admin/accounts/1", json=off)
    assert account.get("/api/me").status_code == 401
    admin.patch("/api/admin/accounts/1", json=off | {"active": True})
    assert account.get("/api/me").status_code == 200
    for row in db.scalars(select(LoginSession)):
        row.expires_at = now() - timedelta(seconds=1)
    db.commit()
    assert account.get("/api/me").status_code == 401


def test_new_account_must_choose_a_password(admin):
    made = admin.post("/api/admin/accounts", json={"name": "C", "type": "office", "email": "C@x.test "}).json()
    client = Client(main.app).login("c@x.test", made["password"])
    assert client.get("/api/dashboard").status_code == 403
    old = client.headers["Authorization"]
    assert client.post("/api/password", json={"current": made["password"], "new": "short"}).status_code == 400
    reply = client.post("/api/password", json={"current": made["password"], "new": "a longer one"})
    assert client.get("/api/me").status_code == 401  # the old login ended
    client.headers["Authorization"] = f"Bearer {reply.json()['token']}"
    assert old != client.headers["Authorization"]
    assert client.get("/api/dashboard").json()["balance"] == 0
    assert (
        admin.post("/api/admin/accounts", json={"name": "D", "type": "office", "email": "c@x.test"}).status_code == 400
    )
    assert admin.post("/api/admin/accounts", json={"name": "D", "type": "office", "email": "nope"}).status_code == 400


def test_only_our_website_may_read_replies(db):
    client = Client(main.app)
    good = client.get("/api/me", headers={"Origin": "http://site.test"})
    assert good.headers["access-control-allow-origin"] == "http://site.test"
    assert "access-control-allow-origin" not in client.get("/api/me", headers={"Origin": "http://evil.test"}).headers


# --- Excel


def test_every_kind_of_account_gets_a_template_with_an_example():
    for kind in [*kinds.AGENTS.values(), *kinds.FORMS.values(), kinds.form_for(list(kinds.AGENTS), "school")]:
        guide = load_workbook(io.BytesIO(excel.template(kind)))["How to fill"]
        example = next(row[1].value for row in guide.iter_rows() if row[0].value == "Example")
        assert all(part.strip() for part in example.split(" | ")), (kind, example)


def test_template_comes_back_in(account):
    book = load_workbook(io.BytesIO(account.get("/api/contacts/template").content))
    book["Contacts"].append(["Asha", "98000 00001", "Aarav", 10, "Yes", ""])
    out = io.BytesIO()
    book.save(out)
    # append() lands after the pre-formatted empty rows, which must be ignored
    assert upload(account, out.getvalue()).json() == {"added": 1, "updated": 0, "skipped": []}


def test_upload_reads_messy_rows(account, db):
    data = sheet(
        ["Asha", 9800000001, "Aarav", 10, "Yes", None],
        ["Ravi", "+91 98000-00002", None, None, "no", None],
        [None] * 6,
        ["Dup", "09800000001", None, None, "Yes", None],
        [None, "9800000003", None, None, "Yes", None],
        ["Bad", "12345", None, None, "Yes", None],
        ["Maybe", 9800000004.0, None, None, "perhaps", None],
    )
    reply = upload(account, data).json()
    assert reply["added"] == 3
    assert [s["row"] for s in reply["skipped"]] == [5, 7, 8]
    rows = {c.phone: c for c in db.scalars(select(Contact))}
    assert set(rows) == {"+919800000001", "+919800000002", "+919800000003"}  # only the phone is required
    assert rows["+919800000001"].details["grade"] == "10" and rows["+919800000001"].agreed
    assert not rows["+919800000002"].agreed


def test_upload_again_updates_and_keeps_do_not_contact(account, db, add):
    row = add(details={"child_name": "Old"}, do_not_contact=True)
    reply = upload(account, sheet(["Asha K", "9800000001", None, "10", "Yes", None])).json()
    assert (reply["added"], reply["updated"]) == (0, 1)
    db.refresh(row)
    assert (row.name, row.details, row.do_not_contact) == (
        "Asha K",
        {"child_name": "Old", "grade": "10"},
        True,
    )


def test_bad_files_get_a_clear_answer(account):
    for data in (b"hello", b"", sheet(["x"], head=("Name",)), sheet()):
        reply = upload(account, data)
        assert reply.status_code == 400 and reply.json()["detail"]
    too_many = sheet(*[[f"P{i}", 9800000000 + i, None, None, "Yes", None] for i in range(5001)])
    assert "5,000" in upload(account, too_many).json()["detail"]
    assert upload(account, b"x" * (6 * 1024 * 1024)).status_code == 413


def test_undo_removes_only_untouched_contacts(account, db):
    upload(account, sheet(*[["P", 9800000001 + i, None, None, "Yes", None] for i in range(3)]))
    called = db.scalars(select(Contact)).first()
    called.call_state, called.last_called_at = "talked", now()
    db.commit()
    assert account.post("/api/uploads/1/undo").json() == {"removed": 2}
    assert account.get("/api/contacts").json()["states"] == {"talked": 1}


def test_download_has_answers_and_no_live_formulas(account, agent, add):
    add(details={"child_name": "Aarav"})
    agent.post("/api/agent/calls", json=CALL)
    book = load_workbook(io.BytesIO(account.get("/api/leads/download").content))
    head, row = book.active.iter_rows()
    got = dict(zip([c.value for c in head], row, strict=True))
    assert got["Status"].value == "Hot" and got["Parent name"].value == "Asha"
    assert got["Summary"].value == "=1+1 wants a seat" and got["Summary"].data_type != "f"
    assert got["What the parent said"].value == "Haan  ji"
    assert got["Phone"].value == "+919800000001"
    assert str(got["Date and time (IST)"].value) == "2026-12-29 15:30:00"
    none = load_workbook(io.BytesIO(account.get("/api/leads/download?status=cold").content))
    assert none.active.max_row == 1


# --- Leads


def test_accounts_never_see_each_other(account, other, agent, add):
    contact = add()
    upload(account, sheet(["P", 9800000009, None, None, "Yes", None]))
    agent.post("/api/agent/calls", json=CALL)
    assert account.get("/api/leads/1").status_code == 200
    assert other.get("/api/leads").json()["rows"] == [] and other.get("/api/contacts").json()["rows"] == []
    assert other.get("/api/leads/1").status_code == 404
    assert other.patch("/api/leads/1", json={"status": "cold"}).status_code == 404
    assert other.delete(f"/api/contacts/{contact.id}").status_code == 404
    assert other.post("/api/uploads/1/undo").status_code == 404
    assert load_workbook(io.BytesIO(other.get("/api/leads/download").content)).active.max_row == 1


def test_lead_search_filter_and_edit(account, agent, add):
    add(details={"child_name": "Aarav"})
    agent.post("/api/agent/calls", json=CALL)
    for query, found in [
        ("q=aar", 1),
        ("q=%25", 0),
        ("q=seat", 1),
        ("status=cold", 0),
        ("status=hot", 1),
        ("days=1", 0),
    ]:
        # days=1: the sample call is dated 2026-12-29, so only check it doesn't crash
        rows = account.get(f"/api/leads?{query}").json()["rows"]
        assert query == "days=1" or len(rows) == found, query
    changed = account.patch("/api/leads/1", json={"status": "warm", "note": " rang ", "followed_up": True}).json()
    assert (changed["status"], changed["agent_status"], changed["note"]) == ("warm", "hot", "rang")
    assert account.patch("/api/leads/1", json={"status": "boiling"}).status_code == 422


def test_rescore_uses_the_corrected_details(account, other, agent, add):
    add()
    agent.post("/api/agent/calls", json=CALL)
    lead = account.get("/api/leads/1").json()
    assert "+60" in lead["rationale"] and "+25" in lead["rationale"] and lead["channel"] == "Incoming call"
    assert lead["next_step"]["title"] == "Send the payment link"
    url, form = "/api/leads/1/rescore", {"intent": "details_requested", "concern": "other"}
    changed = account.post(url, json=form).json()
    assert (changed["score"], changed["status"], changed["agent_status"]) == (60, "warm", "hot")
    assert other.post(url, json=form).status_code == 404
    assert account.post(url, json=form | {"intent": "anything"}).status_code == 422
    stop = account.post(url, json=form | {"intent": "do_not_contact"}).json()
    assert (stop["score"], stop["status"], stop["do_not_contact"]) == (0, "cold", True)


# --- The voice agent


def test_a_call_is_charged_once(account, agent, add, credit):
    credit(100)
    add()
    assert agent.post("/api/agent/calls", json=CALL).json()["new"] is True
    assert agent.post("/api/agent/calls", json=CALL).json()["new"] is False
    assert account.get("/api/dashboard").json()["balance"] == 96  # 61 seconds is 2 minutes at ₹2
    assert account.get("/api/leads/1").json()["credits"] == 4


def ask(agent, ours="", phone="919800000001"):
    reply = agent.get("/api/agent/caller", params={"call_id": "x", "phone": phone, "ours": ours}).json()
    return reply["account"], reply["agent"], reply["parent_name"]


def test_the_number_decides_the_account_and_the_agent(account, other, agent, admin, add, db):
    add(account_id=2, name="Known to B")
    assert ask(agent) == (1, "school", "")  # B knows them, but A has the number
    assert agent.post("/api/agent/calls", json=CALL).status_code == 200
    assert len(account.get("/api/leads").json()["rows"]) == 1 and other.get("/api/leads").json()["rows"] == []

    # One account, two numbers, a different agent on each
    db.add(PhoneNumber(phone="+918000000002"))
    db.commit()
    page = admin.post("/api/admin/accounts/1/numbers", json={"number": 2, "agent": "growth"}).json()
    assert [(n["phone"][-1], n["agent"]) for n in page["numbers"]] == [("1", "school"), ("2", "growth")]
    assert page["free"] == []
    assert ask(agent, "918000000001")[:2] == (1, "school") and ask(agent, "918000000002")[:2] == (1, "growth")
    assert ask(agent)[1] == ""  # we weren't told which number, so don't guess
    assert [f["key"] for f in account.get("/api/me").json()["kind"]["fields"]] == [
        "child_name", "grade", "school_name", "admissions"]  # fmt: skip
    agent.post(
        "/api/agent/calls", json=CALL | {"call_id": "c2", "ours": "918000000002", "account": 1, "agent": "growth"}
    )
    assert account.get("/api/leads/2").json()["kind"]["key"] == "growth"
    assert account.get("/api/leads/1").json()["kind"]["key"] == "school"

    # Change the agent on a number, then unlink it and give it to B
    one = "/api/admin/accounts/1/numbers/1"
    assert admin.put(one, json={"number": 1, "agent": "growth"}).json()["numbers"][0]["agent"] == "growth"
    page = admin.delete(one).json()
    assert [n["id"] for n in page["free"]] == [1] and [n["id"] for n in page["numbers"]] == [2]
    assert ask(agent, "918000000001") == (None, "", "")  # nobody answers it
    assert agent.post("/api/agent/calls", json=CALL | {"call_id": "c3", "ours": "918000000001"}).status_code == 409
    assert admin.post("/api/admin/accounts/2/numbers", json={"number": 1, "agent": "growth"}).status_code == 200
    assert ask(agent, "918000000001") == (2, "growth", "Known to B")
    assert [n["phone"] for n in other.get("/api/numbers").json()] == ["+918000000001"]
    # A call that began before the move still belongs to A
    agent.post(
        "/api/agent/calls", json=CALL | {"call_id": "c4", "ours": "918000000001", "account": 1, "agent": "school"}
    )
    assert account.get("/api/leads/3").json()["kind"]["key"] == "school"


def test_linking_rules(account, admin, db):
    db.add_all([PhoneNumber(phone="+918000000002"), PhoneNumber(phone="+918000000003", ready=False)])
    db.commit()
    mine, theirs = "/api/admin/accounts/1/numbers", "/api/admin/accounts/2/numbers"
    assert account.get("/api/admin/links").status_code == 404
    assert account.post(mine, json={"number": 2, "agent": "school"}).status_code == 404
    assert admin.post(theirs, json={"number": 1, "agent": "school"}).status_code == 409  # A has it
    assert admin.post(mine, json={"number": 1, "agent": "growth"}).status_code == 409
    assert admin.post(mine, json={"number": 9, "agent": "school"}).status_code == 404
    assert admin.post(mine, json={"number": 3, "agent": "school"}).status_code == 400  # not set up in Plivo
    assert admin.post(mine, json={"number": 2, "agent": "office"}).status_code == 422  # a type, not an agent
    assert admin.post(mine, json={"number": 2}).status_code == 422  # a number always has an agent
    assert admin.delete(theirs + "/1").status_code == 404
    assert admin.put(theirs + "/1", json={"number": 1, "agent": "school"}).status_code == 404
    # A refused swap changes nothing, and a good one frees the old number
    assert admin.put(mine + "/1", json={"number": 3, "agent": "school"}).status_code == 400
    assert [n["id"] for n in admin.get("/api/admin/accounts/1").json()["numbers"]] == [1]
    page = admin.put(mine + "/1", json={"number": 2, "agent": "growth"}).json()
    assert [(n["id"], n["agent"]) for n in page["numbers"]] == [(2, "growth")] and page["free"][0]["id"] == 1
    # With no numbers left, the form is the one for its type
    page = admin.delete(mine + "/2").json()
    assert page["numbers"] == [] and page["type"] == "School" and page["kind"]["fields"][0]["key"] == "child_name"
    assert (
        admin.post("/api/admin/accounts", json={"name": "Z", "type": "growth", "email": "z@x.test"}).status_code == 422
    )
    made = admin.post("/api/admin/accounts", json={"name": "C", "type": "office", "email": "c@x.test"}).json()
    fresh = admin.get(f"/api/admin/accounts/{made['id']}").json()
    assert fresh["numbers"] == [] and fresh["type"] == "Office"
    assert admin.post("/api/admin/numbers/refresh").status_code == 503  # no Plivo login here


def test_details_of_another_agent_are_kept(account, admin, add, db):
    row = add(details={"child_name": "Aarav"})
    admin.put("/api/admin/accounts/1/numbers/1", json={"number": 1, "agent": "growth"})
    form = {"name": "Asha", "details": {"school_name": "Green Valley"}, "agreed": True}
    assert account.patch(f"/api/contacts/{row.id}", json=form).status_code == 200
    db.refresh(row)
    assert row.details == {"child_name": "Aarav", "school_name": "Green Valley"}


def test_asking_not_to_be_called_sticks(account, agent, add, db):
    row = add()
    agent.post("/api/agent/calls", json=CALL | {"intent": "do_not_contact", "status": "cold"})
    assert account.get("/api/leads/1").json()["do_not_contact"]
    assert account.delete(f"/api/contacts/{row.id}").status_code == 400
    assert account.get("/api/contacts").json()["fresh"] == 0


def test_agent_gets_names(agent, add):
    add(details={"child_name": "Aarav"})
    names = agent.get("/api/agent/caller", params={"call_id": "x", "phone": "919800000001"}).json()
    assert (names["agent"], names["phone"], names["earlier"]) == ("school", "+919800000001", "")
    assert (names["parent_name"], names["child_name"]) == ("Asha", "Aarav")
    assert agent.get("/api/agent/caller", params={"call_id": "x"}).json()["parent_name"] == ""


# --- Admin


def test_wallet(admin, account):
    url = "/api/admin/accounts/1/wallet"
    add = {"form_id": "form-0001", "action": "add", "credits": 100}
    assert admin.post(url, json=add).json() == {"balance": 100, "mail": "off"}
    assert admin.post(url, json=add).json() == {"balance": 100, "mail": ""}  # double click
    take = {"form_id": "form-0002", "action": "remove", "credits": 101, "note": "Mistake"}
    assert admin.post(url, json=take).status_code == 400
    assert admin.post(url, json=take | {"credits": 1, "note": ""}).status_code == 400
    assert admin.post(url, json=take | {"credits": 1}).json() == {"balance": 99, "mail": ""}
    assert admin.post(url, json=add | {"form_id": "form-0003", "credits": -5}).status_code == 422
    seen = account.get("/api/wallet").json()
    assert seen["balance"] == 99 and len(seen["rows"]) == 2 and "by" not in seen["rows"][0]
    over = admin.get("/api/admin/overview").json()
    assert (over["added"], over["held"]) == (100, 99)


def test_reset_password_logs_the_account_out(admin, account):
    made = admin.post("/api/admin/accounts/1/password").json()
    assert account.get("/api/me").status_code == 401
    assert Client(main.app).login("a@x.test", made["password"]).get("/api/me").json()["must_change_password"]


# --- Account types and the contact form


def test_form_needs_only_a_phone_number(account, other, add):
    made = account.post("/api/contacts", json={"phone": "098000 00001"}).json()
    assert (made["phone"], made["name"], made["agreed"]) == ("+919800000001", "", False)
    assert account.post("/api/contacts", json={"phone": "9800000001"}).status_code == 409
    assert account.post("/api/contacts", json={"phone": "123"}).status_code == 400
    assert account.post("/api/contacts", json={"name": "No phone"}).status_code == 422
    url = f"/api/contacts/{made['id']}"
    form = {
        "name": "Asha",
        "agreed": True,
        "details": {"child_name": "Aarav", "company": "not a school field"},
    }
    changed = account.patch(url, json=form).json()
    assert changed["details"] == {"child_name": "Aarav"} and changed["agreed"]
    assert account.patch(url, json={"details": {"grade": "x" * 21}}).status_code == 400
    assert other.patch(url, json=form).status_code == 404
    assert [c["name"] for c in account.get("/api/contacts?q=aarav").json()["rows"]] == ["Asha"]


def test_marking_agreed(account, other, add, db):
    row = add(agreed=False)
    assert other.post("/api/contacts/agreed", json={"contacts": [row.id]}).json() == {"changed": 0}
    assert account.get("/api/contacts").json()["fresh"] == 0
    assert account.post("/api/contacts/agreed", json={"contacts": [row.id]}).json() == {"changed": 1}
    assert account.get("/api/contacts").json()["fresh"] == 1


def test_a_type_has_a_form_until_a_number_is_linked(admin):
    made = admin.post("/api/admin/accounts", json={"name": "O", "type": "office", "email": "o@x.test"}).json()
    client = Client(main.app).login("o@x.test", made["password"])
    reply = client.post("/api/password", json={"current": made["password"], "new": "a longer one"}).json()
    client.headers["Authorization"] = f"Bearer {reply['token']}"
    assert [f["key"] for f in reply["user"]["kind"]["fields"]] == ["company", "purpose"]
    book = load_workbook(io.BytesIO(client.get("/api/contacts/template").content))
    head = [c.value for c in book["Contacts"][1]]
    assert head == ["Name", "Phone", "Company", "Reason for the call", "Agreed to be called", "Notes"]
    assert upload(client, sheet(["Ravi", 9800000001, "Acme", "Visit", None, None], head=head)).json()["added"] == 1
    contact = client.get("/api/contacts?q=acme").json()["rows"][0]
    assert contact["details"] == {"company": "Acme", "purpose": "Visit"} and not contact["agreed"]
    down = load_workbook(io.BytesIO(client.get("/api/leads/download").content))
    assert "Company" in [c.value for c in down.active[1]]


def test_every_wallet_change_is_audited(db, account, admin, agent, credit):
    url = "/api/admin/accounts/1/wallet"
    admin.post(url, json={"form_id": "form-0001", "action": "add", "credits": 50})
    admin.post(url, json={"form_id": "form-0001", "action": "add", "credits": 50})  # double click
    admin.post(url, json={"form_id": "form-0002", "action": "remove", "credits": 10, "note": "Mistake"})
    agent.post("/api/agent/calls", json=CALL)
    # By hand, straight in the database
    with main.engine.begin() as sql:
        sql.execute(text("SET LOCAL application_name = 'psql'"))
        sql.execute(text("UPDATE app.wallet_entries SET units = 6000 WHERE kind = 'topup'"))
        sql.execute(text("DELETE FROM app.wallet_entries WHERE kind = 'call'"))
    rows = admin.get("/api/admin/recharge").json()["rows"][::-1]
    assert [(r["action"], r["kind"], r["credits"], r["after"], r["by"], r["source"]) for r in rows] == [
        ("INSERT", "topup", 50, 50, "admin@x.test", "dashboard"),
        ("INSERT", "adjustment", -10, 40, "admin@x.test", "dashboard"),
        ("INSERT", "call", -4, 36, "call agent", "dashboard"),
        ("UPDATE", "topup", 10, 46, "admin@x.test", "psql"),
        ("DELETE", "call", 4, 50, "call agent", "psql"),
    ]
    assert account.get("/api/wallet").json()["balance"] == 50
    for change in ("DELETE FROM app.wallet_audit", "UPDATE app.wallet_audit SET change = 0"):
        with pytest.raises(DBAPIError), main.engine.begin() as sql:
            sql.execute(text(change))
    assert account.get("/api/admin/recharge").status_code == 404


def test_the_same_call_ten_times_at_once(db, account, agent, credit):
    credit(100)
    with ThreadPoolExecutor(10) as pool:
        replies = list(pool.map(lambda _: agent.post("/api/agent/calls", json=CALL), range(10)))
    assert {reply.status_code for reply in replies} == {200}
    assert sum(reply.json()["new"] for reply in replies) == 1
    assert len({reply.json()["lead_id"] for reply in replies}) == 1
    wallet = account.get("/api/wallet").json()
    assert wallet["balance"] == 96 and wallet["page"]["total"] == 2


def test_a_call_charged_meanwhile_is_still_saved(db, account, agent, credit, monkeypatch):
    """The round that reads Plivo's results charges the call between our check and our charge."""
    credit(100)
    charge, raced = main.charge_call, []

    def slow(session, *args):
        if not raced:
            raced.append(1)
            charge(db, *args)
            db.commit()
            session.add(Entry(account_id=1, kind="call", units=-1, request_id="call:1:c1"))
            session.flush()
        return charge(session, *args)

    monkeypatch.setattr(main, "charge_call", slow)
    assert agent.post("/api/agent/calls", json=CALL).json()["new"]
    assert len(account.get("/api/leads").json()["rows"]) == 1 and account.get("/api/me").status_code == 200
    assert account.get("/api/wallet").json()["balance"] == 96


def test_odd_lines(admin, account, agent, credit):
    credit(100)
    lines = [{"said": "सुनकर तसल्ली हुई", "better": "चलो बढ़िया"}, {"said": "शुभकामनाएँ", "better": "all the best"}]
    for _ in range(2):  # sent twice, saved once
        assert agent.post("/api/agent/calls", json=CALL | {"odd_lines": lines, "agent": "growth"}).status_code == 200
    get = lambda query="": admin.get(f"/api/admin/odd-lines?{query}").json()  # noqa: E731
    page = get()
    assert [row["said"] for row in page["rows"]] == [line["said"] for line in lines] and page["open"] == 2
    assert page["rows"][0]["account"] == "Account A" and "Haan" not in str(page)
    assert get("agent=school")["open"] == 0 and get("agent=growth&q=best")["page"]["total"] == 1

    link = f"/api/admin/odd-lines/{page['rows'][0]['id']}"
    assert admin.patch(link, json={"fixed": True}).status_code == 200
    assert (get()["open"], get()["fixed"], len(get("fixed=true")["rows"])) == (1, 1, 1)
    assert admin.patch("/api/admin/odd-lines/999", json={"fixed": True}).status_code == 404
    assert account.get("/api/admin/odd-lines").status_code == 404
    assert "तसल्ली" not in account.get("/api/leads").text

    # They go with the account, and calls without any are fine
    assert agent.post("/api/agent/calls", json=CALL | {"call_id": "c2"}).json()["new"]
    assert admin.request("DELETE", "/api/admin/accounts/1", json={"name": "Account A"}).status_code == 200
    assert get()["open"] == get()["fixed"] == 0


def test_finding_accounts(db, admin, credit):
    credit(20)
    db.add_all([Account(name=f"Office {n:02}", kind="office", phone="98765 00000") for n in range(25)])
    db.flush()
    db.add_all([User(email=f"o{a.id}@x.test", password_hash="x", account_id=a.id)
                for a in db.scalars(select(Account).where(Account.kind == "office"))])  # fmt: skip
    db.commit()
    get = lambda query="": admin.get(f"/api/admin/overview?{query}").json()  # noqa: E731
    names = lambda query: [a["name"] for a in get(query)["accounts"]]  # noqa: E731
    first = get()
    assert first["page"] == {"p": 1, "size": 20, "total": 27} and len(first["accounts"]) == 20
    assert first["types"] == {"school": 2, "office": 25}
    assert len(names("p=2")) == 7 and names("p=99") == names("p=2")
    assert not {*names("p=1")} & {*names("p=2")}
    assert names("q=account b") == ["Account B"] and names("q=a@x.test") == ["Account A"]
    assert names("q=%2B91800000 0002") == [] and names("q=%2B9180000 00001") == ["Account A"]
    assert names("q=%25") == [] and get("q=9876500000")["page"]["total"] == 25
    assert names("type=school&state=low") == ["Account B"] and names("state=calling") == ["Account A"]
    assert get("state=no_number")["page"]["total"] == 26 and names("state=disabled") == []

    page = admin.get("/api/admin/explore").json()
    seen = {t["key"]: (t["accounts"], t["calling"], t["held"]) for t in page["types"]}
    assert seen == {"school": (2, 1, 20), "office": (25, 0, 0), "general": (0, 0, 0)}
    assert page["needs"] == {"email": 0, "low": 26, "no_number": 26, "disabled": 0}


def test_wallet_changes_come_in_pages(admin, account, credit):
    for n in range(12):
        credit(n + 1)
    get = lambda query: admin.get(f"/api/admin/recharge?{query}").json()  # noqa: E731
    assert get("")["page"] == {"p": 1, "size": 10, "total": 12}
    assert [row["credits"] for row in get("p=2")["rows"]] == [2, 1]
    assert get("what=call")["rows"] == [] and get("what=topup&q=account a")["page"]["total"] == 12
    assert get("q=account b")["page"]["total"] == 0
    assert account.get("/api/wallet?p=2").json()["page"] == {"p": 2, "size": 10, "total": 12}


def delete_account(client, name, account_id=1):
    return client.request("DELETE", f"/api/admin/accounts/{account_id}", json={"name": name})


def test_deleting_an_account(db, account, other, admin, agent, add, credit):
    credit(20)
    add()
    add(account_id=2)
    agent.post("/api/agent/calls", json=CALL)
    assert delete_account(admin, "Account B").status_code == 400  # not its name
    assert delete_account(other, "Account A").status_code == 404
    busy = Job(account_id=1, phone="+919800000001", status="calling")
    db.add(busy)
    db.commit()
    assert delete_account(admin, "Account A").status_code == 409
    db.delete(busy)
    db.commit()

    assert delete_account(admin, "account a").status_code == 200
    assert account.get("/api/me").status_code == 401
    page = admin.get("/api/admin/recharge").json()
    assert [a["name"] for a in page["accounts"]] == ["Account B"]
    last = page["rows"][0]  # one line for the whole account, and the earlier ones stay
    assert (last["action"], last["credits"], last["after"], last["by"]) == ("CLOSED", -16, 0, "admin@x.test")
    assert len(page["rows"]) == 3
    # Its number is free, nobody answers it, and B is untouched
    assert admin.get("/api/admin/accounts/2").json()["free"][0]["phone"] == "+918000000001"
    assert ask(agent) == (None, "", "")
    assert len(other.get("/api/contacts").json()["rows"]) == 1


def test_disabling_an_account(account, admin, agent):
    url = "/api/admin/accounts/1"
    admin.patch(url, json={"active": False})
    assert ask(agent)[1] == "" and account.get("/api/me").status_code == 401  # no calls answered, no login
    admin.patch(url, json={"active": True})
    assert ask(agent)[1] == "school"
    assert admin.get(url).json()["numbers"][0]["agent"] == "school"  # its number stayed


def test_the_website_may_use_every_method(admin):
    """Browsers ask first. Tests that skip this miss a method the website isn't allowed to send."""
    methods = {method for route in main.app.routes for method in getattr(route, "methods", None) or ()}
    for method in methods - {"HEAD", "OPTIONS"}:
        ask = {"Origin": "http://site.test", "Access-Control-Request-Method": method}
        assert admin.options("/api/me", headers=ask).status_code == 200, method


def test_each_account_has_its_own_rate(admin, account):
    row = account.get("/api/me").json()
    with Session(main.engine) as db:
        mine = db.scalar(select(User.account_id).where(User.email == row["email"]))
    path = f"/api/admin/accounts/{mine}"
    assert admin.get(path).json()["rates"] == {
        "phone": None,
        "browser": None,
        "standard_phone": 2,
        "standard_browser": 1.5,
    }
    for bad in (0, -1, 101, "abc"):
        assert admin.patch(path, json={"phone_rate": bad}).status_code == 422
    assert admin.patch(path, json={"phone_rate": 3.25, "browser_rate": 2}).status_code == 200
    assert account.patch(path, json={"phone_rate": 1}).status_code == 404
    admin.patch(path, json={"can_call": True})  # leaves the rates alone
    wallet = account.get("/api/wallet").json()
    assert (wallet["rate"], wallet["browser_rate"]) == (3.25, 2) and account.get("/api/talk").json()["rate"] == 2
    with Session(main.engine) as db:
        assert main.charge_call(db, mine, "rate-1", 121, "Call") == 975  # 2:01 is 3 minutes
        assert main.charge_call(db, mine, "web-rate-1", 30, "Browser call") == 200
        other = Account(name="Other")
        db.add(other)
        db.flush()
        assert main.charge_call(db, other.id, "rate-2", 60, "Call") == 200
        db.rollback()
    admin.patch(path, json={"phone_rate": None})
    assert admin.get(path).json()["rates"]["phone"] is None and admin.get(path).json()["rates"]["browser"] == 2


def test_admin_sees_an_accounts_leads(admin, account, agent, add):
    agent.post("/api/agent/calls", json=CALL)
    path = "/api/admin/accounts/1/leads"
    mine, seen = account.get("/api/leads").json(), admin.get(path).json()
    assert seen["rows"] == mine["rows"] and len(seen["rows"]) == 1 and seen["kind"]["name_label"]
    lead = seen["rows"][0]
    assert admin.get(f"{path}/{lead['id']}").json() == account.get(f"/api/leads/{lead['id']}").json()
    others = [s for s in ("hot", "warm", "cold") if s != lead["status"]]
    assert [len(admin.get(f"{path}?status={s}").json()["rows"]) for s in (lead["status"], *others)] == [1, 0, 0]
    assert admin.get(f"/api/admin/accounts/2/leads/{lead['id']}").status_code == 404  # another account's
    assert admin.get("/api/admin/accounts/99/leads").status_code == 404
    assert account.get(path).status_code == 404 and account.get(f"{path}/{lead['id']}").status_code == 404


def test_one_lead_per_person_with_every_call(db, admin, account, other, agent, add):
    add(details={"child_name": "Aarav"})
    post = lambda **more: agent.post("/api/agent/calls", json=CALL | more).json()["lead_id"]  # noqa: E731
    talk = post(status="warm", intent="callback", ended_at="2026-12-29T10:00:00Z", call_summary="Wants fees")
    before = balance(db, 1)
    said = [{"speaker": "agent", "text": "Namaste"}, {"speaker": "caller", "text": "Hello."}]
    short = post(call_id="c2", status="cold", intent="hung_up", score=0, whatsapp_consent=False, call_summary="",
                 ended_at="2026-12-29T14:00:00Z", duration_seconds=11, transcript=said, pain_point=None)  # fmt: skip
    db.expire_all()
    assert balance(db, 1) == before  # they rang us and hung up, which was never charged
    row, *more = account.get("/api/leads").json()["rows"]
    # The short call is there, but doesn't hide that they want a callback
    assert not more and (row["id"], row["status"], row["calls"]) == (talk, "warm", 2)
    assert row["last_call"].startswith("2026-12-29T14:00") and row["ended_at"].startswith("2026-12-29T10:00")
    for lead in (talk, short):
        full = account.get(f"/api/leads/{lead}").json()
        assert [c["id"] for c in full["history"]] == [short, talk]
    assert full["transcript"] == said and full["intent"] == "hung_up" and "hung up" in full["rationale"]
    counts = account.get("/api/dashboard").json()["counts"]
    assert (counts["warm"], counts["cold"]) == (1, 0) and account.get("/api/leads?status=cold").json()["rows"] == []
    assert load_workbook(io.BytesIO(account.get("/api/leads/download").content)).active.max_row == 3  # both calls
    assert admin.get(f"/api/admin/accounts/1/leads/{short}").json()["history"] == full["history"]

    newest = post(call_id="c3", status="hot", ended_at="2026-12-29T15:00:00Z", call_summary="Booked")
    rows = account.get("/api/leads?q=wants fees").json()["rows"]  # words from an earlier call find them too
    assert [(r["id"], r["status"], r["calls"]) for r in rows] == [(newest, "hot", 3)]
    seen = next(a for a in admin.get("/api/admin/overview").json()["accounts"] if a["id"] == 1)
    assert (seen["calls"], seen["hot"]) == (3, 1)

    stranger = post(call_id="c4", caller="919800000009", status="cold", intent="hung_up")  # only ever hung up
    rows = account.get("/api/leads").json()["rows"]
    assert (rows[1]["id"], rows[1]["calls"]) == (stranger, 1) or (rows[0]["id"], rows[0]["calls"]) == (stranger, 1)
    hidden = [post(call_id=f"h{n}", caller="") for n in range(2)]  # nobody's number, so never joined together
    assert [account.get(f"/api/leads/{h}").json()["history"][0]["id"] for h in hidden] == hidden
    assert account.get("/api/leads").json()["page"]["total"] == 4 and other.get("/api/leads").json()["rows"] == []


def test_calls_today(db, account, other, agent, add, monkeypatch):
    """Today starts at midnight in India, which is 18:30 the day before in UTC."""
    monkeypatch.setattr(main, "now", lambda: datetime(2026, 12, 30, 5, 0))
    today = lambda who: who.get("/api/dashboard").json()["today"]  # noqa: E731
    assert today(account) == {"total": 0, "missed": 0, "counts": dict.fromkeys(main.STATUS, 0)}
    times = [("2026-12-29T18:29:59Z", "hot"), ("2026-12-29T18:30:00Z", "hot"), ("2026-12-30T04:00:00Z", "warm"),
             ("2026-12-30T04:10:00Z", "cold"), ("2026-12-30T04:20:00Z", "cold")]  # fmt: skip
    for n, (at, status) in enumerate(times):  # all with one person, and each is a call
        body = CALL | {"call_id": f"t{n}", "ended_at": at, "status": status}
        assert agent.post("/api/agent/calls", json=body).status_code == 200
    person = add(phone="+919800000077")
    for at, status in ((18, "no_answer"), (19, "no_answer"), (19, "cancelled")):
        db.add(Job(account_id=1, contact_id=person.id, phone=person.phone, status=status,
                   started_at=datetime(2026, 12, 29, at)))  # fmt: skip
    db.commit()
    got = today(account)
    assert (got["total"], got["missed"]) == (4, 1)
    assert got["counts"] == {"hot": 1, "warm": 1, "cold": 2, "needs_review": 0}
    assert today(other)["total"] == today(other)["missed"] == 0
