# backend/src/ingestion/content_integrity.py
"""
Content integrity check (meaning preservation through ingestion)
=================================================================
After a document is indexed, the text that was extracted from each PDF page is compared with the
text that is actually STORED in the vector database for that document (read back from Qdrant, so
the final indexed content is tested, not only the parser).

Two kinds of differences are reported:
  - VALUE: a value from the PDF is missing or changed in the indexed text. Values are numbers
    with a decimal separator, ranges ("2-8 °C", "15–25"), signed values ("-20", "± 0,5"),
    numbers with a unit ("5 barG", "2 degC", "10 mL", "95 %") and document identifiers
    ("PROC-000123", "SOP-QA-001").
  - TEXT: a line of the PDF (3+ words) cannot be found in the indexed text (e.g. a dropped line).

Intended exclusions are not compared: title / contents / signature pages, running headers and
footers, page numbers, reversed (mirrored) flowchart text, stamp artifacts and revision-history
sections (see process_languages.py).

The findings are stored per document (table content_integrity). The signed approval in the
metadata review window is blocked until the reviewer has compared the listed excerpts with the
PDF and either confirmed them or excluded the document (routes_sops_review.py).
"""
import json
import re
import threading
import unicodedata
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Source text handed over by the PDF processor (same process, sequential ingestion)
# ---------------------------------------------------------------------------
_SOURCES = {}
_SOURCES_LOCK = threading.Lock()

MAX_FINDINGS_STORED = 200


def _key(pdf_path: str) -> str:
    import os
    return os.path.normcase(os.path.abspath(pdf_path))


def record_source(pdf_path: str, pages: dict, is_excluded_line, heading_pattern=None,
                  drop_preamble: bool = False, drop_phrases=()) -> None:
    """
    pages: {page_number: {"extracted": text as extracted, "skipped": revision-history text}}
    is_excluded_line(line) -> True for lines the cleaning removes on purpose.
    heading_pattern: function(line) -> True for a section heading (the chunker's rule). Headings are compared for their values
        only (their text becomes the section title and, for a section without body, only a breadcrumb).
    drop_preamble: the chunker leaves out the text before the first section heading (title block,
        signatures, translation notes): those lines are not compared.
    drop_phrases: a section whose whole text is one of these ("Not applicable", "N/A", ...) is left out.
    """
    phrases = {p.strip().lower() for p in (drop_phrases or ())}
    prepared = {}
    seen_heading = False
    for page_num in sorted(pages or {}, key=int):
        item = pages[page_num]
        skipped = set(l.strip() for l in _sanitize(item.get("skipped") or "").split("\n") if l.strip())
        lines = []
        for line in _sanitize(item.get("extracted") or "").split("\n"):
            line_str = line.strip()
            if not line_str or line_str in skipped:
                continue
            try:
                if is_excluded_line(line_str):
                    continue
            except Exception:
                pass
            is_heading = bool(heading_pattern is not None and heading_pattern(line_str))
            if is_heading:
                seen_heading = True
            elif drop_preamble and not seen_heading:
                continue                      # text before the first section heading
            if line_str.lower() in phrases:
                continue                      # "Not applicable" section body
            lines.append((line_str, is_heading))
        prepared[int(page_num)] = lines
    with _SOURCES_LOCK:
        _SOURCES[_key(pdf_path)] = prepared


def take_source(pdf_path: str):
    with _SOURCES_LOCK:
        return _SOURCES.pop(_key(pdf_path), None)


def _sanitize(text: str) -> str:
    """The same character clean-up as BaseSOPProcessor.sanitize_text (intended conversions)."""
    from .process_languages import BaseSOPProcessor
    return BaseSOPProcessor.sanitize_text(text or "")


