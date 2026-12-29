"""The Admission Growth Plan PDF, filled in for one school.

The design is a finished PDF with the school's details left out. It holds business details, so
it stays out of this public repository: put it at backend/private/growth_plan.pdf, or give
another place in PLAN_PDF. This file writes the missing words on top.
"""

import io
import os
from pathlib import Path

from pypdf import PdfReader, PdfWriter
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

HERE = Path(__file__).parent
PDF = Path(os.getenv("PLAN_PDF") or HERE.parent / "private/growth_plan.pdf")
FEE = int(os.getenv("PLAN_FEE") or 0)  # what a new plan starts with
WIDTH, HEIGHT = 810, 1146
REGULAR, SEMIBOLD, BOLD = "DMSans-Regular", "DMSans-SemiBold", "DMSans-Bold"
for font in (REGULAR, SEMIBOLD, BOLD):
    pdfmetrics.registerFont(TTFont(font, HERE / f"fonts/{font}.ttf"))


def can_write(text: str) -> bool:
    """The font has English letters only, so a name in Hindi script would come out as boxes."""
    known = pdfmetrics.getFont(REGULAR).face.charToGlyph
    return all(ord(letter) in known for letter in text)


def rupees(amount: int) -> str:
    """5000 -> ₹5,000 and 150000 -> ₹1,50,000."""
    digits = str(amount)
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while head:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return "₹" + ",".join([*groups, tail])


def _wrap(text: str, font: str, size: float, width: float) -> list[str]:
    lines = [""]
    for word in text.split():
        longer = f"{lines[-1]} {word}".strip()
        if pdfmetrics.stringWidth(longer, font, size) <= width or not lines[-1]:
            lines[-1] = longer
        else:
            lines.append(word)
    return lines


def make(school: str, admissions: int, fee: int) -> bytes:
    page = io.BytesIO()
    canvas = Canvas(page, pagesize=(WIDTH, HEIGHT))

    def write(x: float, y: float, text: str, font: str, size: float, color: str) -> float:
        """Writes at x, y points from the top left. Returns where the text ends."""
        canvas.setFont(font, size)
        canvas.setFillColor(HexColor(color))
        canvas.drawString(x, HEIGHT - y, text)
        return x + pdfmetrics.stringWidth(text, font, size)

    # Under the title: the school's name, then the tagline if there is room for it.
    title, size, tagline = school.upper(), 15.8, "Strategic Partnership for Admission Acceleration"
    while pdfmetrics.stringWidth(title, SEMIBOLD, size) > 635:
        size -= 0.2
    end = write(131, 197.2, title, SEMIBOLD, size, "#ffffff")
    if end + 27 + pdfmetrics.stringWidth(tagline, REGULAR, 14.2) <= 768:
        write(end + 12, 197.2, "|", REGULAR, 14.2, "#c6d5ec")
        write(end + 27, 197.2, tagline, REGULAR, 14.2, "#c6d5ec")

    purpose = (
        "To drive qualified student footfall, streamline enquiry conversions, and rapidly accelerate "
        f"new student admissions for {school} through end-to-end marketing intervention and "
        "operational support valid through 31st March."
    )
    size, gap = 14.6, 20.6
    while len(lines := _wrap(purpose, REGULAR, size, 543)) * gap > 63:
        size, gap = size - 0.2, gap - 0.3
    for number, line in enumerate(lines):
        write(225, 273.8 + number * gap, line, REGULAR, size, "#24365a")

    end = write(258, 957, f"{admissions:,}", SEMIBOLD, 69, "#ffffff")
    write(end + 6, 957, "admissions/year.", SEMIBOLD, 15, "#bfddfa")
    write(261, 982.5, f"For admissions exceeding {admissions:,} this year, a", REGULAR, 11.4, "#e6f0fb")
    write(261, 999, "mutually agreed post-threshold fee will be", REGULAR, 11.4, "#e6f0fb")
    write(550.6, 897.8, rupees(fee), SEMIBOLD, 15, "#ffffff")
    canvas.save()

    writer = PdfWriter(clone_from=PdfReader(PDF))
    writer.pages[0].merge_page(PdfReader(page).pages[0])
    writer.add_metadata({"/Title": f"Admission Growth Plan for {school}"})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()
