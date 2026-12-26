"""
loader.py
---------
PDF loading and chunking entry point.

Metadata extraction strategy (in strict priority order):
  1. Detect whether PDF is text-based or scan-based (per page, first 3 pages).
  2. Detect language from those same first 3 pages (OCR if needed).
  3. Detect whether page 1 is a title page.
     - Title page + text-based  → regex extraction (extract_from_title_page)
       - If some fields missing   → LLM fallback with title-page text + top-15% of pages 2-3
     - Title page + scan         → OCR the title page first, then same regex path
     - No title page             → top 15% text of pages 1-2 sent to language-aware header regex
       - If some fields missing   → LLM fallback with those same snippets
  4. After any regex attempt, if some fields are still missing (but not all), try the
     language-aware header regex on pages 1-3 to fill the gaps (no LLM for partial hits).
  5. Language is always detected and stored; it never triggers an LLM call.
"""

import os
import sys
import logging
from datetime import datetime
from pathlib import Path
from typing import List, Optional, Tuple

import fitz
import pdfplumber
import pytesseract
from llama_index.core.schema import TextNode

from .versioning import VersionManager
from .process_languages import DifferentLanguages, BaseSOPProcessor
from .metadata_extractor import (
    extract_from_title_page,
    extract_from_header,
    extract_from_form_fields,
    extract_from_dynamic_prefixes,
    extract_version_from_dynamic_prefixes,
    extract_via_llm,
    merge_meta,
    _is_meta_complete,
    _is_meta_empty,
)

from src.config import CFG

# Centralized Tesseract path resolution (supports Docker, custom installs, Windows default)
_tesseract_path = CFG.resolve_tesseract_cmd()
if _tesseract_path:
    pytesseract.pytesseract.tesseract_cmd = _tesseract_path

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
MAX_PAGES_FOR_META = 3          # Only look at first N pages for metadata
TOP_FRACTION = 0.3             # Top 15 % of a page height for header snippets
OCR_TEXT_THRESHOLD = 20         # Characters below this → treat page as scan


# ===========================================================================
# Low-level helpers
# ===========================================================================

def _page_is_scan(page_text: str) -> bool:
    """True when the native text layer is essentially empty (scanned image)."""
    return len((page_text or "").strip()) < OCR_TEXT_THRESHOLD


def _ocr_page(pdfplumber_page) -> str:
    """Rasterise a single pdfplumber page and run Tesseract OCR on it."""
    try:
        pil_img = pdfplumber_page.to_image(resolution=300).original
        return pytesseract.image_to_string(
            pil_img, lang="eng+deu+ita+por+spa", config="--psm 6"
        ).strip()
    except Exception as e:
        logger.warning(f"OCR failed on page: {e}")
        return ""


def _top_fraction_text(text: str, fraction: float = TOP_FRACTION) -> str:
    """
    Returns approximately the top `fraction` of a text block by line count.
    Used to extract header region without loading images.
    """
    lines = text.splitlines()
    n = max(1, int(len(lines) * fraction))
    return "\n".join(lines[:n])


def _bottom_fraction_text(text: str, fraction: float = TOP_FRACTION) -> str:
    lines = text.splitlines()
    n = max(1, int(len(lines) * fraction))
    return "\n".join(lines[-n:])


def _get_page_text(pdfplumber_page, force_ocr: bool = False) -> Tuple[str, bool]:
    """
    Returns (text, was_ocr).
    Tries native extraction first; falls back to OCR when the page is a scan
    or when force_ocr=True.
    """
    native = (pdfplumber_page.extract_text() or "").strip()
    if not _page_is_scan(native) and not force_ocr:
        return native, False
    ocr_text = _ocr_page(pdfplumber_page)
    return ocr_text, True


# ===========================================================================
# Language detection
# ===========================================================================

