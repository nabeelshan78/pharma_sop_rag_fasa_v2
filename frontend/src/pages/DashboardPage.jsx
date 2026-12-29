import React, { useEffect, useState, useRef } from 'react';
import Fuse from 'fuse.js';
import * as XLSX from 'xlsx';
import { fetchSops, deleteSop, ingestSops, updateSopStatus, getIngestStatus, logExportAction } from '../services/api';
import FileUploader from '../components/FileUploader';
import GmpSignatureModal from '../components/GmpSignatureModal';
import MetadataEditModal from '../components/MetadataEditModal';
import api from '../services/api';
import toast from 'react-hot-toast';
import { formatLocalDate } from '../utils/formatters';
import {
  Trash2, RefreshCw, FileText, LayoutDashboard, Database,
  AlertTriangle, CheckCircle, XCircle, Shield, Activity,
  Search, X, Filter, Calendar, Download
} from 'lucide-react';

const DashboardPage = () => {
  // Data State
  const [sops, setSops] = useState([]);
  const [loading, setLoading] = useState(false);
  const [ingesting, setIngesting] = useState(false);

  // Live Status State
  const [ingestStatus, setIngestStatus] = useState({ state: 'idle', message: 'Ready', progress: 0 });
  const pollingRef = useRef(null);

  // UI State
  const [activeTab, setActiveTab] = useState('ingest');
  const [selectedSop, setSelectedSop] = useState(null);
  const [ingestModal, setIngestModal] = useState({ open: false, incremental: true });
  const [confirmDelete, setConfirmDelete] = useState({ open: false, filename: null });
  const [statusToggleModal, setStatusToggleModal] = useState({ open: false, filename: null, newStatus: null });
  const [metadataModal, setMetadataModal] = useState({ open: false, sops: [] });

  // Filtering State
  const [searchQuery, setSearchQuery] = useState("");
  const [filterStatus, setFilterStatus] = useState("All");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const filteredRepoSops = React.useMemo(() => {
    let results = sops.filter(f => f.is_indexed);

    if (filterStatus !== "All") {
      results = results.filter(sop => sop.status === filterStatus);
    }

    // Date filters compare LOCAL calendar dates ("YYYY-MM-DD"), the same dates shown
    // in the table (the server stores the ingestion time in UTC).
    const localIngestionDate = (sop) => {
      if (!sop.ingestion_date || sop.ingestion_date === "-") return null;
      const day = formatLocalDate(sop.ingestion_date);
      return /^\d{4}-\d{2}-\d{2}$/.test(day) ? day : null;
    };

    if (dateFrom) {
      results = results.filter(sop => {
        const day = localIngestionDate(sop);
        return day !== null && day >= dateFrom;
      });
    }

    if (dateTo) {
      results = results.filter(sop => {
        const day = localIngestionDate(sop);
        return day !== null && day <= dateTo;
      });
    }

    if (searchQuery.trim() !== "") {
      const fuse = new Fuse(results, {
        keys: ['title', 'filename', 'original_filename', 'doc_number'],
        threshold: 0.3,
        ignoreLocation: true
      });
      results = fuse.search(searchQuery).map(res => res.item);
    }

    return results;
  }, [sops, filterStatus, dateFrom, dateTo, searchQuery]);

  const loadFiles = async () => {
    setLoading(true);
    try {
      const data = await fetchSops();
      setSops(data);
      if (selectedSop) {
        const updated = data.find(f => f.filename === selectedSop.filename);
        if (updated) setSelectedSop(updated);
        else setSelectedSop(null);
      }
    } catch (err) {
      console.error("Failed to load SOPs", err);
    } finally {
      setLoading(false);
    }
  };

  // 2. Initial Check on Mount
  useEffect(() => {
    loadFiles();
    checkStatus(); // Check once when page loads
    return () => stopPolling();
  }, []);

  // --- CORE STATUS LOGIC ---

  // A. Single Check Function (Used by Button & Poller)
  const checkStatus = async () => {
    try {
      const status = await getIngestStatus();
      setIngestStatus(status);

      if (status.state === 'running') {
        setIngesting(true);
        startPolling(); // If we see it's running, ensure poller is active
      } else {
        setIngesting(false);
        stopPolling(); // If idle/done, stop wasting API calls

        // Documents awaiting the mandatory e-signed metadata approval (computed by the backend:
        // the last ingestion batch + any document still in PendingReview). They are NOT
        // retrievable by the AI until approved, and the approval window cannot be dismissed.
        const pendingReview = Array.isArray(status.pending_review) ? status.pending_review : [];

        if (pendingReview.length > 0) {
          setMetadataModal({ open: true, sops: pendingReview });
          if (status.state === 'completed') {
            setIngestStatus({ state: 'idle', message: 'Ready', progress: 0 }); // hide the finished progress bar behind the window
          }
        } else if (status.state === 'completed') {
          // Safety Refresh logic: wait 1 second, refresh, and reset UI completely
          setTimeout(() => {
            console.log("🔄 Safety Refresh Complete");
            loadFiles();
            setIngestStatus({ state: 'idle', message: 'Ready', progress: 0 });
          }, 1000);
        }
      }
    } catch (err) {
      console.error("Status check failed", err);
    }
  };

  // B. The Poller (Aggressive 2 Seconds Interval)
  const startPolling = () => {
    if (pollingRef.current) return; // Don't start twice

    // 👇 CHANGED TO 2000ms (2 Seconds)
    pollingRef.current = setInterval(checkStatus, 2000);
  };

  const stopPolling = () => {
    if (pollingRef.current) clearInterval(pollingRef.current);
    pollingRef.current = null;
  };

  // --- HANDLERS ---
  const handleDeleteClick = (filename) => {
    setConfirmDelete({ open: true, filename });
  };

  const executeDelete = async (justification) => {
    const sop_id = confirmDelete.filename; // filename field holds sop_id
    const displayName = sops.find(s => s.filename === sop_id)?.original_filename || sop_id;
    setConfirmDelete({ open: false, filename: null });
    try {
      await deleteSop(sop_id, justification);
      toast.success(`Deleted: ${displayName}`);
      loadFiles();
      if (selectedSop?.filename === sop_id) setSelectedSop(null);
    } catch (e) {
      // Show the backend's reason (e.g. vector database unavailable -> nothing was deleted)
      const detail = e.response?.data?.detail;
      toast.error(typeof detail === 'string' && detail ? detail : "Failed to delete SOP", { duration: 6000 });
      // A partly completed deletion leaves the document listed as 'Deleting': show it
      loadFiles();
      if (selectedSop?.filename === sop_id) setSelectedSop(null);
    }
  };

  const handleIngest = (incremental) => {
    setIngestModal({ open: true, incremental });
  };

  const confirmIngest = async (justification) => {
    const incremental = ingestModal.incremental;
    setIngestModal({ open: false, incremental: true });

    setIngesting(true);
    setIngestStatus({ state: 'running', message: 'Starting...', progress: 0 });

    try {
      await ingestSops(incremental, justification);
      startPolling(); // Start the 2s loop immediately
    } catch (e) {
      if (e.response?.status === 409) {
        // A previous ingestion's metadata review is still pending (not yet e-signed).
        // Show the reason and bring up the metadata window so it can be signed.
        const detail = e.response?.data?.detail;
        toast.error(typeof detail === 'string' && detail ? detail : "Metadata review pending. Please approve it with your electronic signature first.");
        setIngesting(false);
        checkStatus();
        return;
      }
      toast.error("Failed to start ingestion");
      setIngesting(false);
    }
  };

  const handleStatusToggle = (filename, newStatus) => {
    setStatusToggleModal({ open: true, filename, newStatus });
  };

  const executeStatusToggle = async (justification) => {
    const { filename, newStatus } = statusToggleModal;
    setStatusToggleModal({ open: false, filename: null, newStatus: null });

    try {
      await updateSopStatus(filename, newStatus === 'Active', justification);
      setSops(prev => prev.map(f => f.filename === filename ? { ...f, status: newStatus } : f));
      if (selectedSop && selectedSop.filename === filename) {
        setSelectedSop(prev => ({ ...prev, status: newStatus }));
      }
      toast.success(`SOP marked as ${newStatus}`);
    } catch (e) {
      // Show the backend's reason (e.g. "Only one version of a document can be active ...")
      const detail = e.response?.data?.detail;
      toast.error(typeof detail === 'string' && detail ? detail : "Failed to update status", { duration: 6000 });
    }
  };

  const handleExportActiveSops = async () => {
    try {
      const activeSops = filteredRepoSops;
      if (activeSops.length === 0) {
        toast.error("No SOPs to export.");
        return;
      }
      
      const exportData = activeSops.map(s => ({
        "Filename": s.original_filename || s.filename,
        "Document Number": s.doc_number || "Unknown",
        "Title": s.title || "Unknown",
        "Version": s.version || "1.0",
        "Ingested Date": s.ingestion_date && s.ingestion_date !== "-" ? formatLocalDate(s.ingestion_date) : "Unknown",
        "Status": s.status
      }));

      // Append metadata at the bottom
      exportData.push({});
      exportData.push({ "Filename": "--- EXPORT METADATA ---" });
      
      const filtersApplied = [];
      if (filterStatus !== "All") filtersApplied.push(`Status: ${filterStatus}`);
      if (dateFrom) filtersApplied.push(`Date From: ${dateFrom}`);
      if (dateTo) filtersApplied.push(`Date To: ${dateTo}`);
      if (searchQuery.trim() !== "") filtersApplied.push(`Search: ${searchQuery}`);
      
      if (filtersApplied.length === 0) {
        exportData.push({ "Filename": "Filters Applied:", "Document Number": "None (Full Export)" });
      } else {
        exportData.push({ "Filename": "Filters Applied:" });
        filtersApplied.forEach(f => exportData.push({ "Document Number": f }));
      }

      const ws = XLSX.utils.json_to_sheet(exportData);
      const wb = XLSX.utils.book_new();
      XLSX.utils.book_append_sheet(wb, ws, "Filtered SOPs");
      XLSX.writeFile(wb, "Repository_Export.xlsx");

      await logExportAction("REPOSITORY_CONTROL", "EXCEL", { count: activeSops.length });
      toast.success("Export successful");
    } catch (err) {
      console.error(err);
      toast.error("Failed to export Excel file");
    }
  };

  // --- TAB 1: INGESTION HUB ---
  const renderIngestionTab = () => {
    const pendingFiles = sops.filter(f => !f.is_indexed);
    const indexedCount = sops.filter(f => f.is_indexed).length;

    return (
      <div className="grid grid-cols-1 lg:grid-cols-2 gap-8 animate-fade-in">
        {/* Left: Upload */}
        <div className="space-y-6">
          <div className="bg-white p-6 rounded-xl shadow-sm border border-gray-100">
            <h2 className="text-xl font-semibold mb-4 text-gray-800 flex items-center gap-2">
              <FileText className="text-blue-500" /> Upload Documents
            </h2>
            <FileUploader onUploadSuccess={loadFiles} />
          </div>

          <div className="bg-white p-6 rounded-xl shadow-sm border border-gray-100">
            <h3 className="text-sm font-bold text-gray-500 uppercase mb-3">Pending Staging Area ({pendingFiles.length})</h3>
            <div className="space-y-2 max-h-64 overflow-y-auto pr-2 custom-scrollbar">
              {pendingFiles.length === 0 ? (
                <p className="text-gray-400 text-sm italic text-center py-4">No pending files. All synced.</p>
              ) : (
                pendingFiles.map(f => (
                  <div key={f.filename} className="flex justify-between items-center bg-gray-50 p-3 rounded-lg border border-gray-200">
                    <span className="text-sm font-medium text-gray-700 truncate w-3/4" title={f.original_filename || f.filename}>{f.original_filename || f.filename}</span>
                    <button onClick={() => handleDeleteClick(f.filename)} className="text-gray-400 hover:text-red-500 transition-colors p-1">
                      <Trash2 size={16} />
                    </button>
                  </div>
                ))
              )}
            </div>
          </div>
        </div>

        {/* Right: Actions & Stats */}
        <div className="space-y-6">
          <div className="bg-white p-6 rounded-xl shadow-sm border border-gray-100">
            <div className="flex justify-between items-center mb-4">
              <h2 className="text-xl font-semibold text-gray-800 flex items-center gap-2">
                <RefreshCw className="text-green-500" /> System Actions
              </h2>
            </div>

            <div className="space-y-4">

              {/* Progress Bar */}
              {ingestStatus.state === 'running' && (
                <div className="bg-blue-50 border border-blue-200 p-4 rounded-lg animate-pulse">
                  <p className="text-sm font-semibold text-blue-800 mb-2 flex justify-between">
                    <span>🔄 {ingestStatus.message}</span>
                    <span>{ingestStatus.progress}%</span>
                  </p>
                  <div className="w-full bg-blue-200 rounded-full h-2.5">
                    <div className="bg-blue-600 h-2.5 rounded-full transition-all duration-500" style={{ width: `${ingestStatus.progress}%` }}></div>
                  </div>
                </div>
              )}

              {/* Error Message */}
              {ingestStatus.state === 'failed' && (
                <div className="bg-red-50 border border-red-200 p-3 rounded-lg text-sm text-red-800 flex items-center gap-2">
                  <AlertTriangle size={16} /> {ingestStatus.message}
                </div>
              )}

              <button
                onClick={() => handleIngest(true)}
                disabled={ingesting}
                className={`w-full py-4 px-4 rounded-xl flex items-center justify-center gap-3 font-semibold transition-all shadow-md
                  ${ingesting
                    ? 'bg-gray-100 text-gray-400 cursor-not-allowed'
                    : 'bg-blue-600 hover:bg-blue-700 text-white hover:shadow-lg'}`}
              >
                <RefreshCw className={ingesting ? "animate-spin" : ""} size={20} />
                {ingesting ? 'Processing...' : 'Ingest Pending Files'}
              </button>

              <div className="border-t pt-4">
                <details className="group">
                  <summary className="flex items-center gap-2 text-sm font-medium text-yellow-600 cursor-pointer hover:text-yellow-700 select-none">
                    <AlertTriangle size={16} /> Disaster Recovery
                  </summary>
                  <div className="mt-3 p-4 bg-yellow-50 rounded-lg border border-yellow-100">
                    <p className="text-xs text-yellow-800 mb-3">
                      This will delete the entire vector index and re-process all documents from scratch. Approved documents keep their status (Active or Inactive) and their approved metadata.
                    </p>
                    <button
                      onClick={() => handleIngest(false)}
                      disabled={ingesting}
                      className="w-full py-2 px-3 bg-white border border-yellow-300 text-yellow-700 text-sm rounded hover:bg-yellow-100 transition-colors"
                    >
                      Full Re-Index (Reset)
                    </button>
                  </div>
                </details>
              </div>
            </div>
          </div>

          <div className="bg-white p-6 rounded-2xl shadow-sm border border-slate-200">
            <h3 className="text-sm font-bold text-slate-500 uppercase mb-4 tracking-wider">Repository Health</h3>
            <div className="grid grid-cols-2 gap-4">
              <div className="relative overflow-hidden bg-gradient-to-br from-indigo-50 to-blue-50 p-5 rounded-xl border border-indigo-100/50">
                <div className="relative z-10">
                  <div className="text-3xl font-bold text-indigo-700">{sops.length}</div>
                  <div className="text-xs font-semibold text-indigo-500 mt-1 uppercase tracking-wide">Total Docs</div>
                </div>
                <Database className="absolute -bottom-4 -right-4 text-indigo-500/10 w-24 h-24" />
              </div>
              <div className="relative overflow-hidden bg-gradient-to-br from-emerald-50 to-teal-50 p-5 rounded-xl border border-emerald-100/50">
                <div className="relative z-10">
                  <div className="text-3xl font-bold text-emerald-700">{indexedCount}</div>
                  <div className="text-xs font-semibold text-emerald-500 mt-1 uppercase tracking-wide">Indexed & Ready</div>
                </div>
                <CheckCircle className="absolute -bottom-4 -right-4 text-emerald-500/10 w-24 h-24" />
              </div>
            </div>
          </div>
        </div>
      </div>
    );
  };

  // --- TAB 2: REPOSITORY CONTROL ---
  const renderRepoTab = () => {
    const filteredSops = filteredRepoSops;

    return (
      <div className="space-y-6 animate-fade-in">

        {/* Advanced Filtering Control Bar */}
        <div className="bg-white p-4 rounded-xl shadow-sm border border-gray-200 flex flex-col md:flex-row gap-4 items-center justify-between">
          {/* Search Input */}
          <div className="relative w-full md:w-1/2 group">
            <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400 group-focus-within:text-blue-500 transition-colors">
              <Search size={18} />
            </div>
            <input
              type="text"
              placeholder="Fuzzy search across titles, filenames, and IDs..."
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-10 pr-10 py-2.5 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:ring-[3px] focus:ring-blue-500/20 focus:border-blue-500 transition-all text-gray-800 placeholder:text-gray-400 font-medium"
            />
          </div>

          {/* Dropdown Filters */}
          <div className="grid grid-cols-2 md:flex gap-4 w-full md:w-auto items-end">
            {/* Status Dropdown */}
            <div className="relative w-full md:w-40 group col-span-2 md:col-span-1">
              <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-gray-400 group-focus-within:text-blue-500 transition-colors">
                <Filter size={16} />
              </div>
              <select
                value={filterStatus}
                onChange={(e) => setFilterStatus(e.target.value)}
                className="w-full pl-9 pr-8 py-2.5 bg-gray-50 border border-gray-200 rounded-lg focus:outline-none focus:ring-[3px] focus:ring-blue-500/20 focus:border-blue-500 transition-all text-gray-700 font-medium appearance-none cursor-pointer"
              >
                <option value="All">All Status</option>
                <option value="Active">Active</option>
                <option value="Inactive">Inactive</option>
                <option value="PendingReview">Pending Review</option>
                <option value="Rejected">Rejected</option>
                <option value="Failed">Failed</option>
              </select>
            </div>

            {/* Date From (local date) */}
            <div className="w-full md:w-auto">
              <label className="block text-xs font-bold text-gray-500 tracking-wider uppercase mb-1">From</label>
              <input
                type="date"
                value={dateFrom}
                onChange={(e) => setDateFrom(e.target.value)}
                className="w-full bg-gray-50 border border-gray-200 rounded-lg p-2.5 text-gray-800 text-sm focus:ring-[3px] focus:ring-blue-500/20 focus:border-blue-500 outline-none transition-all"
              />
            </div>

            {/* Date To (local date) */}
            <div className="w-full md:w-auto">
              <label className="block text-xs font-bold text-gray-500 tracking-wider uppercase mb-1">To</label>
              <input
                type="date"
                value={dateTo}
                onChange={(e) => setDateTo(e.target.value)}
                className="w-full bg-gray-50 border border-gray-200 rounded-lg p-2.5 text-gray-800 text-sm focus:ring-[3px] focus:ring-blue-500/20 focus:border-blue-500 outline-none transition-all"
              />
            </div>

            {/* Global Clear Filters Button */}
            <div className="col-span-2 md:col-span-1 flex justify-end md:block">
              <button
                onClick={() => { setSearchQuery(""); setFilterStatus("All"); setDateFrom(""); setDateTo(""); }}
                className="h-[42px] px-3 flex items-center justify-center bg-gray-50 border border-gray-200 rounded-lg text-gray-400 hover:bg-rose-50 hover:text-rose-500 hover:border-rose-200 transition-all"
                title="Clear Filters"
              >
                <X size={18} />
              </button>
            </div>
          </div>
        </div>

        {/* Table Container - Fixed Height for Vertical Scroll */}
        <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden flex flex-col h-[500px]">

          {/* Header Row (Non-scrolling part) */}
          <div className="p-4 border-b border-gray-200 bg-gray-50 flex justify-between items-center shrink-0">
            <h3 className="font-semibold text-gray-700">Indexed Documents</h3>
            <div className="flex items-center gap-4">
              <button
                onClick={handleExportActiveSops}
                className="flex items-center gap-2 px-3 py-1.5 bg-green-50 text-green-700 hover:bg-green-100 border border-green-200 rounded-lg text-sm font-semibold transition-colors"
                title="Export Active SOPs to Excel"
              >
                <Download size={16} /> Export Excel
              </button>
              <span className="text-xs text-gray-500">{filteredSops.length} items</span>
            </div>
          </div>

          {/* Scrollable Area (Handles BOTH Left-Right and Up-Down) */}
          <div className="overflow-auto flex-1 w-full">
            {/* CHANGED: 'min-w-max' forces the table to be as wide as the content needs.
                  If it exceeds the screen width, 'overflow-auto' (parent) adds the scrollbar.
              */}
            <table className="w-full text-left border-collapse min-w-max">
              <thead className="bg-gray-50 text-xs text-gray-500 uppercase tracking-wider sticky top-0 z-10 shadow-sm ring-1 ring-black/5">
                <tr>
                  <th className="p-4 font-semibold bg-gray-50 whitespace-nowrap">Status</th>
                  {/* Note: I removed whitespace-nowrap from Title/File headers to let them flow if needed, but usually headers stay single line */}
                  <th className="p-4 font-semibold bg-gray-50 whitespace-nowrap">Title</th>
                  <th className="p-4 font-semibold bg-gray-50 whitespace-nowrap">File Name</th>
                  <th className="p-4 font-semibold bg-gray-50 whitespace-nowrap">Ver</th>
                  <th className="p-4 font-semibold bg-gray-50 whitespace-nowrap">Doc No</th>
                  <th className="p-4 font-semibold bg-gray-50 whitespace-nowrap">Ingested Date</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-gray-100">
                {filteredSops.map((sop) => (
                  <tr
                    key={sop.filename}
                    onClick={() => setSelectedSop(sop)}
                    className={`cursor-pointer transition-colors ${selectedSop?.filename === sop.filename ? 'bg-blue-50' : 'hover:bg-gray-50'}`}
                  >
                    {/* 1. Status */}
                    <td className="p-4 whitespace-nowrap">
                      {sop.status === 'Active' ? (
                        <span className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-medium bg-green-100 text-green-700">
                          <CheckCircle size={10} /> Active
                        </span>
                      ) : sop.status === 'Inactive' ? (
                        <span className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-medium bg-gray-100 text-gray-600">
                          <XCircle size={10} /> Inactive
                        </span>
                      ) : sop.status === 'PendingReview' ? (
                        <span className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-medium bg-indigo-100 text-indigo-700" title="Awaiting signed metadata approval — not retrievable by the AI">
                          <Shield size={10} /> Pending Review
                        </span>
                      ) : sop.status === 'Rejected' ? (
                        <span className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-medium bg-yellow-100 text-yellow-700">
                          <AlertTriangle size={10} /> Rejected
                        </span>
                      ) : (
                        <span className="inline-flex items-center gap-1 px-2 py-1 rounded-full text-xs font-medium bg-red-100 text-red-700">
                          <AlertTriangle size={10} /> {sop.status === 'Failed' ? 'Failed' : sop.status}
                        </span>
                      )}
                    </td>

                    {/* 2. Title 
                          CHANGED: Removed 'truncate' and 'max-w'. 
                          Added 'whitespace-normal break-words' to wrap long text.
                      */}
                    <td className="p-4 font-medium text-gray-800 whitespace-normal break-words max-w-sm">
                      {sop.title}
                    </td>

                    {/* 3. Filename
                          CHANGED: Removed 'truncate'. Added wrapping. 
                      */}
                    <td className="p-4 text-sm text-gray-500 whitespace-normal break-words max-w-sm">
                      {sop.original_filename || sop.filename}
                    </td>

                    {/* 4. Version */}
                    <td className="p-4 text-sm text-gray-500 whitespace-nowrap">{sop.version}</td>

                    {/* 5. Doc Number */}
                    <td className="p-4 text-sm text-gray-500 whitespace-nowrap">{sop.doc_number}</td>

                    {/* 6. Ingestion Date */}
                    <td className="p-4 text-sm text-gray-500 whitespace-nowrap font-mono">
                      {formatLocalDate(sop.ingestion_date)}
                    </td>
                  </tr>
                ))}

                {filteredSops.length === 0 && (
                  <tr>
                    <td colSpan="6" className="p-8 text-center text-gray-500 italic">
                      {(searchQuery || filterStatus !== "All" || dateFrom || dateTo)
                        ? "No documents match your current filters."
                        : "No indexed documents found."}
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* Management Panel */}
        {selectedSop && (
          <div className="bg-white rounded-xl shadow-lg border border-blue-100 overflow-hidden animate-slide-up">
            <div className="bg-blue-600 px-6 py-3 flex justify-between items-center text-white">
              <div className="flex items-center gap-2">
                <Shield size={18} />
                <span className="font-semibold">Managing: {selectedSop.title}</span>
              </div>
              <button onClick={() => setSelectedSop(null)} className="hover:bg-blue-700 p-1 rounded"><XCircle size={18} /></button>
            </div>

            <div className="p-6 grid grid-cols-1 md:grid-cols-3 gap-8">
              {/* Info */}
              <div className="space-y-3">
                <h4 className="text-sm font-bold text-gray-500 uppercase">Document Details</h4>
                <div className="text-sm text-gray-700 space-y-1">
                  <p className="break-all"><span className="font-medium">File Name:</span> {selectedSop.original_filename || selectedSop.filename}</p>
                  <p><span className="font-medium">SOP ID:</span> {selectedSop.filename}</p>
                  <p><span className="font-medium">Version:</span> {selectedSop.version}</p>
                  <p><span className="font-medium">Doc No:</span> {selectedSop.doc_number}</p>
                  <p><span className="font-medium">Ingested:</span> {formatLocalDate(selectedSop.ingestion_date)}</p>
                </div>
              </div>

              {/* Visibility */}
              <div className="space-y-3">
                <h4 className="text-sm font-bold text-slate-500 uppercase">Visibility Status</h4>
                {['Active', 'Inactive'].includes(selectedSop.status) ? (
                  <div className="flex items-center gap-3">
                    <button
                      onClick={() => handleStatusToggle(selectedSop.filename, selectedSop.status === 'Active' ? 'Inactive' : 'Active')}
                      className={`relative inline-flex h-6 w-11 flex-shrink-0 cursor-pointer rounded-full border-2 border-transparent transition-colors duration-200 ease-in-out focus:outline-none focus:ring-2 focus:ring-indigo-600 focus:ring-offset-2 ${selectedSop.status === 'Active' ? 'bg-emerald-500' : 'bg-slate-300'
                        }`}
                      role="switch"
                      aria-checked={selectedSop.status === 'Active'}
                    >
                      <span
                        aria-hidden="true"
                        className={`pointer-events-none inline-block h-5 w-5 transform rounded-full bg-white shadow ring-0 transition duration-200 ease-in-out ${selectedSop.status === 'Active' ? 'translate-x-5' : 'translate-x-0'
                          }`}
                      />
                    </button>
                    <span className={`text-sm font-medium ${selectedSop.status === 'Active' ? 'text-emerald-600' : 'text-slate-500'}`}>
                      {selectedSop.status}
                    </span>
                  </div>
                ) : selectedSop.status === 'PendingReview' ? (
                  <div className="p-3 bg-indigo-50 rounded-lg border border-indigo-200 text-xs text-indigo-800">
                    <span className="font-bold block mb-1">🔒 Pending metadata review.</span>
                    This document is not available to the AI. It becomes Active only when its metadata is approved with an electronic signature in the Verify Extracted Metadata window.
                  </div>
                ) : selectedSop.status === 'Deleting' ? (
                  <div className="p-3 bg-red-50 rounded-lg border border-red-200 text-xs text-red-800">
                    <span className="font-bold block mb-1">⚠️ Deletion not completed.</span>
                    This document is no longer available to the AI. Its deletion was interrupted — click Delete again to finish removing it.
                  </div>
                ) : (
                  <div className="p-3 bg-amber-50 rounded-lg border border-amber-200 text-xs text-amber-800">
                    <span className="font-bold block mb-1">⚠️ Cannot activate this document.</span>
                    This document failed processing or was rejected as a duplicate. If you want to use this document, please delete it and re-upload.
                  </div>
                )}
              </div>

              {/* Danger */}
              <div className="space-y-3">
                <h4 className="text-sm font-bold text-red-400 uppercase">Danger Zone</h4>
                <button
                  onClick={() => handleDeleteClick(selectedSop.filename)}
                  className="flex items-center gap-2 bg-red-50 text-red-600 hover:bg-red-100 px-4 py-2 rounded-lg text-sm font-medium transition-colors w-full justify-center"
                >
                  <Trash2 size={16} /> Delete Permanently
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    );
  };

  // --- MAIN RENDER ---
  return (
    <div className="max-w-6xl mx-auto space-y-8">
      <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
        <div>
          <h1 className="text-3xl font-bold text-gray-800">SOP Management</h1>
          <p className="text-gray-500">Control repository content and indexing status.</p>
        </div>
      </div>

      <div className="flex gap-1 bg-gray-100 p-1 rounded-lg w-fit">
        <button
          onClick={() => setActiveTab('ingest')}
          className={`flex items-center gap-2 px-6 py-2 rounded-md text-sm font-semibold transition-all ${activeTab === 'ingest' ? 'bg-white text-blue-600 shadow-sm' : 'text-gray-500 hover:text-gray-700'
            }`}
        >
          <LayoutDashboard size={18} /> Ingestion Hub
        </button>
        <button
          onClick={() => setActiveTab('repo')}
          className={`flex items-center gap-2 px-6 py-2 rounded-md text-sm font-semibold transition-all ${activeTab === 'repo' ? 'bg-white text-blue-600 shadow-sm' : 'text-gray-500 hover:text-gray-700'
            }`}
        >
          <Database size={18} /> Repository Control
        </button>
      </div>

      <div className="min-h-[400px]">
        {loading && sops.length === 0 ? (
          <div className="flex justify-center items-center h-40 text-gray-400">Loading Dashboard...</div>
        ) : (
          activeTab === 'ingest' ? renderIngestionTab() : renderRepoTab()
        )}
      </div>

      {/* Gmp Signature Modal for Ingestion */}
      <GmpSignatureModal
        isOpen={ingestModal.open}
        onClose={() => setIngestModal({ open: false, incremental: true })}
        onConfirm={confirmIngest}
        loading={ingesting}
        title="Authorize Ingestion"
        message={ingestModal.incremental
          ? "Authorize the processing of pending files into the active knowledge base."
          : "WARNING: Authorize the FULL re-indexing. This wipes the existing vector embedding space."}
      />

      {/* Gmp Signature Modal for Deletion */}
      <GmpSignatureModal
        isOpen={confirmDelete.open}
        onClose={() => setConfirmDelete({ open: false, filename: null })}
        onConfirm={executeDelete}
        title="E-Sign Document Deletion"
        message={`Authorize the PERMANENT deletion of the document "${sops.find(s => s.filename === confirmDelete.filename)?.original_filename || confirmDelete.filename}". This action cannot be undone.`}
      />

      {/* Gmp Signature Modal for Status Toggles */}
      <GmpSignatureModal
        isOpen={statusToggleModal.open}
        onClose={() => setStatusToggleModal({ open: false, filename: null, newStatus: null })}
        onConfirm={executeStatusToggle}
        title="E-Sign Status Change"
        message={`Authorize marking the document "${sops.find(s => s.filename === statusToggleModal.filename)?.original_filename || statusToggleModal.filename}" as ${statusToggleModal.newStatus}.`}
      />

      {/* Post-Ingestion Metadata Review Modal.
          It cannot be dismissed: it closes ONLY after the metadata is accepted with an
          electronic signature. The backend clears the pending review in that same signed request. */}
      <MetadataEditModal
        open={metadataModal.open}
        sops={metadataModal.sops}
        onFinalized={() => {
          setMetadataModal({ open: false, sops: [] });
          setIngestStatus({ state: 'idle', message: 'Ready', progress: 0 });
          loadFiles();
        }}
      />
    </div>
  );
};

export default DashboardPage;