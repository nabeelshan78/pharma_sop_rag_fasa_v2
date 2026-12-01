// frontend/src/pages/LoginPage.jsx
import React, { useState } from 'react';
import { login, resetPassword } from '../services/api';
import { useNavigate } from 'react-router-dom';
import { User, Lock, ArrowRight, AlertCircle, Loader2, Key } from 'lucide-react';
import toast from 'react-hot-toast';
import BrandLogo from '../components/BrandLogo';
import { APP_NAME, APP_FULL_NAME, APP_VERSION } from '../appInfo';

const LoginPage = () => {
  const [creds, setCreds] = useState({ username: '', password: '' });
  const [resetCreds, setResetCreds] = useState({ old_password: '', new_password: '', confirm_password: '' });
  const [resetState, setResetState] = useState(null); // null | 'EXPIRED' | 'ADMIN' | 'INITIAL'
  const [resetUsername, setResetUsername] = useState('');
  // First-login change: the password just entered on the sign-in form is sent as the
  // current password (the backend verifies it again before accepting the new one).
  const [initialPassword, setInitialPassword] = useState('');
  const [error, setError] = useState('');
  const [isLoading, setIsLoading] = useState(false); // Added for UX
  const navigate = useNavigate();

  const handleSubmit = async (e) => {
    e.preventDefault();
    setError('');
    setIsLoading(true);

    try {
      const data = await login(creds.username, creds.password);
      localStorage.setItem('token', data.access_token);
      localStorage.setItem('role', data.role);
      localStorage.setItem('username', data.username);
      navigate('/');
    } catch (err) {
      if (err.response && err.response.status === 403 && err.response.data && err.response.data.detail) {
        const detail = err.response.data.detail;
        
        if (typeof detail === 'object' && detail.type) {
           if (detail.type === 'ADMIN_RESET_REQUIRED') {
               setResetState('ADMIN');
               setResetUsername(detail.username || creds.username); // <-- ADD THIS LINE
               return; 
           } else if (detail.type === 'PASSWORD_EXPIRED') {
               setResetState('EXPIRED');
               setResetUsername(detail.username || creds.username); // <-- ADD THIS LINE
               return;
           } else if (detail.type === 'INITIAL_PASSWORD_CHANGE_REQUIRED') {
               // First sign-in with the initial Super Admin password: no session is issued
               // until the user sets their own password.
               setResetState('INITIAL');
               setResetUsername(detail.username || creds.username);
               setInitialPassword(creds.password);
               return;
           }
        }
        
        setError(typeof detail === 'string' ? detail : JSON.stringify(detail));
      } else if (err.response && err.response.status === 401) {
        setError('Invalid credentials. Please try again.');
      } else {
        setError('Login failed. Please try again.');
      }
    } finally {
      setIsLoading(false);
    }
  };

  const handleResetSubmit = async (e) => {
    e.preventDefault();
    setError('');

    if (resetCreds.new_password !== resetCreds.confirm_password) {
      setError("New passwords do not match.");
      return;
    }

    setIsLoading(true);
    try {
      const result = await resetPassword({
        username: resetUsername,
        old_password: (resetState === 'INITIAL' ? initialPassword : resetCreds.old_password) || null,
        new_password: resetCreds.new_password
      });

      if (resetState === 'INITIAL' && result?.account_locked) {
        // The password was set, but the account was locked before the change (failed attempts).
        toast.success("Password changed. The account is still locked: sign in again with the emergency key, then unlock it in User Management.", { duration: 10000 });
      } else {
        toast.success(resetState === 'INITIAL'
          ? "Password changed. Please sign in with your new password."
          : "Password reset successful! Please log in.");
      }
      setResetState(null); // Return to normal login screen
      setInitialPassword('');
      setResetCreds({ old_password: '', new_password: '', confirm_password: '' });
      setCreds({ ...creds, password: '' }); // Clear the password field
    } catch (err) {
      setError(err.response?.data?.detail || 'Failed to reset password. Please try again.');
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen flex items-center justify-center bg-gradient-to-br from-slate-50 via-slate-100 to-slate-200 relative overflow-hidden">

      {/* Decorative Background Elements */}
      <div className="absolute top-0 left-0 w-full h-1 bg-gradient-to-r from-indigo-500 to-indigo-700"></div>
      <div className="absolute -top-24 -right-24 w-64 h-64 bg-indigo-50 rounded-full blur-3xl opacity-60"></div>
      <div className="absolute -bottom-24 -left-24 w-64 h-64 bg-slate-200 rounded-full blur-3xl opacity-60"></div>

      <div className="bg-white p-8 sm:p-10 rounded-2xl shadow-xl shadow-slate-200/50 border border-slate-100 w-full max-w-md relative z-10 animate-fade-in">

        {/* Header Section */}
        <div className="text-center mb-8">
          {resetState ? (
            <div className="inline-flex items-center justify-center w-14 h-14 rounded-2xl bg-indigo-50 text-indigo-600 mb-5 ring-4 ring-indigo-50/50 shadow-sm">
              <Key size={32} />
            </div>
          ) : (
            <div className="flex flex-col items-center mb-5">
              <BrandLogo size={64} maxWidth={220} className="drop-shadow-lg" />
              <div className="mt-3 flex items-center gap-2">
                <span className="text-sm font-bold tracking-[0.2em] text-slate-700">{APP_NAME}</span>
                <span className="px-1.5 py-0.5 rounded-md bg-indigo-50 border border-indigo-100 text-[10px] font-bold text-indigo-600 leading-none">v{APP_VERSION}</span>
              </div>
              <span className="text-[11px] text-slate-400 font-medium mt-1">{APP_FULL_NAME}</span>
            </div>
          )}
          <h1 className="text-2xl font-bold text-slate-800 tracking-tight">
            {resetState === 'INITIAL' ? 'Set Your Password' : resetState ? 'Password Reset Required' : 'Welcome Back'}
          </h1>
          <p className="text-slate-500 text-sm mt-2 font-medium">
            {resetState === 'INITIAL' && 'This is the first sign-in with the initial Super Admin password. Please set your own password to continue.'}
            {resetState === 'ADMIN' && 'An administrator has flagged your account for a mandatory password reset.'}
            {resetState === 'EXPIRED' && 'Your password has expired (TTL). Please set a new password to continue.'}
            {!resetState && 'Sign in to FASA Secure Access'}
          </p>
        </div>

        {/* Error Banner inside form to keep layout stable */}
        {error && (
          <div className="p-4 rounded-xl bg-rose-50 border border-rose-100 flex items-start gap-3 animate-fade-in shadow-sm mb-5">
            <AlertCircle size={20} className="text-rose-500 mt-0.5 shrink-0" />
            <p className="text-sm text-rose-600 font-medium">{error}</p>
          </div>
        )}

        {!resetState ? (
          <form onSubmit={handleSubmit} className="space-y-5">
            {/* Username Field */}
            <div className="space-y-2">
              <label className="block text-sm font-bold tracking-wider uppercase text-slate-600 ml-1">Username</label>
              <div className="relative group">
                <div className="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none text-slate-400 group-focus-within:text-indigo-500 transition-colors">
                  <User size={18} />
                </div>
                <input
                  type="text"
                  required
                  className="w-full pl-12 pr-4 py-3.5 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 transition-all text-slate-800 placeholder:text-slate-400 font-medium"
                  placeholder="Enter your ID"
                  value={creds.username}
                  onChange={e => setCreds({ ...creds, username: e.target.value })}
                />
              </div>
            </div>

            {/* Password Field */}
            <div className="space-y-2">
              <label className="block text-sm font-bold tracking-wider uppercase text-slate-600 ml-1">Password</label>
              <div className="relative group">
                <div className="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none text-slate-400 group-focus-within:text-indigo-500 transition-colors">
                  <Lock size={18} />
                </div>
                <input
                  type="password"
                  required
                  className="w-full pl-12 pr-4 py-3.5 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 transition-all text-slate-800 placeholder:text-slate-400 font-medium"
                  placeholder="••••••••"
                  value={creds.password}
                  onChange={e => setCreds({ ...creds, password: e.target.value })}
                />
              </div>
            </div>

            {/* Submit Button */}
            <button
              type="submit"
              disabled={isLoading}
              className="w-full bg-indigo-600 text-white py-3.5 rounded-xl hover:bg-indigo-700 focus:ring-4 focus:ring-indigo-500/20 transition-all font-semibold flex items-center justify-center gap-2 disabled:opacity-70 disabled:cursor-not-allowed mt-4 shadow-md shadow-indigo-500/20 hover:shadow-indigo-600/30"
            >
              {isLoading ? (
                <>
                  <Loader2 size={20} className="animate-spin" />
                  <span>Verifying Credentials...</span>
                </>
              ) : (
                <>
                  <span>Secure Sign In</span>
                  <ArrowRight size={18} />
                </>
              )}
            </button>
          </form>
        ) : (
          <form onSubmit={handleResetSubmit} className="space-y-5 animate-fade-in">
            <div className="space-y-2 opacity-60">
              <label className="block text-sm font-bold tracking-wider uppercase text-slate-600 ml-1">Username</label>
              <div className="relative group">
                <div className="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none text-slate-400">
                  <User size={18} />
                </div>
                <input
                  type="text"
                  disabled
                  value={resetUsername}
                  className="w-full pl-12 pr-4 py-3.5 bg-slate-100 border border-slate-200 rounded-xl text-slate-500 font-medium cursor-not-allowed"
                />
              </div>
            </div>

            {resetState === 'EXPIRED' && (
              <div className="space-y-2">
                <label className="block text-sm font-bold tracking-wider uppercase text-slate-600 ml-1">Old Password</label>
                <div className="relative group">
                  <div className="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none text-slate-400 group-focus-within:text-indigo-500 transition-colors">
                    <Lock size={18} />
                  </div>
                  <input
                    type="password"
                    required
                    value={resetCreds.old_password}
                    className="w-full pl-12 pr-4 py-3.5 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 transition-all text-slate-800 placeholder:text-slate-400 font-medium"
                    placeholder="Enter old password"
                    onChange={e => setResetCreds({ ...resetCreds, old_password: e.target.value })}
                  />
                </div>
              </div>
            )}

            <div className="space-y-2">
              <label className="block text-sm font-bold tracking-wider uppercase text-slate-600 ml-1">New Password</label>
              <div className="relative group">
                <div className="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none text-slate-400 group-focus-within:text-indigo-500 transition-colors">
                  <Lock size={18} />
                </div>
                <input
                  type="password"
                  required
                  value={resetCreds.new_password}
                  className="w-full pl-12 pr-4 py-3.5 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 transition-all text-slate-800 placeholder:text-slate-400 font-medium"
                  placeholder="Enter new password"
                  onChange={e => setResetCreds({ ...resetCreds, new_password: e.target.value })}
                />
              </div>
            </div>

            <div className="space-y-2">
              <label className="block text-sm font-bold tracking-wider uppercase text-slate-600 ml-1">Confirm New Password</label>
              <div className="relative group">
                <div className="absolute inset-y-0 left-0 pl-4 flex items-center pointer-events-none text-slate-400 group-focus-within:text-indigo-500 transition-colors">
                  <Lock size={18} />
                </div>
                <input
                  type="password"
                  required
                  value={resetCreds.confirm_password}
                  className="w-full pl-12 pr-4 py-3.5 bg-slate-50 border border-slate-200 rounded-xl focus:outline-none focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 transition-all text-slate-800 placeholder:text-slate-400 font-medium"
                  placeholder="Re-enter new password"
                  onChange={e => setResetCreds({ ...resetCreds, confirm_password: e.target.value })}
                />
              </div>
            </div>

            <button
              type="submit"
              disabled={isLoading}
              className="w-full bg-indigo-600 text-white py-3.5 rounded-xl hover:bg-indigo-700 focus:ring-4 focus:ring-indigo-500/20 transition-all font-semibold flex items-center justify-center gap-2 disabled:opacity-70 disabled:cursor-not-allowed mt-4 shadow-md shadow-indigo-500/20 hover:shadow-indigo-600/30"
            >
              {isLoading ? (
                <>
                  <Loader2 size={20} className="animate-spin" />
                  <span>Updating...</span>
                </>
              ) : (
                <>
                  <span>Change Password</span>
                  <Key size={18} />
                </>
              )}
            </button>
            <div className="text-center mt-3">
              <button
                type="button"
                onClick={() => {
                  setResetState(null);
                  setInitialPassword('');
                  setResetCreds({ old_password: '', new_password: '', confirm_password: '' });
                  setError('');
                }}
                className="text-xs text-slate-500 hover:text-indigo-600 transition-colors font-medium"
              >
                Cancel & Return to Login
              </button>
            </div>
          </form>
        )}

        <div className="mt-8 text-center">
          <p className="text-xs text-slate-400">
            Protected by FASA Security · Version {APP_VERSION}
          </p>
        </div>
      </div>
    </div>
  );
};

export default LoginPage;