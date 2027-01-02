"""The contacts template, reading a filled template, and the leads download."""

import io
import re
import zipfile
from datetime import datetime

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .kinds import Kind

MAX_BYTES = 5 * 1024 * 1024
MAX_UNZIPPED = 60 * 1024 * 1024
MAX_ROWS = 5000
MAX_CELL = 32000  # Excel's own limit is 32,767

AGREED = "Agreed to be called"


def columns(kind: Kind) -> list[tuple[str, str, int, int, str]]:
    """(heading, field, width, longest text, how to fill it)"""
    return [
        (kind.name_label, "name", 24, 80, "The name the agent will use."),
        ("Phone", "phone", 18, 30, "Required. 10-digit Indian mobile number. +91 or 0 in front is fine."),
        *((f.label, f.key, f.width, f.limit, f.hint) for f in kind.fields),
        (
            AGREED,
            "agreed",
            22,
            10,
            "Yes if they asked for or agreed to a call. We only call people with Yes.",
        ),
        ("Notes", "notes", 40, 300, "Only you see this."),
    ]


FONT = Font(name="Arial", size=11)
BOLD = Font(name="Arial", size=11, bold=True)
HEAD = Font(name="Arial", size=11, bold=True, color="FFFFFF")
HEAD_FILL = PatternFill("solid", fgColor="111113")


class BadFile(ValueError):
    """The message is shown to the user."""