# ---------------------------------------------------------------------------
# Normalisation and value extraction
# ---------------------------------------------------------------------------
_DASHES = dict.fromkeys(map(ord, "\u2010\u2011\u2012\u2013\u2014\u2015\u2212\ufe63\uff0d"), "-")
_UNITS = (
    r"°\s?[CFK]|°|%|‰|degC|degF|degK|mbarG|mbarA|mbar|barG|barA|barg|bar|psiG|psiA|psig|psi|"
    r"kPa|MPa|hPa|Pa|mmHg|ppm|ppmV|ppb|ppbV|mg/mL|mg/ml|µg/mL|ug/mL|g/L|mg/L|mol/L|mmol/L|"
    r"kg|mg|µg|ug|mcg|ng|g|mL|ml|µL|uL|dL|L|l|mm|cm|µm|um|nm|m|"
    r"rpm|RPM|min|sec|s|h|hrs|hr|ore|ora|Std|días|dias|days|day|giorni|Tage|"
    r"RH|UR|CFU|cfu|UFC|ufc|IU|UI|kGy|Gy|lux|lx|dB|Hz|kHz|V|mV|A|mA|W|kW|N|Nm|K|"
    r"mS/cm|µS/cm|uS/cm|S/cm|NTU|EU/mL|EU/ml|EU"
)
_NUM = r"\d+(?:[.,]\d+)*"
_VALUE_RE = re.compile(
    rf"(?<![\w.,/-])(?P<val>(?:±\s?|\+/-\s?)?[-+]?{_NUM}"
    rf"(?:\s?(?:-|±|\+/-|to|a|bis|al)\s?[-+]?{_NUM})?"
    rf"(?:\s?(?P<unit>{_UNITS})(?![A-Za-z]))?)"
    rf"(?![\w])"          # a complete value, not glued to a word ("20mg_10tabl", "1.10de" are not values)
)
_IDENTIFIER_RE = re.compile(r"\b[A-Z][A-Z0-9]{1,}(?:[-_/][A-Z0-9]+)+\b")
_LEADING_SECTION_NUMBER = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s+")


def _norm(text: str) -> str:
    """For comparison: Unicode NFKC, one kind of dash, whitespace collapsed to single spaces."""
    text = unicodedata.normalize("NFKC", text or "").translate(_DASHES)
    return re.sub(r"\s+", " ", text).strip()


def _alnum(text: str) -> str:
    return "".join(ch for ch in unicodedata.normalize("NFKC", text or "").lower() if ch.isalnum())


def _is_meaningful_value(match, line: str) -> bool:
    val = match.group("val")
    core = val.strip()
    if match.group("unit"):
        return True
    if re.search(r"\d\s?(?:-|±|\+/-|to|a|bis|al)\s?[-+]?\d", core):      # range / tolerance
        # a section number at the start of a heading ("5.2 Responsibilities") is not a value
        return True
    if core.startswith(("±", "+/-", "+")) or (core.startswith("-") and match.start() > 0 and line[match.start() - 1] == " "):
        return True                                                       # signed value
    if re.fullmatch(r"\d+[.,]\d+", core):                                 # decimal number
        # "5.2 Title" at the start of a line is a section number (its title is indexed without it)
        if match.start() == 0 and re.match(r"\.?\s+[^\W\d_]", line[match.end():] or ""):
            return False
        return True
    return False


def _values_in(line: str) -> list:
    """Values of a line as (value, start, end)."""
    found = []
    for m in _VALUE_RE.finditer(line):
        if _is_meaningful_value(m, line):
            val = m.group("val")
            lead = len(val) - len(val.lstrip())
            found.append((val.strip(), m.start() + lead, m.start() + lead + len(val.strip())))
    for m in _IDENTIFIER_RE.finditer(line):
        if re.search(r"\d", m.group(0)):
            found.append((m.group(0), m.start(), m.end()))
    return found


def _present(fragment: str, target_norm: str) -> bool:
    """fragment (normalised) occurs in the target, not as part of a longer number or word."""
    v = _norm(fragment)
    if not v:
        return True
    pattern = (r"(?<![\w])" if v[0].isalnum() else "") + re.escape(v) + (r"(?![\w])" if v[-1].isalnum() else "")
    if v[0].isdigit():
        pattern = r"(?<!\d[.,])" + pattern
    return re.search(pattern, target_norm) is not None


