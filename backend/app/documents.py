"""Turning a real FIR file into a document the pipeline can read.

The prototype's own corpus is hand-authored JSON, which is convenient and
completely unlike what a police station actually produces. Real FIRs arrive as
a PDF export or a plain-text dump, so this module accepts those and does the
boring part: pull the text out, find the header fields if they are there, and
hand back the same dict shape `firs.json` uses.

Nothing here tries to be clever. Entity extraction is `extraction.py`'s job;
this only has to produce `{fir_id, date, police_station, district, sections,
text}` and be honest when a field is missing.
"""
from __future__ import annotations

import io
import re
from datetime import date

# Header lines vary by state and by form, so each field gets a few spellings.
FIR_NO_RE = re.compile(
    r"(?:(?:F\.?I\.?R\.?|FIR)\s*(?:No\.?|Number)?|Crime\s*No\.?)\s*[:\-]?\s*"
    r"([A-Z0-9][A-Z0-9/\-]{2,30})", re.I)
DATE_RE = re.compile(
    r"(?:date(?:\s*of\s*(?:report|registration|occurrence))?|dated)\s*[:\-]?\s*"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}|\d{4}-\d{2}-\d{2})", re.I)
STATION_RE = re.compile(
    r"(?:police\s*station|p\.?s\.?|thana)\s*[:\-]\s*([A-Za-z][A-Za-z .'\-]{2,40})", re.I)
DISTRICT_RE = re.compile(r"district\s*[:\-]\s*([A-Za-z][A-Za-z .'\-]{2,40})", re.I)
# The value may start with an act name ("IPC 420") or a bare number ("8(c)"),
# and must not run past the end of its line.
SECTIONS_RE = re.compile(
    r"\b(?:u/?s|under\s*sections?|sections?|acts?\s*(?:&|and)?\s*sections?)\s*"
    r"[:\-]\s*([A-Za-z0-9][^\n]{2,80})", re.I)


def read_pdf(data: bytes) -> str:
    """Text layer of a PDF. Scanned-image PDFs have none — say so, don't guess."""
    try:
        from pypdf import PdfReader
    except ImportError as exc:                              # pragma: no cover
        raise ValueError("PDF support needs pypdf: pip install pypdf") from exc
    try:
        reader = PdfReader(io.BytesIO(data))
        pages = [(p.extract_text() or "") for p in reader.pages]
    except Exception as exc:
        raise ValueError(f"could not read the PDF ({type(exc).__name__})") from exc
    text = "\n".join(pages).strip()
    if not text:
        raise ValueError(
            "this PDF has no text layer — it is probably a scan. Run OCR on it "
            "first, or paste the text into a .txt file.")
    return text


# "District: Pune", "U/S: IPC 420, 120B", "FIR No.: 0731/2025" - a short
# label-and-value line, which must never be glued to its neighbours.
HEADER_LINE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9 ./&'()\-]{0,32}:\s*\S")


def _is_header(line: str) -> bool:
    return len(line) <= 90 and bool(HEADER_LINE_RE.match(line))


def clean(text: str) -> str:
    """Undo the line-wrapping a PDF export leaves behind.

    Sentence boundaries matter here: an identifier is only attributed to a person
    named in the *same sentence*, so a stray newline mid-sentence would split a
    person away from their phone number and lose the link.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    lines = [l.strip() for l in text.split("\n")]
    out: list[str] = []
    for line in lines:
        if not line:
            out.append("")
            continue
        prev = out[-1] if out else ""
        # A header line ("District: Pune", "U/S: IPC 420") must stay on its own
        # line in both directions, or the field parse below reads across it and
        # swallows the next field's label.
        join = (prev
                and not re.search(r"[.:;!?]$", prev)
                and not _is_header(prev)
                and not _is_header(line)
                and not re.match(r"^\d+[.)]\s", line))
        if join:
            out[-1] += " " + line
        else:
            out.append(line)
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


def _norm_date(raw: str) -> str:
    raw = raw.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        return raw
    parts = re.split(r"[/\-.]", raw)
    if len(parts) == 3:
        d, m, y = parts
        if len(y) == 2:
            y = "20" + y
        try:
            return f"{int(y):04d}-{int(m):02d}-{int(d):02d}"
        except ValueError:
            pass
    return raw


def parse_fir(filename: str, text: str, fallback_id: str | None = None) -> dict:
    """Best-effort header parse. Missing fields come back empty, never invented."""
    head = text[:1500]          # header fields live at the top, body text below
    fir_no = FIR_NO_RE.search(head)
    dt = DATE_RE.search(head)
    st = STATION_RE.search(head)
    di = DISTRICT_RE.search(head)
    se = SECTIONS_RE.search(head)

    doc_id = (fir_no.group(1).strip() if fir_no else None) or fallback_id or \
        re.sub(r"\.(pdf|txt|text)$", "", filename, flags=re.I)[:40] or "FIR-UNTITLED"

    return {
        "fir_id": doc_id,
        "date": _norm_date(dt.group(1)) if dt else date.today().isoformat(),
        "police_station": st.group(1).strip() if st else "",
        "district": di.group(1).strip() if di else "",
        "sections": se.group(1).strip().rstrip(",") if se else "",
        "text": text,
        "source_file": filename,
        # what the header parse actually found, so the UI can be honest about it
        "parsed_fields": [k for k, v in (("fir_id", fir_no), ("date", dt),
                                         ("police_station", st), ("district", di),
                                         ("sections", se)) if v],
    }


def from_upload(filename: str, content: bytes) -> list[dict]:
    """A .pdf or .txt upload -> one FIR document, ready for the pipeline."""
    lower = filename.lower()
    if lower.endswith(".pdf"):
        raw = read_pdf(content)
    else:
        try:
            raw = content.decode("utf-8")
        except UnicodeDecodeError:
            raw = content.decode("latin-1", errors="replace")
    text = clean(raw)
    if len(text) < 40:
        raise ValueError("that file has almost no text in it")
    return [parse_fir(filename, text)]
