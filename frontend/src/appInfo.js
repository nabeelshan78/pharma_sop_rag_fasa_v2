// frontend/src/appInfo.js
// Product name and version shown in the UI (sidebar, login page). Change the version here.
export const APP_NAME = 'FASA';
export const APP_FULL_NAME = 'Fast AI SOP Assistant';
export const APP_VERSION = '1.0';

// Logo: frontend/public/branding/
//   logo.svg  - the FASA logo shipped with the system
//   logo.png  - optional: if present, it is used instead of logo.svg
// To use your own logo, replace logo.svg (or add logo.png) and restart FASA
// (fasa_start.bat rebuilds the interface). If no image can be loaded, a built-in
// "F" badge is shown instead.
// __FASA_BUILD_ID__ changes with every build, so browsers load a replaced logo at once.
const BUILD_ID = typeof __FASA_BUILD_ID__ !== 'undefined' ? __FASA_BUILD_ID__ : APP_VERSION;
export const LOGO_SOURCES = [
  `/branding/logo.png?v=${BUILD_ID}`,
  `/branding/logo.svg?v=${BUILD_ID}`,
];
