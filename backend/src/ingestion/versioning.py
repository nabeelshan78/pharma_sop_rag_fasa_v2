import re
from pathlib import Path
from typing import Dict, Any, List, Optional
import logging

logger = logging.getLogger(__name__)


class VersionManager:
    """
    Metadata Extractor & Version Controller.
    """

    TIMESTAMP_SUFFIX_PATTERN = re.compile(r"[A-Za-z]{3}\d{10,}$")
    EXPLICIT_VERSION_PATTERN = re.compile(r"[\-_ ](v|ver|rev|version)[\.\-_]?(\d+(\.\d+)*)", re.IGNORECASE)
    IMPLICIT_ID_PATTERN = re.compile(r"[\-_](\d{2,3})$")
    DUPLICATE_PATTERN = re.compile(r"\s*\(\d+\)(\s*\d+)?")

    # ------------------------------------------------------------------
    # PRIMARY: Title-page extractor (labels always English in all langs)
    # ------------------------------------------------------------------
    @staticmethod
    def extract_sop_metadata(text: str) -> dict:
        """
        Parses title-page text (always English labels for all 5 languages).
        Returns dict with document_number, document_title, version_number.
        """
        from .metadata_extractor import extract_from_title_page
        return extract_from_title_page(text)

    # ------------------------------------------------------------------
    # SECONDARY: Language-aware page-header extractor
    # ------------------------------------------------------------------
    @staticmethod
    def extract_sop_metadata_from_header(text: str, language: str = "en") -> dict:
        """
        Extracts metadata from running page headers using per-language regex patterns.
        Falls back to English patterns when language is unknown.
        """
        from .metadata_extractor import extract_from_header
        return extract_from_header(text, language)

    # ------------------------------------------------------------------
    # NORMALISATION HELPERS (unchanged)
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_version(version_str: Any) -> float:
        if version_str is None:
            return 0.0
        try:
            clean = re.sub(r"[^\d\.]", "", str(version_str))
            return float(clean)
        except (ValueError, TypeError):
            logger.warning(f"Could not normalize version '{version_str}'. Defaulting to 0.0")
            return 0.0

    @staticmethod
    def _clean_stem(filename: str) -> str:
        clean_name = re.sub(VersionManager.TIMESTAMP_SUFFIX_PATTERN, "", filename)
        stem = Path(clean_name).stem
        stem = re.sub(VersionManager.DUPLICATE_PATTERN, "", stem)
        return stem.strip()

    @classmethod
    def extract_metadata(cls, file_path: str) -> Dict[str, Any]:
        """
        Filename-based metadata extraction — last resort fallback.
        """
        path_obj = Path(file_path)
        original_filename = path_obj.name

        clean_stem = cls._clean_stem(original_filename)
        title = clean_stem
        version_str = "1.0"
        match_explicit = cls.EXPLICIT_VERSION_PATTERN.search(clean_stem)

        if match_explicit:
            version_str = match_explicit.group(2)
            title = clean_stem[:match_explicit.start()]
        else:
            match_implicit = cls.IMPLICIT_ID_PATTERN.search(clean_stem)
            if match_implicit:
                version_str = match_implicit.group(1)
                title = clean_stem[:match_implicit.start()]

        final_title = title.strip()
        version_float = cls._normalize_version(version_str)

        return {
            "sop_title": final_title,
            "version_original": version_str,
            "version_float": version_float,
            "file_name": original_filename,
            "file_path": str(file_path)
        }


# ---------------------------------------------------------------------------
# __main__ test harness (unchanged from original)
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    import os
    import fitz

    base_dir = os.path.dirname(os.path.abspath(__file__))
    sops_dir = os.path.abspath(os.path.join(base_dir, "../../data/raw_sops"))

    print(f"🔍 Scanning directory: {sops_dir}\n")

    if not os.path.exists(sops_dir):
        print("❌ Directory not found! Check your path.")
    else:
        for filename in os.listdir(sops_dir):
            if filename.lower().endswith(".pdf"):
                pdf_path = os.path.join(sops_dir, filename)
                try:
                    doc = fitz.open(pdf_path)
                    if len(doc) > 0:
                        first_page_text = doc[0].get_text("text")
                        extracted_data = VersionManager.extract_sop_metadata(first_page_text)
                        print(f"📄 File: {filename}")
                        print(f"   ├─ Number:   {extracted_data['document_number']}")
                        print(f"   ├─ Title:    {extracted_data['document_title']}")
                        print(f"   └─ Revision: {extracted_data['version_number']}")
                        print("=" * 100)
                    doc.close()
                except Exception as e:
                    print(f"⚠️ Error reading {filename}: {e}")