def _value_present(value: str, target_norm: str) -> bool:
    return _present(value, target_norm)


def _value_present_in_context(line: str, start: int, end: int, target_norm: str) -> bool:
    """
    The value must be found together with a neighbouring word of the same PDF line (the next one,
    or else the previous one), so a correct copy of the same value elsewhere in the document
    cannot hide a changed occurrence ("tra 2-" + "8 °C fino" indexed as "28 °C fino").
    """
    after = re.match(r"\s*\S+", line[end:])
    before = re.search(r"\S+\s*$", line[:start])
    contexts = []
    if after:
        contexts.append(line[start:end + after.end()])
    if before:
        contexts.append(line[before.start():end])
    if not contexts:
        return _present(line[start:end], target_norm)
    return any(_present(ctx, target_norm) for ctx in contexts)


def _line_present(line: str, target_alnum: str) -> bool:
    body = _alnum(_LEADING_SECTION_NUMBER.sub("", line))
    if len(body) < 12:
        return True
    if body in target_alnum:
        return True
    # A line split between two chunks (long sections are split into several chunks): the longest
    # beginning of the line that is present, followed by the rest of the line, also present.
    lo, hi = 0, len(body)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if body[:mid] in target_alnum:
            lo = mid
        else:
            hi = mid - 1
    return lo >= 4 and len(body) - lo >= 1 and body[lo:] in target_alnum


def _excerpt_around(text: str, start: int, end: int, width: int = 90) -> str:
    a, b = max(0, start - width), min(len(text), end + width)
    return ("…" if a > 0 else "") + text[a:b].strip() + ("…" if b < len(text) else "")


def _indexed_excerpt(line: str, value: str, target_flat: str) -> str:
    """Best-effort excerpt of the indexed text at the place where the PDF line should be."""
    words = [w for w in re.findall(r"[^\W\d_]{3,}", line)]
    lower = target_flat.lower()
    idx = line.find(value) if value else -1
    before = [w for w in re.findall(r"[^\W\d_]{3,}", line[:idx])] if idx > 0 else []
    after = [w for w in re.findall(r"[^\W\d_]{3,}", line[idx + len(value):])] if idx >= 0 else []
    candidates = []
    if len(before) >= 2:
        candidates.append(before[-2:])
    if len(after) >= 2:
        candidates.append(after[:2])
    if len(words) >= 3:
        candidates.append(words[:3])
    for cand in candidates:
        # the words in this order, with up to three other words between them
        # word boundaries + disjoint \w / \W classes: linear time, also on long dot leaders ("Signature ......")
        m = re.search(r"\b" + r"\W{1,20}(?:\w{1,40}\W{1,20}){0,3}".join(re.escape(w.lower()) for w in cand) + r"\b", lower)
        if m:
            return _excerpt_around(target_flat, m.start(), m.end())
    return ""


# ---------------------------------------------------------------------------
# Read back the indexed content
# ---------------------------------------------------------------------------

def read_indexed_texts(client, collection: str, sop_id: str) -> list:
    """All texts stored for one document: chunk text, section title and parent context."""
    from qdrant_client.http import models as rest_models
    texts, offset = [], None
    flt = rest_models.Filter(must=[rest_models.FieldCondition(key="sop_id", match=rest_models.MatchValue(value=sop_id))])
    while True:
        points, offset = client.scroll(collection_name=collection, scroll_filter=flt, limit=256, offset=offset,
                                       with_payload=True, with_vectors=False)
        for p in points:
            payload = p.payload or {}
            text = ""
            raw = payload.get("_node_content")
            if isinstance(raw, str):
                try:
                    text = json.loads(raw).get("text", "") or ""
                except Exception:
                    text = raw
            text = re.sub(r"^search_document:\s*", "", text or str(payload.get("text", "")))
            texts.append({"text": text, "section_title": str(payload.get("section_title") or ""),
                          "parent_context": str(payload.get("parent_context") or "")})
        if offset is None:
            break
    return texts


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------

