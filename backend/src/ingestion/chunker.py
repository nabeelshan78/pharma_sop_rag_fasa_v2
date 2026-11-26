from typing import List, Dict, Set, Optional, Any, Union
import re
from .structure_repair import is_repair_mode, PARENT_WINDOW_THRESHOLD_WORDS, PARENT_WINDOW_OPENING_WORDS

class BaseSOPSemanticChunker:
    """
    Abstract Base Class for SOP Semantic Chunking.
    Contains the core logic for identifying structural headers, tracking 
    hierarchical progression, mathematically splitting chunks, and cleaning output.
    """

    def __init__(
        self, 
        header_pattern: re.Pattern, 
        drop_phrases: Set[str], 
        history_keywords: List[str], 
        drop_chunk_zero: bool
    ) -> None:
        """
        Initializes the base chunker with language-specific rules.

        Args:
            header_pattern (re.Pattern): The regex pattern used to identify headers.
            drop_phrases (Set[str]): Phrases that identify a chunk as low-entropy noise.
            history_keywords (List[str]): Keywords used to identify historical index sections.
            drop_chunk_zero (bool): Flag indicating whether to drop the pre-header orphan text (Chunk 0).
        """
        self.header_pattern = header_pattern
        
        # Strict gate for single-level numbers (blocks colons/commas/semicolons)
        self.strict_invalid_endings = (';', ':', ',')
        
        # Forgiving gate for multi-level numbers
        self.forgiving_invalid_endings = (';', ',')
        
        self.drop_phrases = drop_phrases
        self.history_keywords = history_keywords
        self.drop_chunk_zero = drop_chunk_zero

    def _is_lexically_a_header(self, section_id: str, trailing_dot: str, title_text: str) -> bool:
        """
        Evaluates the lexical and contextual features of the text.
        Adjusts strictness based on the structural depth of the section ID.

        Args:
            section_id (str): The numerical ID of the section (e.g., "5.1").
            trailing_dot (str): The trailing dot captured from regex, if any.
            title_text (str): The remaining text of the header title.

        Returns:
            bool: True if the text passes all lexical gates as a valid header.
        """
        # Determine if this is a single integer (e.g., "1", "2") or multi-level (e.g., "5.1")
        is_single_level = "." not in section_id

        # # Headers typically do not end with a trailing dot on a single integer
        # if is_single_level and trailing_dot == ".":
        #     return False

        # Numbered List Gatekeeper: If "1.", check word count and capitalization
        if is_single_level and trailing_dot == ".":
            word_count = len(title_text.split())
            # List items are usually long; headers are short
            if word_count > 7:
                return False

            # Capitalization & Punctuation Gate
            alpha_words = [w for w in title_text.split() if w.isalpha()]
            if len(alpha_words) > 1:
                caps_count = sum(1 for w in alpha_words if w[0].isupper())
                caps_ratio = caps_count / len(alpha_words)
                
                # If it fails the standard English "Title Case" check (<= 50% caps)
                if caps_ratio <= 0.5:
                    # It might be a Romance language header (Sentence case) OR a list item.
                    # Rule 1: Headers in sentence case do NOT end with a period. Lists usually do.
                    if title_text.endswith(('.', '!', '?')):
                        return False
                    
                    # Rule 2: Romance headers are usually short. If it's sentence case AND long, it's a list.
                    if len(alpha_words) > 6:
                        return False
            
            # # Capitalization Ratio: Headers are Title Case/CAPS, lists are sentence case.
            # alpha_words = [w for w in title_text.split() if w.isalpha()]
            # if len(alpha_words) > 1:
            #     caps_count = sum(1 for w in alpha_words if w[0].isupper())
            #     # Reject if less than half the words are capitalized (e.g., "1. Open the door")
            #     if caps_count / len(alpha_words) <= 0.5:
            #         return False
        
        # 1. Dynamic Punctuation Gate
        if is_single_level:
            # If it's just "1" or "2", and it ends with ":" or ".", it's a list. Reject it.
            if title_text.endswith(self.strict_invalid_endings):
                return False
        else:
            # If it's "5.2.1", allow colons and dots, but still block commas/semicolons.
            if title_text.endswith(self.forgiving_invalid_endings):
                return False
                
        # --- THE EXACT FIX: ADAPTIVE LENGTH GATE ---
        word_count = len(title_text.split())
        
        # If Level 1 (e.g., "5") or Level 2 (e.g., "5.2"), enforce strict 15-word limit
        if is_single_level or section_id.count('.') == 1:
            if word_count > 15:
                return False
        # If Level 3+ (e.g., "5.2.7"), relax the gate to catch inline-merged paragraphs
        else:
            if word_count > 80: 
                return False
            
        return True

    def _is_valid_header_progression(self, current_id: str, candidate_id: str) -> bool:
        """
        Mathematical gatekeeper based ONLY on forward progression.
        Allows legitimate jumps out of deep sub-sections while filtering out false positives.

        Args:
            current_id (str): The active section ID before this candidate.
            candidate_id (str): The new candidate section ID being evaluated.

        Returns:
            bool: True if the progression is mathematically sound and moves forward.
        """
        if current_id == "0":
            return True # Accept the very first header found
            
        curr_parts = [int(x) for x in current_id.split('.')]
        new_parts = [int(x) for x in candidate_id.split('.')]

        # Scenario 1: Moving deeper into a sub-section (e.g., 5.2 -> 5.2.1 OR 5.5 -> 5.5.1.1)
        if len(new_parts) > len(curr_parts):
            
            # Descendant Prefix Check: Candidate must start with the current ID
            if new_parts[:len(curr_parts)] == curr_parts:
                
                # Look at the FIRST new hierarchical level being introduced
                first_new_level = new_parts[len(curr_parts)]
                
                # If this new sub-branch starts logically at 1 (or 2 for an OCR misread), trust it
                if 1 <= first_new_level <= 2:
                    return True
                    
            return False
            
        # Scenario 2: Sibling or Upward jumps (e.g., 5.6.1 -> 5.6.2 OR 5.6.1 -> 6)
        else:
            prefix_len = len(new_parts) - 1
            if new_parts[:prefix_len] == curr_parts[:prefix_len]:
                
                # Calculate the exact mathematical jump 
                increment = new_parts[-1] - curr_parts[prefix_len]
                
                # Relaxed Math Logic: Trust forward progression (+1 or +2)
                if prefix_len == 0 and increment == 1:
                    return True
                elif prefix_len > 0 and 1 <= increment <= 2:
                    return True
                    
            return False

    def filter_production_chunks(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Purges low-entropy noise and historical metadata from the RAG pipeline.

        Args:
            chunks (List[Dict[str, Any]]): The list of constructed chunk dictionaries.

        Returns:
            List[Dict[str, Any]]: The cleaned list of chunks ready for production.
        """
        clean_chunks = []
        
        for chunk in chunks:
            title_lower = chunk["section_title"].lower()
            content_lower = chunk["content"].strip().lower()
            
            # 1. Drop Historical Indexes
            if any(keyword in title_lower for keyword in self.history_keywords):
                # print(f"      [!] Dropped Chunk: {chunk['section_title']} (Historical Noise)")
                continue
                
            # 2. Drop "Not Applicable" Sections
            if content_lower in self.drop_phrases:
                # print(f"      [!] Dropped Chunk: {chunk['section_title']} (Low Entropy / N/A)")
                continue

            # C. Assassinate Chunk 0 by Title and ID (Only enabled for specific languages)
            if self.drop_chunk_zero and chunk["section_id"] == "0" and chunk["section_title"] == "Unknown Title":
                # print(f"      [!] Dropped Chunk 0: Pre-Header Orphan Text")
                continue
                
            clean_chunks.append(chunk)
            
        return clean_chunks

    def _find_pages_for_child(self, child_text: str, parent_pages: List[Union[int, str]], page_dict: Dict[str, str], min_page: Optional[int] = None) -> List[int]:
        """
        Implements Static Anchor String Matching with a Sequential Floor.
        Matches the first 5 words and last 5 words of a child.
        Prevents backward jumping by forbidding the search from looking at pages prior to min_page.

        Args:
            child_text (str): The body content of the child chunk.
            parent_pages (List[Union[int, str]]): List of valid parent pages to search within.
            page_dict (Dict[str, str]): Dictionary mapping page numbers (str) to text content.
            min_page (Optional[int]): The lowest page number to consider in the forward search.

        Returns:
            List[int]: A list of integers representing the pages spanned by the child text.
        """
        import re
        
        # Helper: Strips whitespace and punctuation for a bulletproof exact match
        def normalize(text: str) -> str:
            return re.sub(r'[\W_]+', '', text).lower()

        words = child_text.split()
        sorted_pages = sorted([int(p) for p in parent_pages])
        
        # --- STRATEGY 1: Sequential Floor (Prevent Backward Jumping) ---
        if min_page is not None:
            sorted_pages = [p for p in sorted_pages if p >= min_page]
            
        # If the chunk is tiny, just match the whole thing
        if len(words) < 8:
            anchor_start = normalize(child_text)
            anchor_end = anchor_start
        else:
            # Create the Static Bookends (First 5 words, Last 5 words)
            anchor_start = normalize(" ".join(words[:5]))
            anchor_end = normalize(" ".join(words[-5:]))

        start_page = None
        end_page = None

        # 1. Find which page the START of the chunk lives on
        for page_num in sorted_pages:
            page_str = str(page_num)
            if page_str in page_dict and anchor_start in normalize(page_dict[page_str]):
                start_page = page_num
                break

        # 2. Find which page the END of the chunk lives on
        # We search backwards to ensure we catch the true end of the chunk
        for page_num in reversed(sorted_pages):
            page_str = str(page_num)
            if page_str in page_dict and anchor_end in normalize(page_dict[page_str]):
                end_page = page_num
                break

        # 3. Route the math based on where the anchors landed
        if start_page and end_page:
            if start_page == end_page:
                return [start_page] # It lives entirely on one page
            else:
                # It spans multiple pages (e.g., Start is on 6, End is on 7)
                return list(range(min(start_page, end_page), max(start_page, end_page) + 1))
                
        elif start_page:
            return [start_page]
            
        elif end_page:
            return [end_page]
            
        else:
            # Failsafe: If OCR is completely scrambled, fallback to original parent pages
            return sorted_pages

    def _split_large_chunks(self, chunks: List[Dict[str, Any]], page_dict: Dict[str, str], max_words: int = 300) -> List[Dict[str, Any]]:
        """
        Implements Parent-Child (Small-to-Big) chunking with ZERO OVERLAP.
        Chunks larger than max_words are preserved as 'parent' chunks, and smaller 
        distinct 'child' chunks are generated and mathematically linked to them.
        Includes Sequential Page Tracking to prevent backward jumping.

        Args:
            chunks (List[Dict[str, Any]]): A list of un-split chunks.
            page_dict (Dict[str, str]): The source dictionary of pages.
            max_words (int): The word threshold to trigger a split.

        Returns:
            List[Dict[str, Any]]: The newly populated list containing parent and distinct child chunks.
        """
        split_chunks = []
        for chunk in chunks:
            # 1. Handle Empty Parent Placeholders (Ghosts)
            if "No body content]" in chunk["content"]:
                chunk["chunk_id"] = chunk["section_id"]
                chunk["chunk_type"] = "ghost"
                chunk["parent_context"] = chunk["content"]
                split_chunks.append(chunk)
                continue

            words = chunk["content"].split()
            total_words = len(words)

            # 2. Handle Standard Chunks (No splitting needed)
            if total_words <= max_words:
                chunk["chunk_id"] = chunk["section_id"]
                chunk["chunk_type"] = "standard"
                # THE OPTIMIZATION: Leave empty to save Vector DB storage
                chunk["parent_context"] = ""
                split_chunks.append(chunk)
                continue
            
            # --- DYNAMIC EQUAL SPLITTING MATH (NO OVERLAP) ---
            n_splits = 2
            while True:
                # Calculate size and ensure we account for remainders
                base_size = (total_words // n_splits) + 1 
                if base_size <= max_words:
                    break
                n_splits += 1

            base_size = total_words // n_splits

            # --- 🚀 NEW: THE STATE TRACKER INITIALIZATION ---
            parent_pages = chunk.get("pages", [])
            sorted_parent_pages = sorted(list(parent_pages)) if parent_pages else []
            # Start the floor at the very first page of the parent chunk
            last_known_page = sorted_parent_pages[0] if sorted_parent_pages else None

            # --- REPAIR MODE ONLY (structure_repair.py) ---
            repair = is_repair_mode()
            # (a) Exact page of every word, from the page recorded for each content line
            word_pages = None
            if repair and chunk.get("line_pages"):
                content_lines = chunk["content"].split("\n")
                if len(content_lines) == len(chunk["line_pages"]):
                    word_pages = []
                    for content_line, line_page in zip(content_lines, chunk["line_pages"]):
                        word_pages.extend([line_page] * len(content_line.split()))
                    if len(word_pages) != total_words:
                        word_pages = None
            # (b) Oversized section: focused parent context per child (opening + the child itself)
            windowed = repair and total_words > PARENT_WINDOW_THRESHOLD_WORDS
            word_spans = [m.span() for m in re.finditer(r"\S+", chunk["content"])] if windowed else None

            # Execute the split for the Children
            for i in range(n_splits):
                start_idx = i * base_size
                
                # The last chunk takes whatever is left to prevent dropping words
                if i == n_splits - 1:
                    end_idx = total_words
                else:
                    end_idx = (i + 1) * base_size

                piece_words = words[start_idx:end_idx]
                child_text = " ".join(piece_words)
                
                child_chunk = chunk.copy()
                child_chunk["chunk_id"] = f"{chunk['section_id']}-child-{i+1}"
                child_chunk["chunk_type"] = "child"
                child_chunk["content"] = child_text
                child_chunk["parent_context"] = chunk["content"]

                if windowed and word_spans and len(word_spans) == total_words and end_idx > start_idx:
                    # Repair mode: the section opening (introduction / table header rows) plus this
                    # child, with the original line breaks, instead of the entire oversized section.
                    # "child_window" makes the retriever keep each such child as its own source.
                    content = chunk["content"]
                    child_end = word_spans[end_idx - 1][1]
                    if start_idx <= PARENT_WINDOW_OPENING_WORDS:
                        window_text = content[:child_end]
                    else:
                        opening_end = word_spans[PARENT_WINDOW_OPENING_WORDS - 1][1]
                        window_text = content[:opening_end] + "\n[...]\n" + content[word_spans[start_idx][0]:child_end]
                    child_chunk["parent_context"] = window_text
                    child_chunk["chunk_type"] = "child_window"

                if word_pages is not None:
                    # Repair mode: exact pages of this child's words
                    child_chunk["pages"] = sorted(set(word_pages[start_idx:end_idx])) or sorted_parent_pages
                    split_chunks.append(child_chunk)
                    continue

                # --- 🚀 NEW: THE INJECTION POINT WITH MEMORY ---
                if len(sorted_parent_pages) > 1:
                    # Pass the last_known_page as the min_page floor
                    child_pages = self._find_pages_for_child(child_text, sorted_parent_pages, page_dict, last_known_page)
                    child_chunk["pages"] = child_pages
                    
                    # Update the floor for the NEXT child in the sequence
                    if child_pages:
                        last_known_page = child_pages[-1] 
                else:
                    child_chunk["pages"] = sorted_parent_pages
                
                split_chunks.append(child_chunk)
                
            # print(f"      [✂] Parent-Child Split (Zero Overlap): {chunk['section_id']} ({total_words} words) -> 1 Parent, {n_splits} Children.")

        return split_chunks

    def _inject_context_and_clean(self, chunks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Builds the hierarchical breadcrumbs, injects them into the content, 
        and permanently deletes empty parent headers.

        Args:
            chunks (List[Dict[str, Any]]): Processed chunks pending contextual injection.

        Returns:
            List[Dict[str, Any]]: Fully finalized chunk representations.
        """
        # 1. Build the Memory Registry from ALL chunks
        header_registry = {"0": "Unknown Title"}
        for chunk in chunks:
            # The title is already clean, so we map it directly. No Regex needed.
            header_registry[chunk["section_id"]] = chunk["section_title"].strip()

        final_chunks = []
        for chunk in chunks:
            # 2. DROP EMPTY PARENTS (The Ghosting Phase)
            if "No body content]" in chunk["content"]:
                # We do NOT append this to final_chunks. It is deleted from the pipeline.
                # print(f"      [-] Ghosted Empty Parent: {chunk['section_id']} (Title preserved for children)")
                continue 

            if chunk["section_id"] == "0":
                final_chunks.append(chunk)
                continue

            # 3. Build the Breadcrumb Hierarchy
            parts = chunk["section_id"].split('.')
            breadcrumbs = []
            current_path = ""
            
            for part in parts:
                current_path = current_path + "." + part if current_path else part
                if current_path in header_registry:
                    # breadcrumbs.append(f"Section {current_path}: {header_registry[current_path]}")
                    breadcrumbs.append(header_registry[current_path])

            # Join with the standard breadcrumb arrow
            hierarchy_str = " > ".join(breadcrumbs)
            
            # 4. Inject the final payload into the content body
            injected_content = (
                f"{hierarchy_str}:\n"
                f"{chunk['content']}"
            )
            chunk["content"] = injected_content

            # --- NEW: Inject hierarchy into the parent context too! ---
            if chunk.get("parent_context"):
                chunk["parent_context"] = (
                    f"{hierarchy_str}:\n"
                    f"{chunk['parent_context']}"
                )
            final_chunks.append(chunk)
        return final_chunks

    def chunk_document(self, page_dict: Dict[str, str]) -> List[Dict[str, Any]]:
        """
        Iterates through the document pages, identifies semantic boundaries,
        and aggregates text into structural chunks.

        Args:
            page_dict (Dict[str, str]): Dictionary mapping page number strings to page text.

        Returns:
            List[Dict[str, Any]]: The final output list of all parsed and optimized chunks.
        """
        chunks = []
        
        current_chunk = {
            "section_id": "0", 
            "section_title": "Unknown Title", 
            "level": 0, 
            "content": [],
            "pages": set()
        }
        
        # Tracking variables
        active_section_id = "0"
        
        sorted_pages = sorted(page_dict.keys(), key=lambda x: int(x))

        for page_num_str in sorted_pages:
            page_text = page_dict[page_num_str]
            lines = page_text.split('\n')

            for line in lines:
                # Optimized native string stripping
                line = line.strip()
                if not line:
                    continue

                # Check if the line matches the visual format of a Header
                match = self.header_pattern.match(line)
                if match:
                    candidate_id = match.group(1)
                    trailing_dot = match.group(2)
                    raw_title = match.group(3).strip()

                    # --- THE INLINE CONTENT SPLITTER ---
                    # Detects if a list item (e.g., "a)", "1)", "1.") or body text got glued to the title.
                    # Looks for a space, followed by a list marker, followed by a space.
                    split_match = re.search(r'\s+([a-z]\)|[0-9]+[\)\.])\s', raw_title)
                    
                    if split_match:
                        split_idx = split_match.start()
                        # Extract the true short title
                        title = raw_title[:split_idx].strip() 
                        # Extract the glued body text
                        inline_content = raw_title[split_idx:].strip() 
                    else:
                        title = raw_title
                        inline_content = ""

                    # Dual-Factor Authentication for Headers
                    # 1. Lexical Check
                    if self._is_lexically_a_header(candidate_id, trailing_dot, title):
                        
                        # 2. Mathematical Check
                        if self._is_valid_header_progression(active_section_id, candidate_id):
                            
                            # Save previous chunk if there is text OR if it's a valid empty parent header
                            if current_chunk["content"] or current_chunk["section_id"] != "0":
                                
                                if current_chunk["content"]:
                                    current_chunk["content"] = "\n".join(current_chunk["content"])
                                else:
                                    # Give empty parents a placeholder so they aren't totally blank in a vector database
                                    current_chunk["content"] = f"[{current_chunk['section_title']} - No body content]"
                                    
                                current_chunk["pages"] = sorted(list(current_chunk["pages"])) if current_chunk["pages"] else []
                                chunks.append(current_chunk)

                            # Update tracking and initialize the new chunk
                            active_section_id = candidate_id
                            level = len(candidate_id.split('.'))
                            
                            current_chunk = {
                                "section_id": candidate_id,
                                "section_title": title,
                                "level": level,
                                "content": [inline_content] if inline_content else [],
                                "pages": {int(page_num_str)}
                            }
                            if is_repair_mode():
                                # Repair mode: remember the page of every content line (exact child page numbers)
                                current_chunk["line_pages"] = [int(page_num_str)] if inline_content else []
                            continue # Move to next line

                # 3. Body Content (Appends standard text AND rejected false-positive headers)
                current_chunk["content"].append(line)
                current_chunk["pages"].add(int(page_num_str))
                if is_repair_mode():
                    current_chunk.setdefault("line_pages", []).append(int(page_num_str))
        
        # Append the final chunk after the loop finishes
        if current_chunk["content"] or current_chunk["section_id"] != "0":
            if current_chunk["content"]:
                current_chunk["content"] = "\n".join(current_chunk["content"])
            else:
                # Catch an empty final header
                current_chunk["content"] = f"[{current_chunk['section_title']} - No body content]"
            
            current_chunk["pages"] = sorted(list(current_chunk["pages"])) if current_chunk["pages"] else []
            chunks.append(current_chunk)

        # --- THE FINAL POST-PROCESSING PIPELINE ---
        
        # 1. Strip the Garbage (N/A, Historical)
        chunks = self.filter_production_chunks(chunks)

        # 2. Split massive chunks (e.g., > 300 words) into overlapping pieces
        chunks = self._split_large_chunks(chunks, page_dict, max_words=300)

        # 3. Inject hierarchy into the text and ghost the empty parents
        chunks = self._inject_context_and_clean(chunks)

        return chunks


# ==========================================
# Language-Specific Subclasses
# ==========================================

class SOPSemanticChunkerEnglish(BaseSOPSemanticChunker):
    def __init__(self) -> None:
        super().__init__(
            header_pattern=re.compile(r"^(\d+(?:\.\d+)*)(\.?)[\s\t]+([A-Z].*)$"),
            drop_phrases={"not applicable", "not applicable.", "none", "n/a"},
            history_keywords=["historical index", "revision history"],
            drop_chunk_zero=True
        )


class SOPSemanticChunkerGerman(BaseSOPSemanticChunker):
    def __init__(self) -> None:
        super().__init__(
            header_pattern=re.compile(r"^(\d+(?:\.\d+)*)(\.?)[\s\t]+([A-ZÄÖÜ].*)$"),
            drop_phrases={
                "not applicable", "not applicable.", "none", "n/a",
                "nicht anwendbar", "nicht anwendbar.", "entfällt", "keine"
            },
            history_keywords=[
                "historical index", "revision history", 
                "änderungshistorie", "dokumentenhistorie", 
                "revisionsverlauf", "historischer index",
                "historienindex", "änderungsverlauf"
            ],
            drop_chunk_zero=True
        )


class SOPSemanticChunkerItalian(BaseSOPSemanticChunker):
    def __init__(self) -> None:
        super().__init__(
            header_pattern=re.compile(r"^(\d+(?:\.\d+)*)(\.?)[\s\t]+([A-ZÀÈÉÌÒÙ].*)$"),
            drop_phrases={
                "not applicable", "not applicable.", "none", "n/a",
                "non applicabile", "non applicabile.", "nessuno", "nessuna"
            },
            history_keywords=["indice storico"],
            drop_chunk_zero=True
        )


class SOPSemanticChunkerPortuguese(BaseSOPSemanticChunker):
    def __init__(self) -> None:
        super().__init__(
            header_pattern=re.compile(r"^(\d+(?:\.\d+)*)(\.?)[\s\t]+([A-ZÁÂÃÀÇÉÊÍÓÔÕÚ].*)$"),
            drop_phrases={
                "not applicable", "not applicable.", "none", "n/a",
                "não aplicável", "não aplicável.", "nao aplicavel", 
                "nenhum", "nenhuma", "não se aplica", "entfällt"
            },
            history_keywords=["histórico"],
            drop_chunk_zero=True
        )


class SOPSemanticChunkerSpanish(BaseSOPSemanticChunker):
    def __init__(self) -> None:
        super().__init__(
            header_pattern=re.compile(r"^(\d+(?:\.\d+)*)(\.?)[\s\t]+([A-ZÁÉÍÓÚÜÑ].*)$"),
            drop_phrases={
                "not applicable", "not applicable.", "none", "n/a",
                "no aplicable", "no aplicable.", "ninguno", "ninguna", "no procede"
            },
            history_keywords=["historial de cambios"],
            drop_chunk_zero=True
        )