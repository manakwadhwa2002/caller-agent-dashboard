"""python -m app.cli admin EMAIL   create an admin, or give one a new password
python -m app.cli demo            fill a demo database with invented accounts and calls"""

import getpass
import random
import sys
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import security
from .db import Account, Contact, Entry, Lead, Plan, User, charge_call, make_engine, now


def make_admin(email: str):
    password = getpass.getpass(f"New password for {email} (10 characters or more): ")
    if len(password) < security.MIN_PASSWORD or password != getpass.getpass("Again: "):
        sys.exit("Too short, or the two didn't match. Nothing changed.")
    with Session(make_engine()) as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user and not user.is_admin:
            sys.exit("That email is a account login. Use another one.")
        if not user:
            user = User(email=email.strip().lower(), password_hash="")
            db.add(user)
            db.flush()
        user.password_hash = security.hash_password(password)
        security.end_all_sessions(db, user)
        db.commit()
    print("Admin ready.")


TALKS = [
    ("hot", 95, "stress", "booking_requested", True,
     "Child is anxious about maths and sleeps badly. Parent wants to book the session and agreed to WhatsApp.",
     ["हाँ जी, बोलिए।", "Maths से बहुत डरता है, रात को सोता भी नहीं ठीक से।", "हाँ, हम दोनों आएँगे। WhatsApp पर भेज दीजिए।"]),
    ("hot", 95, "digital", "booking_requested", True,
     "Parent says the phone is the main problem. Wants a seat for both and asked for the payment link.",
     ["हाँ, ठीक हूँ।", "सारा दिन phone, पढ़ाई कम होती है।", "ठीक है, link भेज दो।"]),
    ("warm", 45, "revision", "details_requested", False,
     "Preparation is on track but revision is slow. Parent wants details before deciding.",
     ["जी, बोलिए।", "Revision थोड़ा slow चल रहा है।", "पहले details बता दीजिए, फिर सोचेंगे।"]),
    ("warm", 40, "stress", "callback", False,
     "Parent was at work and asked for a call in the evening.",
     ["अभी office में हूँ, शाम को call करना।"]),
    ("cold", 0, "other", "declined", False,
     "Child already has a coach. Parent isn't interested.", ["नहीं, हमें ज़रूरत नहीं है।"]),
    ("cold", 0, "other", "wrong_number", False, "Wrong number.", ["Wrong number है।"]),
]  # fmt: skip
PARENTS = [
    "Demo Sunita",
    "Demo Rakesh",
    "Demo Farah",
    "Demo Joseph",
    "Demo Kavita",
    "Demo Imran",
    "Demo Neha",
    "Demo Vikram",
]
CHILDREN = ["Aarav", "Diya", "Zoya", "Ryan", "Ishaan", "Sara", "Kabir", "Meera"]


def demo():
    engine = make_engine()
    if not str(engine.url.database).endswith("_demo"):
        sys.exit("DATABASE_URL must name a database ending in _demo, so real data is never touched.")
    pick = random.Random(7)
    passwords = {
        "admin@demo.test": security.temporary_password(),
        "school@demo.test": security.temporary_password(),
        "office@demo.test": security.temporary_password(),
    }
    with Session(engine) as db:
        if db.scalar(select(User.id).limit(1)):
            sys.exit("This demo database is already filled.")
        db.add(User(email="admin@demo.test", password_hash=security.hash_password(passwords["admin@demo.test"])))
        db.add_all(
            [
                Plan(name="Demo small", price_rupees=5000, units=1000),
                Plan(name="Demo large", price_rupees=20000, units=4400),
            ]
        )
        account = Account(name="Demo Public School", contact_name="Demo Contact")
        other = Account(name="Demo Office", kind="office", contact_name="Demo Contact")
        db.add_all([account, other])
        db.flush()
        db.add(User(email="school@demo.test", account_id=account.id,
                    password_hash=security.hash_password(passwords["school@demo.test"])))  # fmt: skip
        db.add(Entry(account_id=account.id, kind="topup", units=1000, amount_rupees=5000, note="Demo small plan",
                     created_by="admin@demo.test", request_id="demo-1", created_at=now() - timedelta(days=20)))  # fmt: skip
        db.add(
            User(
                email="office@demo.test",
                account_id=other.id,
                password_hash=security.hash_password(passwords["office@demo.test"]),
            )
        )
        for i in range(64):
            called = i < 46
            contact = Contact(account_id=account.id, phone=f"+9160000{i:05d}", name=f"{PARENTS[i % 8]} {i + 1}",
                              details={"child_name": CHILDREN[(i * 3) % 8], "grade": "10"}, agreed=i % 13 != 0)  # fmt: skip
            db.add(contact)
            db.flush()
            if not called:
                continue
            weights = [2, 1, 3, 2, 4, 1]
            status, score, pain, intent, consent, summary, said = pick.choices(TALKS, weights)[0]
            seconds = (
                pick.randint(110, 250)
                if status == "hot"
                else pick.randint(60, 150)
                if status == "warm"
                else pick.randint(14, 60)
            )
            at = now() - timedelta(hours=9 * (46 - i) + pick.random() * 4)
            contact.call_state, contact.last_called_at, call_id = "talked", at, f"demo-{i}"
            units = charge_call(db, account.id, call_id, seconds, f"Call to {contact.name}")
            db.scalar(select(Entry).where(Entry.request_id == f"call:{account.id}:{call_id}")).created_at = at
            talk = [{"speaker": "agent", "text": f"हाय {contact.name} जी! आरती बोल रही हूँ। कैसे हैं आप?"}]
            for line in said:
                talk += [
                    {"speaker": "caller", "text": line},
                    {"speaker": "agent", "text": "अच्छा, मैं समझ रही हूँ।"},
                ]
            db.add(Lead(account_id=account.id, contact_id=contact.id, call_id=call_id, ended_at=at, phone=contact.phone,
                        duration_seconds=seconds, units=units, status=status, agent_status=status, score=score,
                        pain_point=pain, intent=intent, whatsapp_consent=consent,
                        whatsapp_number=contact.phone if consent else "", summary=summary, transcript=talk,
                        followed_up=status == "hot" and i < 25))  # fmt: skip
        db.commit()
    for email, password in passwords.items():
        print(email, password)


if __name__ == "__main__":
    match sys.argv[1:]:
        case ["admin", email]:
            make_admin(email)
        case ["demo"]:
            demo()
        case _:
            sys.exit(__doc__)
