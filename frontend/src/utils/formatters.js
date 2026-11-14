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
