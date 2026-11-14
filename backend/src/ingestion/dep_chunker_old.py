from typing import List, Dict, Set, Optional, Any, Union
import re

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
            
            # Capitalization Ratio: Headers are Title Case/CAPS, lists are sentence case.
            alpha_words = [w for w in title_text.split() if w.isalpha()]
            if len(alpha_words) > 1:
                caps_count = sum(1 for w in alpha_words if w[0].isupper())
                # Reject if less than half the words are capitalized (e.g., "1. Open the door")
                if caps_count / len(alpha_words) <= 0.5:
                    return False
        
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

    def _is_strict_ghost_header(self, line: str) -> bool:
        """
        Extremely aggressive gatekeeper to find hidden unnumbered headers 
        buried inside massive blocks of text.
        """
        clean_line = line.strip()
        words = clean_line.split()
        word_count = len(words)

        # 1. Length Gate: Must be a concise phrase.
        if word_count > 12 or word_count == 0:
            return False

        # 2. Terminal Punctuation Gate: Real headers don't end like sentences.
        # ---> ADDED ')', ']', '}' to instantly kill wrapped inline references.
        if clean_line.endswith(('.', '?', '!', ';', ',', ':', ')', ']', '}')):
            return False
            
        # 3. Leading Punctuation Gate: Headers don't start with wrappers.
        # ---> ADDED to kill the first half of a wrapped reference.
        if clean_line.startswith(('(', '[', '{')):
            return False

        # 4. List Item Gate: Reject bullets and fake numbering.
        if re.match(r'^([a-zA-Z][\)\.]\s|[IVXLCDM]+\.\s|[-•])', clean_line):
            return False

        # 5. Density Gate: Must be heavily Title Cased.
        alpha_words = [w for w in words if w.isalpha()]
        if not alpha_words:
            return False
            
        caps_count = sum(1 for w in alpha_words if w[0].isupper())
        if (caps_count / len(alpha_words)) < 0.40:  # At least 40% capitalized
            return False

        return True


    def _build_rescued_chunk(self, original_chunk: Dict[str, Any], new_id: str, new_title: str, content: str, parent_pages: List[int], page_dict: Dict[str, str], min_page: int, chunk_type: str, keep_parent_context: bool = True) -> Dict[str, Any]:
        """Utility to safely construct a new chunk and map it mathematically to its pages."""
        rescued = original_chunk.copy()
        rescued["chunk_id"] = new_id
        rescued["section_id"] = new_id
        rescued["section_title"] = new_title
        rescued["content"] = content.strip()
        rescued["chunk_type"] = chunk_type
        
        rescued["parent_context"] = original_chunk.get("content", "") if keep_parent_context else ""
        
        # Track pages seamlessly
        if len(parent_pages) > 1:
            child_pages = self._find_pages_for_child(content, parent_pages, page_dict, min_page)
            rescued["pages"] = child_pages
        else:
            rescued["pages"] = parent_pages
            
        return rescued

    # def _structural_binning(self, chunk: Dict[str, Any], page_dict: Dict[str, str], max_words: int) -> List[Dict[str, Any]]:
    #     """Phase 2 & 3 & 4: Splits by Paragraphs, then Lists, then Math (as a last resort)."""
    #     text = chunk["content"]
    #     parent_pages = sorted(list(chunk.get("pages", [])))
    #     last_known_page = parent_pages[0] if parent_pages else None
        
    #     # Phase 2: Split by double newlines (Paragraph Breaks)
    #     paragraphs = re.split(r'\n\s*\n', text)
        
    #     # # Phase 3: Sub-split massive paragraphs by single newlines (List Items)
    #     # fine_blocks = []
    #     # for p in paragraphs:
    #     #     if len(p.split()) > max_words:
    #     #         fine_blocks.extend(p.split('\n'))
    #     #     else:
    #     #         fine_blocks.append(p)

    #     # Phase 3: Sub-split massive paragraphs by single newlines (List Items)
    #     fine_blocks = []
    #     for p in paragraphs:
    #         if len(p.split()) > max_words:
    #             # Oversized paragraph -> Tag sub-items as 'list'
    #             for item in p.split('\n'):
    #                 fine_blocks.append((item, "list"))
    #         else:
    #             # Normal paragraph -> Tag as 'paragraph'
    #             fine_blocks.append((p, "paragraph"))
                
    #     bins = []
    #     current_bin = []
    #     current_word_count = 0
    #     binned_chunks = []
    #     child_counter = 1
        
    #     def flush_bin():
    #         nonlocal current_bin, current_word_count, child_counter, last_known_page
    #         if current_bin:
    #             bin_content = "\n".join(current_bin)
    #             new_id = f"{chunk['section_id']}-child-{child_counter}"
                
    #             new_chunk = self._build_rescued_chunk(
    #                 chunk, new_id, chunk["section_title"], bin_content, 
    #                 parent_pages, page_dict, last_known_page, "child"
    #             )
                
    #             if new_chunk["pages"]:
    #                 last_known_page = new_chunk["pages"][-1]
                    
    #             binned_chunks.append(new_chunk)
    #             child_counter += 1
    #             current_bin = []
    #             current_word_count = 0

    #     for block in fine_blocks:
    #         block_words = len(block.split())
            
    #         # Phase 4: The Mathematical Guillotine (Only hits unbreakable blocks)
    #         if block_words > max_words:
    #             flush_bin() # Empty the current bucket first
                
    #             # Math split logic inline
    #             n_splits = (block_words // max_words) + 1
    #             base_size = block_words // n_splits
    #             block_words_list = block.split()
                
    #             for i in range(n_splits):
    #                 start_idx = i * base_size
    #                 end_idx = len(block_words_list) if i == n_splits - 1 else (i + 1) * base_size
    #                 math_piece = " ".join(block_words_list[start_idx:end_idx])
                    
    #                 new_id = f"{chunk['section_id']}-child-{child_counter}"
    #                 math_chunk = self._build_rescued_chunk(
    #                     chunk, new_id, chunk["section_title"], math_piece, 
    #                     parent_pages, page_dict, last_known_page, "child"
    #                 )
                    
    #                 if math_chunk["pages"]:
    #                     last_known_page = math_chunk["pages"][-1]
                        
    #                 binned_chunks.append(math_chunk)
    #                 child_counter += 1
    #             continue
                
    #         # Standard Binning: Pack paragraphs until full
    #         if current_word_count + block_words > max_words and current_bin:
    #             flush_bin()
                
    #         current_bin.append(block)
    #         current_word_count += block_words
            
    #     flush_bin() # Catch remainder
    #     return binned_chunks

    def _structural_binning(self, chunk: Dict[str, Any], page_dict: Dict[str, str], max_words: int) -> List[Dict[str, Any]]:
        """
        Phase 2, 2.5, 3 & 4: Intelligent Balanced Binning.
        - Lists are balanced (e.g., 420 words -> 210/210).
        - Tables are greedy (rows packed up to max_words) with header preservation.
        - Glued text is attached as prefix/suffix.
        """
        text = chunk["content"]
        parent_pages = sorted(list(chunk.get("pages", [])))
        last_known_page = parent_pages[0] if parent_pages else None
        
        paragraphs = re.split(r'\n\s*\n', text.strip())
        fine_blocks = [] # List of (content, type, header, prefix, suffix)
        
        for p in paragraphs:
            lines = p.strip().split('\n')
            temp_para_lines = []
            i = 0
            while i < len(lines):
                # Phase 2.5: Glued Markdown Table Detection
                if i + 1 < len(lines) and '|' in lines[i] and '-' in lines[i+1] and '|' in lines[i+1]:
                    # 1. Capture text BEFORE the table
                    pre_table_text = "\n".join(temp_para_lines) if temp_para_lines else None
                    temp_para_lines = []
                    
                    # 2. Extract Table Header and Rows
                    table_header = lines[i] + "\n" + lines[i+1]
                    i += 2
                    table_rows = []
                    while i < len(lines) and '|' in lines[i]:
                        table_rows.append(lines[i])
                        i += 1
                    
                    # 3. Peek ahead for text AFTER the table (Suffix)
                    post_table_text = None
                    if i < len(lines):
                        rem = []
                        while i < len(lines):
                            if i + 1 < len(lines) and '|' in lines[i] and '-' in lines[i+1] and '|' in lines[i+1]:
                                break
                            rem.append(lines[i])
                            i += 1
                        post_table_text = "\n".join(rem) if rem else None

                    # 4. Add Rows to fine_blocks
                    for idx, row in enumerate(table_rows):
                        # p_text and s_text are only added to the absolute first and last row of the table
                        p_to_add = pre_table_text if idx == 0 else None
                        s_to_add = post_table_text if idx == len(table_rows) - 1 else None
                        fine_blocks.append((row, "table", table_header, p_to_add, s_to_add))
                else:
                    temp_para_lines.append(lines[i])
                    i += 1
            
            # Flush any remaining paragraph lines (non-table)
            if temp_para_lines:
                self._add_balanced_list_to_fine_blocks(temp_para_lines, fine_blocks, max_words)
                
        current_bin, current_word_count = [], 0
        current_bin_type, current_table_header = None, None
        current_prefix, current_suffix = None, None
        binned_chunks = []
        child_counter, part_counter = 1, 1
        
        def flush_bin(is_last_for_table=False):
            nonlocal current_bin, current_word_count, child_counter, part_counter, last_known_page, current_bin_type, current_table_header, current_prefix, current_suffix
            if not current_bin: return
            
            bin_content = "\n".join(current_bin)
            if current_bin_type == "table":
                bin_content = current_table_header + "\n" + bin_content
                if current_prefix: bin_content = current_prefix + "\n" + bin_content
                if is_last_for_table and current_suffix: bin_content = bin_content + "\n" + current_suffix

            # Ontology Routing
            if current_bin_type in ["paragraph", "table"]:
                new_id = f"{chunk['section_id']}-part-{part_counter}"
                chunk_type, keep_ctx = "standard", False
                part_counter += 1
            else: # list/list_fixed
                new_id = f"{chunk['section_id']}-child-{child_counter}"
                chunk_type, keep_ctx = "child", True
                child_counter += 1
                
            new_chunk = self._build_rescued_chunk(chunk, new_id, chunk["section_title"], bin_content, parent_pages, page_dict, last_known_page, chunk_type, keep_ctx)
            if new_chunk["pages"]: last_known_page = new_chunk["pages"][-1]
            binned_chunks.append(new_chunk)
            
            # Reset bin state
            current_bin, current_word_count = [], 0
            current_bin_type, current_table_header, current_prefix = None, None, None
            # suffix is cleared only on is_last_for_table or type change

        for idx, (block, b_type, t_header, p_text, s_text) in enumerate(fine_blocks):
            # Special Handling for pre-balanced lists
            if b_type == "list_fixed":
                flush_bin(is_last_for_table=True)
                current_bin_type = "list"
                current_bin.append(block)
                flush_bin(is_last_for_table=True)
                continue

            block_words = len(block.split())
            # Calculate extra weight for tables
            extra_words = 0
            if b_type == "table":
                if not current_bin:
                    extra_words += len(t_header.split())
                    if p_text: extra_words += len(p_text.split())
                is_last_row = (idx == len(fine_blocks)-1 or fine_blocks[idx+1][2] != t_header)
                if is_last_row and s_text: extra_words += len(s_text.split())

            # Phase 4: Math Split (Last Resort)
            if (block_words + extra_words) > max_words:
                flush_bin(is_last_for_table=True)
                words_list = block.split()
                n_splits = (len(words_list) // max_words) + 1
                base_size = len(words_list) // n_splits
                for i in range(n_splits):
                    start, end = i * base_size, (len(words_list) if i == n_splits - 1 else (i + 1) * base_size)
                    math_piece = " ".join(words_list[start:end])
                    if b_type == "table":
                        math_piece = t_header + "\n" + math_piece
                        if i == 0 and p_text: math_piece = p_text + "\n" + math_piece
                        if i == n_splits-1 and s_text: math_piece = math_piece + "\n" + s_text
                    
                    new_id = f"{chunk['section_id']}-child-{child_counter}"
                    m_chunk = self._build_rescued_chunk(chunk, new_id, chunk["section_title"], math_piece, parent_pages, page_dict, last_known_page, "child", True)
                    if m_chunk["pages"]: last_known_page = m_chunk["pages"][-1]
                    binned_chunks.append(m_chunk)
                    child_counter += 1
                continue

            # Type Change or Table Change Trigger
            if current_bin and (current_bin_type != b_type or (b_type == "table" and current_table_header != t_header)):
                flush_bin(is_last_for_table=True)
            
            # Start New Bin state
            if not current_bin:
                current_bin_type, current_table_header, current_prefix = b_type, t_header, p_text
            
            # Overflow Check
            if (current_word_count + block_words + extra_words) > max_words and current_bin:
                flush_bin(is_last_for_table=False)
                current_bin_type, current_table_header = b_type, t_header

            current_bin.append(block)
            current_word_count += block_words
            if s_text: current_suffix = s_text
            
        flush_bin(is_last_for_table=True) 
        return binned_chunks

    def _add_balanced_list_to_fine_blocks(self, lines: List[str], fine_blocks: List[tuple], max_words: int):
        """Helper to pre-balance lists so they are divided into equal parts."""
        full_text = "\n".join(lines)
        total_w = len(full_text.split())
        
        if total_w <= max_words:
            fine_blocks.append((full_text, "paragraph", None, None, None))
            return

        n_chunks = (total_w // max_words) + 1
        target_avg = total_w // n_chunks
        
        current_group, current_count = [], 0
        for line in lines:
            line_w = len(line.split())
            # +20 buffer to avoid tiny hanging lines
            if current_count + line_w > (target_avg + 20) and current_group:
                fine_blocks.append(("\n".join(current_group), "list_fixed", None, None, None))
                current_group, current_count = [], 0
            current_group.append(line)
            current_count += line_w
            
        if current_group:
            fine_blocks.append(("\n".join(current_group), "list_fixed", None, None, None))

    def _add_balanced_list_to_fine_blocks(self, lines: List[str], fine_blocks: List[tuple], max_words: int):
        """Helper to pre-balance lists so 420 words becomes 210/210."""
        full_text = "\n".join(lines)
        total_w = len(full_text.split())
        
        if total_w <= max_words:
            fine_blocks.append((full_text, "paragraph", None, None, None))
            return

        # Calculate balanced split
        n_chunks = (total_w // max_words) + 1
        target_avg = total_w // n_chunks
        
        current_group, current_count = [], 0
        for line in lines:
            line_w = len(line.split())
            if current_count + line_w > (target_avg + 20) and current_group: # +20 buffer for sentence completion
                fine_blocks.append(("\n".join(current_group), "list_fixed", None, None, None))
                current_group, current_count = [], 0
            current_group.append(line)
            current_count += line_w
            
        if current_group:
            fine_blocks.append(("\n".join(current_group), "list_fixed", None, None, None))

    def _semantic_rescue_split(self, chunks: List[Dict[str, Any]], page_dict: Dict[str, str], max_words: int = 300) -> List[Dict[str, Any]]:
        """The Master Router for the Fallback Cascade architecture."""
        refined_chunks = []
        
        for chunk in chunks:
            # 1. Skip Ghost placeholders immediately
            if "No body content]" in chunk["content"]:
                chunk["chunk_id"] = chunk["section_id"]
                chunk["chunk_type"] = "ghost"
                chunk["parent_context"] = chunk["content"]
                refined_chunks.append(chunk)
                continue
                
            total_words = len(chunk["content"].split())
            
            # 2. Fast Sieve: Pass optimally sized chunks
            if total_words <= max_words:
                chunk["chunk_id"] = chunk["section_id"]
                chunk["chunk_type"] = "standard"
                # THE OPTIMIZATION: Leave empty to save Vector DB storage
                chunk["parent_context"] = ""
                refined_chunks.append(chunk)
                continue
                
            # --- PHASE 1: GHOST HEADER SLICING ---
            lines = chunk["content"].split('\n')
            ghost_blocks = []
            current_block_lines = []
            
            current_title = chunk["section_title"]
            current_id = chunk["section_id"]
            ghost_counter = 0
            
            parent_pages = sorted(list(chunk.get("pages", [])))
            last_known_page = parent_pages[0] if parent_pages else None

            for line in lines:
                clean_line = line.strip()
                if self._is_strict_ghost_header(clean_line):
                    # Flush previous text into a block
                    if current_block_lines:
                        block_content = "\n".join(current_block_lines)
                        new_block = self._build_rescued_chunk(
                            chunk, current_id, current_title, block_content, 
                            parent_pages, page_dict, last_known_page, "standard",
                            keep_parent_context=False
                        )
                        if new_block["pages"]:
                            last_known_page = new_block["pages"][-1]
                        ghost_blocks.append(new_block)
                    
                    # Update state for the newly discovered Ghost Header
                    ghost_counter += 1
                    current_title = clean_line
                    current_id = f"{chunk['section_id']}.u{ghost_counter}"
                    current_block_lines = [] 
                else:
                    current_block_lines.append(line)

            # Flush the tail end
            if current_block_lines:
                new_block = self._build_rescued_chunk(
                    chunk, current_id, current_title, "\n".join(current_block_lines), 
                    parent_pages, page_dict, last_known_page, "standard",
                    keep_parent_context=False
                )
                ghost_blocks.append(new_block)
                
            # --- PHASE 2, 3, & 4: STRUCTURAL ROUTING ---
            for block in ghost_blocks:
                if len(block["content"].split()) <= max_words:
                    refined_chunks.append(block)
                else:
                    # Pass the stubborn blocks to paragraph/math splitting
                    binned_children = self._structural_binning(block, page_dict, max_words)
                    refined_chunks.extend(binned_children)
                    
        return refined_chunks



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
                            continue # Move to next line

                # 3. Body Content (Appends standard text AND rejected false-positive headers)
                current_chunk["content"].append(line)
                current_chunk["pages"].add(int(page_num_str))
        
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

        # # 2. THE RESCUE CASCADE (New Post-Processor)
        # # This function identifies oversized chunks and attempts Ghost Header, 
        # # Paragraph, and List splits. It ONLY calls _split_large_chunks internally 
        # # as a final, absolute last resort.
        # chunks = self._semantic_rescue_split(chunks, page_dict, max_words=300)
        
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