import React, { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { PenTool, X, Lock, User, FileText, Loader2, ShieldCheck } from 'lucide-react';
import { verifyGmpSignature } from '../services/api';
import toast from 'react-hot-toast';

const GmpSignatureModal = ({
    isOpen,
    onClose,
    onConfirm,
    title = "Electronic Signature Required",
    message = "This action requires an electronic signature and justification in accordance with 21 CFR Part 11.",
    loading = false // Parent loading state if action takes time after signature validation
}) => {
    const modalRef = useRef(null);
    const [username, setUsername] = useState('');
    const [password, setPassword] = useState('');
    const [justification, setJustification] = useState('');
    const [isVerifying, setIsVerifying] = useState(false);

    // Auto-fill username when opened
    useEffect(() => {
        if (isOpen) {
            setPassword('');
            setJustification('');
            const storedUser = localStorage.getItem('username');
            if (storedUser) setUsername(storedUser);
        }
    }, [isOpen]);

    // Handle Escape Key
    useEffect(() => {
        const handleEscape = (e) => {
            if (e.key === 'Escape' && isOpen && !loading && !isVerifying) onClose();
        };
        window.addEventListener('keydown', handleEscape);
        return () => window.removeEventListener('keydown', handleEscape);
    }, [isOpen, onClose, loading, isVerifying]);

    if (!isOpen) return null;

    const handleSubmit = async (e) => {
        e.preventDefault();
        if (!username || !password || !justification.trim()) {
            toast.error("All fields (Username, Password, Justification) are required.");
            return;
        }

        setIsVerifying(true);
        try {
            await verifyGmpSignature(username, password);
            // Signature verified successfully -> pass justification up.
            // The credentials are also passed (2nd argument) for actions whose backend
            // endpoint re-verifies the signature itself; other callers simply ignore it.
            onConfirm(justification, { username, password });
        } catch (err) {
            const errorMsg = err.response?.data?.detail || "Invalid credentials. Signature rejected.";
            toast.error(errorMsg);
        } finally {
            setIsVerifying(false);
        }
    };

    const isBusy = loading || isVerifying;

    return createPortal(
        <div className="fixed inset-0 z-[9999] flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-sm animate-fade-in">
            <div
                ref={modalRef}
                className="bg-white rounded-2xl w-full max-w-md shadow-2xl overflow-hidden border border-indigo-100 animate-slide-up"
            >
                {/* Header */}
                <div className="bg-indigo-50 border-b border-indigo-100 p-6 flex justify-between items-start">
                    <div className="flex gap-4">
                        <div className="p-3 bg-white rounded-xl shadow-sm border border-indigo-100 text-indigo-600">
                            <PenTool size={24} />
                        </div>
                        <div>
                            <h2 className="text-xl font-bold text-slate-900 flex items-center gap-2">
                                {title} <ShieldCheck size={18} className="text-emerald-500" />
                            </h2>
                            <p className="text-slate-500 text-xs mt-1 leading-relaxed max-w-[280px]">
                                {message}
                            </p>
                        </div>
                    </div>
                    <button
                        onClick={onClose}
                        disabled={isBusy}
                        className="text-slate-400 hover:text-slate-600 hover:bg-white p-2 rounded-full transition-colors disabled:opacity-50"
                    >
                        <X size={20} />
                    </button>
                </div>

                {/* Body Form */}
                <form onSubmit={handleSubmit} className="p-6 space-y-5">

                    {/* Username Field */}
                    <div>
                        <label className="block text-sm font-semibold text-slate-700 mb-2.5">User ID</label>
                        <div className="relative">
                            <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-slate-400">
                                <User size={18} />
                            </div>
                            <input
                                type="text"
                                value={username}
                                readOnly={true}
                                disabled={true}
                                className="w-full pl-10 pr-4 py-3 bg-slate-100 border border-slate-200 rounded-xl outline-none transition-all font-semibold text-slate-500 cursor-not-allowed select-none"
                                placeholder="System User"
                            />
                        </div>
                    </div>

                    {/* Password Field */}
                    <div>
                        <label className="block text-sm font-semibold text-slate-700 mb-2.5">Password</label>
                        <div className="relative">
                            <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-slate-400">
                                <Lock size={18} />
                            </div>
                            <input
                                type="password"
                                value={password}
                                onChange={(e) => setPassword(e.target.value)}
                                disabled={isBusy}
                                className="w-full pl-10 pr-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-400 font-medium text-slate-800 disabled:opacity-60"
                                placeholder="Enter your password"
                            />
                        </div>
                    </div>

                    {/* Justification Field */}
                    <div>
                        <label className="block text-sm font-semibold text-slate-700 mb-2.5">Reason for Change / Justification</label>
                        <div className="relative">
                            <div className="absolute top-3 left-3 pointer-events-none text-slate-400">
                                <FileText size={18} />
                            </div>
                            <textarea
                                value={justification}
                                onChange={(e) => setJustification(e.target.value)}
                                disabled={isBusy}
                                rows={3}
                                className="w-full pl-10 pr-4 py-3 bg-slate-50 border border-slate-200 rounded-xl focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-400 text-sm disabled:opacity-60 resize-none"
                                placeholder="Required for audit trail..."
                            />
                        </div>
                    </div>

                    {/* Actions */}
                    <div className="flex gap-3 pt-2">
                        <button
                            type="button"
                            onClick={onClose}
                            disabled={isBusy}
                            className="flex-1 px-4 py-3 text-sm font-semibold text-slate-600 bg-white border border-slate-300 rounded-xl hover:bg-slate-50 focus:outline-none focus:ring-2 focus:ring-slate-200 transition-colors disabled:opacity-50"
                        >
                            Cancel
                        </button>
                        <button
                            type="submit"
                            disabled={isBusy}
                            className="flex-1 px-4 py-3 text-sm font-semibold text-white bg-indigo-600 hover:bg-indigo-700 rounded-xl focus:outline-none focus:ring-2 focus:ring-indigo-500 focus:ring-offset-1 transition-all flex items-center justify-center gap-2 shadow-sm disabled:opacity-70 disabled:cursor-not-allowed"
                        >
                            {isBusy ? <Loader2 size={18} className="animate-spin" /> : <PenTool size={18} />}
                            {isBusy ? "Processing..." : "Sign & Confirm"}
                        </button>
                    </div>

                </form>
            </div>
        </div>,
        document.body
    );
};

export default GmpSignatureModal;