# import re
# from pathlib import Path
# from typing import Dict, Any, List, Optional
# import logging

# logger = logging.getLogger(__name__)

# class VersionManager:
#     """
#     Metadata Extractor & Version Controller.
#     """

#     TIMESTAMP_SUFFIX_PATTERN = re.compile(r"[A-Za-z]{3}\d{10,}$")
#     EXPLICIT_VERSION_PATTERN = re.compile(r"[\-_ ](v|ver|rev|version)[\.\-_]?(\d+(\.\d+)*)", re.IGNORECASE)
#     IMPLICIT_ID_PATTERN = re.compile(r"[\-_](\d{2,3})$")
#     DUPLICATE_PATTERN = re.compile(r"\s*\(\d+\)(\s*\d+)?")

#     @staticmethod
#     def extract_sop_metadata_from_header(text: str) -> dict:
#         """
#         Extracts metadata specifically from compressed SOP headers.
#         Example target: 'Number: SUP-011503 Revision 01 Status: Release \n GRUNENTHAL Title: C&Q...'
#         """
#         metadata = {
#             "document_number": None, 
#             "document_title": None,
#             "version_number": None
#         }
        
#         if not text:
#             return metadata

#         # Restrict search to the first 1000 characters to optimize regex performance
#         header_text = text[:1000]

#         # 1. Extract Document Number
#         # Looks for "Number:" followed by alphanumeric characters and hyphens
#         num_match = re.search(r"Number:\s*([A-Z0-9\-]+)", header_text, re.IGNORECASE)
#         if num_match:
#             metadata["document_number"] = num_match.group(1).strip()

#         # 2. Extract Version/Revision Number
#         # Looks for "Revision" followed by optional colon/spaces, then digits
#         rev_match = re.search(r"Revision[:\s]+(\d+)", header_text, re.IGNORECASE)
#         if rev_match:
#             metadata["version_number"] = rev_match.group(1).strip()

#         # 3. Extract Document Title
#         # Looks for "Title:" and captures everything after it until the end of the line.
#         # This completely ignores OCR artifacts or company names like "GRUNENTHAL" preceding "Title:"
#         title_match = re.search(r"Title:\s*([^\n]+)", header_text, re.IGNORECASE)
#         if title_match:
#             metadata["document_title"] = title_match.group(1).strip()

#         return metadata

#     @staticmethod
#     def extract_sop_metadata(text: str) -> dict:
#         """
#         Parses the first page text to extract specific SOP metadata using 
#         pattern anchors (PROC-ID, Status) because labels are often disconnected.
#         """

#         # 1. Initialize with None (Safe) instead of "Unknown" (Dangerous)
#         metadata = {
#             "document_number": None, 
#             "document_title": None,
#             "version_number": None
#         }
        
#         if not text:
#             return metadata

#         # Local import to prevent circular dependence
#         from src.auth.database import get_config
#         prefix_str = get_config("document_prefixes") or "PROC-"
        
#         # Build dynamic regex: e.g. "((?:PROC-|SUP-|DOC-)\d+)"
#         prefixes = [p.strip() for p in prefix_str.split(",") if p.strip()]
#         escaped_prefixes = [re.escape(p) for p in prefixes]
#         pattern = r"((?:" + "|".join(escaped_prefixes) + r")\d+)"

#         # 1. Extract Document Number (Anchor: starts with one of the prefixes)
#         proc_match = re.search(pattern, text, re.IGNORECASE)
#         if proc_match:
#             metadata["document_number"] = proc_match.group(1).strip()
            
