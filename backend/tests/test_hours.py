from datetime import datetime

import pytest

from app import calling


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
    assert settings.open_now(2) is is_open
    assert settings.open_now(1)  # a demo account
