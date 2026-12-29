"""Passwords, login sessions and the login attempt limit."""

import hashlib
import hmac
import secrets
from datetime import timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .db import LoginFailure, LoginSession, PasswordLink, User, now

SESSION_HOURS = 12
MIN_PASSWORD = 10


def _scrypt(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=2**26)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${_scrypt(password, salt).hex()}"


def check_password(password: str, stored: str) -> bool:
    salt, digest = stored.split("$")
    return hmac.compare_digest(_scrypt(password, bytes.fromhex(salt)).hex(), digest)


# Checked when the email is unknown, so both cases take the same time.
DUMMY_HASH = hash_password(secrets.token_hex(8))


def temporary_password() -> str:
    return secrets.token_urlsafe(9)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def start_session(db: Session, user: User) -> str:
    db.execute(delete(LoginSession).where(LoginSession.expires_at < now()))
    token = secrets.token_urlsafe(32)
    expires = now() + timedelta(hours=SESSION_HOURS)
    db.add(LoginSession(token_hash=digest(token), user_id=user.id, expires_at=expires))
    return token


def session_user(db: Session, token: str | None) -> User | None:
    if not token:
        return None
    session = db.get(LoginSession, digest(token))
    if not session or session.expires_at < now():
        return None
    user = db.get(User, session.user_id)
    if user and user.account and not user.account.active:
        return None
    return user


def end_session(db: Session, token: str | None):
    if token:
        db.execute(delete(LoginSession).where(LoginSession.token_hash == digest(token)))


def end_all_sessions(db: Session, user: User):
    db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))


MAX_FAILURES = 15
FAILURE_WINDOW = timedelta(minutes=15)


def too_many_failures(db: Session, key: str, limit: int = MAX_FAILURES) -> bool:
    db.execute(delete(LoginFailure).where(LoginFailure.at < now() - FAILURE_WINDOW))
    count = select(func.count()).select_from(LoginFailure).where(LoginFailure.key == key)
    return db.scalar(count) >= limit


def note_failure(db: Session, key: str):
    db.add(LoginFailure(key=key[:210]))


def clear_failures(db: Session, key: str):
    db.execute(delete(LoginFailure).where(LoginFailure.key == key))


def password_link(db: Session, user: User, hours: int) -> str:
    """A token for one password change. Only its hash is stored."""
    db.execute(delete(PasswordLink).where(PasswordLink.expires_at < now()))
    token = secrets.token_urlsafe(32)
    db.add(PasswordLink(token_hash=digest(token), user_id=user.id, expires_at=now() + timedelta(hours=hours)))
    return token


def use_password_link(db: Session, token: str, password: str) -> User | None:
    """Sets the password, then ends every link and login this person had."""
    link = db.get(PasswordLink, digest(token), with_for_update=True)
    if not link or link.expires_at < now():
        return None
    user = db.get(User, link.user_id)
    user.password_hash, user.must_change_password = hash_password(password), False
    db.execute(delete(PasswordLink).where(PasswordLink.user_id == user.id))
    end_all_sessions(db, user)
    clear_failures(db, user.email)
    return user
