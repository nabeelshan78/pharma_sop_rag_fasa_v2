export const parseDeviceInfo = (uaString) => {
    if (!uaString) return { os: 'Unknown OS', browser: 'Unknown Browser', raw: 'N/A' };

    let os = 'Unknown OS';
    let browser = 'Unknown Browser';

    if (uaString.includes('Windows')) os = 'Windows';
    else if (uaString.includes('Mac OS')) os = 'macOS';
    else if (uaString.includes('Linux')) os = 'Linux';
    else if (uaString.includes('Android')) os = 'Android';
    else if (uaString.includes('like Mac OS X')) os = 'iOS';

    if (uaString.includes('Edg')) browser = 'Edge';
    else if (uaString.includes('Chrome')) browser = 'Chrome';
    else if (uaString.includes('Firefox')) browser = 'Firefox';
    else if (uaString.includes('Safari') && !uaString.includes('Chrome')) browser = 'Safari';

    return { os, browser, raw: uaString };
};

// ─────────────────────────────────────────────
// DATE & TIME (display in the viewer's local time zone)
// ─────────────────────────────────────────────
// The server records every timestamp in UTC (audit records must keep their stored
// value, it is part of the tamper-evident hash). These helpers only change how a
// timestamp is SHOWN: in the time zone of the PC that is viewing the page.

const pad2 = (n) => String(n).padStart(2, '0');
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const SERVER_TS = /^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})(?::(\d{2})(?:\.(\d+))?)?\s*(Z|[+-]\d{2}:?\d{2})?$/i;

/**
 * Parses a server timestamp into a Date.
 * "2026-11-28T02:04:13.123456+00:00" (exact instant). A timestamp without a zone
 * was written by the server in UTC, so it is read as UTC. Returns null if not parseable.
 */
export const parseServerTimestamp = (value) => {
    if (typeof value !== 'string') return null;
    const m = value.trim().match(SERVER_TS);
    if (!m) return null;
    const [, y, mo, d, h, mi, s = '0', frac = '0', zone] = m;
    const ms = Math.floor(Number(`0.${frac}`) * 1000);
    let t = Date.UTC(Number(y), Number(mo) - 1, Number(d), Number(h), Number(mi), Number(s), ms);
    if (zone && zone.toUpperCase() !== 'Z') {
        const digits = zone.slice(1).replace(':', '');
        const minutes = Number(digits.slice(0, 2)) * 60 + Number(digits.slice(2, 4));
        t -= (zone[0] === '-' ? -minutes : minutes) * 60000;
    }
    const date = new Date(t);
    return isNaN(date.getTime()) ? null : date;
};

/** "YYYY-MM-DD HH:mm:ss" in the viewer's local time (falls back to the raw value). */
export const formatLocalDateTime = (value) => {
    const date = parseServerTimestamp(value);
    if (!date) return value || '-';
    return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())} `
        + `${pad2(date.getHours())}:${pad2(date.getMinutes())}:${pad2(date.getSeconds())}`;
};

/** "YYYY-MM-DD" in the viewer's local time. A stored date without a time is shown as is. */
export const formatLocalDate = (value) => {
    if (typeof value === 'string' && DATE_ONLY.test(value.trim())) return value.trim();
    const date = parseServerTimestamp(value);
    if (!date) return value || '-';
    return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`;
};

/** UTC offset of the viewer's time zone at the given moment, e.g. "UTC+01:00". */
export const getUtcOffsetLabel = (date = new Date()) => {
    const offset = -date.getTimezoneOffset();
    const sign = offset >= 0 ? '+' : '-';
    const abs = Math.abs(offset);
    return `UTC${sign}${pad2(Math.floor(abs / 60))}:${pad2(abs % 60)}`;
};

/** IANA name of the viewer's time zone, e.g. "Europe/Rome" (empty if unavailable). */
export const getLocalTimeZoneName = () => {
    try {
        return Intl.DateTimeFormat().resolvedOptions().timeZone || '';
    } catch {
        return '';
    }
};

/**
 * Converts a local date-time picker value ("YYYY-MM-DDTHH:mm[:ss]") to a UTC ISO
 * string for server-side filtering. With endOfPeriod the bound includes the whole
 * selected minute (or second). Returns '' for an empty/invalid value.
 */
export const localInputToUtcIso = (value, endOfPeriod = false) => {
    if (!value) return '';
    const date = new Date(value); // no zone in the value -> interpreted as local time
    if (isNaN(date.getTime())) return '';
    if (endOfPeriod) {
        const hasSeconds = /T\d{2}:\d{2}:\d{2}/.test(value);
        date.setTime(date.getTime() + (hasSeconds ? 999 : 59999));
    }
    return date.toISOString();
};
