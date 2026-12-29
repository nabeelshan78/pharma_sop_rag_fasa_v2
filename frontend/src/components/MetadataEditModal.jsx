import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { Edit3, FileText, Settings, Layers, PenTool, ShieldCheck, AlertTriangle, CheckCircle2, ExternalLink } from 'lucide-react';
import { updateSopsMetadata, openSopPdf } from '../services/api';
import GmpSignatureModal from './GmpSignatureModal';
import toast from 'react-hot-toast';

/**
 * Post-ingestion "Verify Extracted Metadata" window — the APPROVAL GATE.
 *
 * Newly ingested documents are in 'PendingReview' and cannot be retrieved by the AI.
 * They become Active only when their metadata is approved here with an electronic
 * signature (User ID + password + justification), which the backend verifies.
 *
 * This window CANNOT be dismissed: there is no close (X) button, no "Skip" option,
 * no Escape-key or backdrop-click handling. Until it is signed, the review stays pending
 * on the server and this window re-opens every time SOP Management is visited.
 */

// Status tag shown per document, so the reviewer sees what signing will do
const STATUS_TAGS = {
  PendingReview: { label: 'Pending Review — activated on approval', cls: 'bg-indigo-500/10 text-indigo-300 border-indigo-500/30' },
  Active: { label: 'Active', cls: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30' },
  Inactive: { label: 'Inactive', cls: 'bg-slate-500/10 text-slate-300 border-slate-500/30' },
  Rejected: { label: 'Rejected — duplicate version (will not be activated)', cls: 'bg-yellow-500/10 text-yellow-300 border-yellow-500/30' },
  Failed: { label: 'Failed processing (will not be activated)', cls: 'bg-rose-500/10 text-rose-300 border-rose-500/30' },
};
// MANDATORY METADATA — mirrors the backend check in PUT /sops/metadata (_metadata_problems).
// The backend is authoritative; this only shows problems early and blocks signing.
const APPROVABLE_STATUSES = ['PendingReview', 'Active', 'Inactive']; // Failed/Rejected are only acknowledged
const PLACEHOLDER_VALUES = new Set([
  '', 'unknown', 'unknown doc', 'unknown document', 'unknown title', 'unknown sop',
  'untitled', '-', '--', '---', 'n/a', 'na', 'n.a.', 'none', 'null', 'tbd', '?'
]);
const fieldValue = (row, primary, fallback) => String(row[primary] ?? row[fallback] ?? '');

const metadataProblems = (row) => {
  const dn = fieldValue(row, 'document_number', 'doc_number').trim();
  const t = fieldValue(row, 'document_title', 'title').trim();
  const v = fieldValue(row, 'version_number', 'version').trim();
  const problems = {};
  if (PLACEHOLDER_VALUES.has(dn.toLowerCase()) || !/[A-Za-z0-9]/.test(dn)) problems.doc_number = 'Document number is required';
  else if (dn.length > 100) problems.doc_number = 'Max 100 characters';
  if (PLACEHOLDER_VALUES.has(t.toLowerCase()) || !/[\p{L}\p{N}_]/u.test(t)) problems.title = 'Document title is required';
  else if (t.length > 300) problems.title = 'Max 300 characters';
  // Version is free text (e.g. 0.4, 0-6, Rev. B) but must be filled in.
  if (PLACEHOLDER_VALUES.has(v.toLowerCase()) || !/[\p{L}\p{N}]/u.test(v)) problems.version = 'Version is required';
  else if (v.length > 50) problems.version = 'Max 50 characters';
  return problems;
};

// CONTENT INTEGRITY — mirrors the backend rule in PUT /sops/metadata: a document whose indexed
// text differs from its PDF (or could not be checked) needs the reviewer's decision before signing.
const hasContentDifferences = (row) =>
  row.status === 'PendingReview' && row.content_integrity && row.content_integrity.status !== 'ok';
// A decision is required unless one was already signed in an earlier (unfinished) review.
const needsContentDecision = (row) => hasContentDifferences(row) && !row.content_integrity.review_decision;

const FINDING_LABELS = { VALUE: 'Value', TEXT: 'Text line', CHUNKS: 'Stored chunks', CHECK_ERROR: 'Check' };

const MetadataEditModal = ({ open, sops, onFinalized }) => {
  const [formData, setFormData] = useState([]);
  const [saving, setSaving] = useState(false);
  const [signOpen, setSignOpen] = useState(false);
  const [contentDecisions, setContentDecisions] = useState({}); // sop_id -> 'confirmed' | 'excluded'

  useEffect(() => {
    if (open && sops) {
      setFormData(sops.map(s => ({ ...s })));
      setSignOpen(false);
      setSaving(false);
      setContentDecisions({});
    }
  }, [open, sops]);

  const handleOpenPdf = async (sopId, page) => {
    try {
      await openSopPdf(sopId, page);
    } catch (err) {
      console.error(err);
      toast.error('The PDF could not be opened.');
    }
  };

  if (!open) return null;

  const handleChange = (index, field, value) => {
    const newData = [...formData];
    newData[index][field] = value;
    setFormData(newData);
  };

  const isApprovable = (row) => APPROVABLE_STATUSES.includes(row.status);

  // A row must have valid metadata if it is being approved (PendingReview), or if it is an
  // already approved document whose metadata was changed. Failed/Rejected rows are read-only.
  const rowNeedsCheck = (row, idx) => {
    if (!isApprovable(row)) return false;
    if (row.status === 'PendingReview') return true;
    const orig = (sops && sops[idx]) || {};
    return ['document_number', 'document_title', 'version_number'].some(
      k => String(row[k] ?? '').trim() !== String(orig[k] ?? '')
    );
  };

  const isExcluded = (row) => contentDecisions[row.sop_id] === 'excluded';
  const problemsByRow = formData.map((row, idx) => (rowNeedsCheck(row, idx) && !isExcluded(row) ? metadataProblems(row) : {}));
  const invalidCount = problemsByRow.filter(p => Object.keys(p).length > 0).length;
  const undecidedCount = formData.filter(row => needsContentDecision(row) && !contentDecisions[row.sop_id]).length;

  // Values exactly as entered (trimmed). No placeholder values are invented: missing
  // metadata must be filled in by the reviewer (the backend rejects it otherwise).
  const buildUpdates = () => formData.map(f => ({
    sop_id: f.sop_id,
    doc_number: fieldValue(f, 'document_number', 'doc_number').trim(),
    title: fieldValue(f, 'document_title', 'title').trim(),
    version: fieldValue(f, 'version_number', 'version').trim()
  }));

  // Opens the electronic signature dialog on top of this window (this window stays open).
  const handleRequestSignature = () => {
    if (saving) return;
    if (invalidCount > 0) {
      toast.error("Please fill in the highlighted metadata fields before signing.");
      return;
    }
    if (undecidedCount > 0) {
      toast.error("Please compare the listed content differences with the PDF and choose an option for each document.");
      return;
    }
    setSignOpen(true);
  };

  // Called by GmpSignatureModal after the password was verified.
  // The backend re-verifies the same credentials before saving anything.
  const handleSignedFinalize = async (justification, credentials) => {
    if (!credentials || !credentials.username || !credentials.password) {
      toast.error("An electronic signature is required to accept the metadata.");
      return;
    }

    setSaving(true);
    try {
      const decisions = formData
        .filter(row => hasContentDifferences(row) && contentDecisions[row.sop_id])
        .map(row => ({ sop_id: row.sop_id, decision: contentDecisions[row.sop_id] }));
      const result = await updateSopsMetadata(buildUpdates(), {
        username: credentials.username,
        password: credentials.password,
        justification
      }, decisions);
      toast.success("Metadata approved and signed successfully");
      // e.g. a version approved as Inactive because its order against the active version is unclear
      (result?.notices || []).forEach((notice) => toast(notice, { icon: '⚠️', duration: 15000 }));
      setSignOpen(false);
      if (onFinalized) onFinalized();
    } catch (err) {
      console.error(err);
      const detail = err.response?.data?.detail;
      toast.error(typeof detail === 'string' && detail ? detail : "Failed to finalize metadata. Please try again.");
    } finally {
      setSaving(false);
    }
  };

  const docCount = formData.length;

  return (
    <>
      {createPortal(
        <div className="fixed inset-0 z-[9998] flex items-center justify-center p-4 bg-[#0B0F19]/80 backdrop-blur-md animate-fade-in">
          <div className="bg-[#1C2333] border border-slate-700/50 rounded-3xl w-full max-w-5xl shadow-2xl overflow-hidden animate-slide-up flex flex-col max-h-[90vh]">
            {/* Header (no close button: this window can only be left by signing) */}
            <div className="relative overflow-hidden bg-gradient-to-r from-indigo-900/40 via-[#1C2333] to-[#1C2333] p-8 border-b border-slate-800">
              <div className="absolute top-0 left-0 w-1 h-full bg-indigo-500 shadow-[0_0_20px_rgba(99,102,241,0.5)]"></div>
              <div className="flex gap-5 items-center">
                <div className="p-4 bg-indigo-500/10 rounded-2xl shadow-inner border border-indigo-500/20 text-indigo-400">
                  <Edit3 size={28} />
                </div>
                <div>
                  <h2 className="text-2xl font-bold text-white tracking-tight mb-1">Verify Extracted Metadata</h2>
                  <p className="text-slate-400 text-sm">Please review and correct any incorrectly extracted metadata, then sign to approve it. Documents stay in Pending Review and cannot be retrieved by the AI until approved.</p>
                </div>
              </div>
            </div>

            {/* Body Form */}
            <div className="flex-1 overflow-y-auto p-8 custom-scrollbar">
              <div className="space-y-6">
                {formData.map((row, idx) => {
                  const problems = problemsByRow[idx] || {};
                  const readOnly = saving || !isApprovable(row);
                  const inputCls = (hasError) => `w-full bg-[#1C2333] border rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] outline-none transition-all placeholder:text-slate-600 disabled:opacity-60 ${hasError ? 'border-rose-500 focus:ring-rose-500/30 focus:border-rose-500' : 'border-slate-700 focus:ring-indigo-500/30 focus:border-indigo-500'}`;
                  return (
                  <div key={idx} className={`bg-[#151A28] border rounded-2xl p-6 shadow-inner transition-colors ${Object.keys(problems).length ? 'border-rose-500/50' : 'border-slate-800 hover:border-slate-700'}`}>
                    <div className="flex items-center gap-3 mb-5 pb-4 border-b border-slate-800/60">
                      <FileText size={18} className="text-slate-500 flex-shrink-0" />
                      <span className="text-sm font-semibold text-slate-300 truncate" title={row.original_filename}>{row.original_filename}</span>
                      {row.status && (
                        <span className={`ml-auto flex-shrink-0 text-[10px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-full border ${(STATUS_TAGS[row.status] || STATUS_TAGS.Inactive).cls}`}>
                          {row.status === 'PendingReview' && row.previous_status
                            ? `Pending Review — returns to ${row.previous_status} on approval`
                            : (STATUS_TAGS[row.status] || { label: row.status }).label}
                        </span>
                      )}
                    </div>

                    <div className="grid grid-cols-1 md:grid-cols-12 gap-6">
                      {/* Doc Number */}
                      <div className="md:col-span-3">
                        <label className="block text-[11px] font-bold text-slate-500 uppercase tracking-widest mb-2 flex items-center gap-2">
                          <Settings size={12} /> Doc Number
                        </label>
                        <input
                          type="text"
                          value={row.document_number || row.doc_number || ''}
                          onChange={(e) => handleChange(idx, 'document_number', e.target.value)}
                          disabled={readOnly}
                          className={inputCls(!!problems.doc_number)}
                          placeholder="e.g. SOP-123"
                        />
                        {problems.doc_number && <p className="mt-1.5 text-[11px] font-semibold text-rose-400">{problems.doc_number}</p>}
                      </div>

                      {/* Title */}
                      <div className="md:col-span-7">
                        <label className="block text-[11px] font-bold text-slate-500 uppercase tracking-widest mb-2 flex items-center gap-2">
                          <FileText size={12} /> Document Title
                        </label>
                        <input
                          type="text"
                          value={row.document_title || row.title || ''}
                          onChange={(e) => handleChange(idx, 'document_title', e.target.value)}
                          disabled={readOnly}
                          className={inputCls(!!problems.title)}
                          placeholder="e.g. Quality Assurance Guidelines"
                        />
                        {problems.title && <p className="mt-1.5 text-[11px] font-semibold text-rose-400">{problems.title}</p>}
                      </div>

                      {/* Version */}
                      <div className="md:col-span-2">
                        <label className="block text-[11px] font-bold text-slate-500 uppercase tracking-widest mb-2 flex items-center gap-2">
                          <Layers size={12} /> Version
                        </label>
                        <input
                          type="text"
                          value={row.version_number || row.version || ''}
                          onChange={(e) => handleChange(idx, 'version_number', e.target.value)}
                          disabled={readOnly}
                          className={inputCls(!!problems.version)}
                          placeholder="e.g. 1.0"
                        />
                        {problems.version && <p className="mt-1.5 text-[11px] font-semibold text-rose-400">{problems.version}</p>}
                      </div>
                    </div>

                    {/* Content integrity: PDF text compared with the text stored for the AI */}
                    {row.status === 'PendingReview' && row.content_integrity && (
                      row.content_integrity.status === 'ok' ? (
                        <p className="mt-5 text-xs text-emerald-300/90 flex items-center gap-2">
                          <CheckCircle2 size={14} className="flex-shrink-0" />
                          Content check passed: the values and text lines of the PDF were found unchanged in the indexed text
                          {row.content_integrity.values_checked != null ? ` (${row.content_integrity.values_checked} values, ${row.content_integrity.lines_checked} lines checked)` : ''}.
                        </p>
                      ) : (
                        <div className={`mt-5 rounded-xl border p-4 ${contentDecisions[row.sop_id] ? 'border-slate-700 bg-[#1C2333]' : 'border-amber-500/50 bg-amber-500/5'}`}>
                          <div className="flex items-start gap-2 mb-3">
                            <AlertTriangle size={16} className="text-amber-400 flex-shrink-0 mt-0.5" />
                            <div className="flex-1">
                              <p className="text-sm font-semibold text-amber-200">
                                Content check: {row.content_integrity.findings_total} difference{row.content_integrity.findings_total === 1 ? '' : 's'} between the PDF and the indexed text
                              </p>
                              <p className="text-xs text-slate-400 mt-0.5">
                                Compare each excerpt with the PDF before signing. A difference can change an instruction (e.g. a range, a unit or a value).
                              </p>
                            </div>
                            <button
                              type="button"
                              onClick={() => handleOpenPdf(row.sop_id)}
                              className="flex-shrink-0 text-xs font-semibold text-indigo-300 hover:text-indigo-200 flex items-center gap-1"
                            >
                              <ExternalLink size={13} /> Open PDF
                            </button>
                          </div>
                          <ul className="space-y-2 max-h-60 overflow-y-auto custom-scrollbar pr-1">
                            {(row.content_integrity.findings || []).map((f) => (
                              <li key={f.id} className="rounded-lg bg-[#151A28] border border-slate-800 p-3 text-xs">
                                <div className="flex items-center gap-2 mb-1">
                                  <span className="font-bold text-amber-300">{FINDING_LABELS[f.kind] || f.kind}{f.expected ? `: ${f.expected}` : ''}</span>
                                  {f.page && (
                                    <button type="button" onClick={() => handleOpenPdf(row.sop_id, f.page)}
                                      className="ml-auto text-indigo-300 hover:text-indigo-200 flex items-center gap-1">
                                      <ExternalLink size={12} /> PDF page {f.page}
                                    </button>
                                  )}
                                </div>
                                <p className="text-slate-400">{f.message}</p>
                                {f.pdf_excerpt && <p className="mt-1 text-slate-300"><span className="text-slate-500 font-semibold">PDF: </span>{f.pdf_excerpt}</p>}
                                {(f.kind === 'VALUE' || f.kind === 'TEXT') && (
                                  <p className="mt-0.5 text-slate-300"><span className="text-slate-500 font-semibold">Indexed: </span>{f.indexed_excerpt || 'not found'}</p>
                                )}
                              </li>
                            ))}
                            {row.content_integrity.findings_total > (row.content_integrity.findings || []).length && (
                              <li className="text-xs text-slate-400">… and {row.content_integrity.findings_total - row.content_integrity.findings.length} more (see the PDF).</li>
                            )}
                          </ul>
                          <div className="mt-3 space-y-2">
                            {row.content_integrity.review_decision && !contentDecisions[row.sop_id] && (
                              <p className="text-xs text-slate-400">
                                Already {row.content_integrity.review_decision} by {row.content_integrity.reviewed_by} in an earlier signing; you may change the decision below.
                              </p>
                            )}
                            <label className="flex items-start gap-2 text-xs text-slate-300 cursor-pointer">
                              <input type="radio" name={`content-${row.sop_id}`} disabled={saving}
                                checked={contentDecisions[row.sop_id] === 'confirmed'}
                                onChange={() => setContentDecisions(d => ({ ...d, [row.sop_id]: 'confirmed' }))} />
                              <span>I compared every listed excerpt with the PDF: the indexed text keeps the meaning of the PDF. Approve this document.</span>
                            </label>
                            <label className="flex items-start gap-2 text-xs text-slate-300 cursor-pointer">
                              <input type="radio" name={`content-${row.sop_id}`} disabled={saving}
                                checked={contentDecisions[row.sop_id] === 'excluded'}
                                onChange={() => setContentDecisions(d => ({ ...d, [row.sop_id]: 'excluded' }))} />
                              <span>Do not approve: exclude this document (it is set to Failed and is never used by the AI; delete it in SOP Management).</span>
                            </label>
                          </div>
                        </div>
                      )
                    )}
                  </div>
                  );
                })}
              </div>
            </div>

            {/* Footer Actions: signing is the only way to accept and leave this window */}
            <div className="bg-[#1C2333] border-t border-slate-800 p-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
              <p className="text-xs text-slate-400 leading-relaxed flex items-start gap-2 max-w-xl">
                <ShieldCheck size={16} className="text-indigo-400 flex-shrink-0 mt-0.5" />
                <span>
                  Approving this metadata requires your electronic signature (User ID and password). Pending documents become available to the AI only after approval. This window cannot be closed until the metadata is signed.
                  {invalidCount > 0 && (
                    <span className="block mt-1 font-semibold text-rose-400">
                      Document number, title and version are required: {invalidCount} document{invalidCount === 1 ? ' needs' : 's need'} correction before signing.
                    </span>
                  )}
                  {undecidedCount > 0 && (
                    <span className="block mt-1 font-semibold text-amber-300">
                      Content differences: {undecidedCount} document{undecidedCount === 1 ? ' needs' : 's need'} your decision before signing.
                    </span>
                  )}
                </span>
              </p>
              <button
                type="button"
                onClick={handleRequestSignature}
                disabled={saving || invalidCount > 0 || undecidedCount > 0}
                className="px-8 py-3 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-bold shadow-[0_0_15px_rgba(79,70,229,0.4)] hover:shadow-[0_0_25px_rgba(79,70,229,0.6)] transition-all flex items-center justify-center gap-2 flex-shrink-0 disabled:opacity-70 disabled:cursor-not-allowed"
              >
                {saving ? <span className="animate-spin border-2 border-white/30 border-t-white rounded-full w-4 h-4" /> : <PenTool size={18} />}
                {saving ? 'Approving...' : 'Sign & Approve'}
              </button>
            </div>
          </div>
        </div>,
        document.body
      )}

      {/* Electronic signature (z-[9999]) always renders above this window (z-[9998]).
          Cancelling the signature only returns to this window — it does not dismiss it. */}
      <GmpSignatureModal
        isOpen={signOpen}
        onClose={() => { if (!saving) setSignOpen(false); }}
        onConfirm={handleSignedFinalize}
        loading={saving}
        title="E-Sign Metadata Approval"
        message={`Sign to approve the metadata of ${docCount} document${docCount === 1 ? '' : 's'}. Approved documents become available to the AI. Your User ID and password serve as your electronic signature.`}
      />
    </>
  );
};

export default MetadataEditModal;
