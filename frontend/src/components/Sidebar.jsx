import React from 'react';
import { NavLink, useNavigate } from 'react-router-dom';
import { useChat } from '../context/ChatProvider';
import { MessageSquare, FileText, LogOut, Users, Settings, Shield, Sliders } from 'lucide-react';
import { logout } from '../services/api';
import BrandLogo from './BrandLogo';
import { APP_NAME, APP_FULL_NAME, APP_VERSION } from '../appInfo';

const Sidebar = ({ isOpen = true }) => {
  const navigate = useNavigate();
  const role = localStorage.getItem('role') || 'Guest';
  const username = localStorage.getItem('username') || 'User';

  const { clearChat } = useChat();

  const handleLogout = async () => {
    try {
      await logout();
    } catch (e) {
      console.error("Logout API failed", e);
    }
    localStorage.clear();
    clearChat();
    navigate('/login');
  };

  const navClass = ({ isActive }) =>
    `flex items-center gap-3 px-4 py-3 text-sm font-medium rounded-xl transition-all duration-200 group ${isActive
      ? 'bg-indigo-600 text-white shadow-md shadow-indigo-900/20'
      : 'text-slate-400 hover:bg-slate-800/80 hover:text-slate-200'
    }`;

  return (
    <div className={`bg-slate-900 text-white flex flex-col h-full border-r border-slate-800 relative z-20 transition-all duration-300 overflow-hidden ${isOpen ? 'w-64' : 'w-0 border-transparent'}`}>
      <div className="w-64 flex flex-col h-full">
      {/* --- UPDATED HEADER SECTION --- */}
      <div className="flex items-center gap-3 px-6 py-8" title={`${APP_NAME} — ${APP_FULL_NAME}, version ${APP_VERSION}`}>
        <BrandLogo size={40} maxWidth={96} className="shrink-0 drop-shadow-md" />
        <div className="min-w-0">
          <div className="flex items-center gap-2">
            <span className="text-xl font-bold tracking-tight text-white leading-none">{APP_NAME}</span>
            <span className="px-1.5 py-0.5 rounded-md bg-indigo-500/15 border border-indigo-400/30 text-[10px] font-bold text-indigo-300 leading-none tracking-wide">
              v{APP_VERSION}
            </span>
          </div>
          <span className="text-[10px] font-semibold text-indigo-400 uppercase tracking-widest mt-1.5 block">Neural Core</span>
        </div>
      </div>

      <nav className="flex-1 px-4 space-y-1 overflow-y-auto scrollbar-hide">
        {/* 1. CHAT */}
        <NavLink to="/" className={navClass}>
          <MessageSquare size={18} className="text-inherit" /> Chat
        </NavLink>

        {/* 2. SOP MANAGEMENT */}
        {role !== 'Operator' && (
          <NavLink to="/sops" className={navClass}>
            <FileText size={18} className="text-inherit" /> SOP Management
          </NavLink>
        )}

        {/* 3. USER MANAGEMENT */}
        {(role === 'FASA SUPER ADMIN' || role === 'Admin') && (
          <NavLink to="/users" className={navClass}>
            <Users size={18} className="text-inherit" /> User Management
          </NavLink>
        )}

        {/* 4. SYSTEM CONFIG */}
        {(role === 'FASA SUPER ADMIN' || role === 'Admin') && (
          <NavLink to="/system" className={navClass}>
            <Settings size={18} className="text-inherit" /> System Config
          </NavLink>
        )}
        {role === 'FASA SUPER ADMIN' && (
          <NavLink to="/advanced-config" className={navClass}>
            <Sliders size={18} className="text-inherit" /> AI Tuning
          </NavLink>
        )}

        {/* 5. AUDIT TRAIL */}
        {(role === 'FASA SUPER ADMIN' || role === 'QA Operator' || role === 'Admin') && (
          <NavLink to="/audit" className={navClass}>
            <Shield size={18} className="text-inherit" /> Audit Trail
          </NavLink>
        )}
      </nav>

      {/* FOOTER AREA: Profile Profile + Logout */}
      <div className="p-4 mt-auto border-t border-slate-800 bg-slate-900/50">
        {/* User Profile Info */}
        <div className="flex items-center gap-3 px-2 py-3 mb-2 rounded-xl">
          <div className="w-10 h-10 rounded-full bg-gradient-to-br from-indigo-500 to-purple-600 flex items-center justify-center text-sm font-bold text-white shadow-inner ring-2 ring-slate-800">
            {username.charAt(0).toUpperCase()}
          </div>
          <div className="flex flex-col">
            <span className="text-sm font-bold text-slate-100 leading-tight">{username}</span>
            <span className="text-[10px] font-bold text-indigo-400 uppercase tracking-widest mt-0.5">{role}</span>
          </div>
        </div>

        {/* Logout Button */}
        <button
          onClick={handleLogout}
          className="flex items-center gap-3 w-full px-4 py-2.5 text-sm font-medium text-slate-400 hover:text-red-400 hover:bg-slate-800/80 rounded-xl transition-all duration-200"
        >
          <LogOut size={18} /> Logout Session
        </button>
      </div>
      </div>
    </div>
  );
};

export default Sidebar;