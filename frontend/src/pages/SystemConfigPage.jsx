import React, { useState, useEffect, useRef, useCallback } from 'react';
import {
  Settings, Save, Server, Clock, AlertTriangle, ToggleLeft,
  Download, Upload, ShieldAlert, RotateCcw, CheckCircle2, Loader2,
  X, HardDrive
} from 'lucide-react';
import {
  getSystemConfig, updateSystemConfig,
  exportSnapshot, importSnapshot, checkHealth
} from '../services/api';
import toast from 'react-hot-toast';
import GmpSignatureModal from '../components/GmpSignatureModal';

// ─────────────────────────────────────────────────────────────
// Restore-in-progress modal — cannot be dismissed
// Polls /health every 3 s until backend is back, then force-logs out.
// ─────────────────────────────────────────────────────────────
const RestoreModal = ({ phase }) => {
  const messages = {
    uploading: 'Uploading snapshot to server...',
    restoring: 'System restore in progress. Please wait — do not close this tab.',
    polling:   'Waiting for server to come back online...',
    done:      'Server is back online! Redirecting to login...',
  };

  return (
    <div className="fixed inset-0 z-[9999] flex items-center justify-center bg-slate-950/90 backdrop-blur-sm">
      <div className="bg-white rounded-3xl shadow-2xl p-10 max-w-md w-full mx-4 text-center border border-rose-200">
        {/* Animated ring */}
        <div className="relative mx-auto mb-6 w-20 h-20">
          <div className="absolute inset-0 rounded-full border-4 border-rose-100" />
          {phase === 'done' ? (
            <CheckCircle2 size={80} className="text-emerald-500 absolute inset-0" />
          ) : (
            <Loader2 size={80} className="text-rose-500 animate-spin absolute inset-0" />
          )}
        </div>

        <h2 className="text-2xl font-bold text-slate-900 mb-2">
          {phase === 'done' ? 'Restore Complete' : 'System Restoration Active'}
        </h2>
        <p className="text-slate-500 text-sm leading-relaxed mb-6">
          {messages[phase] || messages.restoring}
        </p>

        {phase === 'polling' && (
          <div className="flex items-center justify-center gap-2 text-xs text-slate-400">
            <span className="inline-block w-2 h-2 rounded-full bg-rose-400 animate-ping" />
            Polling backend every 3 seconds...
          </div>
        )}

        <div className="mt-6 rounded-xl bg-rose-50 border border-rose-100 p-4 text-left">
          <p className="text-xs font-semibold text-rose-700 flex items-center gap-2">
            <ShieldAlert size={14} /> DO NOT close or refresh this page
          </p>
          <p className="text-xs text-rose-500 mt-1">
            Closing this window during a restore may leave the system in a corrupted state.
          </p>
        </div>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────
// Confirm destructive action dialog
// ─────────────────────────────────────────────────────────────
const ConfirmRestoreDialog = ({ file, onConfirm, onCancel }) => (
  <div className="fixed inset-0 z-[999] flex items-center justify-center bg-slate-900/70 backdrop-blur-sm">
    <div className="bg-white rounded-2xl shadow-2xl p-8 max-w-lg w-full mx-4">
      <div className="flex items-start gap-4 mb-6">
        <div className="p-3 bg-rose-100 rounded-xl shrink-0">
          <ShieldAlert size={26} className="text-rose-600" />
        </div>
        <div>
          <h3 className="text-xl font-bold text-slate-900">Destructive Action — Confirm Restore</h3>
          <p className="text-sm text-slate-500 mt-1">This action is irreversible. Please read carefully.</p>
        </div>
      </div>

      <ul className="space-y-2 mb-6">
        {[
          'The entire current database, all SOPs, and the vector index will be permanently overwritten.',
          'This system will be locked and unavailable to all users during the restore process.',          
          'The backup is checked first in a separate staging area. The current data is replaced only after that check passes, and the restored data is verified against the backup.',
          'If anything fails, the previous database, PDFs and vector index are restored and verified. If that is not possible, the system stays locked until a valid backup is restored.',
        ].map((line, i) => (
          <li key={i} className="flex items-start gap-2 text-sm text-slate-600">
            <X size={14} className="text-rose-500 mt-0.5 shrink-0" />
            {line}
          </li>
        ))}
      </ul>

      <div className="bg-slate-50 border border-slate-200 rounded-xl p-4 mb-6">
        <p className="text-xs text-slate-500 font-semibold uppercase tracking-wider mb-1">File to restore</p>
        <p className="text-sm font-mono text-slate-800 break-all">{file?.name}</p>
        <p className="text-xs text-slate-400 mt-1">{file ? `${(file.size / 1024 / 1024).toFixed(2)} MB` : ''}</p>
      </div>

      <div className="flex gap-3">
        <button
          onClick={onCancel}
          className="flex-1 py-3 rounded-xl border border-slate-200 text-slate-700 font-semibold hover:bg-slate-50 transition-all"
        >
          Cancel
        </button>
        <button
          onClick={onConfirm}
          className="flex-1 py-3 rounded-xl bg-rose-600 hover:bg-rose-700 text-white font-bold shadow transition-all"
        >
          Yes, Restore System
        </button>
      </div>
    </div>
  </div>
);

// ─────────────────────────────────────────────────────────────
// Main Page
// ─────────────────────────────────────────────────────────────
const SystemConfigPage = () => {
  const role = localStorage.getItem('role') || '';
  const isSuperAdmin = role === 'FASA SUPER ADMIN';

  const [config, setConfig] = useState({
    active_model: 'loading...',
    timeout: 30,
    max_failed_logins: 3,
    password_expiration_days: 90,
    min_password_length: 5,
    max_chat_queue_size: 5,
    query_rewrite_enabled: 'true',
    debug_save_chunks: 'true',
    language_selector_enabled: 'true',
    admin_can_delete_users: 'false',
    engine_alive: true,
  });
  const [selectedModel, setSelectedModel] = useState('');
  const [loading, setLoading] = useState(true);
  const [justification, setJustification] = useState('');

  // ── Export state ──
  const [exporting, setExporting] = useState(false);

  // ── Import / restore state ──
  const [dragOver, setDragOver] = useState(false);
  const [selectedFile, setSelectedFile]   = useState(null);
  const [showConfirm, setShowConfirm]     = useState(false);
  const [restoreSignatureModal, setRestoreSignatureModal] = useState(false);
  const [uploadProgress, setUploadProgress] = useState(0);  // 0-100
  const [restorePhase, setRestorePhase]   = useState(null); // null | 'uploading' | 'restoring' | 'polling' | 'done'
  const fileInputRef = useRef(null);
  const pollingRef   = useRef(null);

  // ─── Cleanup polling on unmount ───
  useEffect(() => () => { if (pollingRef.current) clearInterval(pollingRef.current); }, []);

  useEffect(() => { fetchConfig(); }, []);

  const fetchConfig = async () => {
    try {
      const data = await getSystemConfig();
      setConfig(data);
      setSelectedModel(data.active_model);
    } catch {
      toast.error('Failed to load system settings. Are you Super Admin?');
    } finally {
      setLoading(false);
    }
  };

  const handleUpdate = async (key, value) => {
    if (!justification.trim()) {
      toast.error('A justification is required for the audit trail before saving changes.');
      return;
    }

    const p = updateSystemConfig(key, value, justification)
      .then(() => {
        setConfig(prev => ({ ...prev, [key]: value }));
        setJustification('');
        return `Updated ${key} successfully`;
      })
      .catch(err => {
        throw new Error(err.response?.data?.detail || 'Failed to update setting');
      });

    toast.promise(p, {
      loading: 'Saving configuration...',
      success: (msg) => msg,
      error:   (err) => err.message,
    });
  };

  // ─── Export ───────────────────────────────────────────────
  const handleExport = async () => {
    setExporting(true);
    const toastId = toast.loading('Packaging system snapshot — this may take a moment...');
    try {
      const filename = await exportSnapshot();
      toast.success(`Downloaded: ${filename}`, { id: toastId, duration: 5000 });
    } catch (err) {
      const msg = err.response?.data?.detail || err.message || 'Export failed';
      toast.error(msg, { id: toastId });
    } finally {
      setExporting(false);
    }
  };

  // ─── File selection helpers ────────────────────────────────
  const handleFileDrop = (e) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer?.files?.[0];
    if (validateFile(file)) setSelectedFile(file);
  };

  const handleFileChange = (e) => {
    const file = e.target.files?.[0];
    if (validateFile(file)) setSelectedFile(file);
    // Reset input so the same file can be re-selected after cancel
    if (fileInputRef.current) fileInputRef.current.value = '';
  };

  const validateFile = (file) => {
    if (!file) return false;
    if (!file.name.endsWith('.tar.gz')) {
      toast.error('Invalid file type. Only .tar.gz archives are accepted.');
      return false;
    }
    return true;
  };

  // ─── Restore flow ──────────────────────────────────────────
  const handleRestoreConfirm = async (justification) => {
    setRestoreSignatureModal(false);
    setUploadProgress(0);
    setRestorePhase('uploading');

    try {
      // Phase 1: Upload with progress
      await importSnapshot(selectedFile, justification, (pct) => {
        setUploadProgress(pct);
        if (pct >= 100) setRestorePhase('restoring');
      });

      // Phase 2: File fully uploaded; backend is now overwriting.
      // The connection will eventually time out / close as backend reboots.
      setRestorePhase('polling');
    } catch (err) {
      const msg = err.response?.data?.detail?.message
                || err.response?.data?.detail
                || err.message
                || 'Restore request failed';
      // If we get here from a real error (not a connection drop), bubble it up
      // BUT if it looks like a network error (backend went down), start polling anyway
      if (err.code === 'ERR_NETWORK' || err.message?.includes('Network')) {
        setRestorePhase('polling');
      } else {
        toast.error(typeof msg === 'string' ? msg : 'Restore request failed', { duration: 15000 });
        setRestorePhase(null);
        setSelectedFile(null);
        return;
      }
    }

    // Phase 3: Poll /health every 3 s until it responds
    let attempts = 0;
    pollingRef.current = setInterval(async () => {
      attempts++;
      try {
        await checkHealth();
        // Backend is alive — restore succeeded
        clearInterval(pollingRef.current);
        setRestorePhase('done');
        setTimeout(() => {
          localStorage.clear();        // force full re-login
          window.location.href = '/login';
        }, 2500);
      } catch {
        // Still down — keep polling (max 5 min = 100 × 3 s)
        if (attempts > 100) {
          clearInterval(pollingRef.current);
          toast.error('Server did not come back within 5 minutes. Please check the server manually.');
          setRestorePhase(null);
          setSelectedFile(null);
        }
      }
    }, 3000);
  };

  if (loading) return <div className="p-10 text-slate-400">Loading system configuration...</div>;

  return (
    <>
      {/* ── Full-screen restore modal (cannot be dismissed) ── */}
      {restorePhase && <RestoreModal phase={restorePhase} />}

      {/* ── Confirm dialog ── */}
      {showConfirm && (
        <ConfirmRestoreDialog
          file={selectedFile}
          onConfirm={() => { setShowConfirm(false); setRestoreSignatureModal(true); }}
          onCancel={() => { setShowConfirm(false); setSelectedFile(null); }}
        />
      )}

      {/* ── GMP Signature Modal for Restore ── */}
      <GmpSignatureModal
        isOpen={restoreSignatureModal}
        onClose={() => { setRestoreSignatureModal(false); setSelectedFile(null); }}
        onConfirm={handleRestoreConfirm}
        title="E-Sign System Restoration"
        message="Authorize the PERMANENT replacement of all system data with the selected snapshot. This action cannot be undone."
      />

      <div className="max-w-4xl mx-auto animate-fade-in">
        {/* Header */}
        <div className="flex items-center gap-3 mb-8">
          <Settings className="text-indigo-600" size={32} />
          <div>
            <h1 className="text-3xl font-bold text-slate-900 leading-tight">System Configuration</h1>
            <p className="text-slate-500 text-sm mt-1">Manage underlying LLM engine and global constraints.</p>
          </div>
        </div>

        {/* Audit Justification */}
        <div className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm mb-8 relative overflow-hidden">
          <div className="absolute top-0 left-0 w-1 h-full bg-rose-500" />
          <div className="flex items-start gap-3">
            <AlertTriangle className="text-rose-500 mt-0.5 shrink-0" size={20} />
            <div className="flex-1">
              <label className="block text-sm font-bold tracking-wider uppercase text-slate-700 mb-2">
                Change Justification (Required for Audit Trail)
              </label>
              <input
                type="text"
                placeholder="E.g. Updating timeout..."
                value={justification}
                onChange={(e) => setJustification(e.target.value)}
                className="w-full bg-slate-50 border border-slate-200 rounded-xl p-3 text-slate-900 focus:ring-[3px] focus:ring-rose-500/20 focus:border-rose-500 outline-none transition-all placeholder:text-slate-400"
              />
              <p className="text-xs font-semibold text-rose-500 mt-3 flex items-center gap-1.5">
                All system configuration changes must be justified and permanently logged.
              </p>
            </div>
          </div>
        </div>

        <div className="grid gap-6">

          {/* ── SUPER ADMIN ONLY SECTIONS ── */}
          {isSuperAdmin && (
            <>
              {/* ── ENGINE DEATH WARNING BANNER ── */}
              {!config.engine_alive && (
                <div className="bg-rose-50 border border-rose-200 rounded-2xl p-5 shadow-sm flex items-start gap-4 animate-fade-in">
                  <div className="p-3 bg-rose-100 rounded-xl shrink-0">
                    <Server size={24} className="text-rose-600" />
                  </div>
                  <div>
                    <h3 className="text-lg font-bold text-rose-800">Neural Engine Offline</h3>
                    <p className="text-sm text-rose-600 mt-1 leading-relaxed">
                      The currently selected model (<strong>{config.active_model}</strong>) failed to load into memory. The system is operating in a degraded state and chat queries will fail. 
                      Please ensure Ollama is running, the model is pulled, qdrant container is running or select a different model below to resurrect the engine.
                    </p>
                  </div>
                </div>
              )}

              {/* ── Card 1: AI Model ── */}
              <div className={`bg-white border rounded-2xl p-6 md:p-8 shadow-sm transition-all ${!config.engine_alive ? 'border-rose-300 ring-4 ring-rose-50' : 'border-slate-200'}`}>
                <div className="flex justify-between items-start mb-6">
                  <div className="flex items-center gap-3 text-xl font-bold text-slate-800">
                    <Server size={24} className={!config.engine_alive ? "text-rose-500" : "text-indigo-500"} /> 
                    AI Model Configuration
                  </div>
                  {/* Dynamic Status Badge */}
                  <span className={`px-3 py-1 rounded-full text-xs font-bold uppercase tracking-widest border ${
                    config.engine_alive ? 'bg-emerald-100 text-emerald-700 border-emerald-200' : 'bg-rose-100 text-rose-700 border-rose-200'
                  }`}>
                    {config.engine_alive ? 'System Online' : 'System Offline'}
                  </span>
                </div>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-6">
                  <div>
                    <label className="block text-sm font-semibold text-slate-600 mb-2">Active LLM Model</label>
                    <div className="flex items-center gap-3">
                      <select
                        value={selectedModel}
                        onChange={(e) => setSelectedModel(e.target.value)}
                        className="flex-1 bg-slate-50 border border-slate-200 rounded-xl p-3 text-slate-900 focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all cursor-pointer appearance-none"
                      >
                        <option value="llama3.1:8b">Llama 3.1 8B</option>
                        <option value="llama3.2:3b">Llama 3.2 3B</option>
                        <option value="llama3.1:70b">Llama 3.1 70B</option>
                        <option value="qwen2.5:32b">Qwen 2.5 32B</option>
                        <option value="qwen2.5:14b">Qwen 2.5 14B</option>
                        <option value="gemma2:27b">Gemma 2 27B</option>
                        <option value="gemma2:9b">Gemma 2 9B</option>
                        <option value="gemma3:1b">Gemma 3 1B</option>
                        <option value="ministral-3:14b">Mistral 3 14B</option>
                        <option value="mistral-nemo">Mistral-Nemo 12B</option>
                        <option value="cniongolo/biomistral">BioMistral 7B (Medical/Pharma)</option>
                      </select>
                      <button
                        onClick={() => handleUpdate('active_model', selectedModel)}
                        disabled={selectedModel === config.active_model}
                        className="bg-indigo-600 hover:bg-indigo-700 disabled:bg-slate-300 disabled:cursor-not-allowed text-white px-5 py-3 rounded-xl flex items-center gap-2 font-semibold shadow-sm focus:ring-2 focus:ring-indigo-500 focus:ring-offset-1 transition-all"
                      >
                        Apply Change
                      </button>
                    </div>
                    <p className="text-xs text-slate-400 mt-3 leading-relaxed">
                      <span className="font-bold text-slate-500">Important:</span> Ensure the model is running on the backend with:
                      <br /><code className="bg-slate-100 text-indigo-600 px-1.5 py-0.5 rounded-md mt-1.5 inline-block font-mono font-medium border border-slate-200">ollama pull &lt;model_name&gt;</code>
                    </p>
                  </div>
                </div>
              </div>

              {/* ── Card 2: Feature Visibility ── */}
              <div className="bg-white border border-slate-200 rounded-2xl p-6 md:p-8 shadow-sm">
                <div className="flex items-center gap-3 mb-6 text-xl font-bold text-slate-800">
                  <ToggleLeft size={24} className="text-violet-500" /> Feature Visibility
                </div>
                <p className="text-sm text-slate-500 mb-6">Control which features are visible to all users across the application.</p>

                {/* Toggle: Query Rewriting */}
                <div className="flex items-center justify-between bg-slate-50 border border-slate-200 rounded-xl p-5">
                  <div>
                    <p className="font-semibold text-slate-700">Smart Query Rewriting</p>
                    <p className="text-xs text-slate-400 mt-1">When enabled, users see a toggle on the Chat page to activate AI-powered query expansion before search.</p>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className={`text-xs font-bold uppercase tracking-wider px-3 py-1 rounded-full ${
                      config.query_rewrite_enabled === 'true' ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-500'
                    }`}>
                      {config.query_rewrite_enabled === 'true' ? 'Visible' : 'Hidden'}
                    </span>
                    <button
                      onClick={() => handleUpdate('query_rewrite_enabled', config.query_rewrite_enabled === 'true' ? 'false' : 'true')}
                      className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-offset-1 ${
                        config.query_rewrite_enabled === 'true' ? 'bg-violet-500 focus:ring-violet-400' : 'bg-slate-300 focus:ring-slate-400'
                      }`}
                    >
                      <span className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-md transition-transform duration-200 ${
                        config.query_rewrite_enabled === 'true' ? 'translate-x-6' : 'translate-x-1'
                      }`} />
                    </button>
                  </div>
                </div>

                {/* Toggle: Debug Chunk Saving */}
                <div className="flex items-center justify-between bg-slate-50 border border-slate-200 rounded-xl p-5 mt-4">
                  <div>
                    <p className="font-semibold text-slate-700">Debug Chunk Saving</p>
                    <p className="text-xs text-slate-400 mt-1">When active, ingested and retrieved chunks are exported as .txt files to the debug directories for offline inspection.</p>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className={`text-xs font-bold uppercase tracking-wider px-3 py-1 rounded-full ${
                      config.debug_save_chunks === 'true' ? 'bg-amber-100 text-amber-700' : 'bg-slate-200 text-slate-500'
                    }`}>
                      {config.debug_save_chunks === 'true' ? 'Active' : 'Inactive'}
                    </span>
                    <button
                      onClick={() => handleUpdate('debug_save_chunks', config.debug_save_chunks === 'true' ? 'false' : 'true')}
                      className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-offset-1 ${
                        config.debug_save_chunks === 'true' ? 'bg-amber-500 focus:ring-amber-400' : 'bg-slate-300 focus:ring-slate-400'
                      }`}
                    >
                      <span className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-md transition-transform duration-200 ${
                        config.debug_save_chunks === 'true' ? 'translate-x-6' : 'translate-x-1'
                      }`} />
                    </button>
                  </div>
                </div>

                {/* Toggle: Language Selector */}
                <div className="flex items-center justify-between bg-slate-50 border border-slate-200 rounded-xl p-5 mt-4">
                  <div>
                    <p className="font-semibold text-slate-700">Language Selector in Chat</p>
                    <p className="text-xs text-slate-400 mt-1">When enabled, users see a dropdown to select the target language for responses.</p>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className={`text-xs font-bold uppercase tracking-wider px-3 py-1 rounded-full ${
                      config.language_selector_enabled === 'true' ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-200 text-slate-500'
                    }`}>
                      {config.language_selector_enabled === 'true' ? 'Visible' : 'Hidden'}
                    </span>
                    <button
                      onClick={() => handleUpdate('language_selector_enabled', config.language_selector_enabled === 'true' ? 'false' : 'true')}
                      className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-offset-1 ${
                        config.language_selector_enabled === 'true' ? 'bg-violet-500 focus:ring-violet-400' : 'bg-slate-300 focus:ring-slate-400'
                      }`}
                    >
                      <span className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-md transition-transform duration-200 ${
                        config.language_selector_enabled === 'true' ? 'translate-x-6' : 'translate-x-1'
                      }`} />
                    </button>
                  </div>
                </div>
                {/* Toggle: Admin Deletion Rights */}
                <div className="flex items-center justify-between bg-slate-50 border border-slate-200 rounded-xl p-5 mt-4">
                  <div>
                    <p className="font-semibold text-slate-700">Admin Permanent Deletion Rights</p>
                    <p className="text-xs text-slate-400 mt-1">When enabled, regular Admins are allowed to permanently delete users. When disabled, they can only deactivate users.</p>
                  </div>
                  <div className="flex items-center gap-4">
                    <span className={`text-xs font-bold uppercase tracking-wider px-3 py-1 rounded-full ${
                      config.admin_can_delete_users === 'true' ? 'bg-rose-100 text-rose-700' : 'bg-slate-200 text-slate-500'
                    }`}>
                      {config.admin_can_delete_users === 'true' ? 'Allowed' : 'Revoked'}
                    </span>
                    <button
                      onClick={() => handleUpdate('admin_can_delete_users', config.admin_can_delete_users === 'true' ? 'false' : 'true')}
                      className={`relative inline-flex h-7 w-12 items-center rounded-full transition-colors duration-200 focus:outline-none focus:ring-2 focus:ring-offset-1 ${
                        config.admin_can_delete_users === 'true' ? 'bg-rose-500 focus:ring-rose-400' : 'bg-slate-300 focus:ring-slate-400'
                      }`}
                    >
                      <span className={`inline-block h-5 w-5 transform rounded-full bg-white shadow-md transition-transform duration-200 ${
                        config.admin_can_delete_users === 'true' ? 'translate-x-6' : 'translate-x-1'
                      }`} />
                    </button>
                  </div>
                </div>
              </div>
            </>
          )}

          {/* ── Card 3: Session / Security Limits ── */}
          <div className="bg-white border border-slate-200 rounded-2xl p-6 md:p-8 shadow-sm">
            <div className="flex items-center gap-3 mb-6 text-xl font-bold text-slate-800">
              <Clock size={24} className="text-emerald-500" /> System Limits
            </div>
            <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-8">

              <div>
                <label className="block text-sm font-semibold text-slate-600 mb-2">Session Timeout Duration</label>
                <div className="flex flex-col gap-3">
                  <div className="relative">
                    <input type="number" value={config.timeout}
                      onChange={(e) => setConfig({ ...config, timeout: e.target.value })}
                      className="w-full bg-slate-50 border border-slate-200 rounded-xl py-2.5 pl-4 pr-12 text-slate-900 focus:ring-[3px] focus:ring-emerald-500/20 focus:border-emerald-500 outline-none font-semibold transition-all"
                    />
                    <span className="absolute right-4 top-1/2 -translate-y-1/2 text-sm text-slate-400 font-medium">min</span>
                  </div>
                  <button onClick={() => handleUpdate('session_timeout_minutes', config.timeout)}
                    className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl flex items-center justify-center font-semibold shadow-sm focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 transition-all text-sm">
                    Apply Change
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-sm font-semibold text-slate-600 mb-2">Max Failed Logins</label>
                <div className="flex flex-col gap-3">
                  <div className="relative">
                    <input type="number" value={config.max_failed_logins}
                      onChange={(e) => setConfig({ ...config, max_failed_logins: e.target.value })}
                      className="w-full bg-slate-50 border border-slate-200 rounded-xl py-2.5 pl-4 pr-12 text-slate-900 focus:ring-[3px] focus:ring-emerald-500/20 focus:border-emerald-500 outline-none font-semibold transition-all"
                    />
                    <span className="absolute right-4 top-1/2 -translate-y-1/2 text-sm text-slate-400 font-medium">tries</span>
                  </div>
                  <button onClick={() => handleUpdate('max_failed_logins', config.max_failed_logins)}
                    className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl flex items-center justify-center font-semibold shadow-sm focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 transition-all text-sm">
                    Apply Change
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-sm font-semibold text-slate-600 mb-2">Password Expiration (TTL)</label>
                <div className="flex flex-col gap-3">
                  <div className="relative">
                    <input type="number" value={config.password_expiration_days}
                      onChange={(e) => setConfig({ ...config, password_expiration_days: e.target.value })}
                      className="w-full bg-slate-50 border border-slate-200 rounded-xl py-2.5 pl-4 pr-12 text-slate-900 focus:ring-[3px] focus:ring-emerald-500/20 focus:border-emerald-500 outline-none font-semibold transition-all"
                    />
                    <span className="absolute right-4 top-1/2 -translate-y-1/2 text-sm text-slate-400 font-medium">days</span>
                  </div>
                  <button onClick={() => handleUpdate('password_expiration_days', config.password_expiration_days)}
                    className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl flex items-center justify-center font-semibold shadow-sm focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 transition-all text-sm">
                    Apply Change
                  </button>
                </div>
              </div>

              <div>
                <label className="block text-sm font-semibold text-slate-600 mb-2">Minimum Password Length</label>
                <div className="flex flex-col gap-3">
                  <div className="relative">
                    <input type="number" value={config.min_password_length}
                      onChange={(e) => setConfig({ ...config, min_password_length: e.target.value })}
                      className="w-full bg-slate-50 border border-slate-200 rounded-xl py-2.5 pl-4 pr-12 text-slate-900 focus:ring-[3px] focus:ring-emerald-500/20 focus:border-emerald-500 outline-none font-semibold transition-all"
                    />
                    <span className="absolute right-4 top-1/2 -translate-y-1/2 text-sm text-slate-400 font-medium">chars</span>
                  </div>
                  <button onClick={() => handleUpdate('min_password_length', config.min_password_length)}
                    className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl flex items-center justify-center font-semibold shadow-sm focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 transition-all text-sm">
                    Apply Change
                  </button>
                </div>
              </div>

              {isSuperAdmin && (
                <div>
                  <label className="block text-sm font-semibold text-slate-600 mb-2">Max Chat Queue Size</label>
                  <div className="flex flex-col gap-3">
                    <div className="relative">
                      <input type="number" value={config.max_chat_queue_size}
                        onChange={(e) => setConfig({ ...config, max_chat_queue_size: e.target.value })}
                        className="w-full bg-slate-50 border border-slate-200 rounded-xl py-2.5 pl-4 pr-12 text-slate-900 focus:ring-[3px] focus:ring-emerald-500/20 focus:border-emerald-500 outline-none font-semibold transition-all"
                      />
                      <span className="absolute right-4 top-1/2 -translate-y-1/2 text-sm text-slate-400 font-medium">users</span>
                    </div>
                    <button onClick={() => handleUpdate('max_chat_queue_size', config.max_chat_queue_size)}
                      className="w-full bg-emerald-600 hover:bg-emerald-700 text-white py-2.5 rounded-xl flex items-center justify-center font-semibold shadow-sm focus:ring-2 focus:ring-emerald-500 focus:ring-offset-1 transition-all text-sm">
                      Apply Change
                    </button>
                  </div>
                </div>
              )}

            </div>
          </div>

          {/* ── Card 4: Disaster Recovery (Super Admin & Admin) ── */}
          {(isSuperAdmin || role === 'Admin') && (
            <div className="bg-white border-2 border-slate-200 rounded-2xl p-6 md:p-8 shadow-sm relative overflow-hidden">
              {/* Red accent stripe */}
              <div className="absolute top-0 left-0 w-full h-1 bg-gradient-to-r from-rose-500 via-orange-400 to-amber-400" />

              <div className="flex items-center gap-3 mb-2 text-xl font-bold text-slate-800">
                <HardDrive size={24} className="text-rose-500" /> Disaster Recovery &amp; Data Portability
              </div>
              <p className="text-sm text-slate-500 mb-8">
                Full system snapshots (SQLite DB + Qdrant vectors + raw SOP files). Export creates a portable
                <code className="mx-1 bg-slate-100 text-rose-600 px-1.5 py-0.5 rounded font-mono border border-slate-200">.tar.gz</code>
                archive. Import <span className="font-semibold text-rose-600">completely overwrites</span> all live data.
              </p>

              <div className="grid grid-cols-1 md:grid-cols-2 gap-6">

                {/* ── Export Panel ── */}
                <div className="rounded-2xl border border-slate-200 bg-slate-50 p-6 flex flex-col">
                  <div className="flex items-center gap-2 mb-3">
                    <div className="p-2 bg-indigo-100 rounded-lg">
                      <Download size={18} className="text-indigo-600" />
                    </div>
                    <div>
                      <p className="font-bold text-slate-800">Export Snapshot</p>
                      <p className="text-xs text-slate-400">Download full system backup</p>
                    </div>
                  </div>

                  <p className="text-xs text-slate-500 mb-5 leading-relaxed">
                    Packages the live SQLite database (hot-cloned), Qdrant vector collection snapshot, and all raw SOP files into a single archive. Safe to run while the system is live.
                  </p>

                  <div className="mt-auto">
                    <button
                      onClick={handleExport}
                      disabled={exporting}
                      className="w-full flex items-center justify-center gap-2 py-3 rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:bg-indigo-300 disabled:cursor-not-allowed text-white font-bold shadow-md transition-all"
                    >
                      {exporting ? (
                        <><Loader2 size={18} className="animate-spin" /> Packaging Snapshot...</>
                      ) : (
                        <><Download size={18} /> Export System Snapshot</>
                      )}
                    </button>
                    <p className="text-xs text-slate-400 text-center mt-2">
                      Large systems may take 30–120 seconds to package.
                    </p>
                  </div>
                </div>

                {/* ── Import / Restore Panel ── */}
                <div className="rounded-2xl border-2 border-dashed border-rose-200 bg-rose-50/40 p-6 flex flex-col">
                  <div className="flex items-center gap-2 mb-3">
                    <div className="p-2 bg-rose-100 rounded-lg">
                      <RotateCcw size={18} className="text-rose-600" />
                    </div>
                    <div>
                      <p className="font-bold text-slate-800">Restore Snapshot</p>
                      <p className="text-xs text-rose-500 font-semibold">Destructive &amp; Irreversible</p>
                    </div>
                  </div>

                  {/* Drop zone */}
                  <div
                    onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={handleFileDrop}
                    onClick={() => fileInputRef.current?.click()}
                    className={`flex-1 rounded-xl border-2 border-dashed cursor-pointer transition-all flex flex-col items-center justify-center py-8 px-4 text-center min-h-[120px] ${
                      dragOver
                        ? 'border-rose-400 bg-rose-100 scale-[1.01]'
                        : selectedFile
                          ? 'border-emerald-400 bg-emerald-50'
                          : 'border-slate-300 bg-white hover:border-rose-300 hover:bg-rose-50/50'
                    }`}
                  >
                    <input
                      ref={fileInputRef}
                      type="file"
                      accept=".tar.gz,application/gzip"
                      onChange={handleFileChange}
                      className="hidden"
                    />
                    {selectedFile ? (
                      <>
                        <CheckCircle2 size={32} className="text-emerald-500 mb-2" />
                        <p className="text-sm font-semibold text-emerald-700 break-all">{selectedFile.name}</p>
                        <p className="text-xs text-slate-400 mt-1">{(selectedFile.size / 1024 / 1024).toFixed(2)} MB — click to change</p>
                      </>
                    ) : (
                      <>
                        <Upload size={28} className="text-slate-300 mb-2" />
                        <p className="text-sm font-semibold text-slate-500">Drop <code>.tar.gz</code> here or click to select</p>
                        <p className="text-xs text-slate-400 mt-1">Only FASA-exported archives are accepted</p>
                      </>
                    )}
                  </div>

                  {/* Upload progress bar (visible during upload phase) */}
                  {restorePhase === 'uploading' && (
                    <div className="mt-3">
                      <div className="flex justify-between text-xs text-slate-500 mb-1">
                        <span>Uploading...</span><span>{uploadProgress}%</span>
                      </div>
                      <div className="w-full bg-slate-200 rounded-full h-2">
                        <div
                          className="bg-rose-500 h-2 rounded-full transition-all duration-300"
                          style={{ width: `${uploadProgress}%` }}
                        />
                      </div>
                    </div>
                  )}

                  <button
                    onClick={() => { if (selectedFile) setShowConfirm(true); }}
                    disabled={!selectedFile || !!restorePhase}
                    className="mt-4 w-full flex items-center justify-center gap-2 py-3 rounded-xl bg-rose-600 hover:bg-rose-700 disabled:opacity-40 disabled:cursor-not-allowed text-white font-bold shadow-md transition-all"
                  >
                    <RotateCcw size={18} /> Restore System from Snapshot
                  </button>

                  <p className="text-xs text-rose-500 text-center mt-2 font-medium">
                    All users will be locked out during the restore process.
                  </p>
                </div>

              </div>
            </div>
          )}

        </div>
      </div>
    </>
  );
};

export default SystemConfigPage;