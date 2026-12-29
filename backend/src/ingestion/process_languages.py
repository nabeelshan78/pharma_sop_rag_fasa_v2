import re
import os
from pathlib import Path
from typing import Any, List
from typing import Tuple
import pytesseract
import pdfplumber
from llama_index.core.schema import TextNode
from langdetect import detect, DetectorFactory, LangDetectException
DetectorFactory.seed = 0 
from .chunker import (
    SOPSemanticChunkerEnglish, 
    SOPSemanticChunkerGerman, 
    SOPSemanticChunkerItalian, 
    SOPSemanticChunkerPortuguese, 
    SOPSemanticChunkerSpanish
)
from src.config import CFG
# Symptom-triggered fallback ("repair mode"). Its helpers make exactly the original calls when repair mode is off.
from . import structure_repair as _repair
# Fallback for tables drawn with filled-shape borders and vertical headers (table_fallback.py).
# It returns the normal detection's tables unchanged for every other table.
from . import table_fallback as _table_fallback

# =========================================================================
# ZERO-CONTENT FALLBACK: OCR WITHOUT PDF FORM FIELDS
# =========================================================================
# For OCR, a page area is rendered as an image (pdfplumber .to_image). pdfplumber also
# paints the PDF's form fields (AcroForm widgets). Some stamping tools ("uncontrolled
# copy ... Printed on ...") leave full-page form fields with a WHITE background, which
# then cover a scanned page completely: OCR receives a blank image and the document
# yields no content. ONLY for a document that produced no content at all, it is
# processed once more with the OCR areas rendered without form fields (same area,
# same resolution). Per thread (ContextVar); when off, the original call is made.
from contextlib import contextmanager
from contextvars import ContextVar

_OCR_WITHOUT_FORM_FIELDS = ContextVar("fasa_ocr_without_form_fields", default=False)


def is_ocr_without_form_fields() -> bool:
    return _OCR_WITHOUT_FORM_FIELDS.get()


@contextmanager
def ocr_without_form_fields():
    token = _OCR_WITHOUT_FORM_FIELDS.set(True)
    try:
        yield
    finally:
        _OCR_WITHOUT_FORM_FIELDS.reset(token)


def _render_for_ocr(pl_page, resolution: int = 300):
    """
    Image of a pdfplumber page (or cropped page area) for OCR.
    Normal mode: exactly the original call (pdfplumber .to_image(...).original).
    Fallback mode: the page is rendered by the same engine (pdfium) with the same
    settings but WITHOUT form fields, then cropped by pdfplumber itself (PageImage),
    so the area and size are identical to the normal render.
    """
    if not _OCR_WITHOUT_FORM_FIELDS.get():
        return pl_page.to_image(resolution=resolution).original

    import pypdfium2
    from pdfplumber.display import PageImage

    src = pl_page.pdf.path or pl_page.pdf.stream
    if not pl_page.pdf.path:
        src.seek(0)
    pdfium_doc = pypdfium2.PdfDocument(src, password=pl_page.pdf.password)  # no init_forms()
    try:
        full_page = pdfium_doc.get_page(pl_page.page_number - 1).render(
            scale=resolution / 72,
            no_smoothtext=True,
            no_smoothpath=True,
            no_smoothimage=True,
            prefer_bgrx=True,
        ).to_pil().convert("RGB")
    finally:
        pdfium_doc.close()
    return PageImage(pl_page, original=full_page, resolution=resolution).original


def _pdf_has_images(pdf_path: str) -> bool:
    try:
        with pdfplumber.open(pdf_path) as pdf:
            return any(page.images for page in pdf.pages)
    except Exception:
        return False

# Centralized Tesseract path resolution (supports Docker, custom installs, Windows default)
_tesseract_path = CFG.resolve_tesseract_cmd()
if _tesseract_path:
    pytesseract.pytesseract.tesseract_cmd = _tesseract_path

# =========================================================================
# ARCHITECTURAL ABSTRACTION: BASE PROCESSOR
# =========================================================================

# --- Text cleaning rules (shared by all languages) ---
# Corrupted strings generated when digital stamps overlap text (removed line by line)
_STAMP_ARTIFACTS = ["Taphpel", "iecmabplleoytoe", "Tchhaen", "IgMeQ", "navdovlveertdis"]
# A reversed Title Case word ("egnahC"): at least two lowercase letters followed by one capital
_REVERSED_WORD = re.compile(r'\b[a-z]{2,}[A-Z]\b')
# Unit symbols with that shape: never treated as reversed words
_UNIT_TOKENS = frozenset({
    "degC", "degF", "degK", "barG", "barA", "barD", "mbarG", "mbarA", "mbarD",
    "psiG", "psiA", "psiD", "ppmV", "ppmW", "ppbV", "ppbW", "kgF", "lbF", "ozF",
})
_ENDS_WITH_NUMBER = re.compile(r'\d\s*$')
_ALPHA_WORD = re.compile(r'[^\W\d_]+')

# --- Revision-history sections ---
# Such a section lists past changes of the document, not instructions: it is not indexed.
# Only that section is skipped: reading continues at the next section of the same or a
# higher level (e.g. "8 ..." after "7 Historical index") or at an attachments heading.
# Attachment sections are indexed like any other section.
_HISTORY_HEADINGS = [
    r"Historical\s*index", r"Revision\s*history", r"Document\s*history",                 # English
    r"Änderungshistorie", r"Dokumentenhistorie", r"Revisionsverlauf",
    r"Historischer\s*index", r"Historienindex", r"Änderungsverlauf",                       # German
    r"Indice\s*storico",                                                                   # Italian
    r"Histórico",                                                                          # Portuguese
    r"Historial\s*de\s*cambios",                                                           # Spanish
]
_ATTACHMENT_HEADINGS = [r"Attachments?", r"Anhänge", r"Allegati", r"Anexos"]
_HISTORY_HEADING_RE = re.compile(rf"^(?:(\d+(?:\.\d+)*)\.?\s*)?(?:{'|'.join(_HISTORY_HEADINGS)})\s*$", re.IGNORECASE)
_ATTACHMENT_HEADING_RE = re.compile(rf"^(?:\d+(?:\.\d+)*\.?\s*)?(?:{'|'.join(_ATTACHMENT_HEADINGS)})\s*$", re.IGNORECASE)
_NUMBERED_HEADING_RE = re.compile(r"^(\d+(?:\.\d+)*)\.?[ \t]+[^\W\d_]")
# An attachment item heading ("Attachment 1: ...", "Allegato A", "Annex II") also ends a skipped
# revision-history section, so attachments that follow an unnumbered history heading are read.
_ATTACHMENT_ITEM_RE = re.compile(
    r"^(?:Attachment|Allegato|Anexo|Anhang|Annex|Appendix|Appendice|Apéndice|Apêndice)\b\s*[:.\-–]?\s*"
    r"(?:[A-Z]|[IVX]{1,4}|\d{1,3})\b", re.IGNORECASE)


# --- Words split at a line break ("calibra-\ntion") ---
# A hyphen at a line break is either a split word ("calibra-" / "tion") or a real hyphen
# ("2-" / "8 °C", "PROC-" / "000123", "quality-" / "related"). The decision uses the document's
# own words (its vocabulary): see _keep_line_hyphen.
_LINE_HYPHEN = re.compile(r'([^\W_]+)-\n\s*([^\W_]+)')
_DOC_VOCABULARY = ContextVar("fasa_document_vocabulary", default=None)


