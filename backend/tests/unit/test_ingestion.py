import shutil
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from app.ingestion import formats, sandbox, text
from app.ingestion.chunking import (
    ChunkConfig,
    FixedTokenChunker,
    StructureAwareChunker,
    count_tokens,
)
from app.ingestion.errors import PermanentError, Rejected
from app.ingestion.parsers import parse
from tests import files

needs_ocr = pytest.mark.skipif(shutil.which("tesseract") is None, reason="needs tesseract")


def kind_for(name: str) -> str:
    return formats.kind_of(f"x.{name}")


def contents(result: dict[str, Any]) -> str:
    return "\n".join(b["text"] for b in result["blocks"])


@pytest.mark.parametrize(
    "name",
    [pytest.param(n, marks=needs_ocr) if n in ("scanned.pdf", "png") else n for n in files.SAMPLES],
)
def test_every_format_parses(tmp_path: Path, name: str) -> None:
    path = files.sample(tmp_path, name)
    kind = kind_for(name)
    formats.check_content(path, kind)
    result = parse(kind, path)
    assert files.SAMPLES[name][1].lower() in contents(result).lower()
    assert result["page_count"] >= 1


def test_structure_is_recognised(tmp_path: Path) -> None:
    pdf = parse("pdf", files.sample(tmp_path, "pdf"))
    headings = [b["text"] for b in pdf["blocks"] if b["type"] == "heading"]
    assert headings == ["Section 1 Leave", "Section 2 Leave", "Section 3 Leave"]
    docx = parse("docx", files.sample(tmp_path, "docx"))
    assert [(b["type"], b["level"]) for b in docx["blocks"][:2]] == [
        ("heading", 1),
        ("heading", 2),
    ]
    assert any(b["type"] == "table" and "Staff | 25" in b["text"] for b in docx["blocks"])
    assert "Speaker notes: Mention" in contents(parse("pptx", files.sample(tmp_path, "pptx")))
    html = contents(parse("html", files.sample(tmp_path, "html")))
    assert "steal" not in html and "Menu" not in html
    assert "<script>" not in contents(parse("md", files.sample(tmp_path, "md"))).split("\n")[0]


def test_columns_are_not_interleaved(tmp_path: Path) -> None:
    result = parse("pdf", files.pdf(tmp_path / "c.pdf", pages=1, columns=True))
    body = contents(result)
    assert "holidays right" not in body
    assert body.index("left column line 29") < body.index("right column line 0 ")


def test_cleaning_removes_headers_and_page_numbers(tmp_path: Path) -> None:
    raw = parse("pdf", files.pdf(tmp_path / "h.pdf", pages=4))
    cleaned = "\n".join(b["text"] for b in text.clean(raw["blocks"], raw["page_count"]))
    assert "ACME Employee Handbook" not in cleaned and "Page 2" not in cleaned
    assert "Section 2 Leave" not in cleaned or "Rule 2.0" in cleaned
    assert "Rule 4.4" in cleaned
    assert text.normalize("an exam-\nple of  ﬁne\u200b text") == "an example of fine text"


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("a.pdf", b"not a pdf", "type_mismatch"),
        ("a.png", b"GIF89a", "type_mismatch"),
        ("a.txt", b"a\x00b", "type_mismatch"),
        ("a.txt", b"", "empty_file"),
        ("a.docx", formats.OLE_MAGIC + b"x", "encrypted_document"),
        ("a.docx", b"PK\x03\x04junk", "corrupt_file"),
    ],
)
def test_bad_files_are_rejected(tmp_path: Path, name: str, data: bytes, code: str) -> None:
    path = tmp_path / name
    path.write_bytes(data)
    with pytest.raises(Rejected) as error:
        formats.check_content(path, formats.kind_of(name))
    assert error.value.code == code


def test_zip_bomb_and_wrong_container(tmp_path: Path) -> None:
    with pytest.raises(Rejected, match="zip_bomb"):
        formats.check_content(files.zip_bomb(tmp_path / "b.docx"), "docx")
    with pytest.raises(Rejected, match="type_mismatch"):
        formats.check_content(files.docx(tmp_path / "d.docx"), "xlsx")
    with pytest.raises(Rejected) as error:
        formats.kind_of("tool.exe")
    assert error.value.code == "unsupported_type"


