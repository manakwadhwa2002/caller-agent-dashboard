import io
from datetime import timedelta

from conftest import PASSWORD, Client
from openpyxl import Workbook, load_workbook
from sqlalchemy import select

from app import main
from app.db import Contact, LoginSession, PhoneNumber, now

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
    made = admin.post("/api/admin/accounts", json={"name": "C", "email": "C@x.test "}).json()
    client = Client(main.app).login("c@x.test", made["password"])
    assert client.get("/api/dashboard").status_code == 403
    old = client.headers["Authorization"]
    assert client.post("/api/password", json={"current": made["password"], "new": "short"}).status_code == 400
    reply = client.post("/api/password", json={"current": made["password"], "new": "a longer one"})
    assert client.get("/api/me").status_code == 401  # the old login ended
    client.headers["Authorization"] = f"Bearer {reply.json()['token']}"
    assert old != client.headers["Authorization"]
    assert client.get("/api/dashboard").json()["balance"] == 0
    assert admin.post("/api/admin/accounts", json={"name": "D", "email": "c@x.test"}).status_code == 400
    assert admin.post("/api/admin/accounts", json={"name": "D", "email": "nope"}).status_code == 400


def test_only_our_website_may_read_replies(db):
    client = Client(main.app)
    good = client.get("/api/me", headers={"Origin": "http://site.test"})
    assert good.headers["access-control-allow-origin"] == "http://site.test"
    assert "access-control-allow-origin" not in client.get("/api/me", headers={"Origin": "http://evil.test"}).headers


# --- Excel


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
    assert account.get("/api/dashboard").json()["balance"] == 48.5  # 61 seconds is 3 half minutes
    assert account.get("/api/leads/1").json()["credits"] == 1.5


def test_a_call_goes_to_whoever_has_the_number(account, other, agent, admin, add, db):
    add(account_id=2, name="Known to B")
    names = agent.get("/api/agent/caller", params={"call_id": "x", "phone": "919800000001"}).json()
    assert (names["account"], names["parent_name"]) == (1, "")  # B knows them, but A has the number
    assert agent.post("/api/agent/calls", json=CALL).status_code == 200
    assert len(account.get("/api/leads").json()["rows"]) == 1 and other.get("/api/leads").json()["rows"] == []

    # Moving the number and choosing another agent changes who talks, for the next call
    assert admin.patch("/api/admin/accounts/2", json={"agent": "growth", "number": 1}).status_code == 200
    names = agent.get("/api/agent/caller", params={"call_id": "x", "phone": "919800000001"}).json()
    assert (names["account"], names["agent"], names["parent_name"]) == (2, "growth", "Known to B")
    assert (account.get("/api/number").json()["phone"], other.get("/api/number").json()["phone"]) == (
        "",
        "+918000000001",
    )
    # A call that began before the move still belongs to A
    agent.post("/api/agent/calls", json=CALL | {"call_id": "c2", "account": 1})
    assert len(account.get("/api/leads").json()["rows"]) == 2

    # Two numbers: the one they rang decides, and an unlinked one isn't answered
    db.add(PhoneNumber(phone="+918000000002", account_id=1))
    db.commit()
    who = lambda ours: agent.get("/api/agent/caller", params={"call_id": "x", "ours": ours}).json()["account"]  # noqa: E731
    assert (who("918000000001"), who("918000000002"), who("")) == (2, 1, None)
    page = admin.patch("/api/admin/numbers/1", json={"account": 0}).json()
    assert [n["account"] and n["account"]["name"] for n in page["numbers"]] == [None, "Account A"]
    assert agent.get("/api/agent/caller", params={"call_id": "x", "ours": "918000000001"}).json()["agent"] == ""
    assert agent.post("/api/agent/calls", json=CALL | {"call_id": "c3", "ours": "918000000001"}).status_code == 409


def test_linking_rules(account, admin):
    assert account.get("/api/admin/links").status_code == 404
    assert admin.patch("/api/admin/accounts/1", json={"number": 9}).status_code == 404
    assert admin.patch("/api/admin/numbers/9", json={"account": 1}).status_code == 404
    # An agent that can't talk yet gives up the number and calling
    row = admin.patch("/api/admin/accounts/1", json={"agent": "office"}).json()
    assert (row["number"], row["can_call"], row["kind"]["key"]) == (None, False, "office")
    assert admin.patch("/api/admin/accounts/1", json={"number": 1}).status_code == 400
    assert admin.patch("/api/admin/numbers/1", json={"account": 1}).status_code == 400
    assert admin.patch("/api/admin/accounts/1", json={"active": True}).json()["number"] is None
    made = admin.post(
        "/api/admin/accounts", json={"name": "C", "kind": "growth", "email": "c@x.test", "number": 1}
    ).json()
    assert admin.get(f"/api/admin/accounts/{made['id']}").json()["number"]["phone"] == "+918000000001"
    assert admin.post("/api/admin/numbers/refresh").status_code == 503  # no Plivo login here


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
    add = {"form_id": "form-0001", "action": "add", "credits": 100, "rupees": 5000, "reference": "UPI1"}
    assert admin.post(url, json=add).json() == {"balance": 100}
    assert admin.post(url, json=add).json() == {"balance": 100}  # double click
    take = {"form_id": "form-0002", "action": "remove", "credits": 101, "note": "Mistake"}
    assert admin.post(url, json=take).status_code == 400
    assert admin.post(url, json=take | {"credits": 1, "note": ""}).status_code == 400
    assert admin.post(url, json=take | {"credits": 1}).json() == {"balance": 99}
    assert admin.post(url, json=add | {"form_id": "form-0003", "credits": -5}).status_code == 422
    plan = admin.post("/api/admin/plans", json={"name": "Gold", "rupees": 900, "credits": 50}).json()[0]
    buy = {"form_id": "form-0004", "action": "plan", "plan": plan["id"]}
    assert admin.post(url, json=buy).json() == {"balance": 149}
    seen = account.get("/api/wallet").json()
    assert seen["balance"] == 149 and len(seen["rows"]) == 3 and "by" not in seen["rows"][0]
    admin.post(f"/api/admin/plans/{plan['id']}/toggle")
    assert account.get("/api/wallet").json()["plans"] == []
    assert admin.post(url, json=buy | {"form_id": "form-0005"}).status_code == 400
    over = admin.get("/api/admin/overview").json()
    assert (over["received"], over["held"]) == (5900, 149)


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


def test_each_type_has_its_own_template(admin):
    made = admin.post("/api/admin/accounts", json={"name": "O", "kind": "office", "email": "o@x.test"}).json()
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
    # The voice agent only has a school script, so an office account can't call yet.
    on = {"active": True, "can_call": True}
    assert admin.patch(f"/api/admin/accounts/{made['id']}", json=on).status_code == 400
    assert client.post("/api/calls/start", json={"everyone": True}).status_code == 400
    assert admin.post("/api/admin/accounts", json={"name": "Z", "kind": "zoo", "email": "z@x.test"}).status_code == 422
