import os
import json
import time
from src.ingestion import IngestionPipeline
from src.indexing import IndexingPipeline
from src.config import CFG

from src.auth.database import get_all_documents, get_document_by_sop_id, get_documents_by_doc_number, update_document_metadata, change_document_status

# Paths
STATUS_FILE = os.path.join(CFG.DATA_DIR, "ingest_status.json")

def update_ui_status(progress: int, message: str):
    """
    Writes to the shared JSON file so the React Frontend sees the progress.
    """
    try:
        with open(STATUS_FILE, "w") as f:
            json.dump({
                "state": "running", 
                "message": message, 
                "progress": progress
            }, f)
    except Exception as e:
        print(f"⚠️ Status update failed: {e}")

def _mark_ingestion_failed(sop_id: str, filename: str, original_filename: str, reason: str, audit_context=None):
    """
    SAFETY NET: a document that produced no usable content is set to 'Failed' (never left
    in 'Pending', where it would be retried on every ingestion and block the review), and
    the reason is recorded in the audit trail. 'Failed' documents are never retrievable;
    the review window only acknowledges them; they are removed by deleting them.
    """
    print(f"   ❌ {filename} ({original_filename}) -> Failed: {reason}")
    try:
        change_document_status(sop_id, "Failed")
    except Exception as e:
        print(f"   ⚠️ Could not set {filename} to Failed: {e}")
    try:
        from src.audit.logger import log_audit_event
        ctx = audit_context or {}
        log_audit_event(
            event_category="INGESTION",
            event_action="SOP_INGESTION_FAILED",
            user_id=ctx.get("user_id"),
            user_role=ctx.get("user_role"),
            ip_address=ctx.get("ip_address"),
            device_info=ctx.get("device_info"),
            details={
                "sop_id": sop_id,
                "original_filename": original_filename,
                "status": "Failed",
                "reason": reason,
            },
        )
    except Exception as e:
        print(f"   ⚠️ Could not write the ingestion failure to the audit trail: {e}")


def _restore_approved_status(sop_id: str, approved_status: str, integrity_report: dict, index_pipe) -> str:
    """
    After a Full Re-Index of an approved document: gives it back its approved status (vector store
    first, then registry), unless its content check reports differences (or could not run): then it
    goes to Pending Review for the reviewer, and the signed approval returns it to the remembered status.
    The registry metadata is not changed. Returns the document's status.
    """
    from src.ingestion import reindex_state
    if integrity_report.get("status") == "ok":
        try:
            from qdrant_client.http import models as rest_models
            index_pipe.db_manager.client.set_payload(
                collection_name=CFG.COLLECTION_NAME,
                payload={"status": approved_status},
                points=rest_models.Filter(must=[rest_models.FieldCondition(
                    key="sop_id", match=rest_models.MatchValue(value=sop_id))]),
            )
            change_document_status(sop_id, approved_status)
            reindex_state.forget(sop_id)
            return approved_status
        except Exception as e:
            print(f"   ⚠️ Approved status could not be restored for {sop_id} ({e}); the document goes to Pending Review.")
    change_document_status(sop_id, "PendingReview")
    return "PendingReview"


def _run_content_integrity_check(file_path: str, sop_id: str, chunk_count: int, index_pipe) -> dict:
    """Runs and stores the content integrity check of one indexed document (never raises)."""
    from src.ingestion import content_integrity
    try:
        client = index_pipe.db_manager.client
    except Exception as e:
        client = None
        print(f"   ⚠️ Content integrity check: no vector database client ({e})")
    report = content_integrity.run_check(file_path, sop_id, chunk_count, client, CFG.COLLECTION_NAME)
    try:
        content_integrity.save_report(sop_id, report)
    except Exception as e:
        # Without a stored report the document counts as "not checked" and must be compared
        # with the PDF before it can be approved.
        print(f"   ⚠️ Content integrity report could not be saved for {sop_id}: {e}")
    if report.get("status") == "ok":
        print(f"   🔎 Content integrity: OK ({report.get('values_checked')} values, {report.get('lines_checked')} lines checked)")
    else:
        print(f"   🔎 Content integrity: {report.get('findings_total')} difference(s) to review before approval")
    return report


