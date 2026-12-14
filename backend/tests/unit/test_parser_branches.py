"""Parser branches the format tests do not reach: e-mail attachments, legacy encodings,
tables, page layout and how failures are reported to the worker."""

import io
import json
import sys
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import pytest

from app.ingestion import parsers
from tests import files


def _email(path: Path, attachments: list[tuple[str, bytes]]) -> Path:
    message = EmailMessage()
    message["Subject"] = "Policy update"
    message["From"] = "hr@acme.example"
    message.set_content("See the attached policy.")
    for name, data in attachments:
        message.add_attachment(data, maintype="application", subtype="octet-stream", filename=name)
    path.write_bytes(bytes(message))
    return path


def test_email_attachments_are_read(tmp_path: Path) -> None:
    docx = files.docx(tmp_path / "policy.docx", "Remote work is allowed two days a week.")
    path = _email(
        tmp_path / "m.eml",
        [
            ("policy.docx", docx.read_bytes()),
            ("notes.txt", b"Bring your badge."),
            ("logo.png", b"\x89PNG not parsed"),
            ("broken.pdf", b"%PDF-1.4 broken"),
            ("../../etc/passwd.txt", b"name is cleaned"),
        ],
    )
    result = parsers.parse("eml", path)
    text = "\n".join(b["text"] for b in result["blocks"])
    assert "See the attached policy." in text
    assert "Remote work is allowed two days a week." in text
    assert "Attachment: notes.txt" in text and "Bring your badge." in text
    attachments = {a["name"]: a for a in result["metadata"]["attachments"]}
    assert attachments["logo.png"]["skipped"] == "unsupported_type"
    assert attachments["broken.pdf"]["skipped"] == "corrupt_file"
    assert "passwd.txt" in attachments  # no directory parts survive


def test_email_attachment_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(parsers, "MAX_ATTACHMENTS", 1)
    monkeypatch.setattr(parsers, "MAX_ATTACHMENT_BYTES", 10)
    path = _email(
        tmp_path / "m.eml", [("a.txt", b"short"), ("b.txt", b"second"), ("c.txt", b"x" * 50)]
    )
    skipped = {
        a["name"]: a.get("skipped") for a in parsers.parse("eml", path)["metadata"]["attachments"]
    }
    assert skipped == {
        "a.txt": None,
        "b.txt": "too_many_attachments",
        "c.txt": "too_many_attachments",
    }
    monkeypatch.setattr(parsers, "MAX_ATTACHMENTS", 5)
    path = _email(tmp_path / "n.eml", [("c.txt", b"x" * 50)])
    assert parsers.parse("eml", path)["metadata"]["attachments"][0]["skipped"] == "too_large"


def test_legacy_encodings_are_detected() -> None:
    assert parsers.decode("Café – naïve".encode("cp1252")).startswith("Caf")
    assert parsers.decode("ok".encode("utf-8-sig")) == "ok"


def test_empty_tables_are_dropped() -> None:
    assert parsers.table_block([["", " "], []]) is None
    assert parsers.table_block([["a", "b"]])["text"] == "a | b"  # type: ignore[index]


def test_ruled_pdf_tables_become_table_blocks(tmp_path: Path) -> None:
    from reportlab.lib import colors
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

    path = tmp_path / "t.pdf"
    table = Table([["Grade", "Days"], ["A", "25"], ["B", "22"]])
    table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 1, colors.black)]))
    SimpleDocTemplate(str(path)).build([table])
    blocks = parsers.parse("pdf", path)["blocks"]
    tables = [b for b in blocks if b["type"] == "table"]
    assert tables and "Grade | Days" in tables[0]["text"]


def test_dense_pages_without_a_gutter_stay_one_column(tmp_path: Path) -> None:
    from reportlab.pdfgen import canvas

    path = tmp_path / "wide.pdf"
    page = canvas.Canvas(str(path))
    page.setFont("Helvetica", 10)
    for row in range(30):
        page.drawString(
            40, 750 - row * 14, "a long line that runs across the middle of the page " * 2
        )
    page.save()
    text = "\n".join(b["text"] for b in parsers.parse("pdf", path)["blocks"])
    assert "runs across the middle" in text


