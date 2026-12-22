"""Text extraction for local documents. No network, no external binaries required.

Strategy per format:
  pdf              -> pdftotext (if installed) -> Quartz/PDFKit (if pyobjc) -> crude zlib scan
  docx / pptx / xlsx -> stdlib zipfile + XML tag stripping
  txt / md / csv   -> read directly
  rtf              -> control-word stripping
  html             -> tag stripping

Everything here opens files read-only. These helpers are physically incapable of
writing, renaming or uploading anything.
"""

from __future__ import annotations

import html
import re
import shutil
import subprocess
import zlib
from pathlib import Path

TEXT_EXTENSIONS = {
    ".txt",
    ".md",
    ".markdown",
    ".csv",
    ".tsv",
    ".log",
    ".rst",
    ".org",
    ".tex",
}

DOC_EXTENSIONS = {
    ".pdf",
    ".docx",
    ".pptx",
    ".xlsx",
    ".rtf",
    ".html",
    ".htm",
} | TEXT_EXTENSIONS

MAX_BYTES = 40 * 1024 * 1024


def extract_text(path: Path, max_chars: int = 20000) -> str:
    """Return plain text for a file, or '' if we cannot read it."""
    if not path.is_file():
        return ""
    try:
        if path.stat().st_size > MAX_BYTES:
            return ""
    except OSError:
        return ""

    suffix = path.suffix.lower()
    try:
        if suffix == ".pdf":
            text = _pdf_text(path)
        elif suffix == ".docx":
            text = _office_zip_text(path, "word/document.xml")
        elif suffix == ".pptx":
            text = _pptx_text(path)
        elif suffix == ".xlsx":
            text = _xlsx_text(path)
        elif suffix == ".rtf":
            text = _rtf_text(path)
        elif suffix in (".html", ".htm"):
            text = _html_text(path)
        elif suffix in TEXT_EXTENSIONS:
            text = path.read_text(encoding="utf-8", errors="replace")
        else:
            return ""
    except Exception:
        return ""

    return _collapse(text)[:max_chars]


# ------------------------------------------------------------------------ pdf


def _pdf_text(path: Path) -> str:
    via_binary = _pdf_via_pdftotext(path)
    if via_binary:
        return via_binary
    return _pdf_crude(path)


def _pdf_via_pdftotext(path: Path) -> str:
    binary = shutil.which("pdftotext")
    if not binary:
        return ""
    try:
        result = subprocess.run(
            [binary, "-layout", "-nopgbrk", "-enc", "UTF-8", str(path), "-"],
            capture_output=True,
            timeout=60,
        )
        if result.returncode == 0:
            return result.stdout.decode("utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        pass
    return ""


def _pdf_crude(path: Path) -> str:
    """Last-resort PDF text: decompress content streams and pull literal strings.

    Works on a surprising number of simple PDFs (syllabi, exported docs) and
    fails politely on scanned images, which need OCR and out of scope here.
    """
    try:
        data = path.read_bytes()
    except OSError:
        return ""

    chunks = []
    for match in re.finditer(rb"stream\r?\n(.*?)endstream", data, re.S):
        raw = match.group(1).strip(b"\r\n")
        try:
            decoded = zlib.decompress(raw)
        except zlib.error:
            continue
        if b"Tj" not in decoded and b"TJ" not in decoded:
            continue
        chunks.append(_pdf_literals(decoded))

    return "\n".join(part for part in chunks if part.strip())


def _pdf_literals(stream: bytes) -> str:
    pieces = []
    for match in re.finditer(rb"\((?:\\.|[^()\\])*\)", stream):
        literal = match.group(0)[1:-1]
        pieces.append(_pdf_unescape(literal).decode("latin-1", errors="replace"))
    return " ".join(p for p in pieces if p)


def _pdf_unescape(raw: bytes) -> bytes:
    raw = raw.replace(b"\\(", b"(").replace(b"\\)", b")").replace(b"\\\\", b"\\")
    raw = raw.replace(b"\\n", b"\n").replace(b"\\r", b"\r").replace(b"\\t", b"\t")

    def octal(match: "re.Match[bytes]") -> bytes:
        try:
            return bytes([int(match.group(1), 8)])
        except ValueError:
            return b""

    return re.sub(rb"\\([0-7]{1,3})", octal, raw)


# ------------------------------------------------------------------ office xml


def _office_zip_text(path: Path, member: str) -> str:
    import zipfile

    try:
        with zipfile.ZipFile(str(path)) as archive:
            try:
                data = archive.read(member).decode("utf-8", errors="replace")
            except KeyError:
                return ""
    except (zipfile.BadZipFile, OSError):
        return ""

    data = re.sub(r"</w:p>|</a:p>", "\n", data)
    data = re.sub(r"<w:tab[^>]*/>", "\t", data)
    data = re.sub(r"<[^>]+>", "", data)
    return html.unescape(data)


def _pptx_text(path: Path) -> str:
    import zipfile

    try:
        with zipfile.ZipFile(str(path)) as archive:
            slides = sorted(
                name
                for name in archive.namelist()
                if name.startswith("ppt/slides/slide") and name.endswith(".xml")
            )
            parts = []
            for name in slides:
                raw = archive.read(name).decode("utf-8", errors="replace")
                runs = re.findall(r"<a:t>(.*?)</a:t>", raw, re.S)
                if runs:
                    parts.append(" ".join(html.unescape(run) for run in runs))
            return "\n".join(parts)
    except (zipfile.BadZipFile, OSError):
        return ""


def _xlsx_text(path: Path) -> str:
    import zipfile

    try:
        with zipfile.ZipFile(str(path)) as archive:
            names = archive.namelist()
            shared: list = []
            if "xl/sharedStrings.xml" in names:
                raw = archive.read("xl/sharedStrings.xml").decode("utf-8", errors="replace")
                shared = [
                    html.unescape("".join(re.findall(r"<t[^>]*>(.*?)</t>", si, re.S)))
                    for si in re.findall(r"<si>(.*?)</si>", raw, re.S)
                ]
            return "\n".join(shared)
    except (zipfile.BadZipFile, OSError):
        return ""


# ------------------------------------------------------------------ rtf / html


def _rtf_text(path: Path) -> str:
    raw = path.read_bytes().decode("latin-1", errors="replace")
    raw = re.sub(r"\{\\\*.*?\}", " ", raw, flags=re.S)
    raw = re.sub(r"\\'([0-9a-fA-F]{2})", lambda m: chr(int(m.group(1), 16)), raw)
    raw = re.sub(r"\\[a-zA-Z]+-?\d* ?", " ", raw)
    raw = raw.replace("{", " ").replace("}", " ")
    return raw


def _html_text(path: Path) -> str:
    raw = path.read_text(encoding="utf-8", errors="replace")
    raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    return html.unescape(raw)


# ------------------------------------------------------------------- helpers


def _collapse(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()