def _detect_language_from_pages(pdf_path: str) -> str:
    """
    Detects document language from the first MAX_PAGES_FOR_META pages.
    Uses native text when available, OCR otherwise.
    Always returns a language code string (never raises).
    """
    sample_text = ""
    try:
        with pdfplumber.open(pdf_path) as pdf:
            pages_to_check = pdf.pages[:MAX_PAGES_FOR_META]
            for page in pages_to_check:
                text, _ = _get_page_text(page)
                sample_text += text + "\n"
                if len(sample_text) > 1000:
                    break
    except Exception as e:
        logger.warning(f"Language detection page read failed: {e}")

    if not sample_text.strip():
        # Last resort: try fitz
        try:
            doc = fitz.open(pdf_path)
            for i in range(min(MAX_PAGES_FOR_META, len(doc))):
                sample_text += doc[i].get_text()
            doc.close()
        except Exception:
            pass

    return DifferentLanguages.detect_language(sample_text)


# ===========================================================================
# Title-page detection
# ===========================================================================

def _check_title_page(pdfplumber_page) -> Tuple[bool, str, bool]:
    """
    Returns (is_title_page, page_text, was_ocr).
    Tries native text first; if the page is a scan it OCRs it.
    """
    native, was_ocr = _get_page_text(pdfplumber_page)

    # If we got good native text, evaluate it directly
    if not was_ocr:
        return BaseSOPProcessor._is_title_page(native), native, False

    # Scan page: evaluate OCR output
    return BaseSOPProcessor._is_title_page(native), native, True


# ===========================================================================
# Metadata extraction orchestrator
# ===========================================================================
def _extract_metadata(pdf_path: str, language: str) -> dict:
    meta = {"document_number": None, "document_title": None, "version_number": None}
    llm_snippets: List[str] = []

    try:
        with pdfplumber.open(pdf_path) as pdf:
            total_pages = len(pdf.pages)
            pages_to_read = pdf.pages[:min(MAX_PAGES_FOR_META, total_pages)]

            p1 = pages_to_read[0]
            is_title, p1_text, p1_was_ocr = _check_title_page(p1)

            extra_texts: List[str] = []
            for p in pages_to_read[1:]:
                t, _ = _get_page_text(p)
                extra_texts.append(t)

            # Title-page values written as "(cid:NN)" codes are decoded for metadata reading
            # (only text read here; the document content is processed separately, unchanged).
            from .metadata_extractor import decode_cid_text
            p1_text = decode_cid_text(p1_text)
            extra_texts = [decode_cid_text(t) for t in extra_texts]

            # ==============================================================
            # PATH A: Title page detected
            # ==============================================================
            if is_title:
                print(f"  > [Metadata] Title page detected (scan={p1_was_ocr}).")

                # Step 1a — form fields (fastest, works for MasterControl PDFs)
                meta = extract_from_form_fields(pdf_path)
                if _is_meta_complete(meta):
                    print(f"  > [Metadata] Complete from form fields.")
                    return meta
                print(f"  > [Metadata] Form fields incomplete — trying title page regex.")

                # Step 1b — regex on title page text
                regex_meta = extract_from_title_page(p1_text)
                meta = merge_meta(meta, regex_meta)  # form fields may have partial, fill gaps

                # Step 2 — fill any remaining gaps from header regex on pages 2-3
                if not _is_meta_complete(meta):
                    for et in extra_texts:
                        gap_fill = extract_from_header(et, language)
                        meta = merge_meta(meta, gap_fill)
                        if _is_meta_complete(meta):
                            break

                # Step 2.5 - gap fill from dynamic prefixes across all text we have
                if not meta.get("document_number") or not meta.get("version_number"):
                    all_text = p1_text + "\n" + "\n".join(extra_texts)
                    
                    if not meta.get("document_number"):
                        dyn_meta_doc = extract_from_dynamic_prefixes(all_text)
                        meta = merge_meta(meta, dyn_meta_doc)
                        
                    if not meta.get("version_number"):
                        dyn_meta_ver = extract_version_from_dynamic_prefixes(all_text)
                        meta = merge_meta(meta, dyn_meta_ver)

                # Step 3 — LLM fallback
                if not _is_meta_complete(meta):
                    print(f"  > [Metadata] Regex incomplete — using LLM fallback.")
                    llm_snippets = [p1_text] + [
                        _top_fraction_text(t) + "\n" + _bottom_fraction_text(t) 
                        for t in extra_texts
                    ]
                    meta = merge_meta(meta, extract_via_llm(llm_snippets, hint=language))

            # ==============================================================
            # PATH B: No title page
            # ==============================================================
            else:
                print(f"  > [Metadata] No title page — extracting from page headers.")

                # Step 1 — language-aware header regex on top 15% of pages 1-2
                snippets_for_header = [_top_fraction_text(p1_text)]
                for et in extra_texts[:1]:
                    snippets_for_header.append(_top_fraction_text(et))

                for snippet in snippets_for_header:
                    partial = extract_from_header(snippet, language)
                    meta = merge_meta(meta, partial)
                    if _is_meta_complete(meta):
                        break

                # Step 1.5 - gap fill from dynamic prefixes across all text we have
                if not meta.get("document_number") or not meta.get("version_number"):
                    all_text = p1_text + "\n" + "\n".join(extra_texts)
                    
                    if not meta.get("document_number"):
                        dyn_meta_doc = extract_from_dynamic_prefixes(all_text)
                        meta = merge_meta(meta, dyn_meta_doc)
                        
                    if not meta.get("version_number"):
                        dyn_meta_ver = extract_version_from_dynamic_prefixes(all_text)
                        meta = merge_meta(meta, dyn_meta_ver)

                # Step 2 — LLM fallback
                if not _is_meta_complete(meta):
                    print(f"  > [Metadata] Header regex incomplete — using LLM fallback.")
                    llm_snippets = [
                        _top_fraction_text(p1_text) + "\n" + _bottom_fraction_text(p1_text)
                    ] + [
                        _top_fraction_text(et) + "\n" + _bottom_fraction_text(et) 
                        for et in extra_texts[:1]
                    ]
                    meta = merge_meta(meta, extract_via_llm(llm_snippets, hint=language))

    except Exception as e:
        logger.error(f"Metadata extraction failed for {pdf_path}: {e}")

    return meta


