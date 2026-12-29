# FASA 1.0 — Evidence for the checks of 25 December and the fixes of 29 December

All tests used **synthetic documents** and a **disposable installation** (temporary database and data folder, and a separate, isolated Qdrant 1.20.2 container). No existing system or backup was used or changed. The build is identified in `BUILD.json`: base commit and SHA-256 of every changed file (the list of the 25 December update is kept under `update_of_25_december`). The delivery commit and the delivery zip SHA-256 are given in the delivery message.

## 1. Meaning of the source text (`1_meaning_preservation/`)

Six synthetic two-page Italian PDFs are in `synthetic_pdfs/`.

| Case | Previous version (chunk stage) | New version (chunk stage and text read back from Qdrant) |
|---|---|---|
| "2-" / "8 °C" on two lines | became "28 °C" | "2-8 °C" |
| lines "2 degC", "5 barG" (control "5 bar") | dropped | kept |
| heading "7. Allegati" + text + next page | lost | indexed |
| heading "Attachments" + text + next page | lost | indexed |
| decimals and signs (2,5 mg, 0,5 mL, ± 0,2 g, 1.000,5 g, -20 °C, 6,5-7,5) | preserved | preserved |
| reference split over two lines "PROC-" / "000123" | "PROC000123" | "PROC-000123" |
| revision history followed by section 8 | section 8 lost | history skipped, section 8 indexed |

Content integrity check:
- New version: 0 differences on the 6 synthetic PDFs and 0 differences on 47 real SOPs (no false alarms).
- With the previous cleaning rules switched back on, every case above is reported, and the signed approval is blocked until a decision is made.

Files:
- Detailed expected vs actual: `results_new_version.json` and `results_previous_version_chunk_stage.json`.
- Regression on 47 real SOPs (counts only): `regression_47_real_sops_summary.json`.

## 2. System restore (`2_system_restore/`)

15 tests, all passed. `results_new_version.json` lists expected vs actual for each test, and `evidence_files/` contains the evidence file each restore wrote.

1. Successful restore: the restored data was verified against the backup.
2. Qdrant rejects the snapshot: nothing changed, and the previous collection was kept.
3. A PDF is missing in the backup: refused before any change.
4. Database replacement fails after the new collection was accepted: all three parts rolled back and verified.
5. Live collection replacement fails: rolled back and verified.
6. Rollback impossible: the system stays locked, also after a restart. A valid restore then unlocks it.
7. Server stopped during the swap: rolled back and verified at the next start.
8. The same internal ID in two backups with different content: each restore leaves exactly that backup's revision, file and chunks.
9. Restart after success: nothing to recover. The audit trail is intact and complete.
10. A backup is refused while the system is locked: the system stays locked.
11. A rollback onto data that was already locked: the system stays locked, also after a restart.
12. Server stopped after verification: the restored data is kept.
13. The vector database starts late: recovery is postponed, then completed at the next start.
14. A restore is requested while an ingestion runs: refused (409), nothing changed.
15. An unexpected error inside the rollback: the system stays locked and a clear message is shown.

`results_previous_version.json` shows the same failure cases with the previous version:
- In test 2 the collection is gone.
- In test 4 the new collection is left next to the previous registry.

## 3. Approval, PDF view, lock (`3_api_tests/results.json`)

8 checks, all passed:
- the content check is shown in the review window;
- approval without a decision is refused (409) and nothing changes;
- confirm leads to Active, and exclude leads to Failed (in both stores);
- a refusal after the signature applies no decision;
- a later "exclude" overrides an earlier, unfinished confirmation;
- the original PDF is shown to reviewers only;
- the maintenance lock blocks chat and upload, while sign-in still works;
- audit completeness is reported.

## 4. Audit trail (`4_audit_trail/`)

- `event_reference_from_code.json`: all 54 event actions written by the code, with category, trigger, content and code location. Appendix C of the Technical Architecture was generated from this list.
- `previous_appendix_c_names_mapping.json`: the 15 names of the previous Appendix C that the code does not write, each with the event it actually records.
- `sample_audit_records.json` and `../2_system_restore/sample_restore_audit_records.json`: complete sample records (all fields, including the hash) from the test runs.
- Completeness is checked independently of the chain. After the newest record was deleted directly in the database file, the chain was still "intact", but the trail was reported INCOMPLETE (see `3_api_tests`).

## 5. Earlier suites (`5_regression_suites_summary.json`)

All suites passed, except the 2 expected differences in the rerank suite: that suite checks the old default setting, and the setting is now on by default.

## 6. Full Re-Index and words split across line breaks (`6_full_reindex_and_split_words/`)

Four synthetic English PDFs are in `synthetic_pdfs/`. The tests used the real ingestion, an isolated Qdrant and the real API.

Full Re-Index (`full_reindex_results_new_version.json`), all passed:
0. Setup: 3 SOPs approved (one title corrected by QA), one SOP withdrawn (Inactive).
1. Full Re-Index: registry identical before and after (corrected title kept, withdrawn SOP still Inactive); vector store statuses equal the registry.
2. Signing the review window after the re-index: nothing changes; no approval is repeated (SOP_APPROVED 3 → 3).
3. Content difference on the withdrawn SOP: Pending Review, shown as "returns to Inactive on approval"; Inactive again after signing.
4. Re-index interrupted, then run again: nothing lost; everything restored by the next run.
5. New document during a Full Re-Index: normal approval (Pending Review, Active after signing); approved documents unchanged.

`full_reindex_results_previous_version.json`: the previously delivered version reproduces the reported problem (corrected title lost, every document in Pending Review, signing approved all of them again: SOP_APPROVED 3 → 6).

Split words (`split_words_results_*.json`): with the new version "calibra-tion" and "investiga-tion" are indexed as "calibration" and "investigation", while "quality-related", "2-8 °C", "PROC-000123", "Social-Media", "Non-conformities" and "face-to-face" are unchanged; content check passed. The previous version kept "calibra-tion" and "investiga-tion".

`regression_47_real_sops_summary.json`: 47 real SOPs, previous vs new version: 31 identical, 16 changed only in table cells ("so- called" → "so-called"); content check 0 differences.

