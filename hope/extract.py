"""
extract.py - turn a file on disk into plain text Hope can show, read aloud
and send to Claude.

Supported:
  * Plain text: .txt .md .csv .log .json .rtf-free text files
  * PDF:        .pdf   (via pypdf)
  * Word:       .docx  (via python-docx)

Everything returns a `Document` object, so the rest of the app never has to
care which kind of file it came from.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

# File types we treat as plain text. Add more here if you need them.
TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".log", ".json", ".xml", ".html", ".htm"}
PDF_EXTENSIONS = {".pdf"}
WORD_EXTENSIONS = {".docx"}

SUPPORTED_EXTENSIONS = TEXT_EXTENSIONS | PDF_EXTENSIONS | WORD_EXTENSIONS


class UnsupportedFileError(Exception):
    """Raised when Hope can't open a file (wrong type, broken file, ...)."""


@dataclass
class Document:
    """Everything Hope knows about the open file."""

    path: Path
    text: str                       # the readable text ("" for scanned PDFs)
    kind: str                       # "text", "pdf" or "docx"
    pages: int | None = None        # PDF page count, if known
    warnings: list[str] = field(default_factory=list)  # shown to the user

    @property
    def name(self) -> str:
        return self.path.name

    @property
    def has_text(self) -> bool:
        return bool(self.text.strip())


def load_document(path: str | Path) -> Document:
    """Open `path` and return a Document. Raises UnsupportedFileError on failure."""
    path = Path(path)
    if not path.is_file():
        raise UnsupportedFileError(f"File not found: {path}")

    ext = path.suffix.lower()
    if ext in TEXT_EXTENSIONS:
        return _load_text(path)
    if ext in PDF_EXTENSIONS:
        return _load_pdf(path)
    if ext in WORD_EXTENSIONS:
        return _load_docx(path)
    if ext == ".doc":
        # The old binary Word format needs Word or LibreOffice to convert.
        raise UnsupportedFileError(
            "Old .doc files aren't supported. Open it in Word and use "
            "File > Save As > Word Document (.docx), then open that in Hope."
        )
    raise UnsupportedFileError(
        f"Hope can't open '{ext}' files yet. Supported: "
        + ", ".join(sorted(SUPPORTED_EXTENSIONS))
    )


# ---------------------------------------------------------------- text files
def _load_text(path: Path) -> Document:
    raw = path.read_bytes()
    # Try the common encodings in order. utf-8-sig handles files saved by
    # Notepad with a "BOM" marker; cp1252 is the classic Windows encoding;
    # latin-1 never fails, so it's the last resort.
    for encoding in ("utf-8-sig", "utf-16", "cp1252", "latin-1"):
        try:
            text = raw.decode(encoding)
            # utf-16 "succeeds" on almost anything, so only accept it when the
            # file really starts with a UTF-16 byte-order mark.
            if encoding == "utf-16" and not raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
                continue
            return Document(path=path, text=_tidy(text), kind="text")
        except UnicodeDecodeError:
            continue
    raise UnsupportedFileError("Couldn't read this text file.")  # pragma: no cover


# ---------------------------------------------------------------------- PDF
def _load_pdf(path: Path) -> Document:
    try:
        from pypdf import PdfReader
    except ImportError as exc:  # pragma: no cover - only if requirements weren't installed
        raise UnsupportedFileError("pypdf is not installed. Run: pip install -r requirements.txt") from exc

    try:
        reader = PdfReader(str(path))
        if reader.is_encrypted:
            # Many "protected" PDFs use an empty password just to block editing.
            if reader.decrypt("") == 0:
                raise UnsupportedFileError("This PDF is password protected.")
        page_texts = []
        for number, page in enumerate(reader.pages, start=1):
            page_text = (page.extract_text() or "").strip()
            if page_text:
                page_texts.append(f"[Page {number}]\n{page_text}")
    except UnsupportedFileError:
        raise
    except Exception as exc:  # pypdf raises many different errors on broken files
        raise UnsupportedFileError(f"Couldn't read this PDF: {exc}") from exc

    doc = Document(path=path, text=_tidy("\n\n".join(page_texts)), kind="pdf", pages=len(reader.pages))
    if not doc.has_text:
        doc.warnings.append(
            "This PDF has no selectable text (it is probably scanned images), so it "
            "can't be read aloud. You can still ask Claude about it: Hope will send "
            "the PDF itself so Claude can look at the pages."
        )
    return doc


# --------------------------------------------------------------------- Word
def _load_docx(path: Path) -> Document:
    try:
        import docx  # the python-docx package
    except ImportError as exc:  # pragma: no cover
        raise UnsupportedFileError("python-docx is not installed. Run: pip install -r requirements.txt") from exc

    try:
        word = docx.Document(str(path))
    except Exception as exc:
        raise UnsupportedFileError(f"Couldn't read this Word file: {exc}") from exc

    parts: list[str] = [p.text for p in word.paragraphs]
    # Tables are stored separately from paragraphs, so add them at the end,
    # one row per line with " | " between cells.
    for table in word.tables:
        parts.append("")
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return Document(path=path, text=_tidy("\n".join(parts)), kind="docx")


# ------------------------------------------------------------------ helpers
def _tidy(text: str) -> str:
    """Normalise line endings and squash runs of 3+ blank lines."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = [line.rstrip() for line in text.split("\n")]
    out: list[str] = []
    blank_run = 0
    for line in lines:
        blank_run = blank_run + 1 if not line else 0
        if blank_run <= 2:
            out.append(line)
    return "\n".join(out).strip()
