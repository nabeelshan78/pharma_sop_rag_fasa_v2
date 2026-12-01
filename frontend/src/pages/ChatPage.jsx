import React, { useState, useRef, useEffect } from 'react';
import { Send, Bot, User, Sparkles, FileText, Search, BookOpen, AlertCircle } from 'lucide-react';
import { useChat } from '../context/ChatProvider';
import ReactMarkdown from 'react-markdown';
import CitationTooltip from '../components/CitationTooltip';
import { getFeatureFlags } from '../services/api';
import toast from 'react-hot-toast';
import BrandLogo from '../components/BrandLogo';
const ChatPage = () => {
    const role = localStorage.getItem('role') || 'Guest';
    const isAdmin = role === 'FASA SUPER ADMIN' || role === 'Admin';
    // 1. Get State from Context
    const {
        messages,
        isChatLoading,
        sendMessage,
        // Search State (Now History)
        searchHistory,
        isSearchLoading,
        runSearch
    } = useChat();

    // 2. Local State
    const [activeTab, setActiveTab] = useState('chat');
    const [input, setInput] = useState("");
    const [useSmartRewrite, setUseSmartRewrite] = useState(false);
    const [selectedLanguage, setSelectedLanguage] = useState("English");
    const [queryRewriteVisible, setQueryRewriteVisible] = useState(false);
    const [languageSelectorVisible, setLanguageSelectorVisible] = useState(true);
    const bottomRef = useRef(null);
    const textareaRef = useRef(null);

    const isBusy = activeTab === 'chat' ? isChatLoading : isSearchLoading;

    // Auto-scroll for BOTH tabs now
    useEffect(() => {
        bottomRef.current?.scrollIntoView({ behavior: "smooth" });
    }, [messages, searchHistory, isChatLoading, isSearchLoading, activeTab]);

    // Fetch feature flags to decide if query rewrite toggle is visible
    useEffect(() => {
        const loadFeatureFlags = async () => {
            try {
                const flags = await getFeatureFlags();
                setQueryRewriteVisible(flags.query_rewrite_enabled);
                setLanguageSelectorVisible(flags.language_selector_enabled !== false);
                // Disable rewrite if the feature was just turned off
                if (!flags.query_rewrite_enabled) {
                    setUseSmartRewrite(false);
                }
            } catch (err) {
                console.error('Failed to load feature flags:', err);
                setQueryRewriteVisible(false);
                setLanguageSelectorVisible(true);
                setUseSmartRewrite(false);
            }
        };
        loadFeatureFlags();
    }, []);

    // 🔥 NEW: Reset textarea height when input clears (e.g., after sending)
    useEffect(() => {
        if (input === "" && textareaRef.current) {
            textareaRef.current.style.height = '56px'; // Reset to base 1-line height
        }
    }, [input]);

    // --- HANDLER ---
    const handleSend = async (e) => {
        e.preventDefault();
        if (!input.trim()) return;

        if (activeTab === 'chat') {
            await sendMessage(input, useSmartRewrite, selectedLanguage);
        } else {
            await runSearch(input);
        }
        setInput("");
    };

    // 🔥 NEW: Auto-resize textarea as user types
    const handleInputChange = (e) => {
        setInput(e.target.value);
        if (textareaRef.current) {
            textareaRef.current.style.height = 'auto'; // Shrink if text was deleted
            textareaRef.current.style.height = `${textareaRef.current.scrollHeight}px`; // Grow to fit
        }
    };

    // 🔥 NEW: Submit on Enter, New Line on Shift+Enter
    const handleKeyDown = (e) => {
        if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            handleSend(e);
        }
    };

    // --- CITATION FORMATTER ---
    const formatCitations = (text) => {
        if (!text) return '';
        
        // The Python backend guarantees the text is perfectly formatted and sequenced as [Source X].
        // We simply convert it into a Markdown link so ReactMarkdown renders the Tooltip.
        return text.replace(/\[Source (\d+)\]/g, '[Source $1](#cite-$1)');
    };

    return (
        <div className="flex flex-col absolute inset-0 z-20 bg-slate-50">

            {/* 1. TOP TOGGLE BAR */}
            <div className="bg-white border-b border-gray-200 px-6 py-3 flex justify-center">
                <div className="bg-gray-100 p-1 rounded-lg flex gap-1">
                    <button
                        onClick={() => setActiveTab('chat')}
                        className={`flex items-center gap-2 px-4 py-2 rounded-md text-sm font-medium transition-all ${activeTab === 'chat' ? 'bg-white text-blue-600 shadow-sm' : 'text-gray-500 hover:text-gray-700'
                            }`}
                    >
                        <Bot size={18} /> Neural Chat
                    </button>
                    <button
                        onClick={() => setActiveTab('search')}
                        className={`flex items-center gap-2 px-4 py-2 rounded-md text-sm font-medium transition-all ${activeTab === 'search' ? 'bg-white text-blue-600 shadow-sm' : 'text-gray-500 hover:text-gray-700'
                            }`}
                    >
                        <Search size={18} /> Key Terms
                    </button>
                </div>
            </div>

            {/* 2. MAIN CONTENT AREA */}
            <div className="flex-1 overflow-y-auto p-4 sm:p-6 space-y-6 scrollbar-thin scrollbar-thumb-gray-300">

                {/* === VIEW A: CHAT === */}
                {activeTab === 'chat' && (
                    <>
                        {messages.length === 0 && (
                            <div className="flex flex-col items-center justify-center h-full text-center space-y-6 animate-fade-in-up">
                                <div className="bg-white p-5 rounded-3xl shadow-xl shadow-blue-100 ring-1 ring-blue-50">
                                    <BrandLogo size={72} maxWidth={200} />
                                </div>
                                <div className="space-y-2">
                                    <h2 className="text-3xl font-bold bg-gradient-to-r from-blue-600 to-indigo-600 bg-clip-text text-transparent">FASA Neural Core</h2>
                                    <p className="text-slate-500 max-w-md mx-auto">FASA is ready. Ask questions about your SOPs or documents.</p>
                                </div>
                            </div>
                        )}

                        {messages.map((msg, i) => (
                            <div key={i} className={`flex gap-4 ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}>
                                {msg.role === 'assistant' && (
                                    <div className="w-8 h-8 rounded-full bg-indigo-100 flex items-center justify-center flex-shrink-0 mt-1 border border-indigo-200">
                                        <Bot size={16} className="text-indigo-600" />
                                    </div>
                                )}
                                <div className={`flex flex-col max-w-[85%] sm:max-w-[75%] ${msg.role === 'user' ? 'items-end' : 'items-start'}`}>
                                    <div className={`px-5 py-4 rounded-2xl shadow-sm relative text-sm sm:text-base leading-relaxed ${msg.role === 'user' ? 'bg-gradient-to-br from-indigo-500 to-blue-600 text-white rounded-br-sm shadow-blue-500/20 shadow-md' : 'bg-white border border-slate-200 text-slate-800 rounded-bl-sm shadow-sm'
                                        }`}>
                                        {/* <div className="whitespace-pre-wrap">{msg.content}</div> */}
                                        <div className="prose prose-sm max-w-none dark:prose-invert relative [&>p]:mb-3 [&>p:last-child]:mb-0">
                                            <ReactMarkdown
                                                components={{
                                                    a: ({ node, href, children, ...props }) => {
                                                        if (href && href.startsWith('#cite-')) {
                                                            const citationId = parseInt(href.replace('#cite-', ''), 10);
                                                            const sourceData = msg.sources && msg.sources[citationId - 1];
                                                            return <CitationTooltip citationId={citationId} sourceData={sourceData} />;
                                                        }
                                                        return (
                                                            <a href={href} target="_blank" rel="noopener noreferrer" {...props}>
                                                                {children}
                                                            </a>
                                                        );
                                                    }
                                                }}
                                            >
                                                {formatCitations(msg.content)}
                                            </ReactMarkdown>
                                        </div>
                                        {isAdmin && queryRewriteVisible && msg.rewrittenQuery && (
                                            <div className="mt-3 border-t border-slate-100 pt-2">
                                                <details className="group">
                                                    <summary className="flex items-center gap-1.5 text-xs text-indigo-400 cursor-pointer hover:text-indigo-600 select-none font-semibold transition-colors">
                                                        <Sparkles size={12} /> View AI Query Expansion
                                                    </summary>
                                                    <div className="mt-2 p-3 bg-indigo-50/50 border border-indigo-100 rounded-lg text-indigo-800 font-mono text-[11px] leading-relaxed break-words shadow-inner">
                                                        {msg.rewrittenQuery}
                                                    </div>
                                                </details>
                                            </div>
                                        )}
                                    </div>
                                    {/* {msg.sources && msg.sources.length > 0 && (
                                <div className="mt-2 flex flex-wrap gap-2 ml-1">
                                    {msg.sources.map((s, idx) => (
                                        <div key={idx} className="flex items-center gap-1.5 bg-white border border-gray-200 text-xs text-gray-500 px-2 py-1 rounded-md shadow-sm">
                                            <FileText size={12} className="text-blue-400" />
                                            <span className="truncate max-w-[150px]">{s.file} (Pg {s.page})</span>
                                        </div>
                                    ))}
                                </div>
                            )} */}
                                </div>
                                {msg.role === 'user' && (
                                    <div className="w-8 h-8 rounded-full bg-blue-100 flex items-center justify-center flex-shrink-0 mt-1 border border-blue-200">
                                        <User size={16} className="text-blue-600" />
                                    </div>
                                )}
                            </div>
                        ))}

                        {isChatLoading && (
                            <div className="flex gap-4 justify-start animate-fade-in-up">
                                <div className="w-8 h-8 rounded-full bg-indigo-100 flex items-center justify-center flex-shrink-0 border border-indigo-200"><Bot size={16} className="text-indigo-600" /></div>
                                <div className="bg-white border border-slate-200 px-5 py-4 rounded-2xl rounded-bl-sm shadow-sm flex items-center gap-3">
                                    <span className="text-sm text-slate-500 font-medium">FASA is thinking...</span>
                                    <div className="flex gap-1.5">
                                        <span className="w-1.5 h-1.5 bg-indigo-400 rounded-full animate-pulse"></span>
                                        <span className="w-1.5 h-1.5 bg-indigo-400 rounded-full animate-pulse delay-100"></span>
                                        <span className="w-1.5 h-1.5 bg-indigo-400 rounded-full animate-pulse delay-200"></span>
                                    </div>
                                </div>
                            </div>
                        )}
                    </>
                )}

                {/* === VIEW B: KEY TERMS SEARCH (Now with History!) === */}
                {activeTab === 'search' && (
                    <div className="max-w-4xl mx-auto space-y-8 pb-10">

                        {searchHistory.length === 0 && !isSearchLoading && (
                            <div className="flex flex-col items-center justify-center pt-20 text-center space-y-6 animate-fade-in-up">
                                <div className="bg-white p-6 rounded-full shadow-xl shadow-purple-100 ring-1 ring-purple-50">
                                    <Search size={48} className="text-purple-600" />
                                </div>
                                <div className="space-y-2">
                                    <h2 className="text-3xl font-bold bg-gradient-to-r from-purple-600 to-pink-600 bg-clip-text text-transparent">Keyword Discovery</h2>
                                    <p className="text-slate-500 max-w-md mx-auto">Search for specific terms (e.g., "CAPA", "Safety") to find exact matches.</p>
                                </div>
                            </div>
                        )}

                        {/* Iterate through History */}
                        {searchHistory.map((item, idx) => (
                            <div key={idx} className="animate-fade-in">

                                {/* CASE 1: USER SEARCH TERM */}
                                {item.type === 'user' && (
                                    <div className="flex justify-end mb-4">
                                        <div className="bg-purple-600 text-white px-5 py-3 rounded-2xl rounded-br-sm shadow-md text-base">
                                            Searching for: <strong>"{item.term}"</strong>
                                        </div>
                                        <div className="w-8 h-8 rounded-full bg-purple-100 flex items-center justify-center flex-shrink-0 ml-3 border border-purple-200">
                                            <User size={16} className="text-purple-600" />
                                        </div>
                                    </div>
                                )}

                                {/* CASE 2: SEARCH RESULTS */}
                                {item.type === 'results' && (
                                    <div className="space-y-4 mb-8">
                                        <div className="flex items-center gap-2 mb-2">
                                            <div className="h-px bg-gray-200 flex-1"></div>
                                            <span className="text-xs font-bold text-gray-400 uppercase">Results for "{item.term}"</span>
                                            <div className="h-px bg-gray-200 flex-1"></div>
                                        </div>

                                        {item.data.length === 0 ? (
                                            <div className="flex flex-col items-center justify-center py-8 text-gray-500 bg-white rounded-xl border border-dashed border-gray-300">
                                                <AlertCircle size={24} className="mb-2 text-gray-400" />
                                                <p>No exact matches found.</p>
                                            </div>
                                        ) : (
                                            item.data.map((result, rIdx) => (
                                                <div key={rIdx} className="bg-white rounded-xl border border-gray-200 shadow-sm hover:shadow-md transition-shadow overflow-hidden">
                                                    <div className="bg-gray-50 px-6 py-3 border-b border-gray-100 flex justify-between items-center">
                                                        <h3 className="font-semibold text-gray-800 flex items-center gap-2 text-sm">
                                                            <BookOpen size={16} className="text-purple-600" />
                                                            {result['SOP Title']}
                                                        </h3>
                                                        <span className="bg-purple-100 text-purple-700 text-xs font-bold px-2 py-1 rounded">Score: {result.Relevance}</span>
                                                    </div>
                                                    <div className="p-5 space-y-3">
                                                        <div className="text-xs text-gray-500"><span className="font-semibold text-gray-700">Doc No:</span> {result['Doc Number']} (Pages: {result.Pages})</div>
                                                        <div className="bg-gray-50 rounded-lg p-3 text-sm text-gray-700 font-mono leading-relaxed border border-gray-100">
                                                            {result.Snippets.split('\n').map((snip, sIdx) => (
                                                                <p key={sIdx} className="mb-2 last:mb-0 border-l-2 border-purple-300 pl-3">{snip}</p>
                                                            ))}
                                                        </div>
                                                    </div>
                                                </div>
                                            ))
                                        )}
                                    </div>
                                )}

                                {/* CASE 3: SEARCH ERROR */}
                                {item.type === 'error' && (
                                    <div className="flex flex-col items-center justify-center py-6 px-4 mb-8 text-center bg-rose-50 rounded-xl border border-rose-200 shadow-sm animate-fade-in-up">
                                        <AlertCircle size={28} className="mb-2 text-rose-500" />
                                        <p className="font-bold text-sm text-rose-700">Search Request Failed: LLM or Qdrant database is offline</p>
                                        <p className="text-xs text-rose-500 mt-1 max-w-md">
                                            {item.message}
                                        </p>
                                    </div>
                                )}

                            </div>
                        ))}

                        {isSearchLoading && (
                            <div className="flex flex-col items-center justify-center py-10">
                                <Sparkles className="text-purple-500 animate-spin mb-4" size={32} />
                                <p className="text-gray-500">Scanning documents...</p>
                            </div>
                        )}
                    </div>
                )}

                <div ref={bottomRef} />
            </div>

            {/* 3. INPUT AREA */}
            <div className="p-4 bg-white/70 backdrop-blur-xl border-t border-slate-200 sticky bottom-0 z-20">
                <div className="max-w-4xl mx-auto flex flex-col gap-2">
                    {activeTab === 'chat' && (
                        <div className="flex items-center justify-between px-2 animate-fade-in text-sm mb-1">
                            {languageSelectorVisible ? (
                                <select
                                    value={selectedLanguage}
                                    onChange={(e) => setSelectedLanguage(e.target.value)}
                                    disabled={isBusy}
                                    className="bg-transparent text-xs text-slate-500 font-medium py-1 px-2 rounded-md hover:bg-slate-100 transition-colors outline-none focus:ring-2 focus:ring-indigo-300 border border-transparent hover:border-slate-200 cursor-pointer"
                                >
                                    <option value="Neutral">Neutral</option>
                                    <option value="English">English</option>
                                    <option value="German">German</option>
                                    <option value="Italian">Italian</option>
                                    <option value="Portuguese">Portuguese</option>
                                    <option value="Spanish">Spanish</option>
                                </select>
                            ) : <div></div>}

                            {queryRewriteVisible && (
                                <label className="flex items-center gap-2 cursor-pointer group ml-auto">
                                    <span className="text-xs text-slate-500 font-medium group-hover:text-slate-700 transition-colors">✨ Smart Query Enhancement</span>
                                    <div className="relative inline-flex items-center cursor-pointer">
                                        <input
                                            type="checkbox"
                                            className="sr-only peer"
                                            checked={useSmartRewrite}
                                            onChange={(e) => setUseSmartRewrite(e.target.checked)}
                                            disabled={isBusy}
                                        />
                                        <div className="w-8 h-4 bg-slate-200 peer-focus:outline-none peer-focus:ring-2 peer-focus:ring-indigo-300 rounded-full peer peer-checked:after:translate-x-full peer-checked:after:border-white after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white after:border-gray-300 after:border after:rounded-full after:h-3 after:w-3 after:transition-all peer-checked:bg-indigo-500 disabled:opacity-50 disabled:cursor-not-allowed"></div>
                                    </div>
                                </label>
                            )}
                        </div>
                    )}
                    <form onSubmit={handleSend} className="relative flex items-end w-full gap-2">
                        <textarea
                            ref={textareaRef}
                            value={input}
                            onChange={handleInputChange}
                            onKeyDown={handleKeyDown}
                            placeholder={activeTab === 'chat' ? "Ask the Neural Core..." : "Enter specific key term..."}
                            rows={1}
                            style={{ maxHeight: '120px', minHeight: '56px' }}
                            className={`w-full pl-6 pr-14 py-4 bg-white border-slate-200 border rounded-3xl shadow-sm focus:outline-none focus:ring-[3px] transition-all placeholder:text-slate-400 text-slate-800 font-medium resize-none overflow-y-auto input-scrollbar ${
                                activeTab === 'chat' ? 'focus:ring-indigo-500/20 focus:border-indigo-500' : 'focus:ring-purple-500/20 focus:border-purple-500'
                            }`}
                            disabled={isBusy}
                        />
                        {/* <textarea
                            ref={textareaRef}
                            value={input}
                            onChange={handleInputChange}
                            onKeyDown={handleKeyDown}
                            placeholder={activeTab === 'chat' ? "Ask the Neural Core..." : "Enter specific key term..."}
                            rows={1}
                            style={{ maxHeight: '120px', minHeight: '56px' }}
                            className={`w-full pl-6 pr-14 py-4 bg-white border-slate-200 border rounded-3xl shadow-sm focus:outline-none focus:ring-[3px] transition-all placeholder:text-slate-400 text-slate-800 font-medium resize-none overflow-y-auto scrollbar-thin ${
                                activeTab === 'chat' ? 'focus:ring-indigo-500/20 focus:border-indigo-500' : 'focus:ring-purple-500/20 focus:border-purple-500'
                            }`}
                            disabled={isBusy}
                        /> */}
                        <button
                            type="submit"
                            disabled={isBusy || !input.trim()}
                            className={`absolute right-2 bottom-1.5 p-3 text-white rounded-full transition-all duration-200 shadow-md hover:shadow-lg hover:-translate-y-0.5 disabled:opacity-50 disabled:hover:translate-y-0 disabled:hover:shadow-md ${
                                activeTab === 'chat' ? 'bg-gradient-to-r from-indigo-500 to-blue-600' : 'bg-gradient-to-r from-purple-500 to-pink-600'
                            }`}
                        >
                            {isBusy ? <Sparkles size={20} className="animate-spin" /> : (activeTab === 'chat' ? <Send size={20} /> : <Search size={20} />)}
                        </button>
                    </form>
                </div>
            </div>
        </div>
    );
};

export default ChatPage;