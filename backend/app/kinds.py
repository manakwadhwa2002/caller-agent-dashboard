"""The agents that can be put on a phone number, and the types of account.

An agent is what talks on a number. To add one, add an entry to AGENTS, and its conversation to
the voice agent's choose_script(). It brings its own fields for the contact form, the Excel
template and the download. Name, phone, agreed and notes are on every form. An account with
several agents gets one form with all their fields.

A type (school, office...) only groups accounts. It picks the form until a number is linked.
"""

from dataclasses import dataclass, replace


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
    fields: tuple[Field, ...] = ()
    concerns: tuple[str, ...] = ("other",)  # keys of CONCERN in main.py
    meets: bool = False  # what they book is a call or meeting, not a paid session
    makes_plan: bool = False  # each lead can get its own growth plan PDF
    about: str = ""  # shown to the admin
    voice: str = ""


AGENTS = {
    "school": Kind(
        label="School agent",
        about="Talks to parents about their child's exams and invites them to a counselling session.",
        voice="Aarti",
        person="parent",
        people="parents",
        name_label="Parent name",
        fields=(
            Field("child_name", "Child name", "The call sounds more personal with it."),
            Field("grade", "Class", "For example 10.", 10, 20),
        ),
        concerns=("stress", "digital", "revision", "other"),
    ),
    "growth": Kind(
        label="School growth agent",
        about="Talks to schools about admissions, books a meeting and prepares a growth plan.",
        voice="Aarti",
        person="school",
        people="schools",
        name_label="Contact name",
        fields=(
            Field("school_name", "School name", "Printed on their growth plan.", 34, 90),
            Field("admissions", "Admissions a year", "Their usual number, for example 130.", 18, 6),
        ),
        concerns=("admissions", "enquiries", "front_office", "other"),
        makes_plan=True,
        meets=True,
    ),
    "front_desk": Kind(
        label="Front desk agent",
        about="Front desk of a steel shed and fabrication company. Notes what people need and arranges an expert call.",
        voice="Aarti",
        person="customer",
        people="customers",
        name_label="Contact name",
        fields=(
            Field("company", "Company", "Where they work."),
            Field("requirement", "What they need", "For example: godown shed. She mentions it on the call.", 34, 80),
            Field("city", "City", "Where the site is."),
        ),
        concerns=("shed", "mezzanine", "cutting", "tank", "fabrication", "other"),
        meets=True,
    ),
    "learning": Kind(
        label="Learning program agent",
        about="Calls parents about a memory and study skills program for children, and offers a free demo link.",
        voice="Aarti",
        person="parent",
        people="parents",
        name_label="Parent name",
        fields=(
            Field("child_name", "Child name", "The call opens with it."),
            Field("relation", "Relation to the child", "Mother, Father or another relation.", 22, 30),
            Field("grade", "Class", "For example 7.", 10, 20),
        ),
        concerns=("memory", "stress", "revision", "digital", "skills", "other"),
        meets=True,
    ),
}

TYPES = {"school": "School", "office": "Office", "general": "Other"}
BLANK = Kind(label="", person="person", people="people", name_label="Name")
FORMS = {
    "school": AGENTS["school"],
    "office": replace(
        BLANK,
        fields=(
            Field("company", "Company", "Where they work."),
            Field("purpose", "Reason for the call", "For example: visit on Friday.", 34, 120),
        ),
    ),
    "general": BLANK,
}


def form_for(agents: list[str], account_type: str) -> Kind:
    """The words and contact form for an account of this type with these agents."""
    kinds = [AGENTS[agent] for agent in agents]
    if len(kinds) < 2:
        return kinds[0] if kinds else FORMS[account_type]
    fields = {field.key: field for kind in kinds for field in kind.fields}
    return replace(BLANK, fields=tuple(fields.values()))


def agent_json(key: str) -> dict:
    kind = AGENTS[key]
    return kind_words(kind) | {"key": key, "about": kind.about, "voice": kind.voice}


def kind_words(kind: Kind) -> dict:
    return {
        "label": kind.label,
        "person": kind.person,
        "people": kind.people,
        "name_label": kind.name_label,
        "concerns": ["", *kind.concerns],
        "makes_plan": kind.makes_plan,
        "fields": [{"key": f.key, "label": f.label, "limit": f.limit} for f in kind.fields],
    }