def build_document_vocabulary(text: str) -> dict:
    """
    Words and hyphenated word pairs used in a document. Word fragments next to a hyphen at a line
    break are left out (they are not words of their own).
    """
    text = _LINE_HYPHEN.sub(" ", text or "")
    words = {w.lower() for w in re.findall(r"[^\W\d_]{2,}", text)}
    pairs = set()
    for compound in re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)+", text):
        parts = compound.lower().split("-")
        pairs.update(f"{parts[i]}-{parts[i + 1]}" for i in range(len(parts) - 1))
    return {"words": words, "hyphen_pairs": pairs}


# Word endings that never stand alone: a fragment starting with one of them after a line-break
# hyphen is the rest of a split word ("calibra-" + "tion", "Verantwort-" + "lichkeiten").
_SPLIT_WORD_ENDINGS = (
    "tion", "sion", "ment", "ness", "ance", "ence", "ancy", "ency", "able", "ible", "ity", "ities", "ing",
    "ure", "ous", "ive", "ally", "ically", "ology", "ization", "isation",                 # English
    "ung", "keit", "heit", "lich", "schaft", "isch", "ierung",                           # German
    "zione", "zioni", "mento", "menti", "mente", "bile", "bili", "tà",                   # Italian
    "ción", "cion", "miento", "dad", "ble",                                              # Spanish
    "ção", "ções", "dade",                                                                # Portuguese
)


def _keep_line_hyphen(before: str, after: str, vocabulary) -> bool:
    """
    True: real hyphen, kept ("2-8", "PROC-000123", "Social-Media", "GMP-documents", "quality-related").
    False: split word, joined ("calibra" + "tion" -> "calibration").
    A word is joined only with evidence that it was split: the joined word is used elsewhere in the
    document, or the second part is a word ending that never stands alone. Otherwise the hyphen is kept.
    """
    if any(ch.isdigit() for ch in before + after):
        return True                                   # ranges, codes, numbers
    if after[:1].isupper():
        return True                                   # "Social-Media", "Screening-Aktivitäten"
    if len(before) >= 2 and before.isupper():
        return True                                   # acronyms and codes: "GMP-documents"
    b, a = before.lower(), after.lower()
    vocabulary = vocabulary or {"words": set(), "hyphen_pairs": set()}
    if f"{b}-{a}" in vocabulary["hyphen_pairs"]:
        return True                                   # written with a hyphen elsewhere in the document
    if b + a in vocabulary["words"]:
        return False                                  # written as one word elsewhere: "calibration"
    if len(b) >= 2 and len(a) >= 2 and b in vocabulary["words"] and a in vocabulary["words"]:
        return True                                   # two words of the document: "face-to", "holding-platform"
    if a.startswith(_SPLIT_WORD_ENDINGS):
        return False                                  # "-tion", "-ment", "-ung", "-zione", ...: split word
    return True                                       # no evidence of a split: the hyphen is kept


def resolve_line_hyphens(text: str, vocabulary=None) -> str:
    """Joins words split at a line break and keeps real hyphens (line break removed in both cases)."""
    if not text or "-\n" not in text:
        return text
    vocabulary = vocabulary if vocabulary is not None else _DOC_VOCABULARY.get()

    def _replace(m):
        before, after = m.group(1), m.group(2)
        return f"{before}-{after}" if _keep_line_hyphen(before, after, vocabulary) else f"{before}{after}"
    for _ in range(5):                                # "a-\nb-\nc": overlapping cases
        new = _LINE_HYPHEN.sub(_replace, text)
        if new == text:
            break
        text = new
    return text


def _next_section_ids(section_id: str) -> set:
    """Section numbers that follow section_id at the same or a higher level: "8.1" -> {"9", "8.2"}."""
    if not section_id:
        return set()
    parts = [int(p) for p in section_id.split(".")]
    return {".".join(map(str, parts[:k] + [parts[k] + 1])) for k in range(len(parts))}


