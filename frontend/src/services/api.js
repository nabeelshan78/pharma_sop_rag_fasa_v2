import axios from 'axios';

// All API calls go through the Nginx reverse proxy at /api.
// Nginx forwards /api/* to the backend container, enabling LAN access
// without CORS issues (same-origin requests).
const API_URL = '/api';

const api = axios.create({
  baseURL: API_URL,
});

// Auto-inject Token
api.interceptors.request.use((config) => {
  const token = localStorage.getItem('token');
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});



// frontend/src/services/api.js

api.interceptors.response.use(
  (response) => {
    // --- SLIDING SESSION: Check for new token ---
    const newToken = response.headers['x-renewed-token'];
    if (newToken) {
      console.log("🔄 Session Extended automatically");
      localStorage.setItem('token', newToken);
      // Update the default header for future requests immediately
      api.defaults.headers.Authorization = `Bearer ${newToken}`;
    }
    return response;
  },
  (error) => {
    // --- SAFEGUARD ADDED HERE ---
    // Do not trigger global logout if the request was to login or verify-signature
    const originalUrl = error.config?.url || '';
    const isExcludedRoute = originalUrl.includes('/auth/login') || originalUrl.includes('/auth/verify-signature');

    if (error.response && error.response.status === 401 && !isExcludedRoute) {
      console.warn("Session expired. Logging out...");
      localStorage.clear();
      window.location.href = '/login';
    }
    return Promise.reject(error);
  }
);

export const login = async (username, password) => {
  const res = await api.post('/auth/login', { username, password });
  return res.data;
};
export const fetchSops = async () => {
  const timestamp = new Date().getTime();
  return (await api.get(`/sops?t=${timestamp}`)).data;
};
export const deleteSop = async (filename, justification) => await api.delete(`/sops/${filename}?justification=${encodeURIComponent(justification)}`);
export const ingestSops = async (incremental, justification) => await api.post(`/sops/ingest`, { incremental, justification });
export const getIngestStatus = async () => (await api.get('/sops/ingest/status')).data;
export const uploadSops = async (formData) => await api.post('/sops/upload', formData);
export const chatQuery = async (message, rewriteQuery = false, targetLanguage = "English") => (await api.post('/chat', { message, rewrite_query: rewriteQuery, target_language: targetLanguage })).data;
export const keywordSearch = async (query) => (await api.post('/search', { query })).data;
export const updateSopStatus = async (filename, isActive, justification) => {
  const res = await api.patch('/sops/status', { filename, active: isActive, justification });
  return res.data;
};
export const getUsers = async () => (await api.get('/users')).data;
export const createUser = async (userData) => {
  const res = await api.post('/users', userData);
  return res.data;
};
export const deleteUser = async (username, justification) => await api.delete(`/users/${username}?justification=${encodeURIComponent(justification)}`);
export const updateUserLockStatus = async (username, isLocked, justification) => {
  const res = await api.patch(`/users/${username}/status`, { is_locked: isLocked, justification });
  return res.data;
};
export const updateUserActivationStatus = async (username, isActive, justification) => {
  const res = await api.patch(`/users/${username}/activation`, { is_active: isActive, justification });
  return res.data;
};
export const getSystemConfig = async () => (await api.get('/system/config')).data;
export const updateSystemConfig = async (key, value, justification) => {
  const res = await api.post('/system/config', { key, value, justification });
  return res.data;
};

export const getAdvancedConfig = async () => (await api.get('/system/advanced-config')).data;
export const updateAdvancedConfig = async (configData) => {
  const res = await api.post('/system/advanced-config', configData);
  return res.data;
};

export const getFeatureFlags = async () => (await api.get('/system/feature-flags')).data;

export const resetPassword = async (data) => {
  const res = await api.post('/auth/reset-password', data);
  return res.data;
};

export const forceUserPasswordReset = async (username, justification) => {
  const res = await api.patch(`/users/${username}/force-reset`, { justification });
  return res.data;
};

export const verifyGmpSignature = async (username, password) => {
  const res = await api.post('/auth/verify-signature', { username, password });
  return res.data;
};

// --- AUDIT TRAIL API ---

export const fetchAuditLogs = async (params = {}) => {
  const query = new URLSearchParams(params).toString();
  return (await api.get(`/audit/logs?${query}`)).data;
};

export const exportAuditLogsCSV = async (filters = {}) => {
  const query = new URLSearchParams(filters).toString();
  const res = await api.get(`/audit/export/csv?${query}`, { responseType: 'blob' });
  const url = window.URL.createObjectURL(new Blob([res.data]));
  const link = document.createElement('a');
  link.href = url;
  link.setAttribute('download', 'audit_trail.csv');
  document.body.appendChild(link);
  link.click();
  link.remove();
};

