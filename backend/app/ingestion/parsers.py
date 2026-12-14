"""Turn a file into blocks of text with page numbers.

Parsers handle hostile input, so they run in a separate process (see sandbox.py) as
`python -m app.ingestion.parsers <kind> <path>`, printing JSON. This module must not
import settings or anything that holds credentials.
"""

import csv
import email
import io
import json
import sys
from collections.abc import Iterator
from email import policy
from pathlib import Path
from statistics import median
from typing import Any

Block = dict[str, Any]
MAX_ROWS = 20_000
MAX_PAGES = 2_000
OCR_BELOW_CHARS = 50


class ParseError(Exception):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def block(kind: str, text: str, page: int = 1, level: int | None = None, **extra: Any) -> Block:
    return {"type": kind, "text": text, "page": page, "level": level, **extra}


def table_block(rows: list[list[str]], page: int = 1) -> Block | None:
    rows = [r for r in rows if any(cell.strip() for cell in r)]
    if not rows:
        return None
    text = "\n".join(" | ".join(" ".join(c.split()) for c in row) for row in rows)
    return block("table", text, page, rows=rows)


def decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        from charset_normalizer import from_bytes

        best = from_bytes(data).best()
        return str(best) if best else data.decode("latin-1")


# --- PDF ------------------------------------------------------------------------------


def _columns(page: Any) -> list[Any]:
    """Split a two-column page at an empty vertical gutter, so lines are not interleaved."""
    chars = [c for c in page.chars if c["text"].strip()]
    if len(chars) < 200:
        return [page]
    width = page.width
    for step in range(int(width * 0.4), int(width * 0.6), 3):
        if any(c["x0"] < step < c["x1"] for c in chars):
            continue
        left = sum(1 for c in chars if c["x1"] <= step)
        if 0.25 < left / len(chars) < 0.75:
            return [
                page.crop((0, 0, step, page.height)),
                page.crop((step, 0, width, page.height)),
            ]
    return [page]


def _pdf_lines(page: Any, number: int, body_size: float) -> Iterator[Block]:
    tables = page.find_tables()
    for table in tables:
        found = table_block([[cell or "" for cell in row] for row in table.extract()], number)
        if found:
            yield found
    boxes = [t.bbox for t in tables]

    def outside_tables(obj: dict[str, Any]) -> bool:
        if obj.get("object_type") != "char":
            return True
        x, y = (obj["x0"] + obj["x1"]) / 2, (obj["top"] + obj["bottom"]) / 2
        return not any(b[0] <= x <= b[2] and b[1] <= y <= b[3] for b in boxes)

    paragraph: list[str] = []
    previous_bottom: float | None = None
    for column in _columns(page.filter(outside_tables)):
        for line in column.extract_text_lines():
            size = median(c["size"] for c in line["chars"])
            height = line["bottom"] - line["top"]
            heading = size > body_size * 1.15 and len(line["text"]) < 150
            gap = previous_bottom is not None and abs(line["top"] - previous_bottom) > height * 0.8
            if paragraph and (heading or gap):
                yield block("paragraph", "\n".join(paragraph), number)
                paragraph = []
            if heading:
                level = 1 if size > body_size * 1.5 else 2
                yield block("heading", line["text"], number, level)
            else:
                paragraph.append(line["text"])
            previous_bottom = line["bottom"]
        if paragraph:
            yield block("paragraph", "\n".join(paragraph), number)
            paragraph, previous_bottom = [], None


def _ocr(image: Any, languages: str) -> str:
    import pytesseract

    return str(pytesseract.image_to_string(image, lang=languages, timeout=60))


def _paragraphs(text: str, page: int = 1) -> Iterator[Block]:
    for part in text.replace("\r\n", "\n").split("\n\n"):
        if part.strip():
            yield block("paragraph", part.strip(), page)