class BaseSOPProcessor:
    """
    Abstract Base Class defining the pipeline for processing SOP PDFs.
    Implements shared logic for page extraction, text scrubbing, and node generation.
    """
    def __init__(self, chunker: Any):
        self.chunker = chunker
        try:
            from src.auth.database import get_config
            prefix_str = get_config("document_prefixes") or "PROC-"
            self.document_prefixes = [p.strip() for p in prefix_str.split(",") if p.strip()]
        except Exception:
            self.document_prefixes = ["PROC-"]

    def _is_document_header(self, line_str: str) -> bool:
        """
        Evaluates if a line is a document header/footer. 
        Must be overridden by language-specific subclasses.
        
        Args:
            line_str (str): A single stripped line of text.
            
        Returns:
            bool: True if the line is a header artifact, False otherwise.
        """
        raise NotImplementedError

    def _should_drop_page_semantics(self, page_num: int, page_text_lower: str, lines: List[str]) -> bool:
        """
        Evaluates if a page is a TOC or Signature page. 
        Must be overridden by language-specific subclasses.
        
        Args:
            page_num (int): The current page number.
            page_text_lower (str): The full lowercase text of the page.
            lines (List[str]): The page text split by newlines.
            
        Returns:
            bool: True if the page should be dropped, False otherwise.
        """
        raise NotImplementedError

    def _aggressive_noise_scrubber(self, raw_text: str) -> str:
        """
        Scans text line-by-line to eliminate interleaved OCR stamp garbage, 
        reversed flowchart artifacts, and redundant headers.
        """
        clean_lines = []
        for line in raw_text.split('\n'):
            line_str = line.strip()
            
            # 1. Filter out surviving document headers/footers via Subclass Rules
            if self._is_document_header(line_str):
                continue
                
            # 2. Filter out reversed flowchart text (e.g., "lasoporP egnahC")
            # Identifies backward Title Case words ending in a capital letter.
            # MEANING PRESERVATION: unit symbols ("2 degC", "5 barG") are never treated as
            # reversed words, and a normal text line is dropped only if at least half of its
            # words are reversed (see _is_reversed_text_line).
            if self._is_reversed_text_line(line_str):
                continue
                
            # 3. Filter out interleaved OCR stamp artifacts
            # Targets specific corrupted strings generated when digital stamps overlap text
            if any(artifact in line_str for artifact in _STAMP_ARTIFACTS):
                continue
                
            clean_lines.append(line)
            
        return "\n".join(clean_lines)

    @staticmethod
    def _reversed_words(line_str: str) -> List[str]:
        """
        Words that look like reversed Title Case words ("egnahC" = "Change"): lowercase letters
        followed by one capital. Unit symbols are excluded: known units (degC, barG, ppmV, ...)
        and any such token written directly after a number ("2 degC", "5barG").
        """
        words = []
        for m in _REVERSED_WORD.finditer(line_str):
            token = m.group(0)
            if token in _UNIT_TOKENS or _ENDS_WITH_NUMBER.search(line_str[:m.start()]):
                continue
            words.append(token)
        return words

    @classmethod
    def _is_reversed_text_line(cls, line_str: str) -> bool:
        """
        True for a line of reversed (mirrored) flowchart text.
          - Table rows ("| ... |"): dropped if they contain a reversed word (unchanged rule).
          - Other lines with a reversed word are dropped too (unchanged rule), EXCEPT a normal sentence:
            at least 6 words of which fewer than a quarter look reversed (e.g. a sentence ending in
            "... y claseE:"). Mirrored lines also contain fully lowercase mirrored words, so they are
            short or have a high share of reversed words.
        """
        reversed_words = cls._reversed_words(line_str)
        if not reversed_words:
            return False
        if line_str.startswith("|"):
            return True
        all_words = _ALPHA_WORD.findall(line_str)
        is_sentence = len(all_words) >= 6 and len(reversed_words) * 4 < len(all_words)
        return not is_sentence

    @staticmethod
    def _smart_unwrap_paragraphs(text: str, vocabulary=None) -> str:
        """
        Intelligently joins text lines artificially wrapped by the PDF parser,
        preserving intentional line breaks for tables, lists, and headers.
        """
        # 1. Hyphen at a line break.
        # MEANING PRESERVATION: ranges ("2-\n8 °C" -> "2-8 °C"), identifiers ("PROC-\n000123" ->
        # "PROC-000123") and hyphenated terms ("quality-\nrelated") keep their hyphen; words split
        # at the line end are joined ("calibra-\ntion" -> "calibration"). See _keep_line_hyphen.
        text = resolve_line_hyphens(text, vocabulary)
        # After a letter or digit, before anything else (e.g. "2-\n(a)"): hyphen kept.
        text = re.sub(r'(?<=[^\W_])-\n\s*', '-', text)
        # A spaced dash at the end of a line ("SUP-000456 -\nSubmission") is kept as " - ".
        text = re.sub(r'(?<=\S) -\n\s*', ' - ', text)
        # Any other hyphen + line break (e.g. a lone "-" bullet line): unchanged behaviour.
        text = re.sub(r'-\n\s*', '', text)
        
        # 2. Resolve mid-sentence line breaks
        # Negative lookbehind: Match only if previous character is NOT punctuation
        # Positive lookahead: Match only if the next character is a lowercase letter
        text = re.sub(r'(?<![\.\!\?\:\;])\n\s*(?=[a-z])', ' ', text)
        
        return text

    @staticmethod
    def _create_and_append_node(page_nodes: List[TextNode], chunk: dict, file_name: str, sop_meta: dict) -> None:
        """
        Maps a structured Semantic Chunk directly into a LlamaIndex TextNode.
        """
        # Nomic Requirement: Add the prefix to the embedding text
        search_document = f"search_document: {chunk['content']}"
        
        # Format the set of pages into a readable string (e.g., "4, 5")
        pages_str = ", ".join(map(str, chunk['pages'])) if chunk['pages'] else "Unknown"
        
        # The ultimate title (Use SOP title if available, fallback to cleaned filename)
        doc_title = sop_meta.get("document_title") or file_name.replace(".pdf", "").replace("_", " ")

        # 1. Define the full metadata dictionary first so we can reference its keys
        node_metadata = {
            "parent_context": chunk.get('parent_context', ''), 
            "chunk_id": chunk['chunk_id'],
            "chunk_type": chunk.get('chunk_type', 'standard'),
            "section_id": chunk['section_id'],
            "section_title": chunk['section_title'],
            "level": chunk['level'],
            "pages": pages_str,
            "file_name": file_name,
            "sop_title": doc_title,
            "document_number": sop_meta.get("document_number", "Unknown"),
            "version_number": sop_meta.get("version_number", "Unknown"),
            # Approval gate: never retrievable until the metadata is approved (e-signed)
            "status": "PendingReview",
            "language": sop_meta.get("language", "unknown"),
            "ingestion_date": sop_meta.get("ingestion_date", "unknown")
        }

        excluded_embed_keys = [
            "parent_context",
            "chunk_id",
            "chunk_type",
            "section_id",
            "level",
            "pages",
            "file_name",
            "document_number",
            "version_number",
            "status",
            "language",
            "ingestion_date",
            "sop_title",
            "section_title"
        ]
        if _repair.is_repair_mode():
            # Traceability: this document was structured by the repair-mode fallback (never embedded)
            node_metadata["structure_repair"] = "applied"
            excluded_embed_keys.append("structure_repair")
        if is_ocr_without_form_fields():
            # Traceability: scanned pages were read by the zero-content OCR fallback (never embedded)
            node_metadata["ocr_fallback"] = "form_fields_not_rendered"
            excluded_embed_keys.append("ocr_fallback")

        # 2. Build the node with surgical exclusion lists
        node = TextNode(
            text=search_document,
            metadata=node_metadata,

            # --- LLM GATEKEEPER ---
            # Hide ALL metadata from the LLM.
            # Our custom `ParentContextRestorer` handles the LLM injection manually.
            excluded_llm_metadata_keys=list(node_metadata.keys()),

            # --- EMBEDDING GATEKEEPER ---
            # Purge noise from the vector math.
            # Notice we deliberately DO NOT exclude 'sop_title' and 'section_title',
            # so the embedding model uses them as semantic anchors for better retrieval.
            excluded_embed_metadata_keys=excluded_embed_keys
        )
        
        page_nodes.append(node)

    # @staticmethod
    # def _create_and_append_node(page_nodes: List[TextNode], chunk: dict, file_name: str, sop_meta: dict) -> None:
    #     """
    #     Maps a structured Semantic Chunk directly into a LlamaIndex TextNode.
    #     The sliding window logic is removed because the chunk dict is already perfectly sized.
    #     """
    #     # Nomic Requirement: Add the prefix to the embedding text
    #     search_document = f"search_document: {chunk['content']}"
        
    #     # Format the set of pages into a readable string (e.g., "4, 5")
    #     pages_str = ", ".join(map(str, chunk['pages'])) if chunk['pages'] else "Unknown"
        
    #     # The ultimate title (Use SOP title if available, fallback to cleaned filename)
    #     doc_title = sop_meta.get("document_title") or file_name.replace(".pdf", "").replace("_", " ")

    #     node = TextNode(
    #         text=search_document,  # <--- THE CHILD: Used purely for Vector Search
    #         metadata={
    #             # --- PARENT CONTEXT STRATEGY ---
    #             # We store the FULL parent context here for the LLM to read during generation.
    #             "parent_context": chunk.get('parent_context', ''), 
                
    #             # --- STRUCTURAL METADATA (From Semantic Chunker) ---
    #             "chunk_id": chunk['chunk_id'],
    #             "chunk_type": chunk.get('chunk_type', 'standard'),
    #             "section_id": chunk['section_id'],
    #             "section_title": chunk['section_title'],
    #             "level": chunk['level'],
    #             "pages": pages_str,
                
    #             # --- STANDARD SOP METADATA ---
    #             "file_name": file_name,
    #             "sop_title": doc_title,
    #             "document_number": sop_meta.get("document_number", "Unknown"),
    #             "version_number": sop_meta.get("version_number", "Unknown"),
    #             "status": "Active",
    #             "language": sop_meta.get("language", "unknown"),
    #             "ingestion_date": sop_meta.get("ingestion_date", "unknown"),
    #         }
    #     )
        
    #     page_nodes.append(node)

    @staticmethod
    def process_and_save_figures(cropped_page, page_num: int, pdf_stem: str, output_img_dir: Path) -> List[str]:
        """
        Takes an already-cropped pdfplumber page. If images exist within the safe zone, 
        it renders exactly that cropped area as a high-res PNG.
        """
        # 1. Check if ANY image fragments exist inside the safe (cropped) zone
        if not cropped_page.images:
            return []
            
        output_img_dir.mkdir(parents=True, exist_ok=True)
        
        # 2. Render ONLY the cropped page area. 
        # pdfplumber automatically respects the bounding box of a CroppedPage.
        pil_img = cropped_page.to_image(resolution=300).original
        
        # 3. Save to Disk
        img_name = f"{pdf_stem}_p{page_num}_safe_zone_fig.png"
        img_path = output_img_dir / img_name
        pil_img.save(img_path, format="PNG")
        
        return [str(img_path)]

    @staticmethod
    def detect_crop_thresholds(pdf_path: str | Path) -> Tuple[float, float]:
        """
        Scouts the first page of the PDF.
        If 'X of Y' pagination is found in the first 100 characters, returns deep crops (0.10, 0.12).
        Otherwise, returns shallow crops (0.06, 0.08).
        """
        pdf_path = Path(pdf_path)
        if not pdf_path.exists():
            return (0.06, 0.08) # Safe fallback

        try:
            with pdfplumber.open(pdf_path) as pdf:
                if not pdf.pages:
                    print(f"  -> [!] No pages found in {pdf_path.name}. Defaulting to (6%, 8%)")
                    return (0.06, 0.08)
                    
                # Grab Page 1 (index 0)
                # page_text = pdf.pages[4]
                page_text = pdf.pages[min(4, len(pdf.pages) - 1)]
                raw_text = page_text.extract_text() or ""
                
                # Analyze top 100 characters
                top_100_chars = raw_text.strip()[:100].lower()
                
                if re.search(r'\b\d+\s+of\s+\d+\b', top_100_chars):
                    # print(f"  -> [Scout] Pagination detected in {pdf_path.name}. Using (13%, 8%)")
                    return (0.13, 0.08)
                else:
                    # print(f"  -> [Scout] No pagination in {pdf_path.name}. Using (6%, 8%)")
                    return (0.06, 0.08)
                    
        except Exception as e:
            print(f"  -> [!] Scout failed on {pdf_path.name}: {e}. Defaulting to (6%, 8%)")
            return (0.06, 0.08)


    @staticmethod
    def sanitize_text(raw_text: str) -> str:
        """
        Cleans up PDF extraction artifacts like missing font mapping (cid:x).
        Replaces them with a standard Markdown bullet point.
        """
        if not raw_text:
            return ""
        
        raw_text = raw_text.replace('•', '-')
        # remove "-/-"
        raw_text = raw_text.replace('-/-', '')
        raw_text = raw_text.replace('-!-', '')
        raw_text = raw_text.replace('', '-')
        raw_text_lines = raw_text.split("\n")
    
    # Process each line: if it starts with '!', replace only that leading '!'
        sanitized_lines = []
        for line in raw_text_lines:
            stripped = line.lstrip()
            if stripped.startswith("!"):
                # Replaces only the first '!' found at the start
                line = line.replace("!", "-", 1) 
            sanitized_lines.append(line)
        raw_text = "\n".join(sanitized_lines)   

        # Regex to find (cid: followed by any numbers) and replace it with a hyphen
        # We add a space after the hyphen to make it a perfect Markdown bullet
        clean_text = re.sub(r'\(cid:\d+\)', '-', raw_text)
        
        return clean_text.strip()

    @staticmethod
    def format_table_to_markdown(table_data: List[List[str]]) -> str:
        """
        Sanitizes a 2D list, merges staggered misaligned columns, 
        prunes empty rows/cols, and converts to Markdown.
        """
        if not table_data or not table_data[0]:
            return ""

        # 1. SANITIZE CELLS AND NORMALIZE GRID
        cleaned_table = []
        for row in table_data:
            clean_row = [resolve_line_hyphens(str(cell)).replace('\n', ' ').strip() if cell else "" for cell in row]
            cleaned_table.append(clean_row)

        max_cols = max(len(row) for row in cleaned_table)
        for row in cleaned_table:
            while len(row) < max_cols:
                row.append("")

        # 2. THE ZIPPER ALGORITHM (Merge Mutually Exclusive Columns)
        # We merge adjacent columns if they NEVER collide (have data in the same row)
        merged = True
        while merged:
            merged = False
            current_cols = len(cleaned_table[0])
            
            for c in range(current_cols - 1):
                # Check if Col C and Col C+1 collide
                collision = False
                for r in range(len(cleaned_table)):
                    if cleaned_table[r][c] != "" and cleaned_table[r][c+1] != "":
                        collision = True
                        break # Stop checking, they belong in separate columns
                
                if not collision:
                    # No collision! Zip Col C+1 into Col C
                    for r in range(len(cleaned_table)):
                        val1 = cleaned_table[r][c]
                        val2 = cleaned_table[r][c+1]
                        # Combine and strip to handle the empty spaces seamlessly
                        cleaned_table[r][c] = (val1 + " " + val2).strip()
                    
                    # Delete the now-redundant Col C+1
                    for r in range(len(cleaned_table)):
                        del cleaned_table[r][c+1]
                        
                    merged = True
                    break # Restart the while loop because matrix dimensions just shrank

        # 3. ROW & COLUMN PRUNING (Clean up any remaining pure ghost rows/cols)
        valid_col_indices = []
        for c in range(len(cleaned_table[0])):
            if any(cleaned_table[r][c] != "" for r in range(len(cleaned_table))):
                valid_col_indices.append(c)
                
        if not valid_col_indices:
            return ""
            
        final_table = []
        for r in range(len(cleaned_table)):
            filtered_row = [cleaned_table[r][c] for c in valid_col_indices]
            if any(cell != "" for cell in filtered_row):
                final_table.append(filtered_row)

        if not final_table:
            return ""

        # 4. MARKDOWN GENERATION
        md_lines = []
        for i, row in enumerate(final_table):
            md_lines.append("| " + " | ".join(row) + " |")
            
            # Add the Markdown header separator right after the first row
            if i == 0:
                separator = ["---"] * len(row)
                md_lines.append("| " + " | ".join(separator) + " |")
                
        return "\n" + "\n".join(md_lines) + "\n"

    def _process_page_with_images(self, safe_page, width: float, usable_top: float, usable_bottom: float) -> str:
        """
        Spatially interleaves text, tables, and images. 
        Maintains top-to-bottom reading flow and uses OCR strictly for image bounding boxes.
        """
        elements = []
        
        # 1. Grab all tables and normalize their bounding boxes
        for table in _table_fallback.find_tables(safe_page, _repair.find_tables(safe_page)):
            elements.append({'type': 'table', 'bbox': table.bbox, 'obj': table})
            
        for img in safe_page.images:
            bbox = (
                max(0, img['x0']), 
                max(0, img['top']), 
                min(width, img['x1']), 
                min(safe_page.height, img['bottom'])
            )
            
            # Prevent crashes on invalid 0-pixel bounding boxes
            if bbox[0] >= bbox[2] or bbox[1] >= bbox[3]:
                continue
                
            try:
                # Crop exactly where the image is located
                img_crop = safe_page.crop(bbox)
                
                # Check if this exact spot already has an invisible native text layer
                existing_text = img_crop.extract_text(y_tolerance=1.5)
                # print(f"      [!] Existing text: {existing_text}")
                
                # If there are already > 30 characters of native text here, it's a Searchable PDF. 
                # Do NOT run OCR. Let the native text/table extractor handle it.
                if existing_text and len(existing_text.strip()) > 30:
                    # print(f"      [!] Skipping image block: {bbox} (already has native text)")
                    continue
                
                # Ignore tiny invisible spacer images (common in Word-to-PDF exports)
                if (bbox[2] - bbox[0]) < 50 or (bbox[3] - bbox[1]) < 50:
                    # print(f"      [!] Skipping image block: {bbox} (too small)")
                    continue
                    
            except Exception as e:
                pass # If crop/extract fails, proceed to add it just in case
                
            elements.append({'type': 'image', 'bbox': bbox, 'obj': img})
            
        # 3. Sort all elements top-to-bottom based on their Y-coordinate
        elements.sort(key=lambda e: e['bbox'][1])
        
        page_content_blocks = []
        current_y = usable_top

        # 4. Slice the page around the obstacles
        for el in elements:
            e_x0, e_top, e_x1, e_bottom = el['bbox']
            
            # A. Extract standard text ABOVE the current element
            if e_top > current_y:
                text_slice = safe_page.crop((0, current_y, width, e_top))
                text_above = _repair.extract_text(text_slice)
                if text_above:
                    page_content_blocks.append(text_above.strip())
            
            # B. Process the Element (Table vs Image)
            if el['type'] == 'table':
                table_data = el['obj'].extract()
                md_table = self.format_table_to_markdown(table_data)
                page_content_blocks.append("\n" + md_table + "\n")
                
            elif el['type'] == 'image':
                # Crop strictly the image space
                crop_box = (
                    max(0, e_x0), max(0, e_top),
                    min(width, e_x1), min(safe_page.height, e_bottom)
                )
                try:
                    img_crop = safe_page.crop(crop_box)
                    pil_img = _render_for_ocr(img_crop, resolution=300)
                    # Target OCR ONLY to this specific image box
                    ocr_text = pytesseract.image_to_string(
                        pil_img, 
                        lang='eng+deu+ita+por+spa', 
                        config='--psm 6'
                    ).strip()
                    # ocr_text = pytesseract.image_to_string(pil_img).strip()
                    if ocr_text:
                        page_content_blocks.append(f"\n[OCR EXTRACTED]:\n{ocr_text}\n[END OCR]")
                except Exception as e:
                    print(f"      [!] OCR Failed on image block: {e}")
            
            # Move cursor to the bottom of the current element
            current_y = max(current_y, e_bottom)

        # 5. Extract remaining standard text BELOW the final element
        if current_y < usable_bottom:
            text_slice = safe_page.crop((0, current_y + 0.1, width, usable_bottom))
            text_below = _repair.extract_text(text_slice)
            if text_below:
                page_content_blocks.append(text_below.strip())

        return "\n".join(page_content_blocks).strip()

    @staticmethod
    def _skip_history_sections(text: str, state: dict) -> Tuple[str, str]:
        """
        Removes revision-history sections ("7 Historical index", "Indice storico", ...) from a
        page. Only that section is removed: reading resumes at the next section of the same or a
        higher level ("8 ..." after "7 ..."; "8.2"/"9" after "8.1") or at an attachments heading.
        A heading without a number is skipped up to an attachments heading or the end of the
        document. `state` carries an open section over to the next page:
        {"skipping": bool, "resume_ids": set of section numbers}.
        Returns (kept text, skipped text).
        """
        kept, skipped = [], []
        for line in text.split("\n"):
            if state.get("skipping"):
                numbered = _NUMBERED_HEADING_RE.match(line)
                if _ATTACHMENT_HEADING_RE.match(line) or (
                    _ATTACHMENT_ITEM_RE.match(line) and len(line.split()) <= 15
                ) or (
                    numbered and numbered.group(1) in state.get("resume_ids", set()) and len(line.split()) <= 15
                ):
                    state["skipping"] = False
                    kept.append(line)
                else:
                    skipped.append(line)
                continue
            heading = _HISTORY_HEADING_RE.match(line)
            if heading:
                state["skipping"] = True
                state["resume_ids"] = _next_section_ids(heading.group(1))
                skipped.append(line)
                continue
            kept.append(line)
        return "\n".join(kept), "\n".join(skipped)

    def _truncate_terminal_sections(self, text: str) -> Tuple[str, bool]:
        """
        LEGACY (no longer used by the pipeline, kept for the developer test scripts):
        Detects terminal sections (Cross references, Attachments, Historical index) 
        across multiple languages and truncates the document exactly at that point.
        The pipeline now uses _skip_history_sections (attachments are indexed, only the
        revision-history section is skipped).
        """
        # target_headers = [
        #     # English
        #     r"Cross[\s\-]*references?", r"References?", r"Attachments?", 
        #     r"Historical\s*index", r"Revision\s*history", r"Document\s*history",
        #     # German
        #     r"Änderungshistorie", r"Dokumentenhistorie", r"Revisionsverlauf", 
        #     r"Historischer\s*index", r"Historienindex", r"Änderungsverlauf", r"Anhänge", r"Referenzen",
        #     # Italian
        #     r"Indice\s*storico", r"Allegati", r"Riferimenti",
        #     # Portuguese
        #     r"Histórico", r"Anexos", r"Referências",
        #     # Spanish
        #     r"Historial\s*de\s*cambios", r"Anexos", r"Referencias"
        # ]

        target_headers = [
            # English
            r"Attachments?", r"Historical\s*index", r"Revision\s*history", r"Document\s*history",
            # German
            r"Änderungshistorie", r"Dokumentenhistorie", r"Revisionsverlauf", 
            r"Historischer\s*index", r"Historienindex", r"Änderungsverlauf", r"Anhänge",
            # Italian
            r"Indice\s*storico", r"Allegati",
            # Portuguese
            r"Histórico", r"Anexos",
            # Spanish
            r"Historial\s*de\s*cambios", r"Anexos"
        ]
        
        combined_targets = "|".join(target_headers)
        
        # MATCH LOGIC:
        # ^                 : Start of line
        # (?:\d+(?:\.\d+)*\.?\s*)? : Optional numbering (Matches "6 ", "6.1. ", "8.")
        # \s*$              : End of line with optional spaces
        pattern = re.compile(
            rf"^(?:\d+(?:\.\d+)*\.?\s*)?({combined_targets})\s*$", 
            re.IGNORECASE | re.MULTILINE
        )
        
        match = pattern.search(text)
        if match:
            # Cut the text exactly BEFORE the matched header and flag the Hard Stop
            truncated_text = text[:match.start()].strip()
            return truncated_text, True
            
        return text, False

    @staticmethod
    def _is_title_page(page_text: str) -> bool:
        """
        Heuristic check to determine if a page is a standard metadata title page.
        Scores the page based on the presence of specific structural keywords.
        """
        if not page_text:
            return False
            
        text_lower = page_text.lower()
        
        # 1. Define the exact structural markers seen in standard SOP title pages
        title_signatures = [
            "document information",
            "effective date:",
            "previous number:",
            "revision:",
            "status:",
            "title (en):"
        ]
        
        # 2. Calculate a Confidence Score
        # Count how many of these signature phrases appear in the page text
        score = sum(1 for sig in title_signatures if sig in text_lower)
        
        # 3. The Threshold Decision
        # If we hit 3 or more of these highly specific metadata markers, 
        # it is mathematically almost certain to be a document control / title page.
        if score >= 3:
            return True # Safe to drop
            
        return False # Not enough metadata markers, keep this page!

    def process_pages(self, pdf_path: str, sop_meta: dict, img_output_dir: Path = Path("extracted_images")) -> List[TextNode]:
        """
        Processes the document (see _process_pages_select) and records the source text of the
        pages that were used, for the content integrity check after indexing (content_integrity.py).
        """
        nodes, source = self._process_pages_select(pdf_path, sop_meta, img_output_dir)
        try:
            from . import content_integrity
            content_integrity.record_source(
                pdf_path, source, self._source_line_is_excluded,
                heading_pattern=self._is_section_heading,
                drop_preamble=bool(getattr(self.chunker, "drop_chunk_zero", False)),
                drop_phrases=getattr(self.chunker, "drop_phrases", ()),
            )
        except Exception as e:
            print(f"      [Integrity] Source text not recorded: {e}")
        return nodes

    def _is_section_heading(self, line_str: str) -> bool:
        """A section heading as the chunker recognises it (pattern + lexical rules)."""
        pattern = getattr(self.chunker, "header_pattern", None)
        m = pattern.match(line_str) if pattern is not None else None
        if not m:
            return False
        try:
            return bool(self.chunker._is_lexically_a_header(m.group(1), m.group(2), m.group(3)))
        except Exception:
            return True

    def _source_line_is_excluded(self, line_str: str) -> bool:
        """Lines the cleaning removes on purpose (headers, page numbers, reversed text, stamp artifacts)."""
        return (
            self._is_document_header(line_str)
            or bool(re.match(r"(?i)^\s*\d+\s+of\s+\d+\s*$", line_str))
            or self._is_reversed_text_line(line_str)
            or any(artifact in line_str for artifact in _STAMP_ARTIFACTS)
        )

    def _process_pages_select(self, pdf_path: str, sop_meta: dict, img_output_dir: Path = Path("extracted_images")):
        """
        Executes spatial bounding, noise scrubbing, and semantic chunking natively in memory.

        SYMPTOM-TRIGGERED FALLBACK (structure_repair.py):
          1. The document is processed with the standard pipeline, exactly as before.
          2. If that result shows NO known structure-failure symptom, it is returned as is.
          3. Only if symptoms are found, the document is processed again in repair mode,
             and the repaired result is used ONLY if it is structurally better
             (fewer symptoms and no fewer sections). Otherwise the standard result is kept.
        """
        page_nodes, page_dict, strategy, section_count = self._process_pages_impl(pdf_path, sop_meta, img_output_dir)
        source = self._integrity_source

        # ZERO-CONTENT FALLBACK (see ocr_without_form_fields): only for a document that
        # produced NO content and contains images. The result is used only if it has content.
        forms_fallback_used = False
        if not page_nodes and not is_ocr_without_form_fields() and _pdf_has_images(pdf_path):
            print("      [OCR Fallback] No content extracted -> re-processing with OCR images rendered without PDF form fields...")
            try:
                with ocr_without_form_fields():
                    f_result = self._process_pages_impl(pdf_path, sop_meta, img_output_dir)
                if f_result[0]:
                    print(f"      [OCR Fallback] ✅ Content recovered: {len(f_result[0])} chunks.")
                    page_nodes, page_dict, strategy, section_count = f_result
                    source = self._integrity_source
                    forms_fallback_used = True
                else:
                    print("      [OCR Fallback] Still no content -> keeping the original (empty) result.")
            except Exception as e:
                print(f"      [OCR Fallback] Failed ({e}) -> keeping the original (empty) result.")

        if _repair.is_repair_mode():
            return page_nodes, source

        symptoms = _repair.count_structure_symptoms(page_dict)
        if not symptoms["total"]:
            return page_nodes, source

        print(f"      [Repair] Structure symptoms found {symptoms} -> re-processing this document in repair mode...")
        try:
            with _repair.repair_mode():
                if forms_fallback_used:
                    # the repair pass must read the scanned pages the same way
                    with ocr_without_form_fields():
                        r_nodes, r_page_dict, r_strategy, r_section_count = self._process_pages_impl(pdf_path, sop_meta, img_output_dir)
                else:
                    r_nodes, r_page_dict, r_strategy, r_section_count = self._process_pages_impl(pdf_path, sop_meta, img_output_dir)
            r_source = self._integrity_source
            r_symptoms = _repair.count_structure_symptoms(r_page_dict)
            if r_nodes and r_symptoms["total"] < symptoms["total"] and r_section_count >= section_count:
                print(
                    f"      [Repair] ✅ Using repaired structure: {strategy} -> {r_strategy}, "
                    f"sections {section_count} -> {r_section_count}, symptoms {symptoms['total']} -> {r_symptoms['total']}"
                )
                return r_nodes, r_source
            print(f"      [Repair] Repaired result is not better (symptoms {r_symptoms['total']}, sections {r_section_count}) -> keeping the standard result.")
        except Exception as e:
            print(f"      [Repair] Repair mode failed ({e}) -> keeping the standard result.")
        return page_nodes, source

    def _process_pages_impl(self, pdf_path: str, sop_meta: dict, img_output_dir: Path = Path("extracted_images")):
        """Builds the document's vocabulary (for words split at line breaks), then processes the pages."""
        token = _DOC_VOCABULARY.set(self._document_vocabulary(pdf_path))
        try:
            return self._process_pages_run(pdf_path, sop_meta, img_output_dir)
        finally:
            _DOC_VOCABULARY.reset(token)

    @staticmethod
    def _document_vocabulary(pdf_path: str) -> dict:
        try:
            import fitz
            with fitz.open(pdf_path) as doc:
                return build_document_vocabulary("\n".join(page.get_text() for page in doc))
        except Exception as e:
            print(f"      [Hyphens] Document vocabulary not available ({e}); split words are joined by the basic rule.")
            return build_document_vocabulary("")

    def _process_pages_run(self, pdf_path: str, sop_meta: dict, img_output_dir: Path = Path("extracted_images")):
        """
        The standard page processing (unchanged logic). Returns
        (page_nodes, page_dict, routing strategy, number of distinct sections).
        In repair mode only, the repair helpers in structure_repair.py take effect.
        """
        file_name = os.path.basename(pdf_path)
        page_nodes = []
        crop_top_pct, crop_bottom_pct = self.detect_crop_thresholds(pdf_path)
        page_dict = {}
        history_state = {"skipping": False, "resume_ids": set()}
        integrity_source = {}
        self._integrity_source = integrity_source

        with pdfplumber.open(pdf_path) as pdf:
            for page_num, page in enumerate(pdf.pages, start=1):
                if page_num == 1:
                    page_text_temp = page.extract_text() or ""
                    page_text_temp = page_text_temp.strip()

                    if not page_text_temp:
                        print(f"      [*] Page 1 appears to be an image. Running OCR...")
                        pil_img = _render_for_ocr(page, resolution=300)
                        page_text_temp = pytesseract.image_to_string(pil_img).strip()
                    
                    # The Gatekeeper Decision
                    if BaseSOPProcessor._is_title_page(page_text_temp):
                        print(f"      [!] Dropped Page 1: Confirmed Title Page")
                        continue
                
                width = page.width
                height = page.height

                # ADD THIS NEW LOGIC
                usable_top = height * crop_top_pct
                usable_bottom = height * (1.0 - crop_bottom_pct)
                safe_page = page.crop((0, usable_top, width, usable_bottom))

                # =========================================================
                # THE ROUTER: Image Pages vs Standard Pages
                # =========================================================
                if safe_page.images:
                    # Page contains images: Route to our new interleaved OCR function
                    # print(f"      [*] Page {page_num} contains images. Routing to OCR Interleaver...")
                    page_text = self._process_page_with_images(safe_page, width, usable_top, usable_bottom)
                else:
                    # Standard extraction (Tables and Text only)
                    found_tables = _table_fallback.find_tables(safe_page, _repair.find_tables(safe_page))
                    found_tables.sort(key=lambda t: t.bbox[1])

                    page_content_blocks = []
                    current_y = usable_top

                    for table in found_tables:
                        t_x0, t_top, t_x1, t_bottom = table.bbox
                        if t_top > current_y:
                            text_slice = page.crop((0, current_y, width, t_top))
                            text_above = _repair.extract_text(text_slice)
                            if text_above:
                                page_content_blocks.append(text_above.strip())

                        table_data = table.extract()
                        md_table = self.format_table_to_markdown(table_data)
                        page_content_blocks.append("\n" + md_table + "\n")
                        current_y = t_bottom

                    if current_y < usable_bottom:
                        text_slice = page.crop((0, current_y + 0.1, width, usable_bottom))
                        text_below = _repair.extract_text(text_slice)
                        if text_below:
                            page_content_blocks.append(text_below.strip())

                    page_text = "\n".join(page_content_blocks).strip()

                # Revision-history sections are skipped (only that section; attachments and any
                # later section are read normally). The state carries an open section to the next page.
                extracted_text = page_text
                history_state_before = dict(history_state)
                page_text, skipped_history = self._skip_history_sections(page_text, history_state)
                hit_terminal_cutoff = bool(skipped_history.strip())
                # Source text of this page for the content integrity check (content_integrity.py).
                # Removed again only for pages left out on purpose (contents / signature pages).
                integrity_source[page_num] = {"extracted": extracted_text, "skipped": skipped_history}

                page_text = self.sanitize_text(page_text)
                
                if not page_text and not hit_terminal_cutoff:
                    print(f"      [!] Dropped Page {page_num}: Empty Page")
                    continue

                page_text = re.sub(r"(?im)^\s*\d+\s+of\s+\d+\s*$\n?", "", page_text)
                page_text = self._aggressive_noise_scrubber(page_text)
                page_text = self._smart_unwrap_paragraphs(page_text)

                if not page_text.strip() and not hit_terminal_cutoff:
                    print(f"      [!] Dropped Page {page_num}: Empty Page after cleaning")
                    continue
                    
                page_text_lower = page_text.lower()
                lines = page_text_lower.split('\n')

                # REPAIR MODE ONLY: a contents page the language rules did not recognise
                # (e.g. titled "SOMMARIO"): numbered entries ending with leader dots + page number.
                if _repair.is_repair_mode() and _repair.looks_like_toc_page(page_text):
                    print(f"      [Repair] Dropped Page {page_num}: Contents page")
                    history_state.clear(); history_state.update(history_state_before)  # a contents page never opens a skip
                    integrity_source.pop(page_num, None)
                    continue

                # Semantic Drops (TOC & Signatures) routed to subclass implementations
                if self._should_drop_page_semantics(page_num, page_text_lower, lines):
                    history_state.clear(); history_state.update(history_state_before)  # a contents page never opens a skip
                    integrity_source.pop(page_num, None)
                    continue

                # Save the page's procedural text (revision-history lines removed)
                if page_text.strip():
                    page_dict[str(page_num)] = page_text.strip()

        # =============================================================
        # MULTI-STRATEGY ROUTING
        # Probes the document with the HF chunker.  If all structural
        # gates pass, the pre-computed HF chunks are reused (zero waste).
        # Otherwise, the General-Purpose chunker handles the document.
        # =============================================================
        from .router import StructureRouter

        routing = StructureRouter.evaluate(page_dict, self.chunker)

        if routing.strategy == "HIGH_FIDELITY":
            print(
                f"      [Router] ✅ High-Fidelity path "
                f"({routing.header_count} headers, "
                f"{routing.coverage_pct:.0%} coverage, "
                f"depth {routing.max_depth})"
            )
            structured_chunks = routing.chunks
        else:
            print(
                f"      [Router] ⚠️ General-Purpose path "
                f"(reason: {routing.reason})"
            )
            from .general_chunker import GeneralPurposeChunker
            gp_chunker = GeneralPurposeChunker()
            structured_chunks = gp_chunker.chunk_document(page_dict)

        # CREATE LLAMA-INDEX NODES
        for chunk in structured_chunks:
            self._create_and_append_node(page_nodes, chunk, file_name, sop_meta)

        section_count = len({chunk.get("section_id") for chunk in structured_chunks})
        return page_nodes, page_dict, routing.strategy, section_count


