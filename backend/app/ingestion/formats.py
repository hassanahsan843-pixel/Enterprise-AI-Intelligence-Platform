"""Which files are accepted, and checks on their bytes before any parser touches them."""

import zipfile
from pathlib import Path

from app.ingestion.errors import Rejected

MIME_TYPES = {
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
    "txt": "text/plain",
    "md": "text/markdown",
    "html": "text/html",
    "eml": "message/rfc822",
    "png": "image/png",
    "jpg": "image/jpeg",
}
ALIASES = {"htm": "html", "markdown": "md", "jpeg": "jpg"}
OFFICE_MEMBER = {"docx": "word/", "pptx": "ppt/", "xlsx": "xl/"}
TEXT_KINDS = {"csv", "txt", "md", "html", "eml"}
OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # encrypted Office files are OLE containers

MAX_UNCOMPRESSED = 512 * 1024 * 1024
MAX_RATIO = 100
MAX_MEMBERS = 10_000


def kind_of(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    kind = ALIASES.get(suffix, suffix)
    if kind not in MIME_TYPES:
        raise Rejected(
            "unsupported_type", f"Files of type '{suffix or 'unknown'}' are not accepted"
        )
    return kind


def check_content(path: Path, kind: str) -> None:
    """The bytes must be what the file name claims."""
    with path.open("rb") as handle:
        head = handle.read(8192)
    if not head:
        raise Rejected("empty_file")
    if kind == "pdf":
        if b"%PDF-" not in head[:1024]:
            raise Rejected("type_mismatch")
    elif kind == "png":
        if not head.startswith(b"\x89PNG\r\n\x1a\n"):
            raise Rejected("type_mismatch")
    elif kind == "jpg":
        if not head.startswith(b"\xff\xd8\xff"):
            raise Rejected("type_mismatch")
    elif kind in OFFICE_MEMBER:
        if head.startswith(OLE_MAGIC):
            raise Rejected("encrypted_document")
        _check_archive(path, OFFICE_MEMBER[kind])
    elif kind in TEXT_KINDS:
        wide = head.startswith((b"\xff\xfe", b"\xfe\xff"))
        if b"\x00" in head and not wide:
            raise Rejected("type_mismatch")


def _check_archive(path: Path, expected_folder: str) -> None:
    try:
        with zipfile.ZipFile(path) as archive:
            members = archive.infolist()
    except zipfile.BadZipFile as exc:
        raise Rejected("corrupt_file") from exc
    if any(m.flag_bits & 0x1 for m in members):
        raise Rejected("encrypted_document")
    total = sum(m.file_size for m in members)
    compressed = sum(m.compress_size for m in members)
    # Declared sizes are enforced by zipfile when reading, so they can be trusted as a bound.
    if (
        len(members) > MAX_MEMBERS
        or total > MAX_UNCOMPRESSED
        or (total > 10 * 1024 * 1024 and total > MAX_RATIO * max(compressed, 1))
    ):
        raise Rejected("zip_bomb")
    if not any(m.filename.startswith(expected_folder) for m in members):
        raise Rejected("type_mismatch")
