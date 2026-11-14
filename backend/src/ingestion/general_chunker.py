"""
general_chunker.py
------------------
General-Purpose Chunker for the Multi-Strategy Ingestion Pipeline.

Handles documents that lack the strict numbered-header structure required
by the High-Fidelity semantic chunker.  Operates in two phases:

Phase 1 — Opportunistic Header Detection:
    Scans for lines that *look* like section titles using heuristic signals
    (ALL CAPS, Title Case, known SOP keywords, lettered prefixes, etc.).
    If >= 2 potential headers are found, text is segmented around them.

Phase 2 — Recursive Paragraph-Aware Splitting (fallback):
    If < 2 headers are detected, falls back to paragraph-boundary splitting
    with configurable word-level overlap for cross-chunk context continuity.

Both phases feed into the inherited _split_large_chunks() for parent-child
splitting and _inject_context_and_clean() for breadcrumb injection — ensuring
the output schema is IDENTICAL to the High-Fidelity pipeline.
"""

import re
import logging
from typing import Any, Dict, List, Set, Optional

from .chunker import BaseSOPSemanticChunker

logger = logging.getLogger(__name__)


# ===========================================================================
# Known SOP Section Keywords (multi-language)
# ===========================================================================
# These are single-word or very common short-phrase markers that appear as
# standalone section titles in pharmaceutical SOPs.  Used by the opportunistic
# header detector to recognize sections even without numbered prefixes.

_SOP_SECTION_KEYWORDS: Set[str] = {
    # English
    "purpose", "scope", "procedure", "procedures", "objective", "objectives",
    "definitions", "definition", "responsibilities", "responsibility",
    "references", "reference", "introduction", "background", "equipment",
    "materials", "safety", "precautions", "documentation", "training",
    "quality", "compliance", "appendix", "appendices", "glossary",
    "abbreviations", "overview", "requirements", "process", "applicability",
    "summary", "conclusion", "description", "general", "principles",
    "prerequisites", "warnings", "distribution",
    # German
    "zweck", "geltungsbereich", "verfahren", "ziel", "definitionen",
    "verantwortlichkeiten", "referenzen", "einleitung", "hintergrund",
    "sicherheit", "dokumentation", "schulung", "anforderungen",
    "prozess", "grundlagen", "voraussetzungen", "beschreibung",
    # Italian
    "scopo", "procedura", "obiettivo", "definizioni",
    "introduzione", "sicurezza", "documentazione", "formazione",
    "requisiti", "processo", "descrizione", "premessa",
    # Portuguese
    "objetivo", "procedimento", "introdução", "segurança",
    "documentação", "treinamento", "requisitos", "processo",
    "descrição", "finalidade",
    # Spanish
    "alcance", "procedimiento", "introducción", "seguridad",
    "documentación", "capacitación", "requisitos", "descripción",
}

# Multi-word section titles found in pharma SOPs
_SOP_SECTION_PHRASES: Set[str] = {
    # English
    "table of contents", "change history", "revision history",
    "document history", "related documents", "cross references",
    "safety precautions", "quality control", "quality assurance",
    "standard operating procedure", "roles and responsibilities",
    # German
    "campo di applicazione", "änderungshistorie",
    # Italian
    "campo di applicazione",
    # Spanish
    "historial de cambios", "tabla de contenido",
}


# ===========================================================================
# General-Purpose Chunker
# ===========================================================================