# =========================================================================
# LANGUAGE SPECIFIC SUBCLASSES
# =========================================================================

class EnglishSOPProcessor(BaseSOPProcessor):
    def __init__(self) -> None:
        super().__init__(SOPSemanticChunkerEnglish())

    def _is_document_header(self, line_str: str) -> bool:
        if line_str.startswith("Local Title:"):
            return True
        matches_prefix = any(line_str.startswith(f"Number: {p}") for p in getattr(self, "document_prefixes", ["PROC-"]))
        if matches_prefix and "Revision" in line_str:
            return True
        return False

    def _should_drop_page_semantics(self, page_num: int, page_text_lower: str, lines: List[str]) -> bool:
        if "table of contents" in page_text_lower[:200]:
            # print(f"      [!] Dropped Page {page_num}: TOC Page")
            return True
        if ("prepared by" in page_text_lower and 
            "reviewed by" in page_text_lower and 
            "approved by" in page_text_lower):
            # print(f"      [!] Dropped Page {page_num}: Signature/Approval Page")
            return True
        return False


class GermanSOPProcessor(BaseSOPProcessor):
    def __init__(self) -> None:
        super().__init__(SOPSemanticChunkerGerman())

    def _is_document_header(self, line_str: str) -> bool:
        if line_str.startswith("Local Title:"):
            return True
        matches_prefix = any(line_str.startswith(f"Number: {p}") for p in getattr(self, "document_prefixes", ["PROC-"]))
        if matches_prefix and "Revision" in line_str:
            return True
        return False

    def _should_drop_page_semantics(self, page_num: int, page_text_lower: str, lines: List[str]) -> bool:
        if "inhaltsverzeichnis" in page_text_lower[:200]:
            # print(f"      [!] Dropped Page {page_num}: TOC Page")
            return True
        if ("erstellt von" in page_text_lower and 
            "geprüft von" in page_text_lower and 
            ("freigegeben von" in page_text_lower or "genehmigt von" in page_text_lower)):
            # print(f"      [!] Dropped Page {page_num}: Signature/Approval Page")
            return True
        return False


