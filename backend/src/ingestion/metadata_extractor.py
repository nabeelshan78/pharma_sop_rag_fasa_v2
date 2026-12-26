"""
metadata_extractor.py
---------------------
Centralized metadata extraction logic.

Strategy (in order, no LLM unless all regex attempts fail):
  1. Title page regex   (works for all 5 languages — labels are English)
  2. Language-aware header regex  (per-language label variants)
  3. LLM fallback       (only if every field is still None)
"""

import re
import logging
from typing import Optional

from src.auth.database import get_config

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# PDF character codes "(cid:NN)"
# ---------------------------------------------------------------------------
# Some PDFs write the title-page values (number, title, revision) with fonts that have no
# character map, so the PDF library returns "(cid:66)(cid:97)(cid:99)..." instead of "Bac...".
# For such fonts the codes are either the character codes themselves (66 = "B") or Word's
# glyph numbering, shifted by 29 (3 = " ", 40 = "E"). A run of codes is decoded only if the
# result is clean, readable text; otherwise it is left unchanged. Used for METADATA ONLY.
_CID_RUN = re.compile(r"(?:\(cid:\d+\))+")
_CID_CODE = re.compile(r"\(cid:(\d+)\)")
_CID_OFFSETS = (0, 29)


def _decode_cid_run(codes):
    for offset in _CID_OFFSETS:
        chars = [n + offset for n in codes]
        if not all(32 <= c <= 126 or 160 <= c <= 255 for c in chars):
            continue
        text = "".join(chr(c) for c in chars)
        readable = sum(ch.isalnum() or ch in " -./,():'&" for ch in text)
        if readable >= 0.9 * len(text) and any(ch.isalnum() for ch in text):
            return text
    return None


def decode_cid_text(text):
    """Replaces runs of "(cid:NN)" codes by the characters they stand for, when that is unambiguous."""
    if not text or "(cid:" not in text:
        return text

    def _replace(m):
        decoded = _decode_cid_run([int(n) for n in _CID_CODE.findall(m.group(0))])
        return decoded if decoded is not None else m.group(0)
    return _CID_RUN.sub(_replace, text)