async def test_sandbox_reports_hostile_files(tmp_path: Path) -> None:
    locked = files.pdf(tmp_path / "locked.pdf", password="secret")  # noqa: S106
    with pytest.raises(Rejected, match="encrypted_document"):
        await sandbox.run_parser("pdf", locked, "eng", 60, 1536)
    broken = files.text(tmp_path / "broken.pdf", "%PDF-1.7 garbage")
    with pytest.raises(Rejected, match="corrupt_file"):
        await sandbox.run_parser("pdf", broken, "eng", 60, 1536)
    with pytest.raises(PermanentError, match="parser_timeout"):
        await sandbox.run_parser("txt", files.txt(tmp_path / "t.txt"), "eng", 0, 1536)


async def test_sandbox_gets_no_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, str] = {}
    original = sandbox.asyncio.create_subprocess_exec

    async def spy(*args: Any, **kwargs: Any) -> Any:
        seen.update(kwargs["env"])
        return await original(*args, **kwargs)

    monkeypatch.setenv("EAP_DATABASE_URL", "postgresql://secret")
    monkeypatch.setattr(sandbox.asyncio, "create_subprocess_exec", spy)
    await sandbox.run_parser("txt", files.txt(tmp_path / "t.txt"), "eng", 60, 1536)
    assert seen and not any(name.startswith("EAP_") for name in seen)


def test_pii_is_counted_not_collected() -> None:
    sample = (
        "Mail a.b@x.example or call +92 300 1234567. Card 4111 1111 1111 1111, "
        "not 4111 1111 1111 1112. IBAN GB82 WEST 1234 5698 7654 32. ID 35202-1234567-1."
    )
    found = text.find_pii(sample)
    assert found == {"email": 1, "phone": 1, "credit_card": 1, "iban": 1, "national_id": 1}
    assert text.find_pii("Nothing sensitive here, order 12345.") == {}


def test_language_and_type_guess() -> None:
    assert text.detect_language(files.SENTENCE + " The office is open to all of us.") == "en"
    assert text.detect_language("Der Hund läuft schnell durch den Wald") == "und"
    assert text.guess_document_type("Leave-Policy_2026.pdf", "") == "policy"
    assert text.guess_document_type("notes.txt", "Lunch") is None


# --- chunking ------------------------------------------------------------------------

words = st.text(alphabet="abcdefgh.", min_size=1, max_size=40)
paragraphs = st.lists(words, min_size=1, max_size=120).map(" ".join)
blocks_strategy = st.lists(
    st.one_of(
        st.builds(lambda t: {"type": "paragraph", "text": t, "page": 1, "level": None}, paragraphs),
        st.builds(
            lambda t, level: {"type": "heading", "text": t, "page": 1, "level": level},
            words,
            st.integers(1, 3),
        ),
        st.builds(
            lambda rows: {"type": "table", "text": "\n".join(["h1 | h2", *rows]), "page": 1},
            st.lists(paragraphs, min_size=1, max_size=5),
        ),
    ),
    min_size=1,
    max_size=8,
)


@settings(max_examples=200, deadline=None)
@given(
    blocks=blocks_strategy,
    chunker=st.sampled_from([StructureAwareChunker(), FixedTokenChunker()]),
    limit=st.integers(20, 80),
)
def test_chunks_cover_everything_within_the_limit(
    blocks: list[dict[str, Any]], chunker: Any, limit: int
) -> None:
    drafts = chunker.chunk(blocks, ChunkConfig(max_tokens=limit, overlap=limit // 5))
    assert all(0 < d.token_count <= limit for d in drafts)
    produced = " ".join(d.content for d in drafts).split()
    # Headings travel in section_path, not in the body.
    remaining = set(produced) | {w for d in drafts for h in d.section_path for w in h.split()}
    for item in blocks:
        if item["type"] != "heading":
            for word in item["text"].split():
                assert count_tokens(word) > limit or word in remaining


def test_sections_are_kept_apart(tmp_path: Path) -> None:
    result = parse("pdf", files.pdf(tmp_path / "s.pdf", pages=3))
    drafts = StructureAwareChunker().chunk(result["blocks"], ChunkConfig())
    by_section = {d.heading: d for d in drafts if d.heading}
    assert by_section["Section 2 Leave"].page_start == 2
    assert "Rule 3." not in by_section["Section 2 Leave"].content
