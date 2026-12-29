import os

# Tests wipe this database, so its name must say so.
URL = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost/caller_agent_test")
assert URL.split("?")[0].endswith("_test")
os.environ |= {
    "DATABASE_URL": URL,
    "AGENT_TOKEN": "agent-secret",
    "CALLS_ENABLED": "0",
    "SITES": "http://site.test",
    # Never the real ones: load_dotenv() doesn't replace what is already set.
    "SMTP_USER": "",
    "SMTP_PASS": "",
    "WHATSAPP_TOKEN": "",
    "TALK_URL": "wss://agent.test/talk",
    "PLAN_PDF": "",
    "PLIVO_NUMBER": "",
    "PLIVO_AUTH_ID": "",
    "PLIVO_AUTH_TOKEN": "",
    "PLAN_FEE": "50000",
    "RUPEES_PER_MINUTE": "2",
    "BROWSER_RUPEES_PER_MINUTE": "1.5",
}

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from app import main, security  # noqa: E402
from app.db import Account, Base, Contact, Entry, PhoneNumber, User  # noqa: E402

PASSWORD = "correct horse"
HASH = security.hash_password(PASSWORD)


class Now:
    """Runs what would be done in the background straight away."""

    def submit(self, work, *args):
        work(*args)


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(main, "mail_queue", Now())
    names = ", ".join(f"app.{t.name}" for t in Base.metadata.sorted_tables)
    with main.engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    with Session(main.engine, expire_on_commit=False) as session:
        a, b = Account(name="Account A", kind="school", can_call=True), Account(name="Account B", kind="school")
        session.add_all([a, b])
        session.flush()
        session.add(PhoneNumber(phone="+918000000001", account_id=a.id, agent="school"))
        session.add_all(
            [
                User(email="admin@x.test", password_hash=HASH),
                User(email="a@x.test", password_hash=HASH, account_id=a.id),
                User(email="b@x.test", password_hash=HASH, account_id=b.id),
            ]
        )
        session.commit()
        yield session


class Client(TestClient):
    def login(self, email, password=PASSWORD):
        reply = self.post("/api/login", json={"email": email, "password": password, "admin": email.startswith("admin")})
        assert reply.status_code == 200, reply.text
        self.headers["Authorization"] = f"Bearer {reply.json()['token']}"
        return self


@pytest.fixture
def account(db):
    return Client(main.app).login("a@x.test")


@pytest.fixture
def other(db):
    return Client(main.app).login("b@x.test")


@pytest.fixture
def admin(db):
    return Client(main.app).login("admin@x.test")


@pytest.fixture
def agent(db):
    return Client(main.app, headers={"Authorization": "Bearer agent-secret"})


@pytest.fixture
def add(db):
    def contact(phone="+919800000001", account_id=1, **more):
        row = Contact(account_id=account_id, phone=phone, **({"name": "Asha", "agreed": True} | more))
        db.add(row)
        db.commit()
        return row

    return contact


@pytest.fixture
def credit(db):
    def give(credits=100, account_id=1):
        db.add(Entry(account_id=account_id, kind="topup", units=credits * 100, request_id=os.urandom(6).hex()))
        db.commit()

    return give
