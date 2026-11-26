"""
structure_repair.py
-------------------
Symptom-triggered fallback ("repair mode") for SOP PDFs whose structure the
standard pipeline cannot read correctly.

DESIGN GUARANTEE
  * Every PDF is first processed by the standard pipeline exactly as before.
  * Repair mode is entered ONLY for a document whose standard result shows a known
    failure symptom (see count_structure_symptoms), and the repaired result is used
    ONLY if it is structurally better. Otherwise the standard result is kept.
  * When repair mode is OFF, every helper in this module performs exactly the same
    call as the original code (same pdfplumber method, same arguments), so documents
    without symptoms are processed byte-for-byte as before.

What repair mode fixes (observed on real client SOPs):
  1. Contents pages not recognised by the language rules (e.g. Italian "SOMMARIO"),
     whose numbered entries were read as headings and collapsed the document structure.
  2. Headings split over two lines by text extraction (small-caps titles such as
     "7.2 S L" + "ICUREZZA OGICA", or a heading number on its own line).
  3. Tables whose grey cell shading creates phantom columns, which shifted values
     (e.g. permission "X" marks) under the wrong column header.
  4. Wrong page numbers on child chunks of repetitive content (tables).
  5. Oversized sections whose full text was sent to the AI as one source.

Repair mode is per thread (ContextVar), so concurrent ingestions never affect each other.
"""

import re
from contextlib import contextmanager
from contextvars import ContextVar

# ---------------------------------------------------------------------------
# Repair-mode flag
# ---------------------------------------------------------------------------
_REPAIR_MODE = ContextVar("fasa_structure_repair_mode", default=False)


def is_repair_mode() -> bool:
    return _REPAIR_MODE.get()


@contextmanager
def repair_mode():
    token = _REPAIR_MODE.set(True)
    try:
        yield
    finally:
        _REPAIR_MODE.reset(token)


# ---------------------------------------------------------------------------
# Settings (repair mode only)
# ---------------------------------------------------------------------------
# Sections larger than this give each child a focused parent context
# (section opening + the child itself) instead of the whole section.
PARENT_WINDOW_THRESHOLD_WORDS = 1500
# Words of the section opening kept in every focused parent context
# (section introduction and, for tables, the column header rows).
PARENT_WINDOW_OPENING_WORDS = 150

# ---------------------------------------------------------------------------
# Patterns
# ---------------------------------------------------------------------------
_NUM = r"\d+(?:\.\d+)*"
# "7.2 S L" / "0 V" / "5.3 R S C (DO)": a numbered line whose title tokens are all very short
_SPLIT_HEADING = re.compile(rf"^({_NUM})\.?[ \t]+((?:\S{{1,4}}[ \t]*)+)$")
# "13": a heading number alone on its line
_NUMBER_ONLY = re.compile(rf"^({_NUM})\.?$")
# "13 GRUPPI UTENTE ...": any numbered line (used to read merged headings)
_NUMBERED_LINE = re.compile(rf"^({_NUM})\.?[ \t]+(\S.*)$")
# Contents entry: numbered title followed by a leader line and a page number
_TOC_ENTRY = re.compile(
    rf"^{_NUM}\.?\s+\S.*?(?:\.{{3,}}|_{{3,}}|…{{2,}}|(?:\.\s){{3,}}|-{{3,}})\s*\d{{1,4}}\s*$"
)


def _upperish(text: str) -> bool:
    """True when the text is (almost) all capital letters, e.g. a heading or small-caps line."""
    letters = [ch for ch in text if ch.isalpha()]
    return len(letters) >= 2 and sum(ch.isupper() for ch in letters) / len(letters) >= 0.8


def _is_split_heading(line: str) -> bool:
    m = _SPLIT_HEADING.match(line.strip())
    if not m:
        return False
    return any(len(tok) == 1 and tok.isalpha() and tok.isupper() for tok in m.group(2).split())


def _is_detached_number(lines, i) -> bool:
    """A heading number alone on a line, next to an all-caps title line."""
    if not _NUMBER_ONLY.match(lines[i].strip()):
        return False
    for j in (i - 1, i + 1):
        if 0 <= j < len(lines):
            neighbour = lines[j].strip()
            if neighbour and not neighbour[0].isdigit() and len(neighbour.split()) >= 2 and _upperish(neighbour):
                return True
    return False


# ---------------------------------------------------------------------------
# Symptom detection (runs on the STANDARD result; never changes it)
# ---------------------------------------------------------------------------
def looks_like_toc_page(page_text: str) -> bool:
    """A page made mostly of numbered entries ending with a leader line and a page number."""
    lines = [l.strip() for l in (page_text or "").split("\n") if l.strip()]
    if not lines:
        return False
    entries = sum(1 for l in lines if _TOC_ENTRY.match(l))
    return entries >= 3 and entries >= 0.3 * len(lines)


