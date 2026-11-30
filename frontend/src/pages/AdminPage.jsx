import React, { useState, useEffect } from 'react';
import { Trash2, UserPlus, Shield, AlertCircle, Lock, Unlock, Key } from 'lucide-react';
import { getUsers, createUser, deleteUser, updateUserLockStatus, forceUserPasswordReset, getFeatureFlags, updateUserActivationStatus } from '../services/api';
import GmpSignatureModal from '../components/GmpSignatureModal';
import toast from 'react-hot-toast';
import { formatLocalDate } from '../utils/formatters';

const AdminPage = () => {
  const [users, setUsers] = useState([]);
  const [loading, setLoading] = useState(true);
  const [confirmDelete, setConfirmDelete] = useState({ open: false, username: null });
  const [statusToggleModal, setStatusToggleModal] = useState({ open: false, username: null, targetStatus: null });
  const [statusActivationModal, setStatusActivationModal] = useState({ open: false, username: null, targetActive: null });
  const [resetModal, setResetModal] = useState({ open: false, username: null });
  const [isCreating, setIsCreating] = useState(false);
  const [adminCanDelete, setAdminCanDelete] = useState(false);

  // Form State
  const [newUser, setNewUser] = useState({
    username: '',
    password: '',
    role: 'Operator' // Default
  });

  const currentUserRole = localStorage.getItem('role');
  const currentUsername = localStorage.getItem('username');

  // 1. Load Users on Mount
  useEffect(() => {
    fetchUsers();
    fetchFeatureFlags();
  }, []);

  const fetchFeatureFlags = async () => {
    try {
      const flags = await getFeatureFlags();
      setAdminCanDelete(flags.admin_can_delete_users);
    } catch (e) {
      console.warn("Could not fetch feature flags.");
    }
  };

  const fetchUsers = async () => {
    try {
      const data = await getUsers();
      setUsers(data);
    } catch (err) {
      toast.error('Failed to load users. Do you have permission?');
    } finally {
      setLoading(false);
    }
  };

  // 2. Handle Create User
  const handleCreate = (e) => {
    e.preventDefault();
    setIsCreating(true);
  };

  const executeCreate = async (justification) => {
    setIsCreating(false);
    const userData = { ...newUser, justification };

    const createPromise = createUser(userData).then(() => {
      fetchUsers();
      setNewUser({ username: '', password: '', role: 'Operator' });
      return `User ${newUser.username} created successfully!`;
    });

    toast.promise(createPromise, {
      loading: 'Creating user...',
      success: (msg) => msg,
      error: (err) => err.response?.data?.detail || err.message || 'Failed to create user'
    });
  };

  // 3. Handle Delete User
  const handleDeleteClick = (username) => {
    setConfirmDelete({ open: true, username });
  };

  const executeDelete = async (justification) => {
    const username = confirmDelete.username;
    setConfirmDelete({ open: false, username: null });

    const deletePromise = deleteUser(username, justification).then(() => {
      fetchUsers();
      return `User ${username} deleted.`;
    });

    toast.promise(deletePromise, {
      loading: 'Deleting user...',
      success: (msg) => msg,
      error: (err) => err.message || 'Failed to delete user'
    });
  };

  const handleToggleLockClick = (username, currentLockStatus) => {
    setStatusToggleModal({ open: true, username, targetStatus: !currentLockStatus });
  };

  const executeToggleLock = async (justification) => {
    const { username, targetStatus } = statusToggleModal;
    setStatusToggleModal({ open: false, username: null, targetStatus: null });

    const togglePromise = updateUserLockStatus(username, targetStatus, justification).then(() => {
      fetchUsers();
      return `User ${username} is now ${targetStatus ? 'Locked' : 'Active'}.`;
    });

    toast.promise(togglePromise, {
      loading: 'Updating user status...',
      success: (msg) => msg,
      error: (err) => err.message || 'Failed to update user status'
    });
  };

  const handleToggleActivationClick = (username, currentActiveStatus) => {
    setStatusActivationModal({ open: true, username, targetActive: !currentActiveStatus });
  };

  const executeToggleActivation = async (justification) => {
    const { username, targetActive } = statusActivationModal;
    setStatusActivationModal({ open: false, username: null, targetActive: null });

    const togglePromise = updateUserActivationStatus(username, targetActive, justification).then(() => {
      fetchUsers();
      return `User ${username} is now ${targetActive ? 'Activated' : 'Deactivated'}.`;
    });

    toast.promise(togglePromise, {
      loading: 'Updating user activation status...',
      success: (msg) => msg,
      error: (err) => err.message || 'Failed to update user activation status'
    });
  };

  const handleForceResetClick = (username) => {
    setResetModal({ open: true, username });
  };

  const executeForceReset = async (justification) => {
    const { username } = resetModal;
    setResetModal({ open: false, username: null });

    const resetPromise = forceUserPasswordReset(username, justification).then(() => {
      fetchUsers();
      return `User ${username} flagged for forced password reset.`;
    });

    toast.promise(resetPromise, {
      loading: 'Flagging for reset...',
      success: (msg) => msg,
      error: (err) => err.response?.data?.detail || err.message || 'Failed to flag user'
    });
  };

  // Helper: Determine which roles this user can assign
  const getAvailableRoles = () => {
    if (currentUserRole === 'FASA SUPER ADMIN') {
      return ['Admin', 'QA Operator', 'Operator'];
    }
    if (currentUserRole === 'Admin') {
      return ['Admin', 'QA Operator', 'Operator'];
    }
    return [];
  };

  if (loading) return <div className="p-10 text-slate-400">Loading users...</div>;

  return (
    <div className="max-w-6xl mx-auto animate-fade-in">
      <div className="flex items-center gap-3 mb-8">
        <Shield className="text-indigo-600" size={32} />
        <div>
          <h1 className="text-3xl font-bold text-slate-900 leading-tight">User Management</h1>
          <p className="text-slate-500 text-sm mt-1">Control access roles and system permissions.</p>
        </div>
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-8">

        {/* LEFT COLUMN: Create User Form */}
        <div className="bg-white border border-slate-200 rounded-2xl p-6 shadow-sm h-fit">
          <h2 className="text-lg font-bold text-slate-800 mb-6 flex items-center gap-2">
            <UserPlus size={18} className="text-indigo-500" /> Provision Account
          </h2>

          <form onSubmit={handleCreate} className="space-y-4">
            <div>
              <label className="block text-sm font-semibold text-slate-700 mb-1.5">Username</label>
              <input
                type="text"
                required
                value={newUser.username}
                onChange={(e) => setNewUser({ ...newUser, username: e.target.value })}
                className="w-full bg-slate-50 border border-slate-200 rounded-xl p-3 text-slate-900 focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-400"
                placeholder="jdoe"
              />
            </div>

            <div>
              <label className="block text-sm font-semibold text-slate-700 mb-1.5">Password</label>
              <input
                type="password"
                required
                value={newUser.password}
                onChange={(e) => setNewUser({ ...newUser, password: e.target.value })}
                className="w-full bg-slate-50 border border-slate-200 rounded-xl p-3 text-slate-900 focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all placeholder:text-slate-400"
                placeholder="Enter password"
              />
            </div>

            <div>
              <label className="block text-sm font-semibold text-slate-700 mb-1.5">Role Assignment</label>
              <select
                value={newUser.role}
                onChange={(e) => setNewUser({ ...newUser, role: e.target.value })}
                className="w-full bg-slate-50 border border-slate-200 rounded-xl p-3 text-slate-900 focus:ring-[3px] focus:ring-indigo-500/20 focus:border-indigo-500 outline-none transition-all appearance-none"
              >
                {getAvailableRoles().map(role => (
                  <option key={role} value={role}>{role}</option>
                ))}
              </select>
            </div>

            <button
              type="submit"
              className="w-full bg-indigo-600 hover:bg-indigo-700 text-white font-semibold py-3 rounded-xl shadow-sm focus:ring-2 focus:ring-indigo-500 focus:ring-offset-1 transition-all mt-6"
            >
              Create User
            </button>
          </form>
        </div>

        {/* RIGHT COLUMN: User List Table */}
        <div className="lg:col-span-2 bg-white border border-slate-200 rounded-2xl shadow-sm overflow-hidden flex flex-col min-h-[500px]">
          <div className="px-6 py-4 border-b border-slate-200 shrink-0 bg-slate-50 flex justify-between items-center">
            <h2 className="text-sm font-bold text-slate-600 uppercase tracking-widest">Active Directory</h2>
            <span className="bg-indigo-100 text-indigo-700 px-2.5 py-0.5 rounded-full text-xs font-bold">{users.length} Users</span>
          </div>

          <div className="overflow-auto flex-1 w-full">
            <table className="w-full text-left min-w-[700px]">
              <thead className="bg-white text-xs text-slate-500 font-semibold uppercase tracking-wider sticky top-0 z-10 shadow-sm ring-1 ring-slate-100">
                <tr>
                  <th className="px-6 py-4 whitespace-nowrap bg-white">Username</th>
                  <th className="px-6 py-4 whitespace-nowrap bg-white">Role Permission</th>
                  <th className="px-6 py-4 whitespace-nowrap bg-white">Status</th>
                  <th className="px-6 py-4 whitespace-nowrap bg-white">Created By</th>
                  <th className="px-6 py-4 whitespace-nowrap bg-white">Added On</th>
                  <th className="px-6 py-4 text-right whitespace-nowrap bg-white">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 bg-white text-sm">
                {users.map((user) => (
                  <tr key={user.username} className="hover:bg-slate-50 transition-colors group">
                    <td className="px-6 py-4 font-semibold text-slate-800 whitespace-nowrap">{user.username}</td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      <span className={`inline-flex items-center px-2.5 py-1 rounded-full text-[11px] font-bold tracking-wide uppercase shadow-sm border
                        ${user.role.includes('SUPER') ? 'bg-purple-100 text-purple-700 border-purple-200' :
                          user.role === 'Admin' ? 'bg-indigo-100 text-indigo-700 border-indigo-200' :
                            user.role === 'QA Operator' ? 'bg-sky-100 text-sky-700 border-sky-200' :
                              'bg-emerald-100 text-emerald-700 border-emerald-200'}`}>
                        {user.role}
                      </span>
                    </td>
                    <td className="px-6 py-4 whitespace-nowrap">
                      {!user.is_active ? (
                        <span className={`inline-flex items-center px-2.5 py-1 rounded-full text-[11px] font-bold tracking-wide uppercase shadow-sm border bg-slate-100 text-slate-500 border-slate-300`}>
                          Deactivated
                        </span>
                      ) : (
                        <span className={`inline-flex items-center px-2.5 py-1 rounded-full text-[11px] font-bold tracking-wide uppercase shadow-sm border ${user.is_locked ? 'bg-rose-100 text-rose-700 border-rose-200' : 'bg-emerald-100 text-emerald-700 border-emerald-200'}`}>
                          {user.is_locked ? 'Locked' : 'Active'}
                        </span>
                      )}
                    </td>
                    <td className="px-6 py-4 text-slate-500 whitespace-nowrap">
                      <div className="flex items-center gap-2">
                        <div className="w-6 h-6 rounded-full bg-slate-200 flex items-center justify-center text-xs font-bold text-slate-600 ring-1 ring-white shadow-sm">
                          {user.created_by ? user.created_by[0].toUpperCase() : 'S'}
                        </div>
                        {user.created_by || 'SYSTEM'}
                      </div>
                    </td>
                    <td className="px-6 py-4 text-slate-500 whitespace-nowrap font-mono text-xs">
                      {formatLocalDate(user.created_at)}
                    </td>
                    <td className="px-6 py-4 text-right whitespace-nowrap">
                      <div className="flex justify-end items-center gap-2">
                        
                        {/* Users cannot lock/unlock themselves — except a locked Super Admin (signed in
                            with the emergency key) may UNLOCK their own account */}
                        {(user.username !== currentUsername || (currentUserRole === 'FASA SUPER ADMIN' && user.is_locked)) && (currentUserRole === 'FASA SUPER ADMIN' || user.role !== 'FASA SUPER ADMIN') && (
                          <button
                            onClick={() => handleToggleLockClick(user.username, user.is_locked)}
                            className="px-3 py-1.5 text-xs font-bold rounded-md bg-slate-100 text-slate-600 hover:bg-indigo-50 hover:text-indigo-600 transition-colors"
                            title={user.is_locked ? "Unlock User" : "Lock User"}
                          >
                            {user.is_locked ? "Unlock" : "Lock"}
                          </button>
                        )}
                        
                        {/* Users cannot deactivate/activate themselves */}
                        {user.username !== currentUsername && (
                          (currentUserRole === 'FASA SUPER ADMIN' && user.username !== 'root') ||
                          (currentUserRole === 'Admin' && user.role !== 'FASA SUPER ADMIN')
                        ) && (
                          <button
                            onClick={() => handleToggleActivationClick(user.username, user.is_active)}
                            className="px-3 py-1.5 text-xs font-bold rounded-md bg-slate-100 text-slate-600 hover:bg-slate-200 hover:text-slate-800 transition-colors"
                            title={user.is_active ? "Deactivate User" : "Activate User"}
                          >
                            {user.is_active ? "Deactivate" : "Activate"}
                          </button>
                        )}

                        {/* Users cannot force reset themselves */}
                        {user.username !== currentUsername && (currentUserRole === 'FASA SUPER ADMIN' || currentUserRole === 'Admin') && user.role !== 'FASA SUPER ADMIN' && (
                          <button
                            onClick={() => handleForceResetClick(user.username)}
                            className="px-3 py-1.5 text-xs font-bold rounded-md bg-slate-100 text-slate-600 hover:bg-amber-50 hover:text-amber-600 transition-colors"
                            title="Force Password Reset"
                          >
                            Force Reset
                          </button>
                        )}
                        
                        {/* No one can delete root, and users cannot delete themselves */}
                        {user.username !== 'root' && user.username !== currentUsername && (currentUserRole === 'FASA SUPER ADMIN' || (currentUserRole === 'Admin' && adminCanDelete)) && (
                          <button
                            onClick={() => handleDeleteClick(user.username)}
                            className="text-slate-400 hover:text-red-500 p-1.5 hover:bg-red-50 rounded-lg transition-colors ml-1"
                            title="Delete User"
                          >
                            <Trash2 size={16} />
                          </button>
                        )}

                      </div>
                    </td>
                  </tr>
                ))}

                {users.length === 0 && (
                  <tr>
                    <td colSpan="5" className="p-12 text-center text-slate-400 italic">
                      No users found.
                    </td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

      </div>

      <GmpSignatureModal
        isOpen={confirmDelete.open}
        onClose={() => setConfirmDelete({ open: false, username: null })}
        onConfirm={executeDelete}
        title="Revoke User Access"
        message={`Authorize the permanent deletion of user account "${confirmDelete.username}". They will instantly lose access.`}
      />

      <GmpSignatureModal
        isOpen={statusToggleModal.open}
        onClose={() => setStatusToggleModal({ open: false, username: null, targetStatus: null })}
        onConfirm={executeToggleLock}
        title={statusToggleModal.targetStatus ? "Authorize Account Lock" : "Authorize Account Unlock"}
        message={`Authorize the change of account status for "${statusToggleModal.username}" to ${statusToggleModal.targetStatus ? 'Locked' : 'Active'}.`}
      />

      <GmpSignatureModal
        isOpen={statusActivationModal.open}
        onClose={() => setStatusActivationModal({ open: false, username: null, targetActive: null })}
        onConfirm={executeToggleActivation}
        title={statusActivationModal.targetActive ? "Authorize Account Activation" : "Authorize Account Deactivation"}
        message={`Authorize the change of account activation status for "${statusActivationModal.username}" to ${statusActivationModal.targetActive ? 'Active' : 'Deactivated'}.`}
      />

      <GmpSignatureModal
        isOpen={resetModal.open}
        onClose={() => setResetModal({ open: false, username: null })}
        onConfirm={executeForceReset}
        title="Authorize Password Reset"
        message={`Authorize forcing a mandatory password reset for "${resetModal.username}". They will be prompted to reset upon their next login.`}
      />

      <GmpSignatureModal
        isOpen={isCreating}
        onClose={() => setIsCreating(false)}
        onConfirm={executeCreate}
        title="Authorize New User"
        message={`Authorize the provisioning of a new ${newUser.role} account for "${newUser.username}".`}
      />
    </div>
  );
};

export default AdminPage;