class ItalianSOPProcessor(BaseSOPProcessor):
    def __init__(self) -> None:
        super().__init__(SOPSemanticChunkerItalian())

    def _is_document_header(self, line_str: str) -> bool:
        if line_str.startswith(("Local Title:", "Titolo locale:", "Effective Date:", "Data Effettiva:")):
            return True
        if any(line_str.startswith(f"{kw}{p}") for kw in ("Number: ", "Numero: ") for p in getattr(self, "document_prefixes", ["PROC-"])):
            return True
        return False

    def _should_drop_page_semantics(self, page_num: int, page_text_lower: str, lines: List[str]) -> bool:
        if "indice" in page_text_lower[:200]:
            # print(f"      [!] Dropped Page {page_num}: TOC Page")
            return True
        if ("preparato da" in page_text_lower and 
            "revisionato da" in page_text_lower and 
            "approvato da" in page_text_lower):
            # print(f"      [!] Dropped Page {page_num}: Signature/Approval Page")
            return True
        return False


class PortugueseSOPProcessor(BaseSOPProcessor):
    def __init__(self) -> None:
        super().__init__(SOPSemanticChunkerPortuguese())

    def _is_document_header(self, line_str: str) -> bool:
        if line_str.startswith(("Local Title:", "Título Local:", "Effective Date:", "Data Efetiva:")):
            return True
        if any(line_str.startswith(f"{kw}{p}") for kw in ("Number: ", "Número: ") for p in getattr(self, "document_prefixes", ["PROC-"])):
            return True
        return False

    def _should_drop_page_semantics(self, page_num: int, page_text_lower: str, lines: List[str]) -> bool:
        if any(kw in page_text_lower[:200] for kw in ["índice", "indice", "sumário", "sumario"]):
            # print(f"      [!] Dropped Page {page_num}: TOC Page (Índice/Sumário)")
            return True
        if (any(kw in page_text_lower for kw in ["preparado por", "elaborado por"]) and 
            any(kw in page_text_lower for kw in ["revisado por", "revisto por", "verificado por"]) and 
            any(kw in page_text_lower for kw in ["aprovado por", "autorizado por"])):
            # print(f"      [!] Dropped Page {page_num}: Signature/Approval Page")
            return True
        return False