def parse_pdf(path: Path, languages: str) -> tuple[list[Block], int, dict[str, Any]]:
    import pdfplumber
    import pypdfium2
    from pdfminer.pdfdocument import PDFPasswordIncorrect

    try:
        document = pdfplumber.open(path)
        pages = document.pages
    except PDFPasswordIncorrect as exc:
        raise ParseError("encrypted_document") from exc
    except Exception as exc:
        encrypted = "Password" in repr(exc) or "Encrypt" in repr(exc)
        raise ParseError("encrypted_document" if encrypted else "corrupt_file") from exc
    if len(pages) > MAX_PAGES:
        raise ParseError("too_many_pages")

    sizes = [c["size"] for page in pages[:20] for c in page.chars]
    body_size = median(sizes) if sizes else 10.0
    blocks: list[Block] = []
    ocr_pages: list[int] = []
    renderer = None
    for number, page in enumerate(pages, start=1):
        if len(page.chars) < OCR_BELOW_CHARS:
            renderer = renderer or pypdfium2.PdfDocument(path)
            image = renderer[number - 1].render(scale=300 / 72).to_pil()
            text = _ocr(image, languages)
            if len(text.strip()) > len(page.chars):
                blocks.extend(_paragraphs(text, number))
                ocr_pages.append(number)
                continue
        blocks.extend(_pdf_lines(page, number, body_size))
        page.close()
    return blocks, len(pages), {"ocr_pages": ocr_pages}


# --- Office ---------------------------------------------------------------------------