def _clean_document_title(title: str) -> str:
    """
    Strips known document numbers and version numbers from the end of the title.
    Case-insensitive. Handles variants like 'ver.09', 'v 1.2', 'PROC-000098'.
    """
    if not title:
        return title
        
    cleaned = title.strip()
    version_pattern = r"(?:\s*[-_:]*\s*(?<![^\W\d_])(?:ver(?:sion)?|rev(?:ision)?|v)\.?\s*\d[\d.]*)$"
    doc_num_pattern = r"(?:\s*[-_:]*\s*[A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)$"
    
    while True:
        prev = cleaned
        cleaned = re.sub(version_pattern, "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = re.sub(doc_num_pattern, "", cleaned, flags=re.IGNORECASE).strip()
        cleaned = re.sub(r"[-_:]+$", "", cleaned).strip()
        if cleaned == prev:
            break
    return cleaned


# ============================================================
# TITLE-PAGE REGEX  (labels are always English across all langs)
# ============================================================

import fitz

def extract_from_form_fields(pdf_path: str) -> dict:
    """
    Extracts metadata directly from PDF AcroForm fields.
    Works for MasterControl and other form-based SOP formats.
    This is the most reliable method when available.
    """
    meta = {"document_number": None, "document_title": None, "version_number": None}
    
    # Field name mappings — covers known variants
    NUMBER_KEYS  = {"documentnumber", "docnumber", "number", "doc_number", "docno"}
    TITLE_KEYS   = {"title", "englishtitle", "title(en)", "doctitle", "localtitle"}
    VERSION_KEYS = {"revision", "rev", "version", "versionnumber", "revisionnumber"}

    try:
        doc = fitz.open(pdf_path)
        for page in doc:
            widgets = page.widgets()
            if not widgets:
                continue
            for widget in widgets:
                name  = (widget.field_name  or "").strip().lower().replace(" ", "").replace("_", "")
                value = (widget.field_value or "").strip()
                if not value:
                    continue
                if name in NUMBER_KEYS and not meta["document_number"]:
                    meta["document_number"] = value
                elif name in TITLE_KEYS and not meta["document_title"]:
                    meta["document_title"] = value
                elif name in VERSION_KEYS and not meta["version_number"]:
                    meta["version_number"] = value
        doc.close()
    except Exception as e:
        logger.warning(f"Form field extraction failed: {e}")

    if meta["document_title"]:
        meta["document_title"] = _clean_document_title(meta["document_title"])

    return meta


def extract_from_title_page(text: str) -> dict:
    """
    Parses the standard pharma SOP title page.
    Labels are always English regardless of document language.

    Returns a dict with keys: document_number, document_title, version_number
    (any field that could not be found is None).
    """
    meta = {"document_number": None, "document_title": None, "version_number": None}
    if not text:
        return meta

    t = text

    # --- Document Number ---
    # Matches: "Number: PROC-011503" / "Number: SUP-0123"
    m = re.search(r"Number\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)", t, re.IGNORECASE)
    if m:
        meta["document_number"] = m.group(1).strip()

    # --- Version / Revision ---
    m = re.search(r"(?<![^\W\d_])(?:v(?:er(?:sion)?)?|rev(?:ision)?)\.?\s*[:\-]?\s*(\d[\d.]*)", t, re.IGNORECASE)
    if m:
        meta["version_number"] = m.group(1).strip()
    else:
        # fallback: digit(s) immediately before "Release" or "Draft"
        m = re.search(r"(\d{1,2})\s+(?:Release|Draft)", t, re.IGNORECASE)
        if m:
            meta["version_number"] = m.group(1).strip()

    # --- Title ---
    m = re.search(r"Title\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)", t, re.IGNORECASE)
    if m:
        meta["document_title"] = _clean_document_title(m.group(1).strip())

    return meta


# ============================================================
# LANGUAGE-AWARE HEADER REGEX
# ============================================================

# Per-language label variants for the three fields.
# Each entry: (field_name, list_of_regex_patterns)
_LANG_PATTERNS = {
    "en": {
        "document_number": [r"Number\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)"],
        "version_number":  [r"(?<![^\W\d_])(?:v(?:er(?:sion)?)?|rev(?:ision)?)\.?\s*[:\-]?\s*(\d[\d.]*)",
                            r"(\d{1,2})\s+(?:Release|Draft)"],
        "document_title":  [r"Title\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)"],
    },
    "de": {
        "document_number": [r"Nummer\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)",
                            r"Number\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)"],
        "version_number":  [r"(?<![^\W\d_])(?:v(?:er(?:sion)?)?|rev(?:ision)?)\.?\s*[:\-]?\s*(\d[\d.]*)",
                            r"(\d{1,2})\s+(?:Freigabe|Entwurf)"],
        "document_title":  [r"Titel\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)",
                            r"Title\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)"],
    },
    "it": {
        "document_number": [r"Numero\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)",
                            r"Codice\s*[:\-]?\s*(?:[A-Za-z]+\s+)*([A-Z]{2,10}[-_]\d{2,}(?:[-_]\d+)*)",
                            r"Number\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)"],
        "version_number":  [r"(?<![^\W\d_])(?:v(?:er(?:sion)?)?|rev(?:isione)?)\.?\s*[:\-]?\s*(\d[\d.]*)",
                            r"(\d{1,2})\s+(?:Rilascio|Bozza)"],
        "document_title":  [r"Titolo\s*(?:locale)?\s*[:\-]\s*([^\n]+)",
                            r"Title\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)",
                            r"SOP-\d{2,3}\s*[-:]\s*([^\n]+)"],
    },
    "pt": {
        "document_number": [r"N[uú]mero\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)",
                            r"Number\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)"],
        "version_number":  [r"(?<![^\W\d_])(?:v(?:er(?:s[aã]o)?)?|rev(?:is[aã]o)?)\.?\s*[:\-]?\s*(\d[\d.]*)",
                            r"(\d{1,2})\s+(?:Lan[çc]amento|Rascunho)"],
        "document_title":  [r"T[ií]tulo\s*(?:Local)?\s*[:\-]\s*([^\n]+)",
                            r"Title\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)"],
    },
    "es": {
        "document_number": [r"N[uú]mero\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)",
                            r"Number\s*[:\-]\s*([A-Z]{2,10}[-_]\d{3,}(?:[-_]\d+)*)"],
        "version_number":  [r"(?<![^\W\d_])(?:v(?:er(?:si[oó]n)?)?|rev(?:isi[oó]n)?)\.?\s*[:\-]?\s*(\d[\d.]*)",
                            r"(\d{1,2})\s+(?:Lanzamiento|Borrador)"],
        "document_title":  [r"T[ií]tulo\s*(?:Local)?\s*[:\-]\s*([^\n]+)",
                            r"Title\s*(?:\([A-Z]{2}\))?\s*[:\-]\s*([^\n]+)"],
    },
}


def extract_from_header(text: str, language: str = "en") -> dict:
    """
    Extracts metadata from page headers using language-aware regex patterns.
    Falls back to English patterns for unknown languages.
    Searches the first 1500 characters only.
    """
    meta = {"document_number": None, "document_title": None, "version_number": None}
    if not text:
        return meta

    t = text[:1500]
    patterns = _LANG_PATTERNS.get(language, _LANG_PATTERNS["en"])

    for field, pats in patterns.items():
        for pat in pats:
            m = re.search(pat, t, re.IGNORECASE)
            if m:
                meta[field] = m.group(1).strip()
                break  # first match wins for this field

    if meta["document_title"]:
        meta["document_title"] = _clean_document_title(meta["document_title"])

    return meta


def extract_from_dynamic_prefixes(text: str) -> dict:
    """
    Extracts the document_number using dynamically configured prefixes from the database.
    This acts as a powerful gap-filler if standard regex misses the format.
    """
    meta = {"document_number": None, "document_title": None, "version_number": None}
    if not text:
        return meta
        
    try:
        from src.auth.database import get_config
        prefix_str = get_config("document_prefixes")
        if not prefix_str:
            return meta
            
        prefixes = [p.strip() for p in prefix_str.split(",") if p.strip()]
        if not prefixes:
            return meta
            
        safe_prefixes = "|".join([re.escape(p) for p in prefixes])
        
        # Match the prefix followed by numbers and optional hyphens/underscores
        pattern = rf"(?:{safe_prefixes})[-_]*\d+(?:[-_]\d+)*"
        
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            meta["document_number"] = m.group(0).strip()
            
    except Exception as e:
        logger.warning(f"Dynamic prefix extraction failed: {e}")
        
    return meta

def extract_version_from_dynamic_prefixes(text: str) -> dict:
    """
    Extracts the version_number using dynamically configured prefixes from the database.
    This acts as an additional fallback layer if standard regex misses the version.
    """
    meta = {"document_number": None, "document_title": None, "version_number": None}
    if not text:
        return meta
        
    try:
        from src.auth.database import get_config
        prefix_str = get_config("version_prefixes")
        if not prefix_str:
            return meta
            
        prefixes = [p.strip() for p in prefix_str.split(",") if p.strip()]
        if not prefixes:
            return meta
            
        safe_prefixes = "|".join([re.escape(p) for p in prefixes])
        
        # Match the prefix followed by numbers
        pattern = rf"(?<![^\W\d_])(?:{safe_prefixes})\s*(\d{{1,3}})"
        
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            meta["version_number"] = m.group(1).strip()
            
    except Exception as e:
        logger.warning(f"Dynamic version prefix extraction failed: {e}")
        
    return meta

# ============================================================
# MERGE HELPER
# ============================================================

def _is_meta_complete(meta: dict) -> bool:
    """Returns True only if ALL three fields are populated."""
    return all(meta.get(k) for k in ("document_number", "document_title", "version_number"))


def _is_meta_empty(meta: dict) -> bool:
    """Returns True if NO fields were extracted."""
    return not any(meta.get(k) for k in ("document_number", "document_title", "version_number"))


def merge_meta(primary: dict, fallback: dict) -> dict:
    """Fills any None fields in primary from fallback."""
    result = dict(primary)
    for k in ("document_number", "document_title", "version_number"):
        if not result.get(k) and fallback.get(k):
            result[k] = fallback[k]
    return result

def get_metadata_quality(meta: dict) -> str:
    fields = [meta.get("document_number"), meta.get("document_title"), meta.get("version_number")]
    filled = sum(1 for f in fields if f)
    if filled == 3:
        return "complete"
    elif filled > 0:
        return "partial"
    else:
        return "failed"
    
# ============================================================
# LLM FALLBACK
# ============================================================

def extract_via_llm(texts: list[str], hint: str = "") -> dict:
    meta = {"document_number": None, "document_title": None, "version_number": None}

    # Send more text — 3000 chars instead of 1500
    # and don't truncate each snippet too aggressively
    combined = "\n\n---\n\n".join(t[:800] for t in texts if t)[:3000]
    if not combined.strip():
        return meta

    # print(f"\n🤖 LLM fallback triggered. Sending combined text (up to 3000 chars):\n{combined}\n")
    
    try:
        from src.auth.database import get_config
        doc_prefix_str = get_config("document_prefixes") or "PROC-, SUP-, DOC-"
        ver_prefix_str = get_config("version_prefixes") or "V, V., Ver, Version, Rev, Rev."
    except:
        doc_prefix_str = "PROC-, SUP-, DOC-"
        ver_prefix_str = "V, V., Ver, Version, Rev, Rev."

    prompt = f"""You are a strict metadata extractor for pharmaceutical Standard Operating Procedures (SOPs).
Your ONLY job is to extract exactly three fields from the document text provided.

CRITICAL RULES:
- Return ONLY a valid JSON object. No explanation, no preamble, no markdown fences.
- If you are not confident a field is correct, return null for that field.
- NEVER invent, guess, or hallucinate values. A null is always better than a wrong value.
- Do NOT return partial matches, fragments, or label names as values.

FIELD DEFINITIONS:

1. document_number
   The unique document control identifier. You MUST scan the ENTIRE text before deciding. Pick the BEST match using this priority order:

   PRIORITY 1 (strongest) — Structured alphanumeric ID with hyphens and digits:
   CRITICAL: Ensure you specifically look for the system's configured document prefixes: {doc_prefix_str}
   Examples: "QMS-008912", "ENV-00451", "IT-009182", "SOP-0088", PROC-2343, SUP-1256, DOC-0012 etc.
   These look like: PREFIX-DIGITS
   These can be inline with version: "QMS-008912 V.04" → pick "QMS-008912"
   Or in brackets: "(ENV-00451)" → pick "ENV-00451"
   Or can be in any other part of the text — header, footer, centered text, watermarks.
   *CRITICAL: If a Priority 1 format exists ANYWHERE in the document, it OVERRIDES any Priority 2 matches.*

   PRIORITY 2 (weaker) — Series/procedure number with hash:
   Examples: "#9942-X", "#8811-C"
   Only use this if NO Priority 1 format exists anywhere in the text.

   REJECT if too longer or looks like a sentence.
   REJECT pure numbers with no letters.

2. document_title
   The full human-readable name/description of the document.
   Common locations:
   - Near labels: "Title:", "Title (EN):", "Local Title:"
   - As a centered line in the page header block (e.g. "Equipment Sterilization Protocol", "Air Quality Monitoring")
   - The most descriptive short phrase that describes what the SOP is about.
   REJECT if identical to document_number, all caps abbreviations only, too short or too long.
   
3. version_number
   The numeric revision or version. Extract ONLY the number, strip the prefix.
   CRITICAL: Ensure you specifically look for the system's configured version prefixes: {ver_prefix_str}
   Found as:
   - After label: "Revision: 01" → "01", "Rev: 03" → "03", "Version: 7" → "07"
   - Suffix on doc number line: "QMS-008912 V.04" → "04", "SOP-0088 VER.02" → "02"
   - In brackets: "MFG-0005432 (V.12)" → "12"
   - Before status: "01 Release" → "01", "03 Approved" → "03"
   ALWAYS strip the V., VER., Rev prefix — return just the digits: "04" not "V.04"
   REJECT if longer than 10 characters or contains letters other than a leading V/R prefix.
   If version appears on the SAME LINE as the document number, it belongs to that document.

{f'LANGUAGE HINT: The document is in {hint}. Look for field labels in that language as well as English.' if hint else ''}

PRIORITY EXAMPLES (study these carefully to understand the extraction logic):
Input: "Standard Operating Procedure #9942-X\\nEquipment Sterilization Protocol\\nDate\\nQMS-008912 V.04"
Output: {{"document_number": "QMS-008912", "document_title": "Equipment Sterilization Protocol", "version_number": "04"}}
Reason: QMS-008912 is Priority 1, beats #9942-X which is Priority 2. V.04 is on same line so version=04.

Input: "Standard Operating Procedure #8811-C\\nAir Quality Monitoring\\nDate (ENV-00451)"
Output: {{"document_number": "ENV-00451", "document_title": "Air Quality Monitoring", "version_number": null}}
Reason: ENV-00451 found inside brackets, Priority 1. #8811-C ignored.

Input: "MFG-0005432 (V.12)\\nMixer Calibration Guidelines"
Output: {{"document_number": "MFG-0005432", "document_title": "Mixer Calibration Guidelines", "version_number": "12"}}
Reason: Version extracted from brackets, stripped to digits only.

Input: "Number: IT-009182\\nTitle: Server Access Policy\\nRevision: 03\\nStatus: Release"
Output: {{"document_number": "IT-009182", "document_title": "Server Access Policy", "version_number": "03"}}

Input: "SOP-0088 VER.02\\n(rest of document...)"
Output: {{"document_number": "SOP-0088", "document_title": null, "version_number": "02"}}
Reason: No clear title line present, return null rather than guessing.

DOCUMENT TEXT:
---
{combined}
---

Respond with ONLY this JSON structure, nothing else:
{{"document_number": "..." or null, "document_title": "..." or null, "version_number": "..." or null}}"""

    try:
        from llama_index.llms.ollama import Ollama
        from src.config import CFG
        from src.auth.database import get_config

        llm_model = get_config("active_model") or CFG.DEFAULT_LLM_MODEL

        llm = Ollama(
            model=llm_model,
            base_url=CFG.OLLAMA_URL,
            temperature=0,
            request_timeout=300,
            context_window=2048,
            additional_kwargs={"num_predict": 300}
        )

        response = llm.complete(prompt)
        print(f"LLM raw response: {response}")  # Debug log of the raw LLM output before parsing
        raw = str(response).strip()

        raw = re.sub(r"```(?:json)?", "", raw).strip().strip("`").strip()

        import json
        parsed = json.loads(raw)
        for k in ("document_number", "document_title", "version_number"):
            v = parsed.get(k)
            if v and str(v).lower() not in ("null", "none", ""):
                meta[k] = str(v).strip()

    except Exception as e:
        logger.warning(f"LLM metadata fallback failed: {e}")

    return meta