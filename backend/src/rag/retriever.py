from typing import Dict, Any, List, Optional
# LlamaIndex Core
from llama_index.core import VectorStoreIndex, get_response_synthesizer
from llama_index.core.retrievers import VectorIndexRetriever, BaseRetriever
from llama_index.core.query_engine import RetrieverQueryEngine
from llama_index.core.postprocessor.types import BaseNodePostprocessor
from llama_index.core.schema import NodeWithScore, QueryBundle, MetadataMode
from llama_index.core.vector_stores import MetadataFilters, MetadataFilter
from llama_index.core.postprocessor import SentenceTransformerRerank
from src.rag.generator import LLMGenerator
import time
from llama_index.core import Settings
from llama_index.core.schema import QueryBundle

# Internal Modules
from src.indexing.vector_db import QdrantManager
from src.indexing.embeddings import EmbeddingManager
from src.rag.prompts import get_prompts, get_refine_prompts
from src.auth.database import get_document_by_sop_id
from src.config import CFG
from typing import Dict, Any, List, Optional
import re
import string
import contextvars
import os
import datetime
from src.utils.cleaner import clean_llm_response, clean_section_title

# class PreRerankDebugDumper(BaseNodePostprocessor):
#     def _postprocess_nodes(
#         self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
#     ) -> List[NodeWithScore]:
#         if not getattr(CFG, 'DEBUG_SAVE_CHUNKS', False):
#             return nodes
            
#         os.makedirs(CFG.RETRIEVAL_DEBUG_DIR, exist_ok=True)
        
#         timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
#         query_str = query_bundle.query_str if query_bundle else "unknown_query"
#         safe_query = re.sub(r'[^a-zA-Z0-9_-]', '_', query_str)[:50]
        
#         filename = f"{timestamp}_pre_rerank_{safe_query}.txt"
#         filepath = os.path.join(CFG.RETRIEVAL_DEBUG_DIR, filename)
        
#         with open(filepath, "w", encoding="utf-8") as f:
#             for n_idx, node_w_score in enumerate(nodes):
#                 node = node_w_score.node
#                 f.write(f"--- CHUNK {n_idx + 1} ---\n")
#                 f.write(f"SCORE: {node_w_score.score}\n")
#                 f.write("--- METADATA ---\n")
                
#                 for key, val in node.metadata.items():
#                     f.write(f"{key}: {val}\n")
                    
#                 f.write("\n--- RAW TEXT ---\n")
#                 f.write(node.text + "\n")
                
#                 parent_context = node.metadata.get("parent_context", "")
#                 if parent_context:
#                     f.write("\n--- PARENT CONTEXT ---\n")
#                     f.write(parent_context + "\n")
                    
#                 f.write("\n" + "="*80 + "\n\n")
                
#         return nodes

# class PostRerankDebugDumper(BaseNodePostprocessor):
#     def _postprocess_nodes(
#         self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
#     ) -> List[NodeWithScore]:
#         if not getattr(CFG, 'DEBUG_SAVE_CHUNKS', False):
#             return nodes
            
#         os.makedirs(CFG.RETRIEVAL_DEBUG_DIR, exist_ok=True)
        
#         timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
#         query_str = query_bundle.query_str if query_bundle else "unknown_query"
#         safe_query = re.sub(r'[^a-zA-Z0-9_-]', '_', query_str)[:50]
        
#         filename = f"{timestamp}_post_rerank_{safe_query}.txt"
#         filepath = os.path.join(CFG.RETRIEVAL_DEBUG_DIR, filename)
        
#         with open(filepath, "w", encoding="utf-8") as f:
#             for n_idx, node_w_score in enumerate(nodes):
#                 node = node_w_score.node
#                 f.write(f"--- CHUNK {n_idx + 1} ---\n")
#                 f.write(f"SCORE: {node_w_score.score}\n")
#                 f.write("--- METADATA ---\n")
                
#                 for key, val in node.metadata.items():
#                     f.write(f"{key}: {val}\n")
                    
#                 f.write("\n--- RAW TEXT ---\n")
#                 f.write(node.text + "\n")
                
#                 parent_context = node.metadata.get("parent_context", "")
#                 if parent_context:
#                     f.write("\n--- PARENT CONTEXT ---\n")
#                     f.write(parent_context + "\n")
                    
#                 f.write("\n" + "="*80 + "\n\n")
                
#         return nodes


# --- Debug file names (System Config debug switch) ---
# <request id>__<step>__<bare question>.txt  e.g.
#   20261216_142305_123_a1b2__1_pre_rerank__what_is_the_password_policy.txt
# The three files of one question share the request id, sort in pipeline order, and two
# questions asked in the same second never overwrite each other.
_DEBUG_REQUEST_ID = contextvars.ContextVar("fasa_debug_request_id", default="")

def _new_debug_request_id() -> str:
    import uuid
    return datetime.datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3] + "_" + uuid.uuid4().hex[:4]

def _debug_file_path(step: str, query_bundle) -> str:
    request_id = _DEBUG_REQUEST_ID.get() or _new_debug_request_id()
    question = _RERANK_QUESTION.get()  # the bare question of this request
    if not question:
        question = query_bundle.query_str if query_bundle else "unknown_query"
        question = question.split("USER QUESTION:", 1)[-1]
    safe_question = re.sub(r"[^\w-]+", "_", question).strip("_")[:60] or "question"
    return os.path.join(CFG.RETRIEVAL_DEBUG_DIR, f"{request_id}__{step}__{safe_question}.txt")