def clean_phone(value) -> str:
    """Any common way of writing an Indian mobile number -> +91XXXXXXXXXX, or ''."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = re.sub(r"[\s\-().]", "", str(value if value is not None else ""))
    match = re.fullmatch(r"(?:\+?91|0091|0)?([6-9]\d{9})", text)
    return f"+91{match[1]}" if match else ""


def _text(value, limit: int) -> str:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = "".join(c if c.isprintable() else " " for c in str(value if value is not None else ""))
    return " ".join(text.split())[:limit]


def _header(sheet, headings: list[str], widths: list[int]):
    for column, (heading, width) in enumerate(zip(headings, widths, strict=True), 1):
        cell = sheet.cell(1, column, heading)
        cell.font, cell.fill = HEAD, HEAD_FILL
        cell.alignment = Alignment(vertical="center")
        sheet.column_dimensions[cell.column_letter].width = width
    sheet.row_dimensions[1].height = 24
    sheet.freeze_panes = "A2"


def _save(book: Workbook) -> bytes:
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def template(kind: Kind) -> bytes:
    book = Workbook()
    sheet = book.active
    sheet.title = "Contacts"
    every = columns(kind)
    _header(sheet, [c[0] for c in every], [c[2] for c in every])
    phone = "B"
    agreed = get_column_letter([c[1] for c in every].index("agreed") + 1)
    for row in range(2, 502):  # keeps Excel from turning numbers into 9.1E+11
        sheet[f"{phone}{row}"].number_format = "@"
    choice = DataValidation(type="list", formula1='"Yes,No"', allow_blank=True)
    sheet.add_data_validation(choice)
    choice.add(f"{agreed}2:{agreed}{MAX_ROWS + 1}")

    guide = book.create_sheet("How to fill")
    guide.column_dimensions["A"].width = 24
    guide.column_dimensions["B"].width = 78
    sample = {"name": "Sunita Sharma", "phone": "98XXXXXX10", "agreed": "Yes", "notes": "Asked for a call"}
    sample |= {
        "child_name": "Aarav",
        "relation": "Mother",
        "grade": "10",
        "company": "Sharma Traders",
        "purpose": "Visit on Friday",
        "school_name": "New Era School",
        "admissions": "120",
        "requirement": "Godown shed",
        "city": "Ambala",
    }
    rows = [
        ("Column", "What to write"),
        *((c[0], c[4]) for c in every),
        ("", ""),
        ("Where to type", "Fill the Contacts sheet from row 2. Only Phone is required."),
        ("Limit", f"Up to {MAX_ROWS:,} rows and 5 MB in one file."),
        ("Same number again", "Uploading a number you already have updates that contact."),
        ("", ""),
        ("Example", " | ".join(sample.get(c[1], "") for c in every)),
    ]
    for index, (left, right) in enumerate(rows, 1):
        guide.cell(index, 1, left).font = BOLD
        guide.cell(index, 2, right).font = BOLD if index == 1 else FONT
    return _save(book)


def read_contacts(data: bytes, kind: Kind) -> tuple[list[dict], list[tuple[int, str]]]:
    """(good rows, [(row number, why it was skipped)])"""
    if len(data) > MAX_BYTES:
        raise BadFile("This file is larger than 5 MB. Split it into smaller files.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            if sum(item.file_size for item in archive.infolist()) > MAX_UNZIPPED:
                raise BadFile("This file is too large to open. Split it into smaller files.")
        book = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except BadFile:
        raise
    except Exception:
        raise BadFile("This isn't an Excel file we can open. Save it as .xlsx and try again.")

    try:
        sheet = book["Contacts"] if "Contacts" in book.sheetnames else book.worksheets[0]
        if hasattr(sheet, "reset_dimensions"):
            sheet.reset_dimensions()  # some apps write a wrong sheet size
        rows = sheet.iter_rows(values_only=True)
        headings = [_text(cell, 60).lower() for cell in next(rows, ())]
        if "phone" not in headings:
            raise BadFile("There is no Phone column. Use our template's headings.")
        where = {
            field: (headings.index(name.lower()), limit)
            for name, field, _, limit, _ in columns(kind)
            if name.lower() in headings
        }

        good: list[dict] = []
        skipped: list[tuple[int, str]] = []
        seen: dict[str, int] = {}
        for number, row in enumerate(rows, 2):
            if all(cell is None or not str(cell).strip() for cell in row):
                continue
            if len(good) + len(skipped) >= MAX_ROWS:
                raise BadFile(f"This file has more than {MAX_ROWS:,} rows. Split it and try again.")
            item = {field: row[index] if index < len(row) else None for field, (index, _) in where.items()}
            phone = clean_phone(item["phone"])
            fields = {f: _text(item.get(f), where[f][1]) for f in where if f != "phone"}
            agreed = fields.pop("agreed", "").lower()
            if not phone:
                shown = _text(item["phone"], 20)
                why = f"{shown} isn't a 10-digit mobile number" if shown else "Phone is empty"
                skipped.append((number, why))
            elif phone in seen:
                skipped.append((number, f"Same phone number as row {seen[phone]}"))
            elif agreed not in {"yes", "y", "no", "n", ""}:
                skipped.append((number, f"{AGREED} must be Yes or No"))
            else:
                seen[phone] = number
                good.append(
                    {
                        "phone": phone,
                        "name": fields.pop("name", ""),
                        "notes": fields.pop("notes", ""),
                        "agreed": agreed.startswith("y") if agreed else None,  # None: not answered
                        "details": {key: value for key, value in fields.items() if value},
                    }
                )
    except BadFile:
        raise
    except Exception:
        raise BadFile("This Excel file is damaged. Open it, save it again and retry.")
    finally:
        book.close()
    if not good and not skipped:
        raise BadFile("The Contacts sheet is empty. Fill it from row 2 and upload again.")
    return good, skipped


def leads_file(rows: list[list], kind: Kind) -> bytes:
    headings = [
        ("Date and time (IST)", 21), ("Status", 14), ("Score", 8), (kind.name_label, 22),
        *((f.label, f.width) for f in kind.fields), ("Phone", 17), ("What they want", 20),
        ("Main concern", 16), ("Agreed to WhatsApp", 20), ("WhatsApp number", 18),
        ("Summary", 60), (f"What the {kind.person} said", 70), ("Full conversation", 80),
        ("Call length (seconds)", 21), ("Who hung up", 30), ("Credits used", 13), ("Followed up", 13),
        ("Your note", 40),
    ]  # fmt: skip
    book = Workbook()
    sheet = book.active
    sheet.title = "Leads"
    _header(sheet, [h[0] for h in headings], [h[1] for h in headings])
    for index, row in enumerate(rows, 2):
        for column, value in enumerate(row, 1):
            cell = sheet.cell(index, column)
            if isinstance(value, str):
                # Control characters break the file. "=..." must stay text, not run as a formula.
                value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", value)[:MAX_CELL]
                cell.value = value
                if value:
                    cell.data_type = "s"
            else:
                cell.value = value
            if isinstance(value, datetime):
                cell.number_format = "dd-mmm-yyyy hh:mm"
            cell.font = FONT
            cell.alignment = Alignment(vertical="top", wrap_text=headings[column - 1][1] >= 40)
        sheet.row_dimensions[index].height = 60
    sheet.auto_filter.ref = sheet.dimensions
    return _save(book)
