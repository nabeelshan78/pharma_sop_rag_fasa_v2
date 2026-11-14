import React, { useState, useEffect } from 'react';
import { Settings, Save, AlertCircle, Info } from 'lucide-react';
import toast from 'react-hot-toast';
import { getAdvancedConfig, updateAdvancedConfig } from '../services/api';

const AdvancedConfigPage = () => {
  const [config, setConfig] = useState({
    main_system_prompt: '',
    refine_system_prompt: '',
    query_rewrite_prompt: '',
    llm_temperature: 0,
    llm_context_window: 4000,
    retrieval_top_k: 15,
    rerank_top_n: 5,
    retrieval_alpha: 0.8,
    document_prefixes: 'PROC-, SUP-, DOC-',
    version_prefixes: 'V, V., Ver, Version, Rev, Rev.',
  });
  const [originalConfig, setOriginalConfig] = useState({});
  const [justification, setJustification] = useState('');
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    fetchConfig();
  }, []);

  const handleChange = (e) => {
    const { name, value, type } = e.target;
    let parsedValue = value;
    if (type === 'number') {
      parsedValue = name === 'llm_temperature' || name === 'retrieval_alpha' ? parseFloat(value) : parseInt(value, 10);
    }
    setConfig(prev => ({ ...prev, [name]: parsedValue }));
  };

  const fetchConfig = async () => {
    try {
      setLoading(true);
      const data = await getAdvancedConfig();
      setConfig(data);
      setOriginalConfig(data); // Save the baseline
    } catch (error) {
      toast.error('Failed to fetch advanced configurations');
      console.error(error);
    } finally {
      setLoading(false);
    }
  };

  const handleSave = async () => {
    if (!justification.trim()) {
      toast.error('Justification is required to save changes.');
      return;
    }
    try {
      setSaving(true);
      await updateAdvancedConfig({ ...config, justification });
      toast.success('Configurations updated successfully. Neural engine reloaded.');
      setOriginalConfig(config); // Reset the baseline after successful save
      setJustification('');
    } catch (error) {
      toast.error('Failed to save configurations');
      console.error(error);
    } finally {
      setSaving(false);
    }
  };

  // Determine if any configuration value has changed
  const hasChanges = JSON.stringify(config) !== JSON.stringify(originalConfig);

  if (loading) {
    return (
      <div className="flex items-center justify-center h-full">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-indigo-600"></div>
      </div>
    );
  }

  return (
    <div className="max-w-4xl mx-auto space-y-6 pb-20">
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-900 flex items-center gap-2">
            <Settings className="text-indigo-600" /> AI Tuning
          </h1>
          <p className="text-slate-500 text-sm mt-1">Configure neural engine hyperparameters and core prompts.</p>
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="bg-slate-50 border-b border-slate-200 px-6 py-4">
          <h2 className="text-lg font-semibold text-slate-800">System Prompts</h2>
        </div>
        <div className="p-6 space-y-6">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Main System Prompt</label>
            <textarea
              name="main_system_prompt"
              rows={8}
              value={config.main_system_prompt}
              onChange={handleChange}
              className="w-full rounded-xl border border-slate-300 p-3 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
            />
            <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
              <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
              <span>The core instructions for the AI.</span>
            </p>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Refine System Prompt</label>
            <textarea
              name="refine_system_prompt"
              rows={6}
              value={config.refine_system_prompt}
              onChange={handleChange}
              className="w-full rounded-xl border border-slate-300 p-3 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
            />
            <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
              <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
              <span>The iteration prompt. Used when document chunks exceed the context window, forcing the AI to update its initial answer with the remaining chunks while preserving all prior facts and citations.</span>
            </p>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Query Rewrite Prompt</label>
            <textarea
              name="query_rewrite_prompt"
              rows={4}
              value={config.query_rewrite_prompt}
              onChange={handleChange}
              className="w-full rounded-xl border border-slate-300 p-3 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
            />
            <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
              <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
              <span>The translation layer. Converts conversational user questions (e.g., "how to fix mistakes") into highly optimized keyword strings for the vector database.</span>
            </p>
          </div>
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden">
        <div className="bg-slate-50 border-b border-slate-200 px-6 py-4">
          <h2 className="text-lg font-semibold text-slate-800">Document Parsing Rules</h2>
        </div>
        <div className="p-6 space-y-4">
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Valid Document Prefixes</label>
            <input
              type="text"
              name="document_prefixes"
              value={config.document_prefixes}
              onChange={handleChange}
              className="w-full rounded-xl border border-slate-300 p-3 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
            />
            <p className="text-slate-500 text-sm mt-3 flex items-start gap-1.5">
              <Info size={16} className="mt-0.5 shrink-0 text-slate-400" />
              <span>Define valid document prefixes separated by commas (e.g., PROC-, SUP-, DOC-). The ingestion engine will scan title page for these exact prefixes followed by numbers to identify document metadata.</span>
            </p>
          </div>
          <div>
            <label className="block text-sm font-medium text-slate-700 mb-2">Valid Version Prefixes</label>
            <input
              type="text"
              name="version_prefixes"
              value={config.version_prefixes}
              onChange={handleChange}
              className="w-full rounded-xl border border-slate-300 p-3 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
            />
            <p className="text-slate-500 text-sm mt-3 flex items-start gap-1.5">
              <Info size={16} className="mt-0.5 shrink-0 text-slate-400" />
              <span>Define valid version prefixes separated by commas (e.g., V, V., Ver, Version). Used as an additional fallback layer to robustly detect version numbers.</span>
            </p>
          </div>
        </div>
      </div>

      <div className="bg-white rounded-2xl border border-slate-200 shadow-sm overflow-hidden flex flex-col md:flex-row">
        <div className="p-6 flex-1 space-y-6">
          <h2 className="text-lg font-semibold text-slate-800 border-b pb-2">Hyperparameters</h2>
          <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">LLM Temperature</label>
              <input
                type="number"
                step="0.1"
                min="0"
                max="1"
                name="llm_temperature"
                value={config.llm_temperature}
                onChange={handleChange}
                className="w-full rounded-xl border border-slate-300 p-2.5 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
              <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
                <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
                <span>Controls AI creativity. 0 is strict and factual (best for SOPs), 1 is highly creative.</span>
              </p>
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">LLM Context Window</label>
              <input
                type="number"
                step="128"
                min="1024"
                name="llm_context_window"
                value={config.llm_context_window}
                onChange={handleChange}
                className="w-full rounded-xl border border-slate-300 p-2.5 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
              <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
                <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
                <span>Max tokens the AI reads at once. Higher values allow more context but can degrade performance if LLM is not able to handle large context at once.</span>
              </p>
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">Retrieval Top K</label>
              <input
                type="number"
                step="1"
                min="1"
                name="retrieval_top_k"
                value={config.retrieval_top_k}
                onChange={handleChange}
                className="w-full rounded-xl border border-slate-300 p-2.5 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
              <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
                <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
                <span>Initial document chunks fetched from the database. A higher number casts a wider net.</span>
              </p>
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">Rerank Top N</label>
              <input
                type="number"
                step="1"
                min="1"
                name="rerank_top_n"
                value={config.rerank_top_n}
                onChange={handleChange}
                className="w-full rounded-xl border border-slate-300 p-2.5 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
              <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
                <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
                <span>Final, most relevant chunks taken from Top K chunks and sent to the AI. Too high number of chunks risks distracting the AI from the core answer.</span>
              </p>
            </div>
            <div>
              <label className="block text-sm font-medium text-slate-700 mb-1">Retrieval Alpha</label>
              <input
                type="number"
                step="0.1"
                min="0"
                max="1"
                name="retrieval_alpha"
                value={config.retrieval_alpha}
                onChange={handleChange}
                className="w-full rounded-xl border border-slate-300 p-2.5 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
              />
              <p className="text-xs text-slate-500 mt-1.5 flex items-start gap-1">
                <Info size={14} className="mt-0.5 shrink-0 text-slate-400" />
                <span>Hybrid search balance. 0 = pure keyword match, 1 = pure semantic meaning, 0.5 = equal mix.</span>
              </p>
            </div>
          </div>
        </div>
      </div>

      <div className="bg-slate-50 rounded-2xl border border-slate-200 p-6 flex flex-col md:flex-row gap-4 items-end">
        <div className="flex-1 w-full">
          <label className="block text-sm justify-between font-medium text-slate-700 mb-1 flex items-center">
            Justification <span className="text-red-500">* Required</span>
          </label>
          <input
            type="text"
            required
            value={justification}
            onChange={(e) => setJustification(e.target.value)}
            className="w-full rounded-xl border border-slate-300 p-2.5 text-sm focus:border-indigo-500 focus:ring-1 focus:ring-indigo-500"
            placeholder="Reason for changing these parameters..."
          />
        </div>
        <button
          onClick={handleSave}
          disabled={saving || !hasChanges || !justification.trim()}
          className="flex whitespace-nowrap items-center gap-2 bg-indigo-600 hover:bg-indigo-700 disabled:bg-indigo-400 text-white px-6 py-2.5 rounded-xl font-medium transition-colors"
        >
          {saving ? <div className="w-5 h-5 border-2 border-white/30 border-t-white rounded-full animate-spin" /> : <Save size={18} />}
          Save Changes
        </button>
      </div>

    </div>
  );
};

export default AdvancedConfigPage;