def test_unknown_kinds_are_refused(tmp_path: Path) -> None:
    with pytest.raises(parsers.ParseError) as refused:
        parsers.parse("exe", tmp_path / "x")
    assert refused.value.code == "unsupported_type"


@pytest.mark.parametrize(
    ("raised", "reported"),
    [
        (parsers.ParseError("encrypted_document"), "encrypted_document"),
        (MemoryError(), "resource_limit"),
        (RuntimeError("quoted document text"), "corrupt_file"),
    ],
)
def test_the_child_reports_failures_without_details(
    monkeypatch: pytest.MonkeyPatch, raised: BaseException, reported: str
) -> None:
    def explode(*_: Any) -> dict[str, Any]:
        raise raised

    out = io.StringIO()
    monkeypatch.setattr(parsers, "parse", explode)
    monkeypatch.setattr(sys, "argv", ["parsers", "txt", "/nowhere", "eng"])
    monkeypatch.setattr(sys, "stdout", out)
    parsers.main()
    assert json.loads(out.getvalue()) == {"error": reported}
    assert "quoted" not in out.getvalue()


def test_two_column_pages_are_read_column_by_column(tmp_path: Path) -> None:
    text = "\n".join(
        b["text"]
        for b in parsers.parse("pdf", files.pdf(tmp_path / "c.pdf", 1, columns=True))["blocks"]
    )
    left, right = text.index("left column line 0"), text.index("right column line 0")
    assert left < text.index("left column line 29") < right  # not interleaved


def test_pdf_refusals(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    locked = files.pdf(tmp_path / "locked.pdf", 1, password="secret")  # noqa: S106
    with pytest.raises(parsers.ParseError) as refused:
        parsers.parse("pdf", locked)
    assert refused.value.code == "encrypted_document"
    monkeypatch.setattr(parsers, "MAX_PAGES", 1)
    with pytest.raises(parsers.ParseError) as refused:
        parsers.parse("pdf", files.pdf(tmp_path / "long.pdf", 2))
    assert refused.value.code == "too_many_pages"


def test_slide_tables_and_row_limits(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from pptx import Presentation
    from pptx.util import Inches

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "Budget"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(4), Inches(1)).table
    for (row, col), value in {
        (0, 0): "Team",
        (0, 1): "Amount",
        (1, 0): "Ops",
        (1, 1): "900",
    }.items():
        table.cell(row, col).text = value
    deck.save(str(tmp_path / "t.pptx"))
    blocks = parsers.parse("pptx", tmp_path / "t.pptx")["blocks"]
    assert any(b["type"] == "table" and "Ops | 900" in b["text"] for b in blocks)

    monkeypatch.setattr(parsers, "MAX_ROWS", 2)
    for kind, path in (
        ("xlsx", files.xlsx(tmp_path / "b.xlsx")),
        ("csv", files.csv(tmp_path / "b.csv")),
    ):
        with pytest.raises(parsers.ParseError) as refused:
            parsers.parse(kind, path)
        assert refused.value.code == "too_many_rows", kind


def test_html_tables_and_hidden_parts(tmp_path: Path) -> None:
    page = tmp_path / "p.html"
    page.write_text(
        "<html><body><nav>Menu</nav><script>alert(1)</script><h1>Rates</h1>"
        "<table><tr><th>Grade</th><th>Days</th></tr><tr><td>A</td><td>25</td></tr></table>"
        "<table><tr><td> </td></tr></table><p>Ask HR.</p></body></html>",
        encoding="utf-8",
    )
    blocks = parsers.parse("html", page)["blocks"]
    assert [b["type"] for b in blocks] == ["heading", "table", "paragraph"]
    assert "Menu" not in str(blocks) and "alert" not in str(blocks)