def check_document(source_pages: dict, indexed: list, expected_chunks: int) -> dict:
    """Compares the source pages with the indexed texts. Returns the report (never raises)."""
    findings = []
    if len(indexed) != expected_chunks:
        findings.append({
            "kind": "CHUNKS", "page": None, "expected": f"{expected_chunks} chunks",
            "pdf_excerpt": "", "indexed_excerpt": f"{len(indexed)} chunks stored in the vector database",
            "message": "Not all text chunks of the document were stored in the vector database.",
        })
    combined = "\n\n".join(
        "\n".join(x for x in (t["section_title"], t["text"], t["parent_context"]) if x) for t in indexed
    )
    target_norm = _norm(combined)
    target_alnum = _alnum(combined)
    target_flat = re.sub(r"\s+", " ", combined)

    values_checked, lines_checked = 0, 0
    seen = set()
    flat = []
    for page in sorted(source_pages or {}):
        for entry in source_pages[page]:
            line, is_heading = entry if isinstance(entry, (list, tuple)) else (entry, False)
            flat.append((page, line, is_heading))

    def _add_value_finding(page, value, excerpt):
        key = ("VALUE", page, value, excerpt)
        if key in seen:
            return
        seen.add(key)
        findings.append({
            "kind": "VALUE", "page": page, "expected": value,
            "pdf_excerpt": excerpt[:300],
            "indexed_excerpt": _indexed_excerpt(excerpt, value, target_flat),
            "message": f"The value “{value}” from the PDF was not found unchanged in the indexed text.",
        })

    for idx, (page, line, is_heading) in enumerate(flat):
        if ("LINE", page, line) in seen:
            continue
        seen.add(("LINE", page, line))
        lines_checked += 1
        missing = False
        for value, start, end in _values_in(line):
            values_checked += 1
            if not _value_present_in_context(line, start, end, target_norm):
                missing = True
                _add_value_finding(page, value, line)
        # a value split over two lines of the PDF ("PROC-" / "000123", "2-" / "8 °C")
        if re.search(r"[^\W_]-$", line) and idx + 1 < len(flat):
            nxt = flat[idx + 1][1]
            tail = line.split()[-1]
            joined = tail + nxt
            for value, start, end in _values_in(joined):
                if start < len(tail) < end:
                    values_checked += 1
                    if not _value_present_in_context(joined, start, end, target_norm):
                        missing = True
                        _add_value_finding(page, value, line + " / " + nxt)
        if not missing and not is_heading and not _line_present(line, target_alnum):
            findings.append({
                "kind": "TEXT", "page": page, "expected": "",
                "pdf_excerpt": line[:300],
                "indexed_excerpt": _indexed_excerpt(line, "", target_flat),
                "message": "This line of the PDF was not found in the indexed text.",
            })
    for i, f in enumerate(findings, start=1):
        f["id"] = i
    return {
        "status": "findings" if findings else "ok",
        "checked_at_utc": datetime.now(timezone.utc).isoformat(),
        "pages_checked": len(source_pages or {}),
        "lines_checked": lines_checked,
        "values_checked": values_checked,
        "chunks_expected": expected_chunks,
        "chunks_indexed": len(indexed),
        "findings_total": len(findings),
        "findings": findings[:MAX_FINDINGS_STORED],
    }


def run_check(pdf_path: str, sop_id: str, expected_chunks: int, client, collection: str) -> dict:
    """Runs the check for one indexed document. On any error a report with status 'error' is returned."""
    try:
        source = take_source(pdf_path)
        if source is None:
            raise RuntimeError("the source text of the document was not available")
        if client is None:
            raise RuntimeError("the vector database could not be read back")
        indexed = read_indexed_texts(client, collection, sop_id)
        return check_document(source, indexed, expected_chunks)
    except Exception as e:
        return {
            "status": "error",
            "checked_at_utc": datetime.now(timezone.utc).isoformat(),
            "findings_total": 1,
            "findings": [{
                "id": 1, "kind": "CHECK_ERROR", "page": None, "expected": "", "pdf_excerpt": "",
                "indexed_excerpt": "",
                "message": f"The content check could not be completed ({e}). Compare the document with the PDF before approving it.",
            }],
        }