export const exportAuditLogsPDF = async (filters = {}) => {
  const query = new URLSearchParams(filters).toString();
  const res = await api.get(`/audit/export/pdf?${query}`, { responseType: 'blob' });
  const url = window.URL.createObjectURL(new Blob([res.data]));
  const link = document.createElement('a');
  link.href = url;
  link.setAttribute('download', 'audit_trail.pdf');
  document.body.appendChild(link);
  link.click();
  link.remove();
};

export const logout = async () => {
  await api.post('/auth/logout');
};

// ─────────────────────────────────────────────
// DISASTER RECOVERY
// ─────────────────────────────────────────────

/**
 * Triggers GET /disaster/export and streams the response as a .tar.gz
 * browser download. Uses responseType:'blob' so Axios never holds the
 * whole file in memory as a string.
 */
export const exportSnapshot = async () => {
  const res = await api.get('/disaster/export', { responseType: 'blob', timeout: 0 });

  // Read filename from Content-Disposition header
  const disposition = res.headers['content-disposition'] || '';
  const match = disposition.match(/filename="?([^";\n]+)"?/);
  const filename = match ? match[1] : `fasa_export_${Date.now()}.tar.gz`;

  const url = window.URL.createObjectURL(
    new Blob([res.data], { type: 'application/gzip' })
  );
  const link = document.createElement('a');
  link.href = url;
  link.setAttribute('download', filename);
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);

  return filename;
};

/**
 * Uploads a .tar.gz snapshot to POST /disaster/import with upload progress.
 * @param {File}     file        - The .tar.gz File object from the drop zone.
 * @param {Function} onProgress  - Callback(percent: 0–100) fired while uploading.
 */
export const importSnapshot = async (file, justification, onProgress) => {
  const formData = new FormData();
  formData.append('file', file);
  formData.append('justification', justification);

  const res = await api.post('/disaster/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    onUploadProgress: (evt) => {
      if (evt.total) onProgress?.(Math.round((evt.loaded * 100) / evt.total));
    },
    timeout: 0,  // no timeout — large archives can take minutes
  });
  return res.data;
};

/**
 * Accepts (finalizes) the post-ingestion metadata review.
 * Always requires the reviewer's electronic signature, which the backend verifies.
 * @param {Array}  updates   - [{ sop_id, doc_number, title, version }]
 * @param {Object} signature - { username, password, justification }
 */
export const updateSopsMetadata = async (updates, signature, contentDecisions = []) => {
    const response = await api.put('/sops/metadata', {
        updates,
        username: signature.username,
        password: signature.password,
        justification: signature.justification,
        // [{ sop_id, decision: 'confirmed' | 'excluded' }] for documents with content differences
        content_decisions: contentDecisions
    });
    return response.data;
};

/**
 * Opens the original PDF of a document in a new browser tab (at a page, if given),
 * so the reviewer can compare excerpts with the PDF.
 */
export const openSopPdf = async (sopId, page) => {
  const win = window.open('', '_blank');
  try {
    const res = await api.get(`/sops/${encodeURIComponent(sopId)}/pdf`, { responseType: 'blob' });
    const url = window.URL.createObjectURL(new Blob([res.data], { type: 'application/pdf' }));
    const target = page ? `${url}#page=${page}` : url;
    if (win) win.location.href = target; else window.open(target, '_blank');
    setTimeout(() => window.URL.revokeObjectURL(url), 5 * 60 * 1000);
  } catch (err) {
    if (win) win.close();
    throw err;
  }
};

export const acknowledgeIngest = async () => {
    const response = await api.post('/sops/ingest/acknowledge');
    return response.data;
};

/** Read-only integrity check of the whole audit trail hash chain. */
export const verifyAuditChain = async () => {
  const res = await api.post('/audit/verify-chain');
  return res.data;
};

export const logExportAction = async (export_type, format, details) => {
  const res = await api.post('/audit/log-export', { export_type, format, details });
  return res.data;
};

/**
 * Unauthenticated health probe used by the restore-polling loop.
 * Uses raw fetch (NOT the Axios instance) to avoid the 401 interceptor
 * redirecting to /login while we are intentionally waiting for the backend
 * to come back online after a restore + restart.
 */
export const checkHealth = () =>
  fetch(`${API_URL}/health`).then((r) => {
    if (!r.ok) throw new Error(`HTTP ${r.status}`);
    return r.json();
  });

export default api;