def run_ingestion_pipeline(data_dir=CFG.DATA_DIR, incremental=True, rag_engine_instance=None, audit_context=None):
    """
    The Main Worker Function.
    Args:
        incremental (bool): If True, skips files present in history.
        incremental (False): Wipes DB and starts fresh.
    """
    print(f">>> Starting Pipeline. Incremental={incremental}")
    update_ui_status(5, "Initializing Pipelines...")

    # 1. Initialize Pipelines
    try:
        ingest_pipe = IngestionPipeline()
        
        # 👇 PASS THE ENGINE HERE
        index_pipe = IndexingPipeline(rag_engine=rag_engine_instance) 
        
    except Exception as e:
        print(f"❌ Pipeline Init Failed: {e}")
        raise e

    # 2. DISASTER RECOVERY (Full Wipe Logic)
    if not incremental:
        print("⚠️ TRIGGERING FULL SYSTEM WIPE")
        update_ui_status(10, "Wiping Database...")
        
        try:
            # Wipe Qdrant Collection
            client = index_pipe.db_manager.client
            client.delete_collection(CFG.COLLECTION_NAME)
            print("   ✅ Vector Collection Deleted")
            
            # Re-create it immediately so it's ready for use
            index_pipe.db_manager.ensure_collection_exists()
            print("   ✅ Vector Collection Re-created")

            time.sleep(1) # Give DB a moment to breathe

            # DOCUMENT CONTROL: the registry is NOT reset. Approved documents (Active / Inactive)
            # keep their status, approved metadata and history; only their search data is rebuilt
            # below. (Documents whose deletion was started are skipped below.)
            
        except Exception as e:
            print(f"❌ Wipe Failed: {e}")
            raise e

    # 3. Scan Directory & Determine Files to Process
    if not os.path.exists(data_dir):
        print(f"❌ Data directory missing: {data_dir}")
        return

    docs = get_all_documents()
    files_to_process = []
    
    if incremental:
        for doc in docs:
            # doc is: sop_id, original_filename, doc_number, title, version, status, ingested_at, file_hash
            if doc[5] == "Pending":
                files_to_process.append(f"{doc[0]}.pdf")
    else:
        for doc in docs:
            if doc[5] == "Deleting":
                continue  # deletion started but not finished: must not come back
            files_to_process.append(f"{doc[0]}.pdf")

    total_files = len(files_to_process)
    
    if total_files == 0:
        print("✅ System is up to date.")
        update_ui_status(100, "System Up to Date")
        return

    print(f">>> Found {total_files} files to process.")
    update_ui_status(15, f"Starting ingestion of {total_files} files...")

    # 5. Processing Loop
    for i, filename in enumerate(files_to_process):
        current_step = i + 1
        
        # Calculate the starting percentage for this specific file (starts from 20%)
        base_percent = 20 + int((i / total_files) * 70)
        
        # Calculate how much total progress this single file represents
        file_weight = int(70 / total_files)
        
        file_path = os.path.join(data_dir, filename)
        sop_id = filename.replace(".pdf", "")
        
        doc_info = get_document_by_sop_id(sop_id)
        if not doc_info:
            print(f"   ⚠️ Skipping {filename}: not in database.")
            continue
            
        original_filename = doc_info[1]

        # FULL RE-INDEX OF AN APPROVED DOCUMENT: its approved metadata and status are kept.
        # The status is remembered first (survives an interrupted run) and given back after re-indexing.
        from src.ingestion import reindex_state
        remembered_status = reindex_state.get(sop_id) if not incremental else None
        approved_status = doc_info[5] if doc_info[5] in reindex_state.APPROVED_STATUSES else remembered_status
        keep_approval = (not incremental) and approved_status in reindex_state.APPROVED_STATUSES
        if keep_approval:
            reindex_state.remember(sop_id, approved_status)
        
        try:
            # A. Ingest (Parse PDF -> Nodes) - ~10% of the file's workload
            update_ui_status(base_percent + int(file_weight * 0.1), f"Parsing text ({current_step}/{total_files}): {original_filename}")
            nodes = ingest_pipe.run(file_path)
            
            if nodes:
                # Extract Top-Level Metadata
                extracted_doc_num = nodes[0].metadata.get("document_number", "Unknown Doc")
                extracted_version = nodes[0].metadata.get("version_number", "v1.0")
                extracted_title = nodes[0].metadata.get("sop_title", "Unknown Title")

                # --- FIX 2: TITLE FALLBACK OVERRIDE ---
                # If the title fell back to the 10-digit ID (because it's just numbers), or is unknown, 
                # force it to use the human-readable original filename instead.
                if not extracted_title or extracted_title.isdigit() or extracted_title == "Unknown Title":
                    extracted_title = original_filename.replace(".pdf", "").replace("_", " ")

                if keep_approval:
                    # The approved (and possibly manually corrected) metadata is kept: the values
                    # read again from the PDF are not used for an approved document.
                    extracted_doc_num = doc_info[2] or extracted_doc_num
                    extracted_title = doc_info[3] or extracted_title
                    extracted_version = doc_info[4] or extracted_version
                    for node in nodes:
                        node.metadata["document_number"] = extracted_doc_num
                        node.metadata["version_number"] = extracted_version

                # --- FIX 1: VERSION COLLISION OVERRIDE ---
                # Only run collision logic if we actually know what the document is.
                # (Not for an approved document being re-indexed: it is not a new version.)
                if extracted_doc_num != "Unknown Doc" and not keep_approval:
                    siblings = get_documents_by_doc_number(extracted_doc_num)
                    exact_match = any(sib[1] == extracted_version and sib[0] != sop_id for sib in siblings)
                    
                    if exact_match:
                        print(f"   ⚠️ Duplicate version {extracted_version} for {extracted_doc_num}. Rejecting.")
                        update_document_metadata(sop_id, extracted_doc_num, extracted_title, extracted_version, "Rejected")
                        continue
                
                # Inject mapped metadata
                for node in nodes:
                    node.metadata["sop_id"] = sop_id
                    node.metadata["original_filename"] = original_filename
                    node.metadata["file_name"] = filename
                    node.metadata["sop_title"] = extracted_title # Ensure the overridden title goes to Qdrant
                # # Extract Top-Level Metadata
                # extracted_doc_num = nodes[0].metadata.get("document_number", "Unknown Doc")
                # extracted_version = nodes[0].metadata.get("version_number", "v1.0")
                # extracted_title = nodes[0].metadata.get("sop_title", "Unknown Title")
                
                # # Check Version Collision
                # siblings = get_documents_by_doc_number(extracted_doc_num)
                # exact_match = any(sib[1] == extracted_version and sib[0] != sop_id for sib in siblings)
                
                # if exact_match:
                #     print(f"   ⚠️ Duplicate version {extracted_version} for {extracted_doc_num}. Rejecting.")
                #     update_document_metadata(sop_id, extracted_doc_num, extracted_title, extracted_version, "Rejected")
                #     continue
                
                # # Inject mapped metadata
                # for node in nodes:
                #     node.metadata["sop_id"] = sop_id
                #     node.metadata["original_filename"] = original_filename
                #     node.metadata["file_name"] = filename

                # =================================================================
                # NEW FEATURE: SAVE NODES TO TXT FILE
                # =================================================================
                from src.auth.database import get_config as _get_config
                _debug_save = (_get_config('debug_save_chunks') or 'true').lower() == 'true'
                if _debug_save:
                    # Route GP pipeline output to separate subdirectory
                    is_gp_pipeline = any(
                        n.metadata.get("section_id", "").startswith("gp-")
                        for n in nodes
                    )
                    if is_gp_pipeline:
                        export_dir = os.path.join(CFG.INGESTION_DEBUG_DIR, "gp")
                    else:
                        export_dir = CFG.INGESTION_DEBUG_DIR
                    os.makedirs(export_dir, exist_ok=True)
                    txt_path = os.path.join(export_dir, f"{sop_id}.txt")
                    
                    with open(txt_path, "w", encoding="utf-8") as txt_file:
                        metadata_keys = ['chunk_id', 'chunk_type', 'section_id', 'section_title', 'level', 'pages', 'file_name', 'original_filename', 'sop_id', 'sop_title', 'document_number', 'version_number']
                        
                        current_section_id = None
                        pending_parent_context = ""
                        
                        # Helper function to write the parent context once per group
                        def flush_parent_context():
                            if pending_parent_context:
                                txt_file.write("\n" + "▼"*80 + "\n")
                                txt_file.write(f"   [SHARED PARENT CONTEXT FOR SECTION: {current_section_id}]\n")
                                txt_file.write("▲"*80 + "\n")
                                txt_file.write(pending_parent_context.strip() + "\n")
                                txt_file.write("="*80 + "\n\n")

                        for n_idx, node in enumerate(nodes):
                            meta = node.metadata
                            section_id = meta.get("section_id", "Unknown")
                            chunk_type = meta.get("chunk_type", "standard")
                            
                            # If we moved to a new section, flush the previous parent context
                            if section_id != current_section_id:
                                flush_parent_context()
                                current_section_id = section_id
                                # Only queue parent context if the new items are children
                                pending_parent_context = meta.get("parent_context", "") if chunk_type == "child" else ""

                            # --- CHUNK HEADER ---
                            txt_file.write(f"\n{'='*80}\n")
                            txt_file.write(f"--- CHUNK {n_idx + 1} | TYPE: {chunk_type.upper()} ---\n")
                            txt_file.write(f"{'='*80}\n")
                            
                            # --- METADATA ASCII TABLE ---
                            txt_file.write(f"+{'-'*17}+{'-'*60}+\n")
                            txt_file.write(f"| {'METADATA KEY':<15} | {'VALUE'} \n")
                            txt_file.write(f"+{'-'*17}+{'-'*60}+\n")
                            
                            for key in metadata_keys:
                                # Remove newlines from metadata values to prevent breaking the table
                                val = str(meta.get(key, 'N/A')).replace('\n', ' ')
                                txt_file.write(f"| {key:<15} | {val}\n")
                                
                            txt_file.write(f"+{'-'*17}+{'-'*60}+\n\n")
                            
                            # --- MAIN TEXT ---
                            txt_file.write("--- MAIN TEXT ---\n")
                            txt_file.write(node.text.strip() + "\n\n")
                            
                        # End of loop: flush the final parent context if one was pending at the end of the file
                        flush_parent_context()

                    print(f"   💾 Saved {len(nodes)} formatted nodes to: {txt_path}")
                # =================================================================

                # B. Index (Embed Nodes -> Qdrant) - ~30% into the file's workload before the heavy lifting starts
                update_ui_status(base_percent + int(file_weight * 0.3), f"Embedding {len(nodes)} chunks ({current_step}/{total_files}): {original_filename}")
                result_index = index_pipe.run(nodes)
                
                if result_index:
                    # CONTENT INTEGRITY CHECK: the values and lines of the PDF pages are compared
                    # with the text actually stored in the vector database for this document.
                    # Differences block the signed approval until the reviewer has compared them
                    # with the PDF (metadata review window).
                    integrity_report = _run_content_integrity_check(file_path, sop_id, len(nodes), index_pipe)

                    # =================================================================
                    # APPROVAL GATE: ingestion NEVER activates a document.
                    # Its chunks were stored as 'PendingReview' (excluded from all AI
                    # retrieval) and the registry is set to 'PendingReview' too.
                    # The document becomes Active — and older versions are superseded —
                    # only when its metadata is approved with an electronic signature
                    # (PUT /sops/metadata in main.py). Until then, the currently approved
                    # version of the SOP (if any) stays available unchanged.
                    # =================================================================
                    if keep_approval:
                        final_status = _restore_approved_status(sop_id, approved_status, integrity_report, index_pipe)
                    else:
                        update_document_metadata(sop_id, extracted_doc_num, extracted_title, extracted_version, "PendingReview")
                        final_status = "PendingReview"

                    if audit_context:
                        from src.audit.logger import log_audit_event
                        indexed_details = {
                            "doc_number": extracted_doc_num,
                            "title": extracted_title,
                            "version_parsed": extracted_version,
                            "sop_id": sop_id,
                            "status": final_status
                        }
                        if keep_approval:
                            indexed_details["full_reindex"] = {
                                "approved_status_before": approved_status,
                                "status_after": final_status,
                                "metadata": "approved document number, title and version kept",
                            }
                        # Traceability: recorded only for documents structured by the repair-mode fallback
                        if nodes[0].metadata.get("structure_repair"):
                            indexed_details["structure_repair"] = nodes[0].metadata["structure_repair"]
                        indexed_details["content_integrity"] = {
                            "status": integrity_report.get("status"),
                            "values_checked": integrity_report.get("values_checked"),
                            "lines_checked": integrity_report.get("lines_checked"),
                            "differences": integrity_report.get("findings_total"),
                        }
                        log_audit_event(
                            event_category="INGESTION",
                            event_action="SOP_INDEXED",
                            user_id=audit_context.get("user_id"),
                            user_role=audit_context.get("user_role"),
                            ip_address=audit_context.get("ip_address"),
                            device_info=audit_context.get("device_info"),
                            details=indexed_details
                        )

                    update_ui_status(base_percent + file_weight, f"Saved ({current_step}/{total_files}): {original_filename}")
                    if final_status == "PendingReview":
                        print(f"   ✅ Indexed: {filename} ({original_filename}) -> PendingReview (awaiting signed metadata approval)")
                    else:
                        print(f"   ✅ Re-indexed: {filename} ({original_filename}) -> {final_status} (approved status and metadata kept)")
                else:
                    print(f"   ⚠️ Indexing returned None for {filename}")
                    _mark_ingestion_failed(sop_id, filename, original_filename,
                                           "The document's content could not be stored in the vector database.",
                                           audit_context)
            else:
                print(f"   ⚠️ No content extracted from {filename}")
                _mark_ingestion_failed(sop_id, filename, original_filename,
                                       "No text could be extracted from the document (e.g. unreadable scanned pages "
                                       "or a processing error). Delete it and upload a readable PDF.",
                                       audit_context)

        except Exception as e:
            print(f"   ❌ Failed to process {filename}: {e}")
            import traceback
            traceback.print_exc()
            _mark_ingestion_failed(sop_id, filename, original_filename, f"Processing error: {e}", audit_context)
            continue
        finally:
            # release the source text kept for the content integrity check
            from src.ingestion import content_integrity as _content_integrity
            _content_integrity.take_source(file_path)

    # 6. Finalize
    print(">>> Ingestion Complete.")
    update_ui_status(100, "Ingestion Complete")