def count_structure_symptoms(page_dict: dict) -> dict:
    """Counts the known failure symptoms in the text of the pages kept for chunking."""
    toc_pages = split_headings = detached_numbers = 0
    for text in (page_dict or {}).values():
        if looks_like_toc_page(text):
            toc_pages += 1
        lines = (text or "").split("\n")
        for i, line in enumerate(lines):
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if _is_split_heading(line) and nxt and _upperish(nxt):
                split_headings += 1
            elif _is_detached_number(lines, i):
                detached_numbers += 1
    total = toc_pages + split_headings + detached_numbers
    return {"toc_pages": toc_pages, "split_headings": split_headings,
            "detached_numbers": detached_numbers, "total": total}


# ---------------------------------------------------------------------------
# Text extraction (repair: re-join split headings only)
# ---------------------------------------------------------------------------
def _repair_split_headings(text_std: str, text_loose: str) -> str:
    """
    Replaces ONLY split heading lines of the standard extraction with the merged
    heading line found in a looser (y_tolerance=3) extraction of the same area.
    All other lines are kept exactly as extracted by the standard settings.
    """
    merged = {}
    for line in text_loose.split("\n"):
        m = _NUMBERED_LINE.match(line.strip())
        if m and m.group(1) not in merged:
            merged[m.group(1)] = line.strip()

    lines = text_std.split("\n")
    out = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        m_split = _SPLIT_HEADING.match(line)
        m_num = _NUMBER_ONLY.match(line)

        # "7.2 S L" (+ "ICUREZZA OGICA")  ->  "7.2 SICUREZZA LOGICA"
        if m_split and _is_split_heading(line) and m_split.group(1) in merged:
            full = merged[m_split.group(1)]
            if full != line and full.split()[1:2] and full.split()[1][:1] == line.split()[1][:1]:
                out.append(full)
                nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
                if nxt and _upperish(nxt) and all(w in full for w in nxt.split()):
                    i += 1  # the small-caps remainder line is now part of the heading
                i += 1
                continue

        # "GRUPPI UTENTE ..." + "13"  /  "13" + "GRUPPI UTENTE ..."  ->  "13 GRUPPI UTENTE ..."
        if m_num and _is_detached_number(lines, i) and m_num.group(1) in merged:
            full = merged[m_num.group(1)]
            prev = out[-1].strip() if out else ""
            nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if prev and _upperish(prev) and prev in full:
                out[-1] = full
                i += 1
                continue
            if nxt and _upperish(nxt) and nxt in full:
                out.append(full)
                i += 2
                continue

        out.append(lines[i])
        i += 1
    return "\n".join(out)


def extract_text(cropped_page):
    """
    Same call as before: cropped_page.extract_text(y_tolerance=1.5).
    In repair mode, if the area contains a split heading, those heading lines (only)
    are re-joined using a looser extraction of the same area.
    """
    text = cropped_page.extract_text(y_tolerance=1.5)
    if not is_repair_mode() or not text:
        return text
    lines = text.split("\n")
    if not any(_is_split_heading(l) or _is_detached_number(lines, i) for i, l in enumerate(lines)):
        return text
    loose = cropped_page.extract_text(y_tolerance=3) or ""
    return _repair_split_headings(text, loose)


# ---------------------------------------------------------------------------
# Table detection (repair: ignore cell shading when it only adds phantom columns)
# ---------------------------------------------------------------------------
def _is_shading_rect(obj) -> bool:
    """A filled, non-stroked box larger than a border line: a cell background colour."""
    return (obj.get("object_type") == "rect" and bool(obj.get("fill")) and not obj.get("stroke")
            and min(obj.get("width", 0), obj.get("height", 0)) > 2)


def find_tables(page):
    """
    Same call as before: page.find_tables().
    In repair mode, each table is compared with the same table detected without cell
    shading; the shading-free version is used ONLY if it is the same table (same box,
    same number of rows) with fewer (phantom) columns. Otherwise the original is kept.
    """
    tables = page.find_tables()
    if not is_repair_mode() or not tables:
        return tables
    try:
        unshaded = page.filter(lambda o: not _is_shading_rect(o)).find_tables()
    except Exception:
        return tables

    result = []
    for table in tables:
        chosen = table
        for candidate in unshaded:
            if all(abs(a - b) <= 2 for a, b in zip(table.bbox, candidate.bbox)):
                rows_orig, rows_new = table.extract(), candidate.extract()
                if rows_orig and rows_new and len(rows_new) == len(rows_orig) and len(rows_new[0]) < len(rows_orig[0]):
                    chosen = candidate
                break
        result.append(chosen)
    return result