def parse_docx(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(str(path))
    blocks: list[Block] = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            found = table_block([[cell.text for cell in row.cells] for row in item.rows])
            if found:
                blocks.append(found)
        elif isinstance(item, Paragraph) and item.text.strip():
            style = (item.style.name if item.style else "") or ""
            if style.startswith("Heading") or style == "Title":
                digits = style.removeprefix("Heading").strip()
                level = int(digits) if digits.isdigit() else 1
                blocks.append(block("heading", item.text.strip(), level=level))
            else:
                kind = "list" if style.startswith("List") else "paragraph"
                blocks.append(block(kind, item.text.strip()))
    properties = document.core_properties
    return blocks, 1, {"title": properties.title or "", "author": properties.author or ""}


def parse_pptx(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    from pptx import Presentation

    presentation = Presentation(str(path))
    blocks: list[Block] = []
    for number, slide in enumerate(presentation.slides, start=1):
        title = slide.shapes.title
        if title is not None and title.text.strip():
            blocks.append(block("heading", title.text.strip(), number, 1))
        for shape in slide.shapes:
            if title is not None and shape.shape_id == title.shape_id:
                continue
            if shape.has_table:
                rows = [[cell.text for cell in row.cells] for row in shape.table.rows]
                found = table_block(rows, number)
                if found:
                    blocks.append(found)
            elif shape.has_text_frame and shape.text_frame.text.strip():
                blocks.append(block("paragraph", shape.text_frame.text.strip(), number))
        if slide.has_notes_slide:
            notes = slide.notes_slide.notes_text_frame
            if notes is not None and notes.text.strip():
                blocks.append(block("paragraph", f"Speaker notes: {notes.text.strip()}", number))
    return blocks, len(presentation.slides), {}


def parse_xlsx(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    import openpyxl

    workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    blocks: list[Block] = []
    remaining = MAX_ROWS
    for number, sheet in enumerate(workbook.worksheets, start=1):
        rows: list[list[str]] = []
        for values in sheet.iter_rows(values_only=True):
            if remaining <= 0:
                raise ParseError("too_many_rows")
            remaining -= 1
            rows.append(["" if v is None else str(v) for v in values])
        found = table_block(rows, number)
        if found:
            blocks.append(block("heading", sheet.title, number, 1))
            blocks.append(found)
    return blocks, len(workbook.worksheets), {}


# --- text formats ----------------------------------------------------------------------


def parse_csv(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    rows = list(csv.reader(io.StringIO(decode(path.read_bytes()))))
    if len(rows) > MAX_ROWS:
        raise ParseError("too_many_rows")
    found = table_block(rows)
    return ([found] if found else []), 1, {}


def _html_blocks(markup: str) -> list[Block]:
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(["script", "style", "nav", "header", "footer", "aside", "noscript", "form"]):
        tag.decompose()
    root = soup.body or soup
    wanted = ["h1", "h2", "h3", "h4", "h5", "h6", "p", "li", "table", "pre"]
    blocks: list[Block] = []
    for node in root.find_all(wanted):
        if node.find_parent(["table", "li", "pre"]):
            continue
        if node.name == "table":
            rows = [
                [cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])]
                for row in node.find_all("tr")
            ]
            found = table_block(rows)
            if found:
                blocks.append(found)
            continue
        text = node.get_text(" ", strip=True)
        if not text:
            continue
        if node.name[0] == "h" and node.name[1:].isdigit():
            blocks.append(block("heading", text, level=int(node.name[1:])))
        else:
            blocks.append(block("list" if node.name == "li" else "paragraph", text))
    if not blocks:
        blocks = list(_paragraphs(root.get_text("\n")))
    return blocks


def parse_html(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    return _html_blocks(decode(path.read_bytes())), 1, {}


def parse_md(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    from markdown_it import MarkdownIt

    # Rendered to HTML (raw HTML disabled) and read with the same block rules.
    renderer = MarkdownIt("commonmark", {"html": False}).enable("table")
    return _html_blocks(renderer.render(decode(path.read_bytes()))), 1, {}


def parse_txt(path: Path) -> tuple[list[Block], int, dict[str, Any]]:
    return list(_paragraphs(decode(path.read_bytes()))), 1, {}


# Attachments are read when they are a format we parse anyway. Nested e-mails and images are
# not (no recursion, no OCR of every logo); the limits bound the work a single e-mail can cause.
ATTACHMENT_KINDS = {"pdf", "docx", "pptx", "xlsx", "csv", "html", "md", "txt"}
MAX_ATTACHMENTS = 10
MAX_ATTACHMENT_BYTES = 20 * 1024 * 1024


def parse_eml(path: Path, languages: str = "eng") -> tuple[list[Block], int, dict[str, Any]]:
    import tempfile

    message = email.message_from_bytes(path.read_bytes(), policy=policy.default)
    metadata: dict[str, Any] = {
        k.lower(): str(message[k] or "") for k in ("Subject", "From", "Date")
    }
    blocks: list[Block] = []
    if metadata["subject"]:
        blocks.append(block("heading", metadata["subject"], level=1))
    body = message.get_body(preferencelist=("plain", "html"))
    if body is not None:
        content = str(body.get_content())
        is_html = body.get_content_type() == "text/html"
        blocks.extend(_html_blocks(content) if is_html else _paragraphs(content))

    attachments: list[dict[str, Any]] = []
    for part in message.iter_attachments():
        name = Path(str(part.get_filename() or "attachment")).name[:200]
        kind = name.rsplit(".", 1)[-1].lower() if "." in name else ""
        payload = part.get_payload(decode=True)
        data = payload if isinstance(payload, bytes) else b""
        entry: dict[str, Any] = {"name": name, "bytes": len(data)}
        attachments.append(entry)
        if kind not in ATTACHMENT_KINDS:
            entry["skipped"] = "unsupported_type"
        elif len(attachments) > MAX_ATTACHMENTS:
            entry["skipped"] = "too_many_attachments"
        elif len(data) > MAX_ATTACHMENT_BYTES:
            entry["skipped"] = "too_large"
        else:
            with tempfile.TemporaryDirectory() as folder:
                inner = Path(folder) / f"attachment.{kind}"
                inner.write_bytes(data)
                try:
                    parsed = parse(kind, inner, languages)
                except ParseError as exc:
                    entry["skipped"] = exc.code
                    continue
            blocks.append(block("heading", f"Attachment: {name}", level=2))
            blocks.extend(parsed["blocks"])
    if attachments:
        metadata["attachments"] = attachments
    return blocks, 1, metadata


def parse_image(path: Path, languages: str) -> tuple[list[Block], int, dict[str, Any]]:
    from PIL import Image

    with Image.open(path) as image:
        text = _ocr(image, languages)
    return list(_paragraphs(text)), 1, {"ocr_pages": [1]}


def parse(kind: str, path: Path, languages: str = "eng") -> dict[str, Any]:
    if kind == "pdf":
        blocks, pages, metadata = parse_pdf(path, languages)
    elif kind in ("png", "jpg"):
        blocks, pages, metadata = parse_image(path, languages)
    else:
        parser = {
            "docx": parse_docx,
            "pptx": parse_pptx,
            "xlsx": parse_xlsx,
            "csv": parse_csv,
            "html": parse_html,
            "md": parse_md,
            "txt": parse_txt,
        }.get(kind)
        if kind == "eml":
            blocks, pages, metadata = parse_eml(path, languages)
        elif parser is None:
            raise ParseError("unsupported_type")
        else:
            blocks, pages, metadata = parser(path)
    return {"blocks": blocks, "page_count": max(pages, 1), "metadata": metadata}


def main() -> None:
    kind, path, languages = sys.argv[1], Path(sys.argv[2]), sys.argv[3]
    try:
        result: dict[str, Any] = parse(kind, path, languages)
    except ParseError as exc:
        result = {"error": exc.code}
    except MemoryError:
        result = {"error": "resource_limit"}
    except Exception:
        # No traceback: it could quote document text into the logs.
        result = {"error": "corrupt_file"}
    sys.stdout.write(json.dumps(result))


if __name__ == "__main__":
    main()
