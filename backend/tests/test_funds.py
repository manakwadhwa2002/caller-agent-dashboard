import io
import json
import urllib.error
import urllib.request

import pytest

from app import funds, main
from app.calling import Settings

LOGIN = Settings(auth_id="id", auth_token="token")


def refuse(code):
    def reply(request, timeout):
        raise urllib.error.HTTPError(request.full_url, code, "no", {}, io.BytesIO(b"{}"))

    return reply


@pytest.fixture
def web(monkeypatch):
    """Answers instead of the internet."""

    def answer(reply):
        monkeypatch.setattr(urllib.request, "urlopen", reply)

    return answer


@pytest.mark.parametrize(
    "account, state",
    [
        ({"cash_credits": "9.41"}, "ok"),
        ({"cash_credits": "1.50"}, "low"),
        ({"cash_credits": "1.50", "auto_recharge": True}, "ok"),
        ({"cash_credits": "0.00"}, "out"),
        ({"cash_credits": "-3"}, "out"),
        ({"cash_credits": "0", "billing_mode": "postpaid"}, "ok"),
        ({"cash_credits": None}, "unknown"),
        ({}, "unknown"),
    ],
)
def test_plivo_balance(web, account, state):
    web(lambda request, timeout: io.BytesIO(json.dumps(account).encode()))
    assert funds.check_plivo(LOGIN)[0] == state


def test_plivo_refuses(web):
    # Busy or broken isn't the same as a wrong key
    for code, state in {401: "key", 429: "unknown", 500: "unknown"}.items():
        web(refuse(code))
        assert funds.check_plivo(LOGIN)[0] == state
    assert funds.check_plivo(Settings()) == ("off", "")


def test_admins_see_who_is_out_of_money(admin, account, monkeypatch):
    asked = []
    monkeypatch.setattr(main, "money", funds.Funds())
    monkeypatch.setattr(funds, "check_plivo", lambda settings: asked.append("plivo") or ("low", "$1.20"))
    url = "/api/admin/funds"
    [plivo] = admin.get(url).json()
    assert plivo["state"] == "low" and "only $1.20 left" in plivo["message"]
    admin.get(url)
    assert len(asked) == 1  # remembered
    admin.post(url)
    assert len(asked) == 2  # asked again, as after a recharge
    assert account.get(url).status_code == 404 and account.post(url).status_code == 404