# ===========================================================================
# Public entry point
# ===========================================================================

class PDFLoader_and_Chunker:

    @staticmethod
    def load_chunk_pdf(pdf_path: str) -> List[TextNode]:
        if not os.path.exists(pdf_path):
            print(f"File not found: {pdf_path}")
            return []

        file_name = os.path.basename(pdf_path)
        print(f"  > [Loader] Processing: {file_name}")

        # ------------------------------------------------------------------
        # 1. Detect language (text-based or OCR, handled internally)
        # ------------------------------------------------------------------
        detected_language = _detect_language_from_pages(pdf_path)
        print(f"  > [Loader] Detected language: {detected_language}")

        # ------------------------------------------------------------------
        # 2. Extract metadata using the full cascade
        # ------------------------------------------------------------------
        sop_meta = _extract_metadata(pdf_path, detected_language)

        from .metadata_extractor import get_metadata_quality

        # ------------------------------------------------------------------
        # 3. Stamp standard fields
        # ------------------------------------------------------------------
        sop_meta["language"] = detected_language
        sop_meta["ingestion_date"] = datetime.now().strftime("%Y-%m-%d")

        print(
            f"  > [Loader] Metadata — "
            f"doc_num={sop_meta.get('document_number')}  "
            f"title={sop_meta.get('document_title')}  "
            f"version={sop_meta.get('version_number')}"
        )

        # ------------------------------------------------------------------
        # 4. Route to language-specific page processor
        # ------------------------------------------------------------------
        lang = detected_language
        if lang == "en":
            return DifferentLanguages._process_english_pages(pdf_path, sop_meta)
        elif lang == "de":
            return DifferentLanguages._process_german_pages(pdf_path, sop_meta)
        elif lang == "it":
            return DifferentLanguages._process_italian_pages(pdf_path, sop_meta)
        elif lang == "pt":
            return DifferentLanguages._process_portuguese_pages(pdf_path, sop_meta)
        elif lang == "es":
            return DifferentLanguages._process_spanish_pages(pdf_path, sop_meta)
        else:
            print(f"  > [Loader] Warning: Language '{lang}' not explicitly handled. Defaulting to English processor.")
            return DifferentLanguages._process_english_pages(pdf_path, sop_meta)
        

        



