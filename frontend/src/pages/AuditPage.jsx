import React, { useState, useEffect } from 'react';
import * as XLSX from 'xlsx';
import { fetchAuditLogs, exportAuditLogsCSV, exportAuditLogsPDF, logExportAction, fetchSops, verifyAuditChain } from '../services/api';
import { Shield, ShieldCheck, ShieldAlert, Download, FileText, Search, ChevronDown, ChevronUp, X, Table } from 'lucide-react';
import { parseDeviceInfo, formatLocalDateTime, getUtcOffsetLabel, getLocalTimeZoneName, localInputToUtcIso } from '../utils/formatters';
import toast from 'react-hot-toast';

const AuditPage = () => {
    const [logs, setLogs] = useState([]);
    const [loading, setLoading] = useState(true);
    const [filters, setFilters] = useState({
        date_from: '',
        date_to: '',
        user_id: '',
        event_category: ''
    });
    const [expandedRow, setExpandedRow] = useState(null);
    const [verifying, setVerifying] = useState(false);
    const [chainResult, setChainResult] = useState(null);

    const hasFetched = React.useRef(false);

    useEffect(() => {
        if (!hasFetched.current) {
            hasFetched.current = true;
            loadLogs();
        }
    }, []);

    // Time zone of this PC: timestamps are displayed (and exported) in local time.
    const localTimeZone = getLocalTimeZoneName();
    const localOffset = getUtcOffsetLabel();

    // Filters sent to the server. The date pickers are in LOCAL time; records are
    // stored in UTC, so the bounds are converted to UTC instants first.
    const buildServerFilters = (withTimeZone = false) => {
        const params = {};
        const from = localInputToUtcIso(filters.date_from);
        const to = localInputToUtcIso(filters.date_to, true);
        if (from) params.date_from = from;
        if (to) params.date_to = to;
        if (filters.user_id) params.user_id = filters.user_id;
        if (filters.event_category) params.event_category = filters.event_category;
        if (withTimeZone) {
            if (localTimeZone) params.tz = localTimeZone;
            params.tz_offset = String(-new Date().getTimezoneOffset());
        }
        return params;
    };

    const loadLogs = async () => {
        setLoading(true);
        try {
            const data = await fetchAuditLogs(buildServerFilters());
            setLogs(data);
        } catch (err) {
            console.error("Failed to fetch audit logs", err);
        } finally {
            setLoading(false);
        }
    };

    const handleFilterChange = (e) => {
        setFilters({ ...filters, [e.target.name]: e.target.value });
    };

    const handleClearFilters = async () => {
        setFilters({ date_from: '', date_to: '', user_id: '', event_category: '' });
        setLoading(true);
        try {
            const data = await fetchAuditLogs({}); // Fetch immediately with empty filters
            setLogs(data);
        } catch (err) {
            console.error("Failed to fetch audit logs", err);
        } finally {
            setLoading(false);
        }
    };

    const toggleExpand = (id) => {
        if (expandedRow === id) setExpandedRow(null);
        else setExpandedRow(id);
    };

    // Read-only check of the whole hash chain (the check itself is added to the audit trail)
    const handleVerifyChain = async () => {
        setVerifying(true);
        try {
            const result = await verifyAuditChain();
            setChainResult(result);
            if (result.intact && result.complete !== false) toast.success('Audit trail intact and complete');
            else toast.error('Audit trail integrity problem found');
            loadLogs(); // show the new "AUDIT_CHAIN_VERIFIED" record
        } catch (err) {
            console.error('Audit chain check failed', err);
            toast.error(err?.response?.data?.detail || 'The integrity check could not be completed');
        } finally {
            setVerifying(false);
        }
    };

    const handleExportCSV = () => {
        exportAuditLogsCSV(buildServerFilters(true));
    };

    const handleExportPDF = () => {
        exportAuditLogsPDF(buildServerFilters(true));
    };


    const handleExportBatchExcel = async (log) => {
        try {
            if (!log.details || !log.details.ingested_documents || log.details.ingested_documents.length === 0) {
                toast.error("No documents found in this batch.");
                return;
            }

            // Fetch live SOPs to get any metadata edits made AFTER the ingestion completed
            let liveSopsMap = {};
            try {
                const liveSops = await fetchSops();
                liveSops.forEach(s => liveSopsMap[s.filename] = s); // backend maps sop_id to 'filename'
            } catch (e) {
                console.warn("Could not fetch live SOP data, falling back to historical audit data", e);
            }

            const exportData = log.details.ingested_documents.map(doc => {
                const liveDoc = liveSopsMap[doc.sop_id] || {};
                return {
                    "SOP ID": doc.sop_id || "-",
                    "Original Filename": liveDoc.original_filename || doc.original_filename || "-",
                    "Document Number": liveDoc.doc_number || doc.document_number || doc.doc_number || "-",
                    "Title": liveDoc.title || doc.document_title || doc.title || "-",
                    "Version": liveDoc.version || doc.version_number || doc.version || "-",
                    [`Ingestion Date (Local, ${localOffset})`]: formatLocalDateTime(log.timestamp_utc),
                    "Ingestion Date (UTC)": log.timestamp_utc,
                    "Ingested By": log.user_id || "SYSTEM",
                    "Role": log.user_role || "-"
                };
            });

            const ws = XLSX.utils.json_to_sheet(exportData);
            const wb = XLSX.utils.book_new();
            XLSX.utils.book_append_sheet(wb, ws, "Batch Export");
            XLSX.writeFile(wb, `Batch_Export_${log.event_id}.xlsx`);

            await logExportAction("INGESTION_BATCH", "EXCEL", { event_id: log.event_id, count: exportData.length });
            toast.success("Batch Excel Export successful");
        } catch (err) {
            console.error(err);
            toast.error("Failed to export batch Excel");
        }
    };

    return (
        <div className="max-w-7xl mx-auto space-y-6 animate-fade-in pb-10">
            <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4">
                <div>
                    <h1 className="text-3xl font-bold text-slate-900 flex items-center gap-3 tracking-tight">
                        <Shield className="text-indigo-600" size={32} />
                        Regulatory Audit Trail
                    </h1>
                    <p className="text-slate-500 mt-1 flex items-center gap-2">
                        <span className="w-2 h-2 rounded-full bg-emerald-500 animate-pulse"></span>
                        Immutable logs of system events.
                    </p>
                    <p className="text-xs text-slate-400 mt-1">
                        Times are shown in this computer's time zone ({localTimeZone ? `${localTimeZone}, ` : ''}{localOffset}). Records are stored in UTC.
                    </p>
                </div>
                <div className="flex gap-3">
                    <button
                        onClick={handleVerifyChain}
                        disabled={verifying}
                        title="Recompute every record's hash and check that the chain is unbroken (read-only)"
                        className="flex items-center gap-2 bg-white border border-slate-200 text-slate-700 hover:bg-slate-50 hover:border-slate-300 px-4 py-2.5 rounded-xl text-sm font-semibold transition-all shadow-sm focus:ring-2 focus:ring-slate-200 disabled:opacity-60 disabled:cursor-wait"
                    >
                        <ShieldCheck size={18} className="text-emerald-600" /> {verifying ? 'Verifying...' : 'Verify Chain'}
                    </button>
                    <button
                        onClick={handleExportCSV}
                        className="flex items-center gap-2 bg-white border border-slate-200 text-slate-700 hover:bg-slate-50 hover:border-slate-300 px-4 py-2.5 rounded-xl text-sm font-semibold transition-all shadow-sm focus:ring-2 focus:ring-slate-200"
                    >
                        <FileText size={18} className="text-slate-500" /> Export CSV
                    </button>
                    <button
                        onClick={handleExportPDF}
                        className="flex items-center gap-2 bg-indigo-600 hover:bg-indigo-700 text-white px-4 py-2.5 rounded-xl text-sm font-semibold transition-all shadow-sm shadow-indigo-200 focus:ring-2 focus:ring-indigo-500 focus:ring-offset-1"
                    >
                        <Download size={18} /> Export PDF
                    </button>
                </div>
            </div>

            {chainResult && (
                <div className={`p-4 rounded-2xl border flex items-start gap-3 ${chainResult.intact && chainResult.complete !== false ? 'bg-emerald-50 border-emerald-200 text-emerald-800' : 'bg-rose-50 border-rose-200 text-rose-800'}`}>
                    {chainResult.intact && chainResult.complete !== false
                        ? <ShieldCheck size={22} className="text-emerald-600 shrink-0 mt-0.5" />
                        : <ShieldAlert size={22} className="text-rose-600 shrink-0 mt-0.5" />}
                    <div className="flex-1 text-sm">
                        <p className="font-bold">
                            {chainResult.intact
                                ? `Audit trail intact: ${chainResult.total_records} records checked, 0 broken links.`
                                : `Audit trail BROKEN: ${chainResult.broken_links} broken link(s) in ${chainResult.total_records} records. First broken record: #${chainResult.first_broken_id}.`}
                        </p>
                        {!chainResult.intact && chainResult.broken_records?.length > 0 && (
                            <ul className="mt-2 space-y-0.5 font-mono text-xs">
                                {chainResult.broken_records.map((r) => (
                                    <li key={r.id}>Record #{r.id} · {formatLocalDateTime(r.timestamp_utc)} · {r.event_id}</li>
                                ))}
                                {chainResult.broken_links > chainResult.broken_records.length && (
                                    <li>... and {chainResult.broken_links - chainResult.broken_records.length} more</li>
                                )}
                            </ul>
                        )}
                        {Array.isArray(chainResult.completeness_checks) && (
                            <div className="mt-2">
                                <p className="font-bold">
                                    {chainResult.complete
                                        ? `Audit trail complete: the latest expected record #${chainResult.expected_last_record_id ?? '-'} is present and no record is missing.`
                                        : 'Audit trail INCOMPLETE: records are missing.'}
                                </p>
                                <ul className="mt-1 space-y-0.5 text-xs">
                                    {chainResult.completeness_checks.map((ch) => (
                                        <li key={ch.check}>
                                            {ch.passed ? '✓' : '✗'} {ch.check}{ch.detail ? ` — ${ch.detail}` : ''}
                                        </li>
                                    ))}
                                </ul>
                            </div>
                        )}
                        <p className="text-xs opacity-75 mt-1">
                            Checked {formatLocalDateTime(chainResult.checked_at_utc)} ({localOffset}). Every record's SHA-256 hash was recomputed and linked to the previous record; completeness was checked separately (continuous record ids and the latest expected record stored outside the database).
                        </p>
                    </div>
                    <button onClick={() => setChainResult(null)} title="Close" className="opacity-60 hover:opacity-100">
                        <X size={18} />
                    </button>
                </div>
            )}

            <div className="bg-white p-5 rounded-2xl shadow-sm border border-slate-200">
                <div className="grid grid-cols-1 md:grid-cols-5 gap-4 items-end">
                    <div>
                        <label className="block text-xs font-bold text-slate-500 tracking-wider uppercase mb-2">From (Local time)</label>
                        <input type="datetime-local" name="date_from" value={filters.date_from} onChange={handleFilterChange} className="w-full bg-slate-50 border border-slate-200 rounded-xl p-2.5 text-slate-800 text-sm focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all" />
                    </div>
                    <div>
                        <label className="block text-xs font-bold text-slate-500 tracking-wider uppercase mb-2">To (Local time)</label>
                        <input type="datetime-local" name="date_to" value={filters.date_to} onChange={handleFilterChange} className="w-full bg-slate-50 border border-slate-200 rounded-xl p-2.5 text-slate-800 text-sm focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all" />
                    </div>
                    <div>
                        <label className="block text-xs font-bold text-slate-500 tracking-wider uppercase mb-2">User ID</label>
                        <input type="text" name="user_id" value={filters.user_id} onChange={handleFilterChange} placeholder="Search user..." className="w-full bg-slate-50 border border-slate-200 rounded-xl p-2.5 text-slate-800 text-sm placeholder:text-slate-400 focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all" />
                    </div>
                    <div>
                        <label className="block text-xs font-bold text-slate-500 tracking-wider uppercase mb-2">Category</label>
                        <select name="event_category" value={filters.event_category} onChange={handleFilterChange} className="w-full bg-slate-50 border border-slate-200 rounded-xl p-2.5 text-slate-800 text-sm focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all appearance-none cursor-pointer">
                            <option value="">All Categories</option>
                            <option value="AUTH">Authentication</option>
                            <option value="CONFIG">System Config</option>
                            <option value="USER_MANAGEMENT">User Management</option>
                            <option value="INGESTION">Ingestion</option>
                            <option value="SOP">SOP Management</option>
                        </select>
                    </div>
                    <div className="flex gap-2">
                        <button onClick={loadLogs} className="flex-1 flex items-center justify-center gap-2 bg-slate-800 hover:bg-slate-900 text-white px-4 py-2.5 rounded-xl text-sm font-semibold transition-all shadow-sm focus:ring-2 focus:ring-slate-900 focus:ring-offset-1">
                            <Search size={16} /> Filter
                        </button>
                        <button onClick={handleClearFilters} title="Clear Filters" className="flex items-center justify-center bg-white border border-slate-200 text-slate-500 hover:text-rose-500 hover:bg-rose-50 hover:border-rose-200 px-3 py-2.5 rounded-xl transition-all shadow-sm focus:ring-2 focus:ring-rose-200">
                            <X size={18} />
                        </button>
                    </div>
                </div>
            </div>

            <div className="bg-white rounded-2xl shadow-sm border border-slate-200 overflow-hidden flex flex-col">
                <div className="overflow-x-auto">
                    <table className="w-full text-left border-collapse text-sm">
                        <thead className="bg-slate-50 text-slate-500 text-xs font-semibold tracking-wider uppercase sticky top-0 border-b border-slate-200">
                            <tr>
                                <th className="px-6 py-4 whitespace-nowrap">Timestamp (Local, {localOffset})</th>
                                <th className="px-6 py-4 whitespace-nowrap">Subject</th>
                                <th className="px-6 py-4 whitespace-nowrap">Event Stream</th>
                                <th className="px-6 py-4 pr-12">System Justification</th>
                                <th className="px-4 py-4 w-10"></th>
                            </tr>
                        </thead>
                        <tbody className="divide-y divide-slate-100 bg-white">
                            {loading ? (
                                <tr>
                                    <td colSpan="5" className="px-6 py-12 text-center text-slate-400 font-medium tracking-wide">Querying chronological ledger...</td>
                                </tr>
                            ) : logs.length === 0 ? (
                                <tr>
                                    <td colSpan="5" className="px-6 py-12 text-center text-slate-400 italic">No audit records intercepted matching criteria.</td>
                                </tr>
                            ) : (
                                logs.map((log) => (
                                    <React.Fragment key={log.id}>
                                        <tr onClick={() => toggleExpand(log.id)} className={`cursor-pointer transition-all duration-150 ${expandedRow === log.id ? 'bg-indigo-50/50 shadow-inner' : 'hover:bg-slate-50'}`}>
                                            <td className="px-6 py-4 font-mono text-xs text-slate-500 whitespace-nowrap" title={`Recorded (UTC): ${log.timestamp_utc}`}>{formatLocalDateTime(log.timestamp_utc)}</td>
                                            <td className="px-6 py-4">
                                                <div className="font-bold text-slate-800">{log.user_id || 'SYSTEM'}</div>
                                                <div className="text-[10px] text-indigo-500 font-extrabold tracking-widest uppercase mt-0.5">{log.user_role}</div>
                                            </td>
                                            <td className="px-6 py-4">
                                                <span className={`inline-flex px-2.5 py-1 rounded-full text-[10px] font-bold uppercase tracking-widest mr-3 border
                                                    ${log.event_category === 'AUTH' ? 'bg-emerald-100 text-emerald-700 border-emerald-200' :
                                                        log.event_category === 'INGESTION' ? 'bg-sky-100 text-sky-700 border-sky-200' :
                                                            log.event_category === 'USER_MANAGEMENT' ? 'bg-purple-100 text-purple-700 border-purple-200' :
                                                                log.event_category === 'SOP' ? 'bg-blue-100 text-blue-700 border-blue-200' :
                                                                    log.event_category === 'CONFIG' ? 'bg-amber-100 text-amber-700 border-amber-200' :
                                                                        'bg-slate-100 text-slate-600 border-slate-200'}`}>
                                                    {log.event_category}
                                                </span>
                                                <span className="font-semibold text-slate-700">{log.event_action}</span>
                                            </td>
                                            <td className="px-6 py-4 text-slate-500 truncate max-w-sm w-1/3 leading-relaxed" title={log.justification}>
                                                {log.justification || <span className="text-slate-300 italic font-medium">Auto-generated</span>}
                                            </td>
                                            <td className="px-4 py-4 text-slate-400">
                                                <div className={`p-1.5 rounded-full transition-colors ${expandedRow === log.id ? 'bg-indigo-100 text-indigo-600' : 'hover:bg-slate-100'}`}>
                                                    {expandedRow === log.id ? <ChevronUp size={18} /> : <ChevronDown size={18} />}
                                                </div>
                                            </td>
                                        </tr>
                                        {expandedRow === log.id && (
                                            <tr className="bg-slate-50/50 border-t-0 p-0 text-left">
                                                <td colSpan="5" className="p-0">
                                                    <div className="p-6 md:p-8 border-l-4 border-indigo-500 my-4 mx-6 md:mx-10 bg-white rounded-2xl shadow-md border border-slate-100 grid grid-cols-1 md:grid-cols-2 gap-8 animate-slide-up">
                                                        <div>
                                                            <h4 className="text-xs font-extrabold text-slate-400 uppercase tracking-widest mb-4 flex items-center gap-2">
                                                                <Shield size={14} className="text-indigo-400" /> Advanced Security Details
                                                            </h4>
                                                            <div className="space-y-3 text-sm bg-slate-50 p-5 rounded-xl border border-slate-200 shadow-inner">
                                                                <p className="flex justify-between items-center"><span className="font-semibold text-slate-600">System Reference ID</span> <span className="font-mono text-xs font-bold text-slate-500 bg-white px-2 py-1 rounded border border-slate-200">{log.event_id}</span></p>
                                                                <p className="flex justify-between items-center"><span className="font-semibold text-slate-600">IP Address</span> <span className="text-slate-500">{log.ip_address || 'Internal/NA'}</span></p>
                                                                <p className="flex flex-col gap-1.5 mt-2">
                                                                    <span className="font-semibold text-slate-600">Device Environment</span>
                                                                    {(() => {
                                                                        const device = parseDeviceInfo(log.device_info);
                                                                        return (
                                                                            <div className="flex items-center gap-2 mt-1">
                                                                                <span className="bg-indigo-50 text-indigo-700 px-2.5 py-1 rounded-md text-xs font-bold border border-indigo-100 shadow-sm">
                                                                                    {device.os}
                                                                                </span>
                                                                                <span className="bg-slate-100 text-slate-600 px-2.5 py-1 rounded-md text-xs font-bold border border-slate-200 shadow-sm">
                                                                                    {device.browser}
                                                                                </span>
                                                                                
                                                                                <div className="relative group flex items-center ml-2">
                                                                                    <span className="text-slate-400 cursor-help text-xs font-medium border-b border-dashed border-slate-300">
                                                                                        View Raw
                                                                                    </span>
                                                                                    <div className="absolute bottom-full left-1/2 -translate-x-1/2 mb-2 hidden group-hover:block w-64 p-3 bg-slate-800 text-slate-200 text-[10px] rounded-lg shadow-xl z-50 font-mono break-words leading-relaxed border border-slate-700">
                                                                                        {device.raw}
                                                                                        <div className="absolute top-full left-1/2 -translate-x-1/2 border-4 border-transparent border-t-slate-800"></div>
                                                                                    </div>
                                                                                </div>
                                                                            </div>
                                                                        );
                                                                    })()}
                                                                </p>
                                                                <div className="pt-4 mt-4 border-t border-slate-200">
                                                                    <p className="font-bold text-slate-700 text-xs uppercase tracking-wide mb-2 flex items-center gap-1.5"><Shield size={12} className="text-emerald-500" /> SHA-256 Ledger Block Signature</p>
                                                                    <p className="font-mono text-xs bg-slate-900 p-3 rounded-lg text-emerald-400 break-all border border-slate-800 shadow-xl selection:bg-indigo-500/50">
                                                                        {log.record_hash}
                                                                    </p>
                                                                </div>
                                                            </div>
                                                        </div>

                                                        {(log.previous_value || log.new_value || log.details) && (
                                                            <div>
                                                                <h4 className="text-xs font-extrabold text-slate-400 uppercase tracking-widest mb-4">Cryptographic Payload</h4>
                                                                <div className="space-y-4">
                                                                    {log.previous_value && <p className="text-sm"><span className="font-semibold text-slate-600 mb-1.5 block">State Deprecated (Old):</span> <span className="text-rose-500 bg-rose-50/50 p-2.5 rounded-lg text-xs font-mono border border-rose-100 block break-words">{log.previous_value}</span></p>}
                                                                    {log.new_value && <p className="text-sm"><span className="font-semibold text-slate-600 mb-1.5 block">State Asserted (New):</span> <span className="text-emerald-600 bg-emerald-50/50 p-2.5 rounded-lg text-xs font-mono border border-emerald-100 block break-words">{log.new_value}</span></p>}

                                                                        {log.details && (
                                                                            <div>
                                                                                <div className="flex justify-between items-center mb-1.5">
                                                                                    <span className="font-semibold text-slate-600 text-sm">Context Object Array:</span>
                                                                                    {log.event_action === 'INGESTION_COMPLETED' && log.details.ingested_documents && (
                                                                                        <button
                                                                                            onClick={() => handleExportBatchExcel(log)}
                                                                                            className="flex items-center gap-1.5 text-xs font-bold bg-emerald-50 text-emerald-600 px-3 py-1.5 rounded-lg border border-emerald-200 hover:bg-emerald-100 hover:text-emerald-700 transition-colors"
                                                                                        >
                                                                                            <Download size={14} />
                                                                                            Export Batch Excel
                                                                                        </button>
                                                                                    )}
                                                                                </div>
                                                                                <pre className="bg-[#0f111a] border border-[#1a1b26] text-[#7aa2f7] p-4 rounded-xl text-xs overflow-x-auto custom-scrollbar font-mono shadow-2xl leading-relaxed">
                                                                                    {JSON.stringify(log.details, null, 2)}
                                                                                </pre>
                                                                            </div>
                                                                        )}
                                                                </div>
                                                            </div>
                                                        )}
                                                    </div>
                                                </td>
                                            </tr>
                                        )}
                                    </React.Fragment>
                                ))
                            )}
                        </tbody>
                    </table>
                </div>
            </div>
        </div>
    );
};

export default AuditPage;
