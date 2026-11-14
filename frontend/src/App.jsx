import React, { useState } from 'react';
import { BrowserRouter, Routes, Route, Navigate } from 'react-router-dom';
import { Menu } from 'lucide-react';
import LoginPage from './pages/LoginPage';
import DashboardPage from './pages/DashboardPage';
import ChatPage from './pages/ChatPage';
import AdminPage from './pages/AdminPage';
import SystemConfigPage from './pages/SystemConfigPage';
import AdvancedConfigPage from './pages/AdvancedConfigPage';
import AuditPage from './pages/AuditPage';
import Sidebar from './components/Sidebar';
import SessionManager from './components/SessionManager';
import { ChatProvider } from './context/ChatProvider';
import { Toaster } from 'react-hot-toast';

// Helper to decode JWT payloads synchronously
const parseJwt = (token) => {
  try {
    const base64Url = token.split('.')[1];
    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
    const jsonPayload = decodeURIComponent(
      window.atob(base64)
        .split('')
        .map((c) => '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2))
        .join('')
    );
    return JSON.parse(jsonPayload);
  } catch (e) {
    return null;
  }
};

// 👇 UPDATED: ProtectedRoute now handles the layout and the Top-Right ID Badge
const ProtectedRoute = ({ children, allowedRoles = [] }) => {
  const [isSidebarOpen, setIsSidebarOpen] = useState(true);
  const token = localStorage.getItem('token');
  const userRole = localStorage.getItem('role') || 'Guest';
  const username = localStorage.getItem('username') || 'User';

  // 1. Check Login
  if (!token) {
    return <Navigate to="/login" replace />;
  }

  // 2. NEW: Decode token and check if it is already expired
  const decoded = parseJwt(token);
  const currentTime = Date.now() / 1000;
  
  if (!decoded || !decoded.exp || decoded.exp < currentTime) {
    // Token is invalid or expired. Clear the garbage data and reject immediately.
    localStorage.clear();
    return <Navigate to="/login" replace />;
  }

  // 3. Check Permissions
  if (allowedRoles.length > 0 && !allowedRoles.includes(userRole)) {
    return <Navigate to="/" replace />;
  }


  // 4. Render Page with Sidebar + Toaster
  return (
    <div className="flex h-screen bg-slate-50 text-slate-900 font-sans antialiased overflow-hidden selection:bg-indigo-200">
      <Sidebar isOpen={isSidebarOpen} />

      {/* Main Content Area */}
      <div className="flex-1 flex flex-col relative bg-white border-l border-slate-200 shadow-[-4px_0_24px_-10px_rgba(0,0,0,0.05)] rounded-tl-2xl mt-2 overflow-hidden z-10 transition-all duration-300">
        
        {/* Toggle Sidebar Button */}
        <button 
          onClick={() => setIsSidebarOpen(!isSidebarOpen)}
          className="absolute top-4 left-4 z-50 p-2 bg-slate-100 text-slate-600 rounded-lg hover:bg-slate-200 transition-colors shadow-sm border border-slate-200 flex items-center justify-center"
          title="Toggle Sidebar"
        >
          <Menu size={20} />
        </button>

        {/* Scrollable Page Content */}
        <div className="flex-1 overflow-auto p-6 pt-16 md:p-10 md:pt-16 scrollbar-thin">
          {children}
        </div>
      </div>
    </div>
  );
};

function App() {
  return (
    <ChatProvider>
      <BrowserRouter>
        <Toaster
          position="top-right"
          containerStyle={{ zIndex: 999999 }}
          toastOptions={{
            className: 'text-sm font-medium',
            style: {
              background: '#ffffff',
              color: '#0f172a',
              boxShadow: '0 4px 6px -1px rgb(0 0 0 / 0.1), 0 2px 4px -2px rgb(0 0 0 / 0.1)',
              borderRadius: '0.75rem',
              border: '1px solid #e2e8f0',
            },
            success: { iconTheme: { primary: '#10b981', secondary: '#fff' } },
            error: { iconTheme: { primary: '#ef4444', secondary: '#fff' } }
          }}
        />
        <SessionManager />
        <Routes>
          <Route path="/login" element={<LoginPage />} />

          <Route path="/" element={
            <ProtectedRoute>
              <ChatPage />
            </ProtectedRoute>
          } />

          <Route path="/sops" element={
            <ProtectedRoute allowedRoles={['FASA SUPER ADMIN', 'Admin', 'QA Operator']}>
              <DashboardPage />
            </ProtectedRoute>
          } />

          <Route path="/users" element={
            <ProtectedRoute allowedRoles={['FASA SUPER ADMIN', 'Admin']}>
              <AdminPage />
            </ProtectedRoute>
          } />

          <Route path="/system" element={
            <ProtectedRoute allowedRoles={['FASA SUPER ADMIN', 'Admin']}>
              <SystemConfigPage />
            </ProtectedRoute>
          } />

          <Route path="/advanced-config" element={
            <ProtectedRoute allowedRoles={['FASA SUPER ADMIN']}>
              <AdvancedConfigPage />
            </ProtectedRoute>
          } />

          <Route path="/audit" element={
            <ProtectedRoute allowedRoles={['FASA SUPER ADMIN', 'QA Operator', 'Admin']}>
              <AuditPage />
            </ProtectedRoute>
          } />

          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </BrowserRouter>
    </ChatProvider>
  );
}

export default App;