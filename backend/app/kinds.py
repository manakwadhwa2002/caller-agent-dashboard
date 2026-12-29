"""The agents an admin can link to an account.

An agent brings its own contact form, Excel template and download. To add one, add an entry to
KINDS, and its conversation to the voice agent's choose_script(). Name, phone, agreed and notes
are on every form. has_script says whether that conversation exists yet: without it, the
account can collect contacts but not call them.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Field:
    key: str
    label: str
    hint: str
    width: int = 22
    limit: int = 80


@dataclass(frozen=True)
class Kind:
    label: str
    about: str  # shown to the admin
    voice: str
    person: str  # what to call one contact
    people: str
    name_label: str
    has_script: bool
    fields: tuple[Field, ...] = ()
    concerns: tuple[str, ...] = ("other",)  # keys of CONCERN in main.py
    makes_plan: bool = False  # each lead can get its own growth plan PDF


KINDS = {
    "school": Kind(
        label="School agent",
        about="Talks to parents about their child's exams and invites them to a counselling session.",
        voice="Aarti",
        person="parent",
        people="parents",
        name_label="Parent name",
        has_script=True,
        fields=(
            Field("child_name", "Child name", "The call sounds more personal with it."),
            Field("grade", "Class", "For example 10.", 10, 20),
        ),
        concerns=("stress", "digital", "revision", "other"),
    ),
    "growth": Kind(
        label="School growth agent",
        about="Talks to schools about admissions, books a meeting and prepares a growth plan.",
        voice="Shubh",
        person="school",
        people="schools",
        name_label="Contact name",
        has_script=True,
        fields=(
            Field("school_name", "School name", "Printed on their growth plan.", 34, 90),
            Field("admissions", "Admissions a year", "Their usual number, for example 130.", 18, 6),
        ),
        concerns=("admissions", "enquiries", "front_office", "other"),
        makes_plan=True,
    ),
    "office": Kind(
        label="Office agent",
        about="Collects contacts for an office. Its conversation isn't written yet.",
        voice="",
        person="person",
        people="people",
        name_label="Name",
        has_script=False,
        fields=(
            Field("company", "Company", "Where they work."),
            Field("purpose", "Reason for the call", "For example: visit on Friday.", 34, 120),
        ),
    ),
    "general": Kind(
        label="General agent",
        about="Collects contacts of any kind. Its conversation isn't written yet.",
        voice="",
        person="person",
        people="people",
        name_label="Name",
        has_script=False,
    ),
}


def kind_json(key: str) -> dict:
    kind = KINDS[key]
    return {
        "key": key,
        "label": kind.label,
        "about": kind.about,
        "voice": kind.voice,
        "person": kind.person,
        "people": kind.people,
        "name_label": kind.name_label,
        "has_script": kind.has_script,
        "concerns": ["", *kind.concerns],
        "makes_plan": kind.makes_plan,
        "fields": [{"key": f.key, "label": f.label, "limit": f.limit} for f in kind.fields],
    }