class SpanishSOPProcessor(BaseSOPProcessor):
    def __init__(self) -> None:
        super().__init__(SOPSemanticChunkerSpanish())
        self.in_toc_state = False

    def _is_document_header(self, line_str: str) -> bool:
        if line_str.startswith(("Local Title:", "Título Local:", "Título local:")):
            return True
        if any(line_str.startswith(f"{kw}{p}") for kw in ("Number: ", "Número: ", "Numero: ") for p in getattr(self, "document_prefixes", ["PROC-"])):
            return True
        return False

    def _should_drop_page_semantics(self, page_num: int, page_text_lower: str, lines: List[str]) -> bool:
        # 1. TOC Filter (The Dual-Lock Strategy + State Machine)
        is_toc_start = False
        
        # Lock A: Safe Phrases
        if any(kw in page_text_lower[:200] for kw in ["índice", "indice", "tabla de contenido"]):
            is_toc_start = True
            
        # Lock B: Dangerous Single Words. Must be completely isolated.
        if not is_toc_start:
            first_3_lines = [line.strip() for line in lines[:3]]
            if "contenido" in first_3_lines or "contenido:" in first_3_lines:
                is_toc_start = True

        # --- STATE MACHINE ROUTING ---
        if is_toc_start:
            self.in_toc_state = True
            # print(f"      [!] Dropped Page {page_num}: TOC Page (Start)")
            return True

        if getattr(self, "in_toc_state", False):
            # We are currently INSIDE a multi-page TOC. 
            non_empty_lines = [l.strip() for l in lines if l.strip()]
            lines_ending_in_digit = sum(1 for l in non_empty_lines if re.search(r'\d+$', l))
            
            # If at least 2 lines end in a digit, we mathematically assume it's a TOC continuation
            if lines_ending_in_digit >= 4:
                # print(f"      [!] Dropped Page {page_num}: TOC Page (Continuation)")
                return True
            else:
                self.in_toc_state = False

        if (any(kw in page_text_lower for kw in ["preparado por", "elaborado por", "redactado por"]) and 
            any(kw in page_text_lower for kw in ["revisado por", "verificado por"]) and 
            any(kw in page_text_lower for kw in ["aprobado por", "autorizado por"])):
            # print(f"      [!] Dropped Page {page_num}: Signature/Approval Page")
            return True
            
        return False


