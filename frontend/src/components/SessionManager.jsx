// frontend/src/components/SessionManager.jsx
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';

const SessionManager = () => {
  const navigate = useNavigate();

  // [FIX START] Robust JWT Parser
  const parseJwt = (token) => {
    try {
      const base64Url = token.split('.')[1];
      // Replace Base64Url characters with Base64 characters
      const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
      // Decode the base64 string
      const jsonPayload = decodeURIComponent(
        window.atob(base64)
          .split('')
          .map(function (c) {
            return '%' + ('00' + c.charCodeAt(0).toString(16)).slice(-2);
          })
          .join('')
      );
      return JSON.parse(jsonPayload);
    } catch (e) {
      console.error("Failed to parse JWT", e);
      return null;
    }
  };
  // [FIX END]

  useEffect(() => {
    // 1. The "Check Every 5 Seconds" Loop
    const interval = setInterval(() => {
      const token = localStorage.getItem('token');
      
      if (!token) return; // Already logged out

      const decoded = parseJwt(token);
      
      // If we can't decode it, it's invalid anyway. Logout safely or return.
      if (!decoded || !decoded.exp) return;

      // 2. Compare Current Time vs Token Expiry
      const currentTime = Date.now() / 1000;

      if (decoded.exp < currentTime) {
        console.warn("⚠️ Token expired locally. Auto-logging out...");
        localStorage.clear();
        // Redirect to login
        navigate('/login');
      }
    }, 5000); 

    return () => clearInterval(interval);
  }, [navigate]);

  return null;
};

export default SessionManager;