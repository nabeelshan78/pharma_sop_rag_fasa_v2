import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { Edit3, FileText, Settings, Layers, PenTool, ShieldCheck } from 'lucide-react';
import { updateSopsMetadata } from '../services/api';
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
const MetadataEditModal = ({ open, sops, onFinalized }) => {
  const [formData, setFormData] = useState([]);
  const [saving, setSaving] = useState(false);
  const [signOpen, setSignOpen] = useState(false);

  useEffect(() => {
    if (open && sops) {
      setFormData(sops.map(s => ({ ...s })));
      setSignOpen(false);
      setSaving(false);
    }
  }, [open, sops]);

  if (!open) return null;

  const handleChange = (index, field, value) => {
    const newData = [...formData];
    newData[index][field] = value;
    setFormData(newData);
  };

  const buildUpdates = () => formData.map(f => ({
    sop_id: f.sop_id,
    doc_number: f.document_number || f.doc_number || "Unknown",
    title: f.document_title || f.title || "Unknown",
    version: String(f.version_number || f.version || "1.0")
  }));

  // Opens the electronic signature dialog on top of this window (this window stays open).
  const handleRequestSignature = () => {
    if (saving) return;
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
      await updateSopsMetadata(buildUpdates(), {
        username: credentials.username,
        password: credentials.password,
        justification
      });
      toast.success("Metadata approved and signed successfully");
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
                {formData.map((row, idx) => (
                  <div key={idx} className="bg-[#151A28] border border-slate-800 rounded-2xl p-6 shadow-inner hover:border-slate-700 transition-colors">
                    <div className="flex items-center gap-3 mb-5 pb-4 border-b border-slate-800/60">
                      <FileText size={18} className="text-slate-500 flex-shrink-0" />
                      <span className="text-sm font-semibold text-slate-300 truncate" title={row.original_filename}>{row.original_filename}</span>
                      {row.status && (
                        <span className={`ml-auto flex-shrink-0 text-[10px] font-bold uppercase tracking-wider px-2.5 py-1 rounded-full border ${(STATUS_TAGS[row.status] || STATUS_TAGS.Inactive).cls}`}>
                          {(STATUS_TAGS[row.status] || { label: row.status }).label}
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
                          disabled={saving}
                          className="w-full bg-[#1C2333] border border-slate-700 rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] focus:ring-indigo-500/30 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-600 disabled:opacity-60"
                          placeholder="e.g. SOP-123"
                        />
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
                          disabled={saving}
                          className="w-full bg-[#1C2333] border border-slate-700 rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] focus:ring-indigo-500/30 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-600 disabled:opacity-60"
                          placeholder="e.g. Quality Assurance Guidelines"
                        />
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
                          disabled={saving}
                          className="w-full bg-[#1C2333] border border-slate-700 rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] focus:ring-indigo-500/30 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-600 disabled:opacity-60"
                          placeholder="e.g. 1.0"
                        />
                      </div>
                    </div>
                  </div>
                ))}
              </div>
            </div>

            {/* Footer Actions: signing is the only way to accept and leave this window */}
            <div className="bg-[#1C2333] border-t border-slate-800 p-6 flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
              <p className="text-xs text-slate-400 leading-relaxed flex items-start gap-2 max-w-xl">
                <ShieldCheck size={16} className="text-indigo-400 flex-shrink-0 mt-0.5" />
                <span>Approving this metadata requires your electronic signature (User ID and password). Pending documents become available to the AI only after approval. This window cannot be closed until the metadata is signed.</span>
              </p>
              <button
                type="button"
                onClick={handleRequestSignature}
                disabled={saving}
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