# =========================================================================
# FACADE CLASS FOR BACKWARD COMPATIBILITY
# =========================================================================

class DifferentLanguages:
    """
    Facade class mapping original static methods to the new Object-Oriented 
    Processor hierarchy. Provides 100% backward compatibility for existing code.
    """

    @staticmethod
    def detect_language(sample_text: str) -> str:
        detected_lang = "unknown"
        try:
            if len(sample_text.strip()) > 50:
                detected_lang = detect(sample_text) 
            else:
                detected_lang = "en" 
        except LangDetectException:
            detected_lang = "unknown"
        return detected_lang
    
    # -------------------------------------------------------------------------
    # ENGLISH
    # -------------------------------------------------------------------------
    @staticmethod
    def _aggressive_noise_scrubber_english(raw_text: str) -> str:
        return EnglishSOPProcessor()._aggressive_noise_scrubber(raw_text)

    @staticmethod
    def _smart_unwrap_paragraphs_english(text: str) -> str:
        return BaseSOPProcessor._smart_unwrap_paragraphs(text)

    @staticmethod
    def _process_english_pages(pdf_path: str, sop_meta: dict) -> List[TextNode]:
        return EnglishSOPProcessor().process_pages(pdf_path, sop_meta)

    # -------------------------------------------------------------------------
    # GERMAN
    # -------------------------------------------------------------------------
    @staticmethod
    def _aggressive_noise_scrubber_german(raw_text: str) -> str:
        return GermanSOPProcessor()._aggressive_noise_scrubber(raw_text)

    @staticmethod
    def _smart_unwrap_paragraphs_german(text: str) -> str:
        return BaseSOPProcessor._smart_unwrap_paragraphs(text)

    @staticmethod
    def _process_german_pages(pdf_path: str, sop_meta: dict) -> List[TextNode]:
        return GermanSOPProcessor().process_pages(pdf_path, sop_meta)

    # -------------------------------------------------------------------------
    # ITALIAN
    # -------------------------------------------------------------------------
    @staticmethod
    def _aggressive_noise_scrubber_italian(raw_text: str) -> str:
        return ItalianSOPProcessor()._aggressive_noise_scrubber(raw_text)

    @staticmethod
    def _smart_unwrap_paragraphs_italian(text: str) -> str:
        return BaseSOPProcessor._smart_unwrap_paragraphs(text)

    @staticmethod
    def _process_italian_pages(pdf_path: str, sop_meta: dict) -> List[TextNode]:
        return ItalianSOPProcessor().process_pages(pdf_path, sop_meta)

    # -------------------------------------------------------------------------
    # PORTUGUESE
    # -------------------------------------------------------------------------
    @staticmethod
    def _aggressive_noise_scrubber_portuguese(raw_text: str) -> str:
        return PortugueseSOPProcessor()._aggressive_noise_scrubber(raw_text)

    @staticmethod
    def _smart_unwrap_paragraphs_portuguese(text: str) -> str:
        return BaseSOPProcessor._smart_unwrap_paragraphs(text)

    @staticmethod
    def _process_portuguese_pages(pdf_path: str, sop_meta: dict) -> List[TextNode]:
        return PortugueseSOPProcessor().process_pages(pdf_path, sop_meta)

    # -------------------------------------------------------------------------
    # SPANISH
    # -------------------------------------------------------------------------
    @staticmethod
    def _aggressive_noise_scrubber_spanish(raw_text: str) -> str:
        return SpanishSOPProcessor()._aggressive_noise_scrubber(raw_text)

    @staticmethod
    def _smart_unwrap_paragraphs_spanish(text: str) -> str:
        return BaseSOPProcessor._smart_unwrap_paragraphs(text)

    @staticmethod
    def _process_spanish_pages(pdf_path: str, sop_meta: dict) -> List[TextNode]:
        return SpanishSOPProcessor().process_pages(pdf_path, sop_meta)

    # -------------------------------------------------------------------------
    # NODE UTILITY (Inherited directly)
    # -------------------------------------------------------------------------
    @staticmethod
    def _create_and_append_node(page_nodes: List[TextNode], chunk: dict, file_name: str, sop_meta: dict) -> None:
        BaseSOPProcessor._create_and_append_node(page_nodes, chunk, file_name, sop_meta)