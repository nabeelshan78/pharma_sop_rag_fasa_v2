import React, { createContext, useState, useContext } from 'react';
import { chatQuery, keywordSearch } from '../services/api';

const ChatContext = createContext();

export const ChatProvider = ({ children }) => {
  // === CHAT STATE ===
  const [messages, setMessages] = useState([]);
  const [isChatLoading, setIsChatLoading] = useState(false);

  // === SEARCH STATE (Updated) ===
  // We now store a history list: [{ type: 'user', term: '...' }, { type: 'results', data: [...] }]
  const [searchHistory, setSearchHistory] = useState([]);
  const [isSearchLoading, setIsSearchLoading] = useState(false);

  // --- Chat Action ---
  const sendMessage = async (text, rewriteQuery = false, targetLanguage = "English") => {
    const userMsg = { role: 'user', content: text };
    setMessages(prev => [...prev, userMsg]);
    setIsChatLoading(true);

    try {
      const data = await chatQuery(text, rewriteQuery, targetLanguage);
      const botMsg = { 
        role: 'assistant', 
        content: data.answer, 
        sources: data.sources,
        rewrittenQuery: data.rewritten_query 
      };
      setMessages(prev => [...prev, botMsg]);
    } catch (err) {
      if (err.response?.status === 503 && err.response?.data?.detail === "Server Busy") {
        setMessages(prev => [...prev, { role: 'assistant', content: "The Neural Engine is currently serving the maximum number of users. Please try asking again in a few seconds." }]);
      } else {
        setMessages(prev => [...prev, { role: 'assistant', content: "Error: Could not connect to Neural Core. LLM or qdrant database is offline." }]);
      }
    } finally {
      setIsChatLoading(false);
    }
  };

  // --- Search Action (FIXED: Appends history) ---
  const runSearch = async (term) => {
    // 1. Add User's "Question" to history immediately
    const userEntry = { type: 'user', term: term };
    setSearchHistory(prev => [...prev, userEntry]);

    setIsSearchLoading(true);

    try {
      const results = await keywordSearch(term);
      // 2. Add System's "Results" to history
      const resultEntry = { type: 'results', data: results, term: term };
      setSearchHistory(prev => [...prev, resultEntry]);
    } catch (err) {
      console.error("Search failed", err);
      // Extract specific backend error or fallback to a generic network error
      const errorMsg = err.response?.data?.detail || err.message || "System Error: Neural Core Unavailable";
      
      setSearchHistory(prev => [...prev, { 
          type: 'error', 
          term: term, 
          message: errorMsg 
      }]);
    } finally {
      setIsSearchLoading(false);
    }
  };

  // --- Cleanup Action ---
  const clearChat = () => {
    setMessages([]);
    setIsChatLoading(false);

    setSearchHistory([]); // Clear search history too
    setIsSearchLoading(false);
  };

  return (
    <ChatContext.Provider value={{
      messages,
      isChatLoading,
      sendMessage,
      // Export New Search State
      searchHistory,
      isSearchLoading,
      runSearch,
      // Cleanup
      clearChat
    }}>
      {children}
    </ChatContext.Provider>
  );
};

export const useChat = () => useContext(ChatContext);