class PreRerankDebugDumper(BaseNodePostprocessor):
    """Debug only (System Config debug switch): all candidates BEFORE reranking. Never breaks a query."""
    def _postprocess_nodes(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        try:
            self._write(nodes, query_bundle)
        except Exception as e:
            print(f"[WARN] Pre-rerank debug file not written: {e}")
        return nodes

    def _write(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        from src.auth.database import get_config as _get_config
        debug_enabled = (_get_config('debug_save_chunks') or 'true').lower() == 'true'
        if not debug_enabled:
            return nodes
            
        os.makedirs(CFG.RETRIEVAL_DEBUG_DIR, exist_ok=True)
        
        query_str = query_bundle.query_str if query_bundle else "unknown_query"
        filepath = _debug_file_path("1_pre_rerank", query_bundle)
        
        with open(filepath, "w", encoding="utf-8") as f:
            # Output search context
            f.write(f"QUERY: {query_str}\n")
            f.write(f"TOTAL RETRIEVED (PRE-RERANK): {len(nodes)}\n\n")
            
            # Keys we want to always show at the top of the table
            primary_keys = ['chunk_id', 'chunk_type', 'section_id', 'section_title', 'level', 'pages', 'file_name']
            
            for n_idx, node_w_score in enumerate(nodes):
                node = node_w_score.node
                meta = node.metadata
                chunk_type = meta.get("chunk_type", "standard")
                
                # --- CHUNK HEADER ---
                f.write(f"\n{'='*80}\n")
                f.write(f"--- RANK {n_idx + 1} | SCORE: {node_w_score.score:.4f} | TYPE: {chunk_type.upper()} ---\n")
                f.write(f"{'='*80}\n")
                
                # --- METADATA ASCII TABLE ---
                f.write(f"+{'-'*17}+{'-'*60}+\n")
                f.write(f"| {'METADATA KEY':<15} | {'VALUE'} \n")
                f.write(f"+{'-'*17}+{'-'*60}+\n")
                
                # 1. Print primary keys first for guaranteed order
                for key in primary_keys:
                    val = str(meta.get(key, 'N/A')).replace('\n', ' ')
                    f.write(f"| {key:<15} | {val}\n")
                
                # 2. Print any remaining dynamic keys
                for key, val in meta.items():
                    if key not in primary_keys and key != "parent_context":
                        clean_val = str(val).replace('\n', ' ')
                        f.write(f"| {key:<15} | {clean_val}\n")
                        
                f.write(f"+{'-'*17}+{'-'*60}+\n\n")
                
                # --- MAIN TEXT ---
                f.write("--- MAIN TEXT (Vector Target) ---\n")
                f.write(node.text.strip() + "\n\n")
                
                # --- PARENT CONTEXT ---
                parent_context = meta.get("parent_context", "")
                if parent_context:
                    f.write("▼"*80 + "\n")
                    f.write(f"   [PARENT CONTEXT PAYLOAD FOR LLM]\n")
                    f.write("▲"*80 + "\n")
                    f.write(parent_context.strip() + "\n")
                    f.write("="*80 + "\n\n")
                
        return nodes

        
class PostRerankDebugDumper(BaseNodePostprocessor):
    """Debug only (System Config debug switch): the chunks kept AFTER reranking. Never breaks a query."""
    def _postprocess_nodes(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        try:
            self._write(nodes, query_bundle)
        except Exception as e:
            print(f"[WARN] Post-rerank debug file not written: {e}")
        return nodes

    def _write(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        from src.auth.database import get_config as _get_config
        debug_enabled = (_get_config('debug_save_chunks') or 'true').lower() == 'true'
        if not debug_enabled:
            return nodes
            
        os.makedirs(CFG.RETRIEVAL_DEBUG_DIR, exist_ok=True)
        
        query_str = query_bundle.query_str if query_bundle else "unknown_query"
        filepath = _debug_file_path("2_post_rerank", query_bundle)
        
        with open(filepath, "w", encoding="utf-8") as f:
            # Output search context
            f.write(f"QUERY: {query_str}\n")
            f.write(f"TOTAL AFTER RERANK: {len(nodes)}\n\n")
            
            # Keys we want to always show at the top of the table
            primary_keys = ['chunk_id', 'chunk_type', 'section_id', 'section_title', 'level', 'pages', 'file_name']
            
            for n_idx, node_w_score in enumerate(nodes):
                node = node_w_score.node
                meta = node.metadata
                chunk_type = meta.get("chunk_type", "standard")
                
                # --- CHUNK HEADER ---
                f.write(f"\n{'='*80}\n")
                f.write(f"--- RANK {n_idx + 1} | SCORE: {node_w_score.score:.4f} | TYPE: {chunk_type.upper()} ---\n")
                f.write(f"{'='*80}\n")
                
                # --- METADATA ASCII TABLE ---
                f.write(f"+{'-'*17}+{'-'*60}+\n")
                f.write(f"| {'METADATA KEY':<15} | {'VALUE'} \n")
                f.write(f"+{'-'*17}+{'-'*60}+\n")
                
                # 1. Print primary keys first for guaranteed order
                for key in primary_keys:
                    val = str(meta.get(key, 'N/A')).replace('\n', ' ')
                    f.write(f"| {key:<15} | {val}\n")
                
                # 2. Print any remaining dynamic keys
                for key, val in meta.items():
                    if key not in primary_keys and key != "parent_context":
                        clean_val = str(val).replace('\n', ' ')
                        f.write(f"| {key:<15} | {clean_val}\n")
                        
                f.write(f"+{'-'*17}+{'-'*60}+\n\n")
                
                # --- MAIN TEXT ---
                f.write("--- MAIN TEXT (Vector Target) ---\n")
                f.write(node.text.strip() + "\n\n")
                
                # --- PARENT CONTEXT ---
                parent_context = meta.get("parent_context", "")
                if parent_context:
                    f.write("▼"*80 + "\n")
                    f.write(f"   [PARENT CONTEXT PAYLOAD FOR LLM]\n")
                    f.write("▲"*80 + "\n")
                    f.write(parent_context.strip() + "\n")
                    f.write("="*80 + "\n\n")
                
        return nodes


class RegistryUnavailableError(Exception):
    """The SOP registry (SQLite) could not be read, so no document content may be used."""


REGISTRY_UNAVAILABLE_ANSWER = (
    "The SOP registry could not be verified, so no document content was used to answer. "
    "Please try again in a moment or contact an administrator."
)


class FinalContextDebugDumper(BaseNodePostprocessor):
    """
    Debug only (System Config debug switch): the context EXACTLY as the AI receives it,
    after duplicates are merged, child chunks replaced by their section, [Source N] numbers
    and DOCUMENT lines added (the AI sees only this text, no metadata). Never breaks a query.
    """
    def _postprocess_nodes(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        try:
            from src.auth.database import get_config as _get_config
            if (_get_config('debug_save_chunks') or 'true').lower() != 'true':
                return nodes
            os.makedirs(CFG.RETRIEVAL_DEBUG_DIR, exist_ok=True)
            query_str = query_bundle.query_str if query_bundle else "unknown_query"
            filepath = _debug_file_path("3_final_context", query_bundle)
            with open(filepath, "w", encoding="utf-8") as f:
                f.write(f"QUESTION AS SENT TO THE AI:\n{query_str}\n\n")
                f.write(f"CONTEXT BLOCKS GIVEN TO THE AI: {len(nodes)}\n")
                f.write("(inserted as {context_str} into the main system prompt shown in AI Tuning)\n")
                f.write("=" * 80 + "\n")
                for n in nodes:
                    f.write(n.node.get_content(metadata_mode=MetadataMode.LLM))
        except Exception as e:
            print(f"[WARN] Final-context debug file not written: {e}")
        return nodes


def filter_nodes_by_registry_status(nodes: List[NodeWithScore]) -> List[NodeWithScore]:
    """
    SAFETY NET (SQLite registry = source of truth), FAIL-CLOSED: keeps only chunks whose
    document is verified as 'Active' in the SQLite registry. Qdrant already filters on its
    own status payload; this second check guarantees the AI never reads a document that is
    Inactive, PendingReview or deleted in the registry, even if the vector store ever
    disagrees with it (e.g. a failed Qdrant update or an incomplete deletion).
      - Chunks without a sop_id cannot be verified and are excluded.
      - If the registry cannot be read, NOTHING is used: RegistryUnavailableError is raised
        (logged here; the chat answers with REGISTRY_UNAVAILABLE_ANSWER).
    """
    if not nodes:
        return nodes

    unverifiable = [n for n in nodes if not n.node.metadata.get("sop_id")]
    if unverifiable:
        print(f"[WARN] Registry safety net: excluded {len(unverifiable)} chunk(s) without a document id (cannot be verified).")
    nodes = [n for n in nodes if n.node.metadata.get("sop_id")]
    if not nodes:
        return []

    sop_ids = {n.node.metadata.get("sop_id") for n in nodes}
    try:
        from src.auth.database import get_document_statuses
        statuses = get_document_statuses(list(sop_ids))
    except Exception as e:
        print(f"[ERROR] REGISTRY CHECK FAILED: the SOP registry could not be read ({e}). "
              f"No document content was used ({len(nodes)} chunk(s) withheld).")
        try:
            from src.audit.logger import log_audit_event
            log_audit_event(
                event_category="SYSTEM",
                event_action="REGISTRY_CHECK_FAILED",
                details={"error": str(e)[:500], "chunks_withheld": len(nodes)},
            )
        except Exception as audit_error:
            print(f"[ERROR] REGISTRY CHECK FAILED could not be written to the audit trail: {audit_error}")
        raise RegistryUnavailableError(str(e)) from e

    kept, dropped = [], set()
    for n in nodes:
        sop_id = n.node.metadata.get("sop_id")
        if statuses.get(sop_id) == "Active":
            kept.append(n)
        else:
            dropped.add(f"{sop_id}={statuses.get(sop_id, 'not in registry')}")
    if dropped:
        print(f"[WARN] Registry safety net: excluded chunks of non-active documents: {', '.join(sorted(dropped))}")
    return kept


# =============================================================================
# REGISTERED DOCUMENT DETAILS (SOP list = source of truth for number / title / version)
# =============================================================================
# Values that mean "not provided" (same idea as the metadata review window).
_EMPTY_DOC_VALUES = {
    "", "unknown", "unknown doc", "unknown document", "unknown title", "unknown sop",
    "untitled", "-", "--", "---", "n/a", "na", "n.a.", "none", "null", "tbd", "?"
}

def _clean_doc_value(value) -> str:
    """One-line, trimmed value; '' for empty/placeholder values."""
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return "" if text.lower() in _EMPTY_DOC_VALUES else text


def _registered_document_details(sop_ids) -> Dict[str, tuple]:
    """{sop_id: (doc_number, title, version)} from the SOP list. {} if it cannot be read."""
    details = {}
    for sop_id in dict.fromkeys(s for s in sop_ids if s):
        try:
            row = get_document_by_sop_id(sop_id)
        except Exception as e:
            print(f"[WARN] Document header: could not read the SOP list for {sop_id}: {e}")
            continue
        if row:
            # row: (sop_id, original_filename, doc_number, title, version, status, ingested_at)
            details[sop_id] = (row[2], row[3], row[4])
    return details


def _document_header_line(meta: dict, registered: Dict[str, tuple]) -> str:
    """
    'DOCUMENT: <number> | Registered title: <title> | Version: <version>' for a context block.
    Uses the SOP list values; falls back to the chunk's stored values only if the document
    cannot be read from the SOP list. Returns '' when nothing is known.
    """
    reg = registered.get(meta.get("sop_id")) if meta.get("sop_id") else None
    if reg:
        number, title, version = (_clean_doc_value(v) for v in reg)
    else:
        number = _clean_doc_value(meta.get("doc_number") or meta.get("document_number"))
        title = _clean_doc_value(meta.get("sop_title"))
        version = _clean_doc_value(meta.get("version_number"))
    parts = []
    if number:
        parts.append(number)
    if title:
        parts.append(f"Registered title: {title}")
    if version:
        parts.append(f"Version: {version}")
    return f"DOCUMENT: {' | '.join(parts)}" if parts else ""


# =============================================================================
# DOCUMENT-NUMBER-AWARE RETRIEVAL
# =============================================================================
# The document number is not part of the searchable text, so a question such as
# "what is the title of PROC-000003?" may not retrieve that document. When a question names
# a registered Active document number, that document is searched as well and one of the
# final context blocks is reserved for it. Questions without a document number: unchanged.
# The targets of the current question (set in FASAEngine.query, per request/thread).
_DOC_TARGETS: contextvars.ContextVar = contextvars.ContextVar("fasa_doc_targets", default=())
# The bare question of the current request (used by the reranker only if RERANK_WITH_CLEAN_QUESTION).
_RERANK_QUESTION: contextvars.ContextVar = contextvars.ContextVar("fasa_rerank_question", default="")

_DOC_NUM_SEP = r"[\s\-_./]"

def _doc_number_regex(doc_number: str):
    """
    Pattern matching a document number in free text: case-insensitive, separators
    (space - _ . /) interchangeable ("PROC-000003" = "proc 000003" = "PROC000003").
    Between two letter parts or two digit parts a separator is still required, so
    "AB-12-3" does not match "AB-123". It does not match inside a longer code
    ("PROC-000003" does not match "PROC-0000031" or "XPROC-000003").
    """
    parts = [p for p in re.split(rf"{_DOC_NUM_SEP}+", doc_number.strip()) if p]
    if not parts:
        return None
    body = re.escape(parts[0])
    for prev, nxt in zip(parts, parts[1:]):
        same_kind = (prev[-1].isdigit() and nxt[0].isdigit()) or (prev[-1].isalpha() and nxt[0].isalpha())
        body += (f"{_DOC_NUM_SEP}+" if same_kind else f"{_DOC_NUM_SEP}*") + re.escape(nxt)
    return re.compile(
        rf"(?<![^\W_])(?<![^\W_][\-_]){body}(?![^\W_])(?![\-_][^\W_])",
        re.IGNORECASE,
    )


def find_registered_doc_numbers(texts) -> List[str]:
    """
    sop_ids of the registered ACTIVE documents whose document number appears in the texts.
    Overlapping matches keep the longest number. Empty list if the SOP list cannot be read.
    """
    texts = [t for t in dict.fromkeys(texts) if t and t.strip()]
    if not texts:
        return []
    try:
        from src.auth.database import get_all_documents
        docs = get_all_documents()
    except Exception as e:
        print(f"[WARN] Document-number search skipped (SOP list unavailable): {e}")
        return []

    # doc_number -> sop_ids of its Active version(s)
    active_numbers: Dict[str, List[str]] = {}
    for d in docs:
        # d: (sop_id, original_filename, doc_number, title, version, status, ingested_at, file_hash)
        number = _clean_doc_value(d[2])
        alnum = re.sub(r"[^0-9A-Za-z]", "", number)
        # Real document codes only: at least 3 characters with a letter AND a digit, so plain
        # numbers such as "2023" or "001" in a question never select a document.
        if d[5] != "Active" or len(alnum) < 3 or not re.search(r"\d", alnum) or not re.search(r"[A-Za-z]", alnum):
            continue
        active_numbers.setdefault(number, []).append(d[0])

    matches = []  # (text_index, start, end, doc_number)
    for number in active_numbers:
        pattern = _doc_number_regex(number)
        if not pattern:
            continue
        for t_idx, text in enumerate(texts):
            for m in pattern.finditer(text):
                matches.append((t_idx, m.start(), m.end(), number))

    # Longest match first; drop matches overlapping an accepted one in the same text.
    matches.sort(key=lambda x: (x[0], -(x[2] - x[1]), x[1]))
    accepted, found = [], []
    for t_idx, start, end, number in matches:
        if any(a[0] == t_idx and start < a[2] and a[1] < end for a in accepted):
            continue
        accepted.append((t_idx, start, end))
        for sop_id in active_numbers[number]:
            if sop_id not in found:
                found.append(sop_id)
    return found


class DocNumberAwareRetriever(BaseRetriever):
    """
    Normal hybrid retrieval (unchanged). Only when the question names a registered Active
    document number: the same search is also run inside that document and its results are
    added to the normal candidates (duplicates removed). Nothing is replaced.
    """
    def __init__(self, base_retriever, index, top_k: int, alpha: float):
        super().__init__()
        self._base = base_retriever
        self._index = index
        self._top_k = top_k
        self._alpha = alpha

    def _retrieve(self, query_bundle: QueryBundle) -> List[NodeWithScore]:
        nodes = self._base.retrieve(query_bundle)
        targets = _DOC_TARGETS.get()
        if not targets:
            return nodes

        seen = {n.node.node_id for n in nodes}
        added = 0
        for sop_id in targets:
            doc_retriever = self._index.as_retriever(
                similarity_top_k=self._top_k,
                vector_store_query_mode="hybrid",
                alpha=self._alpha,
                filters=MetadataFilters(filters=[
                    MetadataFilter(key="status", value="Active"),
                    MetadataFilter(key="sop_id", value=sop_id),
                ]),
            )
            try:
                extra = doc_retriever.retrieve(query_bundle)
            except Exception as e:
                print(f"[WARN] Document-number search failed for {sop_id}: {e}")
                continue
            for n in extra:
                if n.node.node_id not in seen:
                    seen.add(n.node.node_id)
                    nodes.append(n)
                    added += 1
        print(f"🔎 Document-number search: {len(targets)} document(s) named in the question, {added} extra candidate chunk(s) added.")
        return nodes


class DocTargetAwareRerank(BaseNodePostprocessor):
    """
    Runs the reranker exactly as before. Only when the question names a registered document
    number and none of that document's chunks made the final top_n: its best reranked chunk
    replaces the lowest-ranked chunk of another document (the number of blocks stays top_n).
    """
    reranker: Any = None

    def _postprocess_nodes(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        # Optional (CFG.RERANK_WITH_CLEAN_QUESTION, off by default): score the chunks against the
        # bare question, without the reply-language instruction. The AI still gets the full text.
        clean_question = _RERANK_QUESTION.get()
        if getattr(CFG, "RERANK_WITH_CLEAN_QUESTION", False) and clean_question.strip():
            query_bundle = QueryBundle(query_str=clean_question)

        ranked = self.reranker.postprocess_nodes(nodes, query_bundle=query_bundle)
        targets = _DOC_TARGETS.get()
        if not targets or not ranked:
            return ranked

        ranked = list(ranked)
        for sop_id in targets:
            if any(n.node.metadata.get("sop_id") == sop_id for n in ranked):
                continue
            candidates = [n for n in nodes if n.node.metadata.get("sop_id") == sop_id]
            if not candidates:
                continue
            best = self.reranker.postprocess_nodes(candidates, query_bundle=query_bundle)
            if not best:
                continue
            for i in range(len(ranked) - 1, -1, -1):
                if ranked[i].node.metadata.get("sop_id") not in targets:
                    print(f"🔎 Document-number search: kept 1 block for {sop_id} (replaced rank {i + 1}).")
                    ranked[i] = best[0]
                    break
        ranked.sort(key=lambda n: n.score if n.score is not None else float("-inf"), reverse=True)
        return ranked


class RegistryStatusFilter(BaseNodePostprocessor):
    """Node postprocessor wrapper of filter_nodes_by_registry_status (runs before reranking)."""
    def _postprocess_nodes(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        return filter_nodes_by_registry_status(nodes)


class ParentContextRestorer(BaseNodePostprocessor):
    """
    1. Deduplicates semantically based on the TARGET PAYLOAD, preventing Parent Context Collision.
    2. Cleans up embedding prefixes ("search_document: ").
    3. Injects a simple sequential ID (e.g., [1], [2]) into the text for the LLM.
    """
    def _postprocess_nodes(
        self, nodes: List[NodeWithScore], query_bundle: Optional[QueryBundle] = None
    ) -> List[NodeWithScore]:
        
        unique_payloads = set()
        deduped_nodes = []

        # --- PHASE 1: PAYLOAD-AWARE DEDUPLICATION ---
        for node_w_score in nodes:
            node = node_w_score.node
            meta = node.metadata
            
            file_name = meta.get("file_name", "unknown")
            chunk_type = meta.get("chunk_type", "standard")
            
            # THE FIX: Create a signature based on the content that will actually be injected
            if chunk_type == "child":
                # All children of the same parent will generate this exact same signature.
                # If child-2 comes through, it will be dropped because child-1 already added this parent.
                section_id = meta.get("section_id", "unknown")
                payload_signature = f"{file_name}_{section_id}_parent_context"
            else:
                # Standard chunks inject their own unique body.
                chunk_id = meta.get("chunk_id", node.node_id) 
                payload_signature = f"{file_name}_{chunk_id}"

            # Skip if we already have this payload loaded
            if payload_signature in unique_payloads:
                continue
            
            unique_payloads.add(payload_signature)
            deduped_nodes.append(node_w_score)

        # --- PHASE 2: ID INJECTION & CONTEXT RESTORATION ---
        final_nodes = []
        
        # Registered number / title / version of each document (read once per question)
        header_enabled = getattr(CFG, "CONTEXT_DOCUMENT_HEADER", False)
        registered = (
            _registered_document_details(n.node.metadata.get("sop_id") for n in deduped_nodes)
            if header_enabled else {}
        )

        for index, node_w_score in enumerate(deduped_nodes):
            node = node_w_score.node
            
            # simple_id = f"[{index + 1}]"
            simple_id = f"[Source {index + 1}]" # Or <doc_{index + 1}>
            
            # Extract parent context safely
            raw_parent = node.metadata.get("parent_context", "")
            
            # Determine final content and strip embedding artifacts
            if raw_parent.strip():
                content = raw_parent
            else:
                # If standard chunk, use node.text but strip the Nomic embedding prefix
                # This prevents the LLM from seeing "search_document: " in every block
                content = node.text.replace("search_document: ", "", 1).strip()

            # One line with the document's registered number / title / version
            header_line = _document_header_line(node.metadata, registered) if header_enabled else ""
            document_line = f"{header_line}\n" if header_line else ""

            # Format the block for the LLM
            formatted_context = (
                f"--- BLOCK START ---\n"
                f"CITATION_ID_TO_USE: {simple_id}\n"
                f"{document_line}"
                f"CONTENT:\n"
                f"{content}\n"
                f"--- BLOCK END ---\n\n"
            )

            node.text = formatted_context
            final_nodes.append(node_w_score)
        
        print(f"🔄 Parent Context Restorer: Collapsed {len(nodes)} retrieved chunks into {len(final_nodes)} unique parent blocks.")
        return final_nodes

# =============================================================================
# 2. MAIN ENGINE
# =============================================================================
class FASAEngine:
    """
    The RAG Controller.
    """
    
    def __init__(self):
        print(">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> Initializing FASA RAG Engine...")
        
        # 1. Ensure Embeddings are Active
        LLMGenerator.configure_llm()
        EmbeddingManager.configure_global_settings()
        
        # Fix LlamaIndex PromptHelper compacting by overriding the global context limit
        from llama_index.core import Settings
        from src.auth.database import get_config
        ctx_str = get_config("llm_context_window")
        Settings.context_window = int(ctx_str) if ctx_str is not None else int(CFG.LLM_CONTEXT_WINDOW)
        
        # 2. Connect to Database
        print("Connecting to Vector Database...")
        self.db_manager = QdrantManager()
        print("Vector Database connected.")

        
        # 3. Load Index
        try:
            self.index = VectorStoreIndex.from_vector_store(
                vector_store=self.db_manager.vector_store
            )
        except Exception as e:
            print(f"Failed to load Vector Index: {e}")
            raise e    
        print("Vector Index loaded successfully.")

        # 4. Build the Query Engine
        print("Building Query Engine...")
        self.query_engine = self._build_engine()
        
        self._verify_system_health()
        print(">>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>>> FASA Engine is ONLINE & READY.\n")

    def _verify_system_health(self):
        """
        Performs a live connectivity test to Ollama services.
        If this fails, the system halts immediately.
        """
        print("   🩺 PERFORMING FINAL HEALTH CHECK...")
        
        # A. Check Embedding Service
        try:
            # We try to embed a single word. If Ollama is down/model missing, this explodes.
            start_t = time.time()
            test_embed = Settings.embed_model.get_text_embedding("ping")
            
            # Sanity check dimensions (must match 768 for nomic)
            if len(test_embed) > 0:
                lat = round((time.time() - start_t) * 1000, 2)
                print(f"      ✅ Embeddings: ONLINE ({len(test_embed)} dims) - {lat}ms")
            else:
                raise ValueError("Embedding model returned empty vector")
        except Exception as e:
            err_str = str(e).lower()
            if "not found" in err_str or "404" in err_str:
                model_name = getattr(Settings.embed_model, "model_name", "nomic-embed-text")
                print(f"\n❌ [CRITICAL] Missing Model: {model_name}")
                print(f"💡 FIX: Open terminal and run: ollama pull {model_name}\n")
            else:
                print(f"\n❌ [CRITICAL] Ollama Service is Offline at {CFG.OLLAMA_URL}")
                print(f"💡 FIX: Ensure the Ollama app is running in your system tray/background.\n")
            raise ConnectionError(f"FASA failed to boot: Embedding Model Dead - {e}")

        # B. Check LLM Service
        try:
            # We ask for 1 token.
            start_t = time.time()
            test_resp = Settings.llm.complete("Hi")
            lat = round((time.time() - start_t) * 1000, 2)
            print(f"      ✅ LLM: ONLINE (Responded) - {lat}ms")
        except Exception as e:
            err_str = str(e).lower()
            if "not found" in err_str or "404" in err_str:
                model_name = getattr(Settings.llm, "model", "llama")
                print(f"\n❌ [CRITICAL] Missing Model: {model_name}")
                print(f"💡 FIX: Open terminal and run: ollama pull {model_name}\n")
            else:
                print(f"\n❌ [CRITICAL] Ollama Service is Offline at {CFG.OLLAMA_URL}")
                print(f"💡 FIX: Ensure the Ollama app is running in your system tray/background.\n")
            raise ConnectionError(f"FASA failed to boot: LLM Dead - {e}")

    def safe_switch_llm(self, new_model_name: str) -> bool:
        """
        Safely attempts to hot-swap the LLM in memory.
        If it fails the health check, the old model is restored.
        """
        print(f">>> Attempting Safe Hot-Swap to LLM: {new_model_name}...")
        
        # 1. Store the current working model
        old_model = Settings.llm
        
        try:
            # 2. Build the new model instance
            from llama_index.llms.ollama import Ollama
            from src.config import CFG
            from src.auth.database import get_config
            
            ctx_str = get_config("llm_context_window")
            context_window = int(ctx_str) if ctx_str is not None else int(CFG.LLM_CONTEXT_WINDOW)
            
            new_llm = Ollama(
                model=new_model_name,
                base_url=CFG.OLLAMA_URL,
                temperature=CFG.LLM_TEMPERATURE,
                request_timeout=CFG.LLM_REQUEST_TIMEOUT,
                context_window=context_window,
                additional_kwargs={"num_ctx": context_window}
            )
            
            # 3. Apply it to the global Settings
            Settings.llm = new_llm
            
            # 4. Verify Health
            self._verify_system_health()
            
            # CRITICAL FIX: Rebuild the Query Engine to bind the new LLM in memory
            self.query_engine = self._build_engine()
            
            print(f">>> ✅ Hot-Swap Successful & Verified to {new_model_name}.")
            return True
            
        except Exception as e:
            # 5. Rollback on Failure
            print(f">>> ❌ Hot-Swap FAILED. Reverting to previous model.")
            Settings.llm = old_model
            # Rebuild safely with the old model just in case
            self.query_engine = self._build_engine()
            raise ValueError(f"Model '{new_model_name}' not found or unresponsive.")

    def reload_config(self):
        """
        Re-initializes the global LLM mappings and rebuilds the QueryEngine.
        Allows instant hot-swapping safely.
        """
        print(">>> 🔄 Reloading RAG Engine Configurations...")
        try:
            LLMGenerator.configure_llm()
            self.query_engine = self._build_engine()
            print(">>> ✅ Engine configurations successfully reloaded.")
            return True
        except Exception as e:
            print(f">>> ❌ Engine configuration reload FAILED: {e}")
            raise ValueError("Failed to reload configurations.")

    def _build_engine(self) -> RetrieverQueryEngine:
        from src.auth.database import get_config
        
        # --- Config Resolution ---
        try:
            val = get_config("retrieval_top_k")
            retrieval_top_k = int(val) if val is not None else int(CFG.RETRIEVAL_TOP_K)
        except: retrieval_top_k = int(CFG.RETRIEVAL_TOP_K)
            
        try:
            val = get_config("retrieval_alpha")
            retrieval_alpha = float(val) if val is not None else float(CFG.RETRIEVAL_ALPHA)
        except: retrieval_alpha = float(CFG.RETRIEVAL_ALPHA)
            
        try:
            val = get_config("rerank_top_n")
            rerank_top_n = int(val) if val is not None else int(CFG.RERANK_TOP_N)
        except: rerank_top_n = int(CFG.RERANK_TOP_N)
        
        # --- A. FILTER ---
        # Strict Gatekeeper: Only active documents
        active_filter = MetadataFilters(
            filters=[MetadataFilter(key="status", value="Active")]
        )

        # --- B. RETRIEVER ---
        # Fetch MORE chunks (top_k=15) because duplicates will be removed later.
        retriever = self.index.as_retriever(
            similarity_top_k=retrieval_top_k, 
            vector_store_query_mode="hybrid", 
            alpha=retrieval_alpha,
            filters=active_filter 
        )
        # Adds the named document's chunks only when the question contains a registered
        # Active document number; otherwise returns exactly the normal results.
        if getattr(CFG, "DOC_NUMBER_AWARE_RETRIEVAL", False):
            retriever = DocNumberAwareRetriever(retriever, self.index, retrieval_top_k, retrieval_alpha)

        # --- C. RERANKER ---
        # Filters the 15 chunks down to the best 5 based on semantic relevance.
        # This pushes wrong-language or weak matches to the bottom.
        reranker = SentenceTransformerRerank(
            model=CFG.RERANK_MODEL,
            top_n=rerank_top_n
            # device="cpu"
        )

        # --- D. RESTORER (Your Custom Class) ---
        # Swaps text for Parent Context + Deduplicates pages
        text_restorer = ParentContextRestorer()

        # --- E. SYNTHESIZER ---
        synth = get_response_synthesizer(
            text_qa_template=get_prompts(),
            refine_template=get_refine_prompts(),
            response_mode="compact"
        )
        
        # --- F. ASSEMBLE ---
        # Order: Retrieve (+ named document, if any) -> Registry safety net (Active in SQLite only) -> PreRerankDebugDumper -> Rerank (1 block kept for a named document) -> PostRerankDebugDumper -> Restore/Deduplicate (+ DOCUMENT line) -> FinalContextDebugDumper -> Synthesize
        # (the three debug dumpers write files only when the System Config debug switch is on)
        return RetrieverQueryEngine(
            retriever=retriever,
            response_synthesizer=synth,
            node_postprocessors=[RegistryStatusFilter(), PreRerankDebugDumper(), DocTargetAwareRerank(reranker=reranker),
                                 PostRerankDebugDumper(), text_restorer, FinalContextDebugDumper()]
        )

    
    def query(self, query_text: str, rewrite_query: bool = False, target_language: str = "English") -> Dict[str, Any]:
        if not query_text.strip():
            return {"answer": "Please enter a valid query.", "sources": []}
            
        print(f"@@@@@@@ Querying: '{query_text}'")

        try:
            from llama_index.core import Settings
            # 👇 FIX: Import the database getter, NOT the hardcoded string
            from src.rag.prompts import get_query_rewrite_prompt

            search_target = query_text
            rewritten_text = None
            if rewrite_query:
                print(">>> [Smart Rewrite] Original Query:", query_text)
                
                # 👇 FIX: Fetch from DB, extract the raw string, and format it
                db_rewrite_prompt_str = get_query_rewrite_prompt().template
                rewrite_prompt = db_rewrite_prompt_str.replace("{query_str}", query_text)
                
                rewrite_response = Settings.llm.complete(rewrite_prompt)
                
                # 1. Store the AI's output in a temporary variable
                rewritten_text = str(rewrite_response).strip()
                print(">>> [Smart Rewrite] Rewritten String:", rewritten_text)
                
                # 2. Combine them so the LLM gets both Context and Intent
                search_target = rewritten_text
        
            from llama_index.core.schema import QueryBundle

            # 1. NOMIC REQUIREMENT: Embeddings only see the pure search target
            embed_str = f"search_query: {search_target}"

            # 2. LLM REQUIREMENT: A natural but firm language instruction
            if target_language.lower() == "neutral":
                llm_str = f"USER QUESTION: {search_target}"
            else:
                llm_str = (
                    f"Reply to me entirely in Target Language: {target_language.upper()}.\n\n"
                    f"USER QUESTION: {search_target}"
                )

            # 3. EXECUTE RAG WITH SEPARATED STRINGS
            bundle = QueryBundle(
                query_str=llm_str,
                custom_embedding_strs=[embed_str]
            )
            # Registered Active document numbers named in the question (original or rewritten)
            doc_targets = []
            if getattr(CFG, "DOC_NUMBER_AWARE_RETRIEVAL", False):
                doc_targets = find_registered_doc_numbers([query_text, search_target])
                max_targets = int(getattr(CFG, "DOC_NUMBER_MAX_TARGETS", 3))
                if len(doc_targets) > max_targets:
                    print(f"🔎 Document-number search: {len(doc_targets)} documents named, using the first {max_targets}.")
                    doc_targets = doc_targets[:max_targets]

            targets_token = _DOC_TARGETS.set(tuple(doc_targets))
            rerank_token = _RERANK_QUESTION.set(search_target)
            debug_id_token = _DEBUG_REQUEST_ID.set(_new_debug_request_id())
            try:
                response = self.query_engine.query(bundle)
            finally:
                _DEBUG_REQUEST_ID.reset(debug_id_token)
                _RERANK_QUESTION.reset(rerank_token)
                _DOC_TARGETS.reset(targets_token)

            # We start with the raw text from the LLM
            final_answer = str(response)
            
            # 👇 FIX: Apply centralized robust regex cleaner to strip hallucinated prompt artifacts
            final_answer = clean_llm_response(final_answer)
            
            final_answer = final_answer.replace('［', '[').replace('］', ']')
            
            # --- 3. DYNAMIC CITATION REMAPPING & AUTO-HEALING ---
            sources = []
            
            # STEP A: THE PYTHON AUTO-HEALER (Matches your React logic)
            # Fix grouped citations: [Source 1, 2] -> [Source 1] [Source 2]
            def split_groups(match):
                nums = re.findall(r'\d+', match.group(0))
                return " ".join([f"[Source {n}]" for n in nums])
                
            final_answer = re.sub(
                r'\[\s*(?:Source\s*)?\d+(?:\s*(?:,|&|and)\s*(?:Source\s*)?\d+)+\s*\]', 
                split_groups, 
                final_answer, 
                flags=re.IGNORECASE
            )
            
            # Standardize ALL bracketed numbers (e.g., [ 4 ], [source 4]) to strict [Source 4]
            final_answer = re.sub(
                r'\[\s*(?:Source\s*)?(\d+)\s*\]', 
                r'[Source \1]', 
                final_answer, 
                flags=re.IGNORECASE
            )

            # STEP B: THE SEQUENCER (4, 7 -> 1, 2)
            # Extract unique IDs in the exact order they appear
            raw_citations = list(dict.fromkeys(re.findall(r'\[Source (\d+)\]', final_answer)))
            
            new_index = 1
            invalid_citations = []
            for old_id_str in raw_citations:
                old_id_int = int(old_id_str)

                # INVALID CITATION (the LLM referenced a source that was not provided):
                # remove it completely from the answer. It gets no number and no source entry,
                # so it can never crash the answer or point at another document.
                if not (1 <= old_id_int <= len(response.source_nodes)):
                    final_answer = re.sub(rf'[ \t]*\[Source {old_id_str}\]', '', final_answer)
                    invalid_citations.append(old_id_str)
                    continue

                # Valid citation: replace the old number with a UNIQUE TEMP placeholder to prevent
                # double-overwriting (e.g., if we change 4 to 1, the next loop must not change it again)
                final_answer = final_answer.replace(f'[Source {old_id_str}]', f'[__FASA_TEMP_{new_index}__]')

                node_w_score = response.source_nodes[old_id_int - 1]
                meta = node_w_score.node.metadata

                source_info = {
                    "doc_number": meta.get("doc_number", meta.get("document_number", "Unknown Doc")),
                    "sop_title": meta.get("sop_title", "Unknown SOP"),
                    "version": meta.get("version_number", "N/A"),
                    "section_id": meta.get("section_id", "N/A"),
                    # Display only: remove table-of-contents leader lines ("R ____ 23" -> "R 23") from
                    # the section name shown in the citation popup. Titles without one are unchanged.
                    "section_title": clean_section_title(meta.get("section_title", "Unknown Section")) or "Unknown Section",
                    "pages": meta.get("pages", "?"),
                    "original_filename": meta.get("original_filename", meta.get("file_name", "N/A")),
                    "sop_id": meta.get("sop_id", "N/A"),
                }

                # --- JUST-IN-TIME METADATA SYNC ---
                # Cross-reference the SQL database to ensure citations display the latest UI edits.
                if source_info["sop_id"] != "N/A":
                    try:
                        sql_doc = get_document_by_sop_id(source_info["sop_id"])
                        if sql_doc:
                            # sql_doc tuple: (sop_id, original_filename, doc_number, title, version, status, ingested_at)
                            if sql_doc[2]: source_info["doc_number"] = sql_doc[2]
                            if sql_doc[3]: source_info["sop_title"] = sql_doc[3]
                            if sql_doc[4]: source_info["version"] = sql_doc[4]
                    except Exception as e:
                        print(f"JIT Metadata Sync Failed for {source_info['sop_id']}: {e}")

                sources.append(source_info)
                new_index += 1

            if invalid_citations:
                print(f"[WARN] Removed {len(invalid_citations)} invalid citation(s) referencing non-existent sources: "
                      f"{', '.join('[Source ' + c + ']' for c in invalid_citations)} (only {len(response.source_nodes)} source(s) were provided)")

            # STEP C: CLEANUP PLACEHOLDERS
            # Swap the temporary markers back to the clean, sequenced [Source X]
            final_answer = re.sub(r'\[__FASA_TEMP_(\d+)__\]', r'[Source \1]', final_answer)

            print(f"Answer generated. Auto-healed and mapped {len(sources)} sequential citations.")
            
            return {
                "answer": final_answer,
                "sources": sources,
                "rewritten_query": rewritten_text
            }

        except RegistryUnavailableError:
            # Fail-closed: the registry could not verify the documents, so nothing was used
            return {
                "answer": REGISTRY_UNAVAILABLE_ANSWER,
                "sources": []
            }
        except Exception as e:
            print(f"Query Failed: {e}")
            import traceback
            traceback.print_exc()
            return {
                "answer": "System Error: Unable to process query.",
                "sources": []
            }

    def search(self, query_term: str) -> List[Dict[str, Any]]:
        if not query_term.strip():
            return []

        # --- 1. CONFIGURATION ---
        PUNCTUATION_SET = set(string.punctuation)

        # Comprehensive list of English "Noise" words
        stop_words = {
            # To Be / Auxiliaries
            "is", "am", "are", "was", "were", "be", "been", "being",
            "have", "has", "had", "do", "does", "did", "doing",
            "will", "would", "shall", "should", "can", "could", 
            "may", "might", "must", "ought",
            
            # Pronouns
            "i", "me", "my", "myself", "we", "us", "our", "ours", "ourselves",
            "you", "your", "yours", "yourself", "yourselves",
            "he", "him", "his", "himself", "she", "her", "hers", "herself",
            "it", "its", "itself", "they", "them", "their", "theirs", "themselves",
            
            # Articles & Determiners
            "a", "an", "the", "this", "that", "these", "those",
            
            # Prepositions & Conjunctions
            "and", "but", "if", "or", "because", "as", "until", "while",
            "of", "at", "by", "for", "with", "about", "against", "between",
            "into", "through", "during", "before", "after", "above", "below",
            "to", "from", "up", "down", "in", "out", "on", "off", "over", "under",
            "again", "further", "then", "once",
            
            # Common Adverbs & Others
            "here", "there", "when", "where", "why", "how",
            "all", "any", "both", "each", "few", "more", "most", "other", "some", "such",
            "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very",
            "just", "don", "now", "s", "t", "re", "ve", "m", "d", "ll"
        }

        ADDITIONAL_STOP_WORDS = {
        # --- 1. Expanded Prepositions & Location ---
        # Common in formal writing but usually noise for search
        "within", "without", "upon", "among", "amongst", "throughout", 
        "despite", "towards", "toward", "beside", "besides", "beyond", 
        "concerning", "regarding", "versus", "via", "per", "inside", 
        "outside", "near", "far", "amid", "amidst", "around",

        # --- 2. Logical Transitions & Connectors ---
        # SOPs use these to structure sentences ("Therefore, the user must...")
        "however", "therefore", "thus", "hence", "otherwise", "although", 
        "though", "whereas", "whenever", "wherever", "whereby", "wherein", 
        "whereupon", "unless", "except", "meanwhile", "furthermore", 
        "moreover", "nevertheless", "nonetheless", "instead", "eventually",

        # --- 3. Indefinite Pronouns & Quantifiers ---
        # These dilute the search for specific items
        "anyone", "anything", "anywhere", "anybody",
        "everyone", "everything", "everywhere", "everybody",
        "someone", "something", "somewhere", "somebody",
        "nobody", "nothing", "nowhere", "none",
        "either", "neither", "another", "plenty", "various", "amount",
        "whole", "half", "certain", "entire", "various", "several",

        # --- 4. Extremely Generic Verbs (All Tenses) ---
        # These actions are too vague to be useful keywords
        "use", "used", "using", "uses",       # "Using a beaker" -> Search "Beaker"
        "make", "made", "making", "makes",    # "Make a solution" -> Search "Solution"
        "keep", "kept", "keeping", "keeps", 
        "let", "lets", "letting", 
        "put", "putting", "puts",
        "take", "took", "taken", "taking", "takes",
        "get", "got", "getting", "gets", "gotten",
        "go", "went", "gone", "going", "goes",
        "come", "came", "coming", "comes",
        "become", "became", "becoming", "becomes",
        "seem", "seemed", "seeming", "seems",
        "look", "looked", "looking", "looks",
        "find", "found", "finding", "finds",
        "try", "tried", "trying", "tries",
        "need", "needed", "needing", "needs",
        "want", "wanted", "wanting", "wants",
        "say", "said", "saying", "says",
        "know", "knew", "known", "knowing", "knows",
        "think", "thought", "thinking", "thinks", "what",

        # --- 5. Common SOP/Document "Filler" ---
        # Words that appear in almost every document but aren't the *topic*
        "etc", "ie", "eg", "viz", "ex", "example", 
        "please", "kindly", "follow", "followed", "following", # "Following procedure" -> "Procedure"
        "ensure", "ensuring", "ensured",  # Very common in SOPs ("Ensure safety")
        "describe", "described", "describing", 
        "refer", "referred", "referring", "reference",
        "related", "relating", "relate",
        "accordance", "according",  # "In accordance with"
        "stated", "stating", "states",
        "listed", "listing", "lists",
        "include", "included", "including", "includes",
        "contain", "contained", "containing", "contains",
        "consist", "consisted", "consisting", "consists",
        "base", "based", "basing", "bases",
        "high", "low", "good", "bad", "big", "small", "main", "major", "minor",
        
        # --- 6. Time Fillers ---
        "always", "never", "often", "sometimes", "usually", "rarely",
        "daily", "weekly", "monthly", "yearly", "annually",
        "today", "yesterday", "tomorrow", "now", "then", "later", 
        "early", "soon", "already", "recently", "currently"
        }
        stop_words.update(ADDITIONAL_STOP_WORDS)
        
        # --- 2. CLEAN THE QUERY ---
        # We lowercase here for the SEARCH LOGIC, but we use Regex to match the DB
        cleaned_query = query_term.lower()
        
        for char in string.punctuation:
            cleaned_query = cleaned_query.replace(char, " ")
            
        raw_terms = cleaned_query.split()
        
        # Filter terms (assuming stop_words is defined above)
        filtered_terms = [t for t in raw_terms if t not in stop_words]
        
        if not filtered_terms:
            return []

        print(f"@@@@@@@ Keyword Search: '{filtered_terms}'")

        try:
            # Escape terms for Regex safety
            safe_terms = [re.escape(t) for t in filtered_terms]
            
            # --- THE MAGIC FIX FOR CASE SENSITIVITY ---
            # re.IGNORECASE allows "capa" (query) to match "CAPA" (database text)
            highlight_pattern = re.compile(rf"\b({'|'.join(safe_terms)})\b", re.IGNORECASE)

            # --- 3. RETRIEVE CANDIDATES ---
            active_filter = MetadataFilters(
                filters=[MetadataFilter(key="status", value="Active")]
            )

            # We use the index retriever to fetch candidates based on keyword overlap
            broad_retriever = self.index.as_retriever(
                similarity_top_k=CFG.RETRIEVAL_TOP_K_KeyTerms,
                vector_store_query_mode="hybrid", 
                alpha=CFG.RETRIEVAL_ALPHA_KeyTerms,
                filters=active_filter 
            )

            # Add Nomic prefix just in case hybrid needs it
            search_payload = f"search_query: {' '.join(safe_terms)}"
            candidate_nodes = broad_retriever.retrieve(search_payload)
            # Registry safety net: only documents that are Active in the SQLite registry
            candidate_nodes = filter_nodes_by_registry_status(candidate_nodes)

            sop_grouping = {}
            
            # 🔥 FIX 1: Track seen parent contexts to prevent Snippet Echoes
            seen_parent_contexts = set()

            # --- 4. FILTER & PROCESS ---
            for node_w_score in candidate_nodes:
                node = node_w_score.node
                meta = node.metadata
                
                # [CHANGE 1] Use correct Metadata Key
                text_to_scan = meta.get("parent_context", "")
                
                # [CHANGE 2] Fallback handling
                if not text_to_scan:
                    text_to_scan = node.text.replace("search_document: ", "")

                # [CHANGE 3] Regex Search
                if not highlight_pattern.search(text_to_scan):
                    continue 

                # --- GROUPING LOGIC ---
                sop_title = meta.get("sop_title", "Unknown SOP")
                doc_num = meta.get("document_number", "Unknown Doc")
                page_label = str(meta.get("pages", "?"))

                group_key = f"{doc_num} - {sop_title}"

                if group_key not in sop_grouping:
                    sop_grouping[group_key] = {
                        "sop_title": sop_title,
                        "doc_number": doc_num,
                        "highest_score": node_w_score.score, 
                        "pages_matched": set(),
                        "snippets": []
                    }
                
                group = sop_grouping[group_key]
                
                # Update relevance score if we found a better chunk
                if node_w_score.score > group["highest_score"]:
                    group["highest_score"] = node_w_score.score

                # 🔥 FIX 2: Integer Page Parsing for perfect Deduplication
                if page_label != "?" and page_label.strip() != "":
                    # Split comma-separated strings (e.g., "4, 5") into individual integers
                    for p in page_label.split(","):
                        p_clean = p.strip()
                        if p_clean.isdigit():
                            group["pages_matched"].add(int(p_clean))
                else:
                    if not group["pages_matched"]: 
                        group["pages_matched"].add("?")

                # 🔥 FIX 1 (Continued): The Gatekeeper for Snippets
                # We still aggregate pages above, but we skip extracting snippets if we've seen this exact text
                text_signature = f"{group_key}_{hash(text_to_scan)}"
                
                if text_signature not in seen_parent_contexts:
                    seen_parent_contexts.add(text_signature)
                    
                    # Generate Snippets
                    if len(group["snippets"]) < 3:
                        iterator = highlight_pattern.finditer(text_to_scan)
                        for m in iterator:
                            start = max(0, m.start() - 60)
                            end = min(len(text_to_scan), m.end() + 60)
                            snippet = text_to_scan[start:end].replace("\n", " ")
                            
                            formatted_snippet = f"• (Pg {page_label}) ...{snippet}..."
                            if formatted_snippet not in group["snippets"]:
                                group["snippets"].append(formatted_snippet)
                            
                            if len(group["snippets"]) >= 3: break

            # --- 5. FORMAT OUTPUT ---
            results = []
            for key, data in sop_grouping.items():
                
                # 🔥 FIX 3: Safe, pure integer sorting for pages
                valid_pages = [p for p in data["pages_matched"] if isinstance(p, int)]
                if valid_pages:
                    sorted_pages = [str(p) for p in sorted(valid_pages)]
                else:
                    sorted_pages = ["?"]
                
                results.append({
                    "SOP Title": data["sop_title"],
                    "Doc Number": data["doc_number"],
                    "Relevance": round(data["highest_score"], 3),
                    "Pages": ", ".join(sorted_pages),
                    "Snippets": "\n".join(data["snippets"])
                })
            
            # Sort by relevance
            results.sort(key=lambda x: x["Relevance"], reverse=True)
            print(f"Search Complete. Found matches in {len(results)} SOPs.")
            return results

        except RegistryUnavailableError:
            # Fail-closed: the registry could not verify the documents, so no results are shown
            return []
        except Exception as e:
            print(f"Search Failed: {e}")
            import traceback
            traceback.print_exc()
            return []