#             # 2. Extract Title (Strategy: Text immediately AFTER the Document number)
#             start_index = proc_match.end()
#             remaining_text = text[start_index:]
#             lines = [line.strip() for line in remaining_text.splitlines() if line.strip()]
#             if lines:
#                 metadata["document_title"] = lines[0]

#         # 3. Extract Revision (Anchor: Look for 'Release' or 'Draft')
#         # The revision (e.g., '01', '03') always appears right BEFORE the Status words.
#         # We look for 1-2 digits, followed by optional whitespace/newlines, followed by Release or Draft
#         rev_match = re.search(r"(\d{1,2})\s+(?:Release|Draft)", text, re.MULTILINE)
#         if rev_match:
#             metadata["version_number"] = rev_match.group(1).strip()

#         return metadata

#     @staticmethod
#     def _normalize_version(version_str: Any) -> float:
#         """
#         Converts string/int to float safely. Handles None.
#         """
#         if version_str is None: 
#             return 0.0
            
#         try:
#             # Remove non-numeric characters except dots
#             clean = re.sub(r"[^\d\.]", "", str(version_str))
#             return float(clean)
#         except (ValueError, TypeError):
#             logger.warning(f"Could not normalize version '{version_str}'. Defaulting to 0.0")
#             return 0.0

#     @staticmethod
#     def _clean_stem(filename: str) -> str:
#         clean_name = re.sub(VersionManager.TIMESTAMP_SUFFIX_PATTERN, "", filename)
#         stem = Path(clean_name).stem
#         stem = re.sub(VersionManager.DUPLICATE_PATTERN, "", stem)
#         return stem.strip()

#     @classmethod
#     def extract_metadata(cls, file_path: str) -> Dict[str, Any]:
#         """
#         Main entry point.
#         """
#         path_obj = Path(file_path)
#         original_filename = path_obj.name
        
#         clean_stem = cls._clean_stem(original_filename)
#         title = clean_stem
#         version_str = "1.0" # Default fallback
#         match_explicit = cls.EXPLICIT_VERSION_PATTERN.search(clean_stem)
        
#         if match_explicit:
#             version_str = match_explicit.group(2)
#             title = clean_stem[:match_explicit.start()]
#         else:
#             match_implicit = cls.IMPLICIT_ID_PATTERN.search(clean_stem)
#             if match_implicit:
#                 version_str = match_implicit.group(1)
#                 title = clean_stem[:match_implicit.start()]

#         final_title = title.strip()
#         version_float = cls._normalize_version(version_str)

#         return {
#             "sop_title": final_title,
#             "version_original": version_str,
#             "version_float": version_float,
#             "file_name": original_filename,
#             "file_path": str(file_path)
#         }
    












# if __name__ == "__main__":
#     import os
#     import fitz

#     # Define path to your data directory (2 levels up)
#     base_dir = os.path.dirname(os.path.abspath(__file__))
#     sops_dir = os.path.abspath(os.path.join(base_dir, "../../data/raw_sops"))

#     print(f"🔍 Scanning directory: {sops_dir}\n")

#     if not os.path.exists(sops_dir):
#         print("❌ Directory not found! Check your path.")
#     else:
#         # Loop through all files in the folder
#         for filename in os.listdir(sops_dir):
#             if filename.lower().endswith(".pdf"):
#                 pdf_path = os.path.join(sops_dir, filename)
                
#                 try:
#                     # Open PDF and get text from FIRST page only
#                     doc = fitz.open(pdf_path)
#                     if len(doc) > 0:
#                         first_page_text = doc[0].get_text("text")
#                         # print(f"First page text extracted: {first_page_text}")
                        
#                         # TEST THE FUNCTION
#                         extracted_data = VersionManager.extract_sop_metadata(first_page_text)
                        
#                         print(f"📄 File: {filename}")
#                         print(f"   ├─ Number:   {extracted_data['document_number']}")
#                         print(f"   ├─ Title:    {extracted_data['document_title']}")
#                         print(f"   └─ Revision: {extracted_data['revision_number']}")
#                         print("=" * 100)
                    
#                     doc.close()
#                 except Exception as e:
#                     print(f"⚠️ Error reading {filename}: {e}")