"""Why a lead is hot, warm or cold, and what to do next. Fixed rules, so no AI cost.

The points match score_lead() in the voice agent's leads.py. Change both together.
"""

INTENT_POINTS = {"booking_requested": 60, "details_requested": 35, "callback": 30}
NO_FOLLOW_UP = {"declined", "do_not_contact", "wrong_number"}
REASONS = {
    "booking_requested": "They want to book",
    "details_requested": "They asked for details",
    "callback": "They asked for a later call",
    "declined": "They said they aren't interested",
    "do_not_contact": "They asked not to be contacted again",
    "wrong_number": "It was a wrong number",
}


PRODUCTS = {"shed", "mezzanine", "cutting", "tank", "fabrication"}


def score(intent: str, concern: str, whatsapp: bool) -> tuple[int, str]:
    if intent in NO_FOLLOW_UP:
        return 0, "cold"
    points = INTENT_POINTS.get(intent, 0) + 25 * whatsapp + 10 * (concern not in {"", "other"})
    return points, "hot" if points >= 70 else "warm" if points >= 35 else "cold"


def rationale(intent: str, concern: str, whatsapp: bool) -> str:
    if intent in NO_FOLLOW_UP:
        return f"{REASONS[intent]}, so this lead scores 0."
    if intent == "hung_up":
        return "They hung up before the conversation started, so there is nothing to score."
    parts = []
    if intent in INTENT_POINTS:
        parts.append(f"{REASONS[intent]} (+{INTENT_POINTS[intent]})")
    if whatsapp:
        parts.append("agreed to WhatsApp messages (+25)")
    if concern not in {"", "other"}:
        parts.append("told us what they need (+10)" if concern in PRODUCTS else "shared a clear worry (+10)")
    if not parts:
        return "The call ended before they said what they want, so there is little to score yet."
    text = parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
    return f"{text[0].upper()}{text[1:]}. Hot starts at 70 points and warm at 35."


def next_step(intent: str, whatsapp: bool, number: str, plan: bool = False, meets: bool = False) -> tuple[str, str]:
    channel = "They didn't agree to WhatsApp, so call them."
    if whatsapp:
        channel = "They agreed to WhatsApp, so send it there."
        if not number:
            channel = "They agreed to WhatsApp, but this call has no phone number."
    return {
        "booking_requested": ("Confirm the meeting", "Message or call them with the day and time.")
        if meets
        else ("Send the payment link", channel),
        "details_requested": ("Send their growth plan" if plan else "Share the details they asked for", channel),
        "callback": ("Call them back", "Check the conversation for a time that suits them."),
        "declined": ("No follow-up needed", "They weren't interested this time."),
        "do_not_contact": ("Don't contact them again", "We won't call this number again."),
        "hung_up": ("Try them again later", "They hung up early, so call at another time or message them yourself."),
        "wrong_number": ("Check this number", "Correct it or delete it in Contacts."),
    }.get(intent, ("Call to find out what they need", "The call ended before they said."))