class GeneralPurposeChunker(BaseSOPSemanticChunker):
    """
    Chunker for documents lacking strict numbered-header structure.

    Inherits from BaseSOPSemanticChunker to reuse:
      - _split_large_chunks()       (parent-child splitting for oversized chunks)
      - _find_pages_for_child()     (precise child-to-page mapping)
      - _inject_context_and_clean() (breadcrumb injection & ghost removal)

    Overrides chunk_document() with the two-phase GP logic.
    """

    def __init__(
        self,
        max_chunk_words: int = 250,
        overlap_words: int = 50,
    ) -> None:
        """
        Args:
            max_chunk_words: Target maximum words per chunk before parent-child
                             splitting kicks in.  Chunks will be approximately
                             this size after the recursive splitter.
            overlap_words:   Number of trailing words from the previous chunk
                             to prepend to the next chunk, ensuring cross-chunk
                             context continuity.
        """
        # Initialize the base class with inert values — we never invoke the
        # HF chunking logic from the parent; we only reuse its post-processing
        # utilities (_split_large_chunks, _inject_context_and_clean).
        super().__init__(
            header_pattern=re.compile(r"^$"),   # Never matches (unused)
            drop_phrases=set(),                 # No GP-level noise filtering
            history_keywords=[],                # No GP-level history detection
            drop_chunk_zero=False,              # Retain all content
        )
        self.max_chunk_words = max_chunk_words
        self.overlap_words = overlap_words

    # =================================================================
    # PUBLIC API (overrides BaseSOPSemanticChunker.chunk_document)
    # =================================================================

    def chunk_document(self, page_dict: Dict[str, str]) -> List[Dict[str, Any]]:
        """
        Processes a document through the General-Purpose pipeline.

        Identical signature and output schema to the HF chunker's
        chunk_document(), ensuring downstream compatibility.

        Args:
            page_dict: Dictionary mapping page number strings to cleaned
                       page text (same input the HF chunker receives).

        Returns:
            List of chunk dicts with keys: section_id, section_title,
            level, content, pages, chunk_id, chunk_type, parent_context.
        """
        if not page_dict:
            return []

        # =============================================================
        # Phase 1: Opportunistic Header Detection
        # =============================================================
        detected_headers = self._detect_opportunistic_headers(page_dict)

        if len(detected_headers) >= 2:
            print(f"      [GP Chunker] Detected {len(detected_headers)} "
                  f"opportunistic headers → segmenting by headers")
            chunks = self._segment_by_headers(page_dict, detected_headers)
        else:
            print(f"      [GP Chunker] {len(detected_headers)} headers found "
                  f"(below threshold) → recursive paragraph splitting")
            chunks = self._recursive_split(page_dict)

        if not chunks:
            return []

        # =============================================================
        # Phase 2: Size-aware post-processing (reused from base class)
        # =============================================================

        # Split oversized chunks into parent-child pairs (zero overlap,
        # full parent_context for LLM generation)
        chunks = self._split_large_chunks(chunks, page_dict, max_words=300)

        # Inject breadcrumbs and remove ghosts
        chunks = self._inject_context_and_clean(chunks)

        print(f"      [GP Chunker] Produced {len(chunks)} final chunks")
        return chunks

    # =================================================================
    # PHASE 1a — Opportunistic Header Detection
    # =================================================================

    def _detect_opportunistic_headers(
        self,
        page_dict: Dict[str, str],
    ) -> List[Dict[str, Any]]:
        """
        Scans every line of every page for text that *looks* like a section
        header using multiple heuristic signals.

        Returns a list of header descriptors sorted in document order:
            [{"page_num": int, "line_idx": int, "text": str, "type": str}, ...]
        """
        headers: List[Dict[str, Any]] = []

        for page_num_str in sorted(page_dict.keys(), key=lambda x: int(x)):
            page_text = page_dict[page_num_str]
            page_num = int(page_num_str)
            lines = page_text.split('\n')

            for line_idx, raw_line in enumerate(lines):
                line = raw_line.strip()

                # --- Quick reject filters ---
                if not line or len(line) < 2:
                    continue
                # Table rows (Markdown)
                if line.startswith('|') or line.startswith('---'):
                    continue
                # OCR artifacts
                if line.startswith('[OCR') or line.startswith('[END'):
                    continue

                words = line.split()
                word_count = len(words)

                # We no longer reject long lines here because they might
                # be inline headers (e.g., "Scope: This procedure is...").
                # The length checks are now handled per-heuristic.

                # Minimum: must contain at least one alphabetic character
                if not any(c.isalpha() for c in line):
                    continue

                header_info = self._classify_header_candidate(
                    line, words, word_count, lines, line_idx,
                )

                if header_info:
                    headers.append({
                        "page_num": page_num,
                        "line_idx": line_idx,
                        "text": header_info["title"],
                        "body": header_info.get("body", ""),
                        "type": header_info["type"],
                    })

        # =============================================================
        # STRICT PRIORITY FILTERING (Option B)
        # =============================================================
        # If we have at least 2 Tier 1 headers (lettered, colon, or bracketed),
        # completely discard the weaker Tier 2 headers to prevent false
        # boundaries (like random warning boxes or ALL CAPS sentences).
        tier1_types = {"lettered", "colon", "bracketed"}
        tier1_headers = [h for h in headers if h["type"] in tier1_types]
        
        if len(tier1_headers) >= 2:
            print(f"      [GP Chunker] Strict Priority: Found {len(tier1_headers)} Tier 1 headers. Discarding weaker Tier 2 headers.")
            return tier1_headers

        return headers

    @staticmethod
    def _classify_header_candidate(
        line: str,
        words: List[str],
        word_count: int,
        all_lines: List[str],
        line_idx: int,
    ) -> Optional[Dict[str, str]]:
        """
        Applies heuristic rules to decide if a line contains a section header.
        Can handle both standalone headers and inline headers.

        Returns a dict if it matches, e.g.:
        {"type": "colon", "title": "Scope", "body": "This procedure..."}
        or None if rejected.
        """
        line_lower = line.lower().rstrip(':').strip()

        # ---------------------------------------------------------------
        # TIER 1 Heuristics (High Priority)
        # ---------------------------------------------------------------

        # Heuristic 1: Lettered / numbered / roman prefix (Standalone & Inline)
        #   e.g., "A. Scope", "1) Purpose", "IV. Procedure"
        prefix_match = re.match(
            r'^([A-Za-z0-9]{1,3}|[IVXLCDM]{1,6})[\.\)]\s+([A-Z].*)',
            line,
        )
        if prefix_match:
            suffix_text = prefix_match.group(2)
            # Try to find a natural break indicating inline text
            break_match = re.search(r'([:\.\-]\s+|\s\s+)', suffix_text)
            
            if break_match:
                title_suffix = suffix_text[:break_match.start()].strip()
                body_part = suffix_text[break_match.end():].strip()
                title_part = prefix_match.group(1) + ". " + title_suffix
            else:
                title_suffix = suffix_text
                body_part = ""
                title_part = line.strip()

            title_words = title_suffix.split()
            # if len(title_words) <= 8:
            #     alpha_suffix = [w for w in title_words if w[0].isalpha()]
            #     if alpha_suffix:
            #         caps_count = sum(1 for w in alpha_suffix if w[0].isupper())
            #         if caps_count / len(alpha_suffix) >= 0.5:
            #             return {"type": "lettered", "title": title_part, "body": body_part}
            if len(title_words) <= 8:
                alpha_suffix = [w for w in title_words if w[0].isalpha()]
                if alpha_suffix:
                    caps_count = sum(1 for w in alpha_suffix if w[0].isupper())
                    caps_ratio = caps_count / len(alpha_suffix)
                    
                    # If it's Title Case (English), pass it immediately
                    if caps_ratio >= 0.5:
                        return {"type": "lettered", "title": title_part, "body": body_part}
                    
                    # If it's Sentence Case (Romance languages), pass it ONLY IF it doesn't end in a period
                    elif caps_count > 0 and not title_part.endswith(('.', '!', '?')):
                        return {"type": "lettered", "title": title_part, "body": body_part}

        # Heuristic 1.5: Bracketed / Tagged Headers (Tier 1)
        # Format 1: Entirely wrapped: "[ Procedure ]" or "< Warnings >"
        if re.match(r'^(\[.*\]|<.*>)$', line) and word_count <= 8:
            if any(c.isalpha() for c in line):
                return {"type": "bracketed", "title": line, "body": ""}
                
        # Format 2: Bracketed prefix: "[1.0] Scope"
        bracket_prefix_match = re.match(r'^\[([A-Za-z0-9\.]+)\]\s+([A-Z].*)', line)
        if bracket_prefix_match:
            suffix_text = bracket_prefix_match.group(2)
            break_match = re.search(r'([:\.\-]\s+|\s\s+)', suffix_text)
            
            if break_match:
                title_suffix = suffix_text[:break_match.start()].strip()
                body_part = suffix_text[break_match.end():].strip()
                title_part = f"[{bracket_prefix_match.group(1)}] {title_suffix}"
            else:
                title_suffix = suffix_text
                body_part = ""
                title_part = line.strip()

            title_words = title_suffix.split()
            # if len(title_words) <= 8:
            #     alpha_suffix = [w for w in title_words if w[0].isalpha()]
            #     if alpha_suffix:
            #         caps_count = sum(1 for w in alpha_suffix if w[0].isupper())
            #         if caps_count / len(alpha_suffix) >= 0.5:
            #             return {"type": "bracketed", "title": title_part, "body": body_part}
            if len(title_words) <= 8:
                alpha_suffix = [w for w in title_words if w[0].isalpha()]
                if alpha_suffix:
                    caps_count = sum(1 for w in alpha_suffix if w[0].isupper())
                    caps_ratio = caps_count / len(alpha_suffix)
                    
                    # If it's Title Case (English), pass it immediately
                    if caps_ratio >= 0.5:
                        return {"type": "bracketed", "title": title_part, "body": body_part}
                    
                    # If it's Sentence Case (Romance languages), pass it ONLY IF it doesn't end in a period
                    elif caps_count > 0 and not title_part.endswith(('.', '!', '?')):
                        return {"type": "bracketed", "title": title_part, "body": body_part}

        # Heuristic 2: Colon-terminated (Standalone & Inline)
        #   e.g., "Procedure:" or "Procedure: Wipe down the table."
        colon_idx = line.find(':')
        if colon_idx != -1:
            title_part = line[:colon_idx].strip()
            body_part = line[colon_idx+1:].strip()
            title_words = title_part.split()
            
            if len(title_words) <= 10 and any(c.isalpha() for c in title_part):
                # Reject key-value pairs (usually 1-2 words like "Date: 2024-01-01")
                # where the body contains a 4-digit date.
                is_kv_date = len(title_words) <= 2 and re.search(r'\d{4}', line)
                if not is_kv_date:
                    return {"type": "colon", "title": title_part, "body": body_part}

        # ---------------------------------------------------------------
        # TIER 2 Heuristics (Fallback)
        # ---------------------------------------------------------------
        # For these weaker heuristics, we require them to be standalone lines.
        if word_count > 12:
            return None

        # Heuristic 3: ALL CAPS (e.g., "PURPOSE", "SCOPE AND DEFINITIONS")
        if (line.isupper()
                and word_count >= 1
                and word_count <= 8
                and not line.endswith(('.', ',', ';'))
                # Reject pure numbers like "2024" or "PAGE 5"
                and sum(1 for c in line if c.isalpha()) >= 3):
            return {"type": "allcaps", "title": line, "body": ""}

        # Heuristic 4: Known SOP section keywords
        if line_lower in _SOP_SECTION_KEYWORDS:
            return {"type": "keyword", "title": line, "body": ""}

        # Check multi-word phrases
        if line_lower in _SOP_SECTION_PHRASES:
            return {"type": "keyword_phrase", "title": line, "body": ""}

        # Heuristic 5: Title Case, short, no trailing punctuation
        #   e.g., "Safety Precautions", "Quality Control Requirements"
        if (word_count >= 2
                and word_count <= 8
                and not line.endswith(('.', ',', ';', '?'))
                and not line[0].isdigit()):
            # Check Title Case: majority of words start uppercase
            alpha_words = [w for w in words if w[0].isalpha()]
            if alpha_words:
                caps_count = sum(1 for w in alpha_words if w[0].isupper())
                caps_ratio = caps_count / len(alpha_words)
                if caps_ratio >= 0.7:
                    next_line = ""
                    if line_idx + 1 < len(all_lines):
                        next_line = all_lines[line_idx + 1].strip()

                    if next_line and next_line[0:1].islower():
                        return {"type": "titlecase", "title": line, "body": ""}

                    if line_idx > 0:
                        prev_line = all_lines[line_idx - 1].strip()
                        if not prev_line:
                            return {"type": "titlecase", "title": line, "body": ""}

        # Heuristic 6: Question / Q&A Headers (Tier 2)
        #   e.g., "How do I clean the equipment?" or "What materials are required?"
        if (line.endswith('?') 
                and word_count >= 2 
                and word_count <= 10
                and any(c.isalpha() for c in line)):
            return {"type": "question", "title": line, "body": ""}

        return None

    # =================================================================
    # PHASE 1b — Segment by Detected Headers
    # =================================================================

    def _segment_by_headers(
        self,
        page_dict: Dict[str, str],
        detected_headers: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Segments the document text into sections using the detected
        opportunistic headers as boundaries.

        Returns chunk dicts ready for _split_large_chunks().
        """
        # Build a fast-lookup set of header positions
        header_positions: Dict[tuple, Dict] = {}
        for h in detected_headers:
            header_positions[(h["page_num"], h["line_idx"])] = h

        # Iterate through all pages/lines in document order
        sections: List[Dict[str, Any]] = []
        section_idx = 0

        current = {
            "title": "Introduction",
            "lines": [],
            "pages": set(),
        }

        for page_num_str in sorted(page_dict.keys(), key=lambda x: int(x)):
            page_num = int(page_num_str)
            page_text = page_dict[page_num_str]
            lines = page_text.split('\n')

            for line_idx, raw_line in enumerate(lines):
                key = (page_num, line_idx)

                if key in header_positions:
                    # --- Close current section ---
                    content = '\n'.join(current["lines"]).strip()
                    # Only discard if it's the very first default 'Introduction' and it's completely empty
                    if content or section_idx > 0:
                        pages_list = sorted(current["pages"]) if current["pages"] else [page_num]
                        sections.append({
                            "section_id": f"gp-{section_idx}",
                            "section_title": current["title"],
                            "level": 1,
                            "content": content,
                            "pages": pages_list,
                        })

                    # --- Start new section ---
                    section_idx += 1
                    header_dict = header_positions[key]
                    clean_title = header_dict["text"].rstrip(':').strip()

                    current = {
                        "title": clean_title,
                        "lines": [],
                        "pages": {page_num},
                    }
                    
                    if header_dict.get("body"):
                        current["lines"].append(header_dict["body"])
                else:
                    stripped = raw_line.strip()
                    if stripped:
                        current["lines"].append(stripped)
                        current["pages"].add(page_num)

        # --- Close final section ---
        content = '\n'.join(current["lines"]).strip()
        if content or section_idx > 0:
            # Fallback to the last seen page_num if somehow pages is empty
            pages_list = sorted(current["pages"]) if current["pages"] else [page_num]
            sections.append({
                "section_id": f"gp-{section_idx}",
                "section_title": current["title"],
                "level": 1,
                "content": content,
                "pages": pages_list,
            })

        # --- Merge tiny sections (< 5 words) into their neighbour ---
        return self._merge_tiny_sections(sections)

    @staticmethod
    def _merge_tiny_sections(
        sections: List[Dict[str, Any]],
        min_words: int = 5,
    ) -> List[Dict[str, Any]]:
        """
        Merges sections with very little body content into the following
        section to eliminate false-positive header splits.
        """
        if len(sections) <= 1:
            return sections

        merged: List[Dict[str, Any]] = []

        i = 0
        while i < len(sections):
            sec = sections[i]
            word_count = len(sec["content"].split())

            if word_count < min_words and i + 1 < len(sections):
                # Merge this tiny section into the next one
                nxt = sections[i + 1]
                
                # Combine titles to preserve hierarchical context (e.g., "Procedure - Well water")
                if sec["section_title"] and sec["section_title"].lower() not in nxt["section_title"].lower():
                    nxt["section_title"] = f"{sec['section_title']} - {nxt['section_title']}"
                    
                nxt["content"] = sec["content"] + '\n' + nxt["content"]
                nxt["content"] = nxt["content"].strip()
                nxt["pages"] = sorted(set(sec["pages"]) | set(nxt["pages"]))
                i += 1
                continue

            if word_count < min_words and merged:
                # Last section is tiny — merge into previous
                prev = merged[-1]
                # Prepend the title to the content so it's not lost
                if sec["section_title"] and sec["section_title"].lower() not in prev["content"].lower():
                    sec_content = f"{sec['section_title']}\n{sec['content']}".strip()
                else:
                    sec_content = sec["content"]
                    
                prev["content"] += '\n\n' + sec_content
                prev["content"] = prev["content"].strip()
                prev["pages"] = sorted(set(prev["pages"]) | set(sec["pages"]))
                i += 1
                continue

            merged.append(sec)
            i += 1

        return merged

    # =================================================================
    # PHASE 2 — Recursive Paragraph-Aware Splitting (Fallback)
    # =================================================================

    def _recursive_split(
        self,
        page_dict: Dict[str, str],
    ) -> List[Dict[str, Any]]:
        """
        Splits the document into chunks by paragraph boundaries with
        word-level overlap.  Used when opportunistic header detection
        cannot find enough structural markers.

        Strategy:
          1. Build atomic text segments (paragraphs) with page tracking
          2. Greedily merge segments up to max_chunk_words
          3. Apply word-level overlap between consecutive chunks
        """
        # ---------------------------------------------------------------
        # Step 1: Build atomic segments with page tracking
        # ---------------------------------------------------------------
        segments = self._build_atomic_segments(page_dict)

        if not segments:
            return []

        # ---------------------------------------------------------------
        # Step 2: Greedy merge into raw chunks (no overlap yet)
        # ---------------------------------------------------------------
        raw_chunks = self._greedy_merge_segments(segments)

        # ---------------------------------------------------------------
        # Step 3: Apply word-level overlap
        # ---------------------------------------------------------------
        if self.overlap_words > 0 and len(raw_chunks) > 1:
            raw_chunks = self._apply_overlap(raw_chunks)

        # ---------------------------------------------------------------
        # Step 4: Format into standard chunk dicts
        # ---------------------------------------------------------------
        chunks: List[Dict[str, Any]] = []

        for idx, rc in enumerate(raw_chunks, start=1):
            pages_list = rc["pages"]
            if len(pages_list) == 1:
                page_label = f"Page {pages_list[0]}"
            else:
                page_label = f"Page {pages_list[0]}-{pages_list[-1]}"

            chunks.append({
                "section_id": f"gp-page-{idx}",
                "section_title": f"{page_label} Content",
                "level": 1,
                "content": rc["content"],
                "pages": pages_list,
            })

        return chunks

    def _build_atomic_segments(
        self,
        page_dict: Dict[str, str],
    ) -> List[Dict[str, Any]]:
        """
        Breaks the document into the smallest reasonable text segments
        (paragraphs → lines → sentences) while preserving page provenance.

        Returns:
            [{"text": str, "page": int, "words": int}, ...]
        """
        segments: List[Dict[str, Any]] = []

        for page_num_str in sorted(page_dict.keys(), key=lambda x: int(x)):
            page_text = page_dict[page_num_str]
            page_num = int(page_num_str)

            # Level 1: Paragraph breaks (\n\n)
            paragraphs = re.split(r'\n\s*\n', page_text)

            for para in paragraphs:
                para = para.strip()
                if not para:
                    continue

                para_word_count = len(para.split())

                if para_word_count <= self.max_chunk_words:
                    segments.append({
                        "text": para,
                        "page": page_num,
                        "words": para_word_count,
                    })
                else:
                    # Level 2: Line breaks (\n)
                    lines = para.split('\n')
                    for line in lines:
                        line = line.strip()
                        if not line:
                            continue

                        line_word_count = len(line.split())

                        if line_word_count <= self.max_chunk_words:
                            segments.append({
                                "text": line,
                                "page": page_num,
                                "words": line_word_count,
                            })
                        else:
                            # Level 3: Sentence boundaries
                            sentences = re.split(r'(?<=[\.\!\?])\s+', line)
                            for sent in sentences:
                                sent = sent.strip()
                                if sent:
                                    segments.append({
                                        "text": sent,
                                        "page": page_num,
                                        "words": len(sent.split()),
                                    })

        return segments

    def _greedy_merge_segments(
        self,
        segments: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Greedily merges atomic segments into chunks of approximately
        max_chunk_words, splitting at segment boundaries.

        Returns:
            [{"content": str, "pages": [int, ...]}, ...]
        """
        chunks: List[Dict[str, Any]] = []
        current_texts: List[str] = []
        current_pages: set = set()
        current_word_count: int = 0

        for seg in segments:
            seg_words = seg["words"]

            # Would adding this segment exceed the limit?
            if (current_word_count > 0
                    and current_word_count + seg_words > self.max_chunk_words):
                # Emit current chunk
                chunks.append({
                    "content": '\n'.join(current_texts),
                    "pages": sorted(current_pages),
                })
                current_texts = []
                current_pages = set()
                current_word_count = 0

            current_texts.append(seg["text"])
            current_pages.add(seg["page"])
            current_word_count += seg_words

        # Emit final chunk
        if current_texts:
            chunks.append({
                "content": '\n'.join(current_texts),
                "pages": sorted(current_pages),
            })

        return chunks

    def _apply_overlap(
        self,
        chunks: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """
        Prepends the last `overlap_words` from the previous chunk to
        each subsequent chunk for cross-boundary context continuity.

        Also updates page metadata to include pages that the overlapped
        words originated from.
        """
        if len(chunks) <= 1:
            return chunks

        for i in range(1, len(chunks)):
            prev_content = chunks[i - 1]["content"]
            prev_words = prev_content.split()

            # Take the last N words from the previous chunk
            n = min(self.overlap_words, len(prev_words))
            overlap_text = ' '.join(prev_words[-n:])

            # Prepend to current chunk
            chunks[i]["content"] = overlap_text + '\n' + chunks[i]["content"]

            # Include the last page of the previous chunk for accuracy
            prev_last_page = chunks[i - 1]["pages"][-1]
            if prev_last_page not in chunks[i]["pages"]:
                chunks[i]["pages"] = sorted(
                    set(chunks[i]["pages"]) | {prev_last_page}
                )

        return chunks
