import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { X, Save, Edit3, FileText, Settings, Layers } from 'lucide-react';
import { updateSopsMetadata } from '../services/api';
import toast from 'react-hot-toast';

const MetadataEditModal = ({ open, sops, onClose, onSaved }) => {
  const [formData, setFormData] = useState([]);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open && sops) {
      setFormData(sops.map(s => ({ ...s })));
    }
  }, [open, sops]);

  if (!open) return null;

  const handleChange = (index, field, value) => {
    const newData = [...formData];
    newData[index][field] = value;
    setFormData(newData);
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const updates = formData.map(f => ({
        sop_id: f.sop_id,
        doc_number: f.document_number || f.doc_number || "Unknown",
        title: f.document_title || f.title || "Unknown",
        version: String(f.version_number || f.version || "1.0")
      }));
      
      await updateSopsMetadata(updates);
      toast.success("Metadata finalized successfully");
      onSaved();
      onClose();
    } catch (err) {
      toast.error("Failed to save metadata");
      console.error(err);
    } finally {
      setSaving(false);
    }
  };

  return createPortal(
    <div className="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-[#0B0F19]/80 backdrop-blur-md animate-fade-in">
      <div className="bg-[#1C2333] border border-slate-700/50 rounded-3xl w-full max-w-5xl shadow-2xl overflow-hidden animate-slide-up flex flex-col max-h-[90vh]">
        {/* Header */}
        <div className="relative overflow-hidden bg-gradient-to-r from-indigo-900/40 via-[#1C2333] to-[#1C2333] p-8 border-b border-slate-800">
          <div className="absolute top-0 left-0 w-1 h-full bg-indigo-500 shadow-[0_0_20px_rgba(99,102,241,0.5)]"></div>
          <div className="flex justify-between items-start">
            <div className="flex gap-5 items-center">
              <div className="p-4 bg-indigo-500/10 rounded-2xl shadow-inner border border-indigo-500/20 text-indigo-400">
                <Edit3 size={28} />
              </div>
              <div>
                <h2 className="text-2xl font-bold text-white tracking-tight mb-1">Verify Extracted Metadata</h2>
                <p className="text-slate-400 text-sm">Please review and correct any incorrectly extracted metadata before finalizing.</p>
              </div>
            </div>
            <button
              onClick={onClose}
              disabled={saving}
              className="text-slate-500 hover:text-white hover:bg-slate-800 p-2 rounded-xl transition-colors disabled:opacity-50"
            >
              <X size={24} />
            </button>
          </div>
        </div>

        {/* Body Form */}
        <div className="flex-1 overflow-y-auto p-8 custom-scrollbar">
          <div className="space-y-6">
            {formData.map((row, idx) => (
              <div key={idx} className="bg-[#151A28] border border-slate-800 rounded-2xl p-6 shadow-inner hover:border-slate-700 transition-colors">
                <div className="flex items-center gap-3 mb-5 pb-4 border-b border-slate-800/60">
                  <FileText size={18} className="text-slate-500" />
                  <span className="text-sm font-semibold text-slate-300 truncate" title={row.original_filename}>{row.original_filename}</span>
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
                      className="w-full bg-[#1C2333] border border-slate-700 rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] focus:ring-indigo-500/30 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-600"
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
                      className="w-full bg-[#1C2333] border border-slate-700 rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] focus:ring-indigo-500/30 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-600"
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
                      className="w-full bg-[#1C2333] border border-slate-700 rounded-xl px-4 py-3 text-slate-200 text-sm focus:ring-[3px] focus:ring-indigo-500/30 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-600"
                      placeholder="e.g. 1.0"
                    />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </div>

        {/* Footer Actions */}
        <div className="bg-[#1C2333] border-t border-slate-800 p-6 flex justify-end gap-4">
          <button
            onClick={onClose}
            disabled={saving}
            className="px-6 py-3 rounded-xl border border-slate-700 text-slate-400 font-semibold hover:bg-slate-800 hover:text-white transition-all disabled:opacity-50"
          >
            Skip for now
          </button>
          <button
            onClick={handleSave}
            disabled={saving}
            className="px-8 py-3 rounded-xl bg-indigo-600 hover:bg-indigo-500 text-white font-bold shadow-[0_0_15px_rgba(79,70,229,0.4)] hover:shadow-[0_0_25px_rgba(79,70,229,0.6)] transition-all flex items-center gap-2 disabled:opacity-70 disabled:cursor-not-allowed"
          >
            {saving ? <span className="animate-spin border-2 border-white/30 border-t-white rounded-full w-4 h-4" /> : <Save size={18} />}
            {saving ? 'Finalizing...' : 'Save & Finalize'}
          </button>
        </div>
      </div>
    </div>,
    document.body
  );
};

export default MetadataEditModal;
