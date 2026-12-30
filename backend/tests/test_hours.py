from datetime import datetime

import pytest

from app import calling, main
from app.db import Account


@pytest.mark.parametrize(
    "hour, minute, is_open",
    [(0, 0, False), (9, 59, False), (10, 0, True), (18, 59, True), (19, 0, False), (23, 0, False)],
)
def test_calls_start_only_from_10_am_to_7_pm_in_india(monkeypatch, hour, minute, is_open):
    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            assert tz == calling.IST
            return cls(2026, 12, 29, hour, minute, tzinfo=tz)

    monkeypatch.setattr(calling, "datetime", Clock)
    settings = calling.Settings(any_time=frozenset({1}))
    assert settings.open_now(Account(id=2)) is is_open
    assert settings.open_now(Account(id=1))  # a demo account
    own = Account(id=1, call_from=9 * 60 + 30, call_until=19 * 60 + 30)  # an admin chose 9:30 am to 7:30 pm
    assert settings.open_now(own) is ((9, 30) <= (hour, minute) < (19, 30))


def test_admin_sets_an_accounts_hours(db, admin, account, monkeypatch):
    monkeypatch.setattr(main, "call_settings", calling.Settings())  # not this computer's own settings
    path, plain = "/api/admin/accounts/1", lambda: account.get("/api/contacts").json()["calling"]
    assert (plain()["start_hour"], plain()["end_hour"]) == (10, 19)
    assert admin.get(path).json()["hours"] == {"own": False, "usual": [10, 19]}
    assert admin.patch(path, json={"call_hours": {"start": 9.5, "end": 20}}).status_code == 200
    assert (plain()["start_hour"], plain()["end_hour"]) == (9.5, 20) and admin.get(path).json()["hours"]["own"]
    assert admin.get("/api/admin/accounts/2").json()["calling"]["start_hour"] == 10  # only this account
    admin.patch(path, json={"can_call": True})
    assert plain()["start_hour"] == 9.5  # not sent, so not changed
    assert admin.patch(path, json={"call_hours": {"start": 12, "end": 12}}).status_code == 400
    for wrong in ({"start": 9.2, "end": 12}, {"start": -1, "end": 12}, {"start": 9, "end": 25}, {"start": 9}):
        assert admin.patch(path, json={"call_hours": wrong}).status_code == 422
    assert account.patch(path, json={"call_hours": None}).status_code == 404
    admin.patch(path, json={"call_hours": None})
    assert plain()["start_hour"] == 10