# import pdfplumber
# import os
# from typing import List
# from datetime import datetime
# from llama_index.core.schema import TextNode
# import fitz
# from .versioning import VersionManager
# from .process_languages import DifferentLanguages
# from pathlib import Path
# import pytesseract
# from .process_languages import BaseSOPProcessor
# import sys
# if sys.platform == 'win32':
#     pytesseract.pytesseract.tesseract_cmd = r'C:\Program Files\Tesseract-OCR\tesseract.exe'


# class PDFLoader_and_Chunker:
#     @staticmethod
#     def load_chunk_pdf(pdf_path: str) -> List[TextNode]:
#         if not os.path.exists(pdf_path):
#             print(f"File not found: {pdf_path}")
#             return []
#         file_name = os.path.basename(pdf_path)
#         try:
#             doc = fitz.open(pdf_path)
#         except Exception as e:
#             print(f"Failed to open PDF {file_name}: {e}")
#             return []

#         sample_text = ""
#         # Safely extract from available pages to prevent IndexError on short PDFs
#         for p_idx in range(1, min(3, len(doc))):
#             sample_text += doc[p_idx].get_text()
        
#         # Fallback if the document is only 1 page long
#         if not sample_text and len(doc) > 0:
#             sample_text = doc[0].get_text()
        
#         if not sample_text:
#             print(f"  > Warning: Could not extract sample text for language detection from {file_name}.")
#             return []

#         detected_language = DifferentLanguages.detect_language(sample_text)

#         with pdfplumber.open(pdf_path) as pdf:
#             first_page = pdf.pages[0]
#             pil_img = first_page.to_image(resolution=300).original
#             page_text_temp = pytesseract.image_to_string(pil_img).strip()
#             has_title_page = BaseSOPProcessor._is_title_page(page_text_temp)
        
#         if has_title_page:
#             first_page_text = ""
#             if len(doc) > 0:
#                 first_page_text = doc[0].get_text("text")
#                 sop_meta = VersionManager.extract_sop_metadata(first_page_text)
#         else:
#             with pdfplumber.open(pdf_path) as pdf:
#                 first_page = pdf.pages[0]
#                 pil_img = first_page.to_image(resolution=300).original
#                 page_text_temp = pytesseract.image_to_string(pil_img).strip()
#                 sop_meta = VersionManager.extract_sop_metadata_from_header(page_text_temp)    

#         doc.close()        
        
#         # sop_meta = VersionManager.extract_sop_metadata(first_page_text)
#         sop_meta["language"] = detected_language
#         current_time = datetime.now().strftime("%Y-%m-%d")
#         sop_meta["ingestion_date"] = current_time

#         if detected_language == 'en':
#             return DifferentLanguages._process_english_pages(pdf_path, sop_meta)
#         elif detected_language == 'de':
#             return DifferentLanguages._process_german_pages(pdf_path, sop_meta)
#         elif detected_language == 'it':
#             return DifferentLanguages._process_italian_pages(pdf_path, sop_meta)
#         elif detected_language == 'pt':
#             return DifferentLanguages._process_portuguese_pages(pdf_path, sop_meta)
#         elif detected_language == 'es':
#             return DifferentLanguages._process_spanish_pages(pdf_path, sop_meta)
#         else:
#             print(f"  > Warning: Language '{detected_language}' not explicitly handled.")