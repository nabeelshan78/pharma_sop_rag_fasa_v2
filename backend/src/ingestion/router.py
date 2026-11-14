"""
router.py
---------
Structure Router for the Multi-Strategy Ingestion Pipeline.

Evaluates a document's structural quality by probing it with the
High-Fidelity semantic chunker.  Based on three quantitative gates,
routes the document to either the High-Fidelity or General-Purpose pipeline.

Gates:
  1. Minimum Header Count  (>= 3 valid numbered headers)
  2. Coverage Ratio         (>= 40 % of text covered by structured sections)
  3. Minimum Depth          (at least one header at depth >= 1, e.g. "5")

If ALL three gates pass  -> HIGH_FIDELITY   (pre-computed chunks reused)
If ANY gate fails        -> GENERAL_PURPOSE (routed to fallback pipeline)
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
import logging

logger = logging.getLogger(__name__)


# ===========================================================================
# Data Structures
# ===========================================================================

@dataclass
class RoutingDecision:
    """
    Encapsulates the router's verdict together with diagnostic metadata
    so the caller can log *why* a particular path was chosen.
    """
    strategy: str                                   # "HIGH_FIDELITY" | "GENERAL_PURPOSE"
    reason: str                                     # Human-readable explanation
    chunks: Optional[List[Dict[str, Any]]] = None   # Pre-computed chunks (HF path only)
    header_count: int = 0                           # Unique structured headers found
    coverage_pct: float = 0.0                       # Fraction of words in structured sections
    max_depth: int = 0                              # Deepest header level detected


# ===========================================================================
# Router
# ===========================================================================

class StructureRouter:
    """
    Routes documents to the appropriate chunking strategy based on
    a quantitative structural analysis.

    The router works by running the existing High-Fidelity chunker as a
    **low-cost probe** (pure regex, no I/O).  If the document passes all
    three structural gates, the already-computed chunks are returned
    directly — zero wasted work.
    """

    # --- Configurable Thresholds (approved by stakeholder) ---
    MINIMUM_HEADERS: int = 3
    MINIMUM_COVERAGE_RATIO: float = 0.40
    MINIMUM_DEPTH: int = 1          # "X.Y" = depth 1

    # -----------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------

    @staticmethod
    def evaluate(
        page_dict: Dict[str, str],
        chunker: Any,
    ) -> RoutingDecision:
        """
        Probes the document with the HF chunker and evaluates whether the
        results meet the structural quality thresholds.

        Args:
            page_dict:  Dictionary mapping page-number strings to page text.
            chunker:    An instance of a BaseSOPSemanticChunker subclass.

        Returns:
            RoutingDecision with strategy, pre-computed chunks (if HF),
            and diagnostic numbers.
        """

        # ==============================================================
        # Step 1 — Run the HF chunker as a probe
        # ==============================================================
        try:
            probe_chunks = chunker.chunk_document(page_dict)
        except Exception as e:
            logger.warning(f"HF chunker probe failed: {e}. "
                           f"Routing to General-Purpose.")
            return RoutingDecision(
                strategy="GENERAL_PURPOSE",
                reason=f"HF probe crashed: {e}",
            )

        # ==============================================================
        # Step 2 — Compute diagnostic metrics
        # ==============================================================
        total_doc_words = sum(len(text.split()) for text in page_dict.values())

        if total_doc_words == 0:
            return RoutingDecision(
                strategy="GENERAL_PURPOSE",
                reason="Document contains no extractable text",
            )

        # Collect unique *base* section IDs (strip "-child-N" suffixes)
        unique_section_ids: set = set()
        structured_word_count: int = 0
        max_depth: int = 0

        for chunk in probe_chunks:
            raw_sid = chunk.get("section_id", "0")

            # Children inherit their parent's section_id; chunk_id has
            # the "-child-N" suffix.  We only care about base IDs.
            base_sid = raw_sid

            if base_sid == "0":
                continue                       # Pre-header orphan text

            unique_section_ids.add(base_sid)

            # Depth: "5" = 1, "5.1" = 2, "5.1.3" = 3
            depth = len(base_sid.split('.'))
            if depth > max_depth:
                max_depth = depth

            # Word count for coverage — strip breadcrumb prefix if present
            content = chunk.get("content", "")
            if ":\n" in content:
                content = content.split(":\n", 1)[1]
            structured_word_count += len(content.split())

        header_count = len(unique_section_ids)
        coverage_ratio = (
            structured_word_count / total_doc_words
            if total_doc_words > 0
            else 0.0
        )

        # ==============================================================
        # Step 3 — Apply the Three Gates
        # ==============================================================

        # Gate 1: Minimum Header Count
        if header_count < StructureRouter.MINIMUM_HEADERS:
            return RoutingDecision(
                strategy="GENERAL_PURPOSE",
                reason=(
                    f"Insufficient headers: {header_count} "
                    f"< {StructureRouter.MINIMUM_HEADERS}"
                ),
                header_count=header_count,
                coverage_pct=coverage_ratio,
                max_depth=max_depth,
            )

        # Gate 2: Coverage Ratio
        if coverage_ratio < StructureRouter.MINIMUM_COVERAGE_RATIO:
            return RoutingDecision(
                strategy="GENERAL_PURPOSE",
                reason=(
                    f"Low coverage: {coverage_ratio:.0%} "
                    f"< {StructureRouter.MINIMUM_COVERAGE_RATIO:.0%}"
                ),
                header_count=header_count,
                coverage_pct=coverage_ratio,
                max_depth=max_depth,
            )

        # Gate 3: Minimum Depth
        if max_depth < StructureRouter.MINIMUM_DEPTH:
            return RoutingDecision(
                strategy="GENERAL_PURPOSE",
                reason=(
                    f"Shallow structure: max depth {max_depth} "
                    f"< {StructureRouter.MINIMUM_DEPTH}"
                ),
                header_count=header_count,
                coverage_pct=coverage_ratio,
                max_depth=max_depth,
            )

        # ==============================================================
        # All gates passed → High-Fidelity path
        # ==============================================================
        return RoutingDecision(
            strategy="HIGH_FIDELITY",
            reason="All structural gates passed",
            chunks=probe_chunks,
            header_count=header_count,
            coverage_pct=coverage_ratio,
            max_depth=max_depth,
        )
