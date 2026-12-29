"""Types of account. Each has its own contact form, Excel template and download.

To add a type, add an entry to KINDS. Name, phone, agreed and notes are in every type.
has_script says whether the voice agent has a conversation written for it. Without one, the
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
        "person": kind.person,
        "people": kind.people,
        "name_label": kind.name_label,
        "has_script": kind.has_script,
        "concerns": ["", *kind.concerns],
        "makes_plan": kind.makes_plan,
        "fields": [{"key": f.key, "label": f.label, "limit": f.limit} for f in kind.fields],
    }
