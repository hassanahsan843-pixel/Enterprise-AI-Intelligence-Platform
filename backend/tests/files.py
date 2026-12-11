"""Builds small real documents in every accepted format."""

import io
import zipfile
from email.message import EmailMessage
from pathlib import Path

SENTENCE = "Employees request annual leave from their manager two weeks in advance."


def pdf(path: Path, pages: int = 3, password: str | None = None, columns: bool = False) -> Path:
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen import canvas

    encrypt = StandardEncryption(password) if password else None
    page = canvas.Canvas(str(path), encrypt=encrypt)
    for number in range(1, pages + 1):
        page.setFont("Helvetica", 9)
        page.drawString(72, 810, "ACME Employee Handbook")
        page.drawString(300, 30, f"Page {number}")
        page.setFont("Helvetica-Bold", 18)
        page.drawString(72, 750, f"Section {number} Leave")
        page.setFont("Helvetica", 10)
        if columns:
            for row in range(30):
                page.drawString(40, 700 - row * 14, f"left column line {row} about holidays")
                page.drawString(330, 700 - row * 14, f"right column line {row} about payroll")
        else:
            for row in range(5):
                page.drawString(72, 700 - row * 14, f"{SENTENCE} Rule {number}.{row}.")
        page.showPage()
    page.save()
    return path


def scanned_pdf(path: Path) -> Path:
    """A PDF that is only a picture of text."""
    _picture().save(path, "PDF", resolution=200)
    return path


def _picture():  # type: ignore[no-untyped-def]
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1600, 600), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.load_default(size=48)
    draw.text((80, 100), "Travel expenses need a receipt.", fill="black", font=font)
    draw.text((80, 220), "Claims are paid monthly.", fill="black", font=font)
    return image


def png(path: Path) -> Path:
    _picture().save(path, "PNG")
    return path


def docx(path: Path, body: str = SENTENCE) -> Path:
    import docx as library

    document = library.Document()
    document.add_heading("Employee Handbook", level=1)
    document.add_heading("Annual Leave", level=2)
    document.add_paragraph(body)
    table = document.add_table(rows=2, cols=2)
    for row, values in enumerate((("Grade", "Days"), ("Staff", "25"))):
        for column, value in enumerate(values):
            table.cell(row, column).text = value
    document.save(str(path))
    return path


def pptx(path: Path) -> Path:
    from pptx import Presentation

    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[1])
    slide.shapes.title.text = "Quarterly Review"
    slide.placeholders[1].text = "Revenue grew in every region."
    slide.notes_slide.notes_text_frame.text = "Mention the new office."
    presentation.save(str(path))
    return path


def xlsx(path: Path) -> Path:
    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Budget"
    sheet.append(["Department", "Amount"])
    for index in range(200):
        sheet.append([f"Team {index}", index * 100])
    workbook.save(path)
    return path


def text(path: Path, content: str) -> Path:
    path.write_text(content, encoding="utf-8")
    return path


def csv(path: Path) -> Path:
    return text(path, "name,city\nAisha,Lahore\nBo,Oslo\n")


def html(path: Path) -> Path:
    return text(
        path,
        "<html><head><script>steal()</script></head><body><nav>Menu</nav>"
        f"<h1>Policy</h1><p>{SENTENCE}</p><ul><li>One item</li></ul></body></html>",
    )


def markdown(path: Path) -> Path:
    return text(path, f"# Guide\n\n## Leave\n\n{SENTENCE}\n\n<script>x()</script>\n")


def txt(path: Path) -> Path:
    return text(path, f"{SENTENCE}\n\nSecond paragraph about the office.")


def eml(path: Path) -> Path:
    message = EmailMessage()
    message["Subject"] = "Office closure"
    message["From"] = "hr@acme.example"
    message.set_content("The office is closed on Friday.")
    path.write_bytes(bytes(message))
    return path


def zip_bomb(path: Path) -> Path:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", b"0" * (200 * 1024 * 1024))
    path.write_bytes(buffer.getvalue())
    return path


# The standard antivirus test string, assembled so this source file is not itself flagged.
EICAR = "X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-" + "STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"

SAMPLES = {
    "pdf": (pdf, "annual leave"),
    "scanned.pdf": (scanned_pdf, "receipt"),
    "docx": (docx, "annual leave"),
    "pptx": (pptx, "Revenue grew"),
    "xlsx": (xlsx, "Team 150"),
    "csv": (csv, "Lahore"),
    "html": (html, "annual leave"),
    "md": (markdown, "annual leave"),
    "txt": (txt, "annual leave"),
    "eml": (eml, "closed on Friday"),
    "png": (png, "receipt"),
}


def sample(folder: Path, name: str) -> Path:
    build, _ = SAMPLES[name]
    return build(folder / f"sample.{name}")  # type: ignore[operator]