# ---------------------------------------------------------------------------
# Storage (SQLite, table created by init_db; created here too for a database
# restored from an older backup)
# ---------------------------------------------------------------------------
_TABLE_SQL = """
    CREATE TABLE IF NOT EXISTS content_integrity (
        sop_id TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        checked_at TEXT NOT NULL,
        report_json TEXT NOT NULL,
        reviewed_by TEXT,
        reviewed_at TEXT,
        review_decision TEXT
    )
"""


def _connect():
    from src.auth.database import get_connection
    conn = get_connection()
    conn.execute(_TABLE_SQL)
    return conn

def save_report(sop_id: str, report: dict) -> None:
    conn = _connect()
    try:
        conn.execute(
            "INSERT OR REPLACE INTO content_integrity (sop_id, status, checked_at, report_json, "
            "reviewed_by, reviewed_at, review_decision) VALUES (?, ?, ?, ?, NULL, NULL, NULL)",
            (sop_id, report["status"], report["checked_at_utc"], json.dumps(report, ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


def get_reports(sop_ids) -> dict:
    """{sop_id: {"status", "report", "reviewed_by", "reviewed_at", "review_decision"}}"""
    sop_ids = [s for s in dict.fromkeys(sop_ids or []) if s]
    if not sop_ids:
        return {}
    conn = _connect()
    try:
        rows = conn.execute(
            f"SELECT sop_id, status, report_json, reviewed_by, reviewed_at, review_decision FROM content_integrity "
            f"WHERE sop_id IN ({','.join('?' for _ in sop_ids)})", sop_ids
        ).fetchall()
    finally:
        conn.close()
    out = {}
    for sop_id, st, report_json, by, at, decision in rows:
        try:
            report = json.loads(report_json)
        except Exception:
            report = {"status": st, "findings": []}
        out[sop_id] = {"status": st, "report": report, "reviewed_by": by, "reviewed_at": at, "review_decision": decision}
    return out


def record_review(sop_id: str, reviewer: str, decision: str) -> None:
    conn = _connect()
    try:
        conn.execute(
            "UPDATE content_integrity SET reviewed_by = ?, reviewed_at = ?, review_decision = ? WHERE sop_id = ?",
            (reviewer, datetime.now(timezone.utc).isoformat(), decision, sop_id),
        )
        conn.commit()
    finally:
        conn.close()


def delete_report(sop_id: str) -> None:
    conn = _connect()
    try:
        conn.execute("DELETE FROM content_integrity WHERE sop_id = ?", (sop_id,))
        conn.commit()
    finally:
        conn.close()


def needs_review(entry) -> bool:
    """True if a document's check reported differences (or failed) and no reviewer decision exists yet."""
    if entry is None:
        return True   # never checked: must be compared with the PDF
    return entry["status"] != "ok" and not entry.get("review_decision")


def public_summary(entry) -> dict:
    """What the review window shows for one document."""
    if entry is None:
        return {
            "status": "not_checked", "findings_total": 1, "reviewed_by": None,
            "findings": [{"id": 1, "kind": "CHECK_ERROR", "page": None, "expected": "", "pdf_excerpt": "",
                          "indexed_excerpt": "",
                          "message": "No content check is available for this document. Compare it with the PDF before approving it."}],
        }
    report = entry["report"]
    return {
        "status": entry["status"],
        "findings_total": report.get("findings_total", len(report.get("findings", []))),
        "findings": report.get("findings", []),
        "values_checked": report.get("values_checked"),
        "lines_checked": report.get("lines_checked"),
        "reviewed_by": entry.get("reviewed_by"),
        "review_decision": entry.get("review_decision"),
    }
