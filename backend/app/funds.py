"""Whether the services behind the calls still have money.

Only Plivo for now: the voice service has no API that tells its balance."""

import logging
import os
import threading
import time
import urllib.error
from datetime import datetime

from .calling import Plivo, Settings
from .db import now

log = logging.getLogger("funds")

PLIVO_LOW = float(os.getenv("PLIVO_LOW_DOLLARS", "2"))
KEEP = 5 * 60  # seconds an answer is used before asking again

NAMES = {"plivo": "Plivo"}
MESSAGES = {
    ("plivo", "out"): "Plivo has no money left, so calls can't be made or received. Top it up.",
    ("plivo", "low"): "Plivo has only {left} left. Top it up before calls stop.",
    ("plivo", "key"): "Plivo refused our login, so calls can't be made. Check its keys on the server.",
}


def check_plivo(settings: Settings) -> tuple[str, str]:
    if not (settings.auth_id and settings.auth_token):
        return "off", ""
    plivo = Plivo(settings)
    try:
        found = plivo._send(plivo.account + "/")
        dollars = float(found["cash_credits"])
    except urllib.error.HTTPError as error:
        return ("key" if error.code in (401, 403) else "unknown"), ""
    except (OSError, ValueError, KeyError, TypeError):
        return "unknown", ""
    left = f"${dollars:,.2f}"
    if found.get("billing_mode") == "postpaid":  # billed later, so it can't run out
        return "ok", left
    if dollars < 0.05:
        return "out", left
    return ("low" if dollars < PLIVO_LOW and not found.get("auto_recharge") else "ok"), left


class Funds:
    """Remembers the last answers, so opening a page doesn't ask again each time."""

    def __init__(self):
        self.lock = threading.Lock()
        self.last: dict[str, tuple[float, datetime, str, str]] = {}  # when it runs out, checked at, state, left

    def look(self, settings: Settings, fresh: bool = False) -> list[dict]:
        checks = {"plivo": lambda: check_plivo(settings)}
        with self.lock:
            due = [key for key in checks if fresh or key not in self.last or self.last[key][0] < time.monotonic()]
            for key in due:
                state, left = checks[key]()
                self.last[key] = (time.monotonic() + KEEP, now(), state, left)
                if state not in ("ok", "off"):
                    log.warning("%s: %s", NAMES[key], state)
            return [
                {"key": key, "name": NAMES[key], "state": state, "left": left, "at": at,
                 "message": MESSAGES.get((key, state), "").format(left=left)}
                for key, (_, at, state, left) in ((key, self.last[key]) for key in checks)
            ]  # fmt: skip
