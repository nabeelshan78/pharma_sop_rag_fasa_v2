import React, { useState } from 'react';
import { LOGO_SOURCES, APP_NAME } from '../appInfo';

// The logo source that loaded successfully, shared by every BrandLogo on the page
// (avoids retrying the missing optional logo.png each time a page renders).
let resolvedSource = null;

/**
 * FASA logo from frontend/public/branding (logo.png if present, otherwise logo.svg).
 * Any image works: it is scaled to fit the box without distortion.
 * If no image can be loaded, a built-in "F" badge is shown.
 *
 * size: height of the box in px (width grows up to maxWidth for wide logos).
 */
const BrandLogo = ({ size = 36, maxWidth, className = '', badgeClassName = '' }) => {
  const [index, setIndex] = useState(() => {
    const i = resolvedSource ? LOGO_SOURCES.indexOf(resolvedSource) : 0;
    return i >= 0 ? i : 0;
  });
  const [loaded, setLoaded] = useState(false);

  if (index >= LOGO_SOURCES.length) {
    return (
      <div
        className={`rounded-xl bg-indigo-600 text-white font-bold flex items-center justify-center shadow-inner ring-1 ring-indigo-500/50 ${badgeClassName}`}
        style={{ width: size, height: size, fontSize: Math.round(size * 0.5) }}
        aria-label={APP_NAME}
      >
        F
      </div>
    );
  }

  const src = LOGO_SOURCES[index];
  return (
    <img
      key={src}
      src={src}
      alt={`${APP_NAME} logo`}
      draggable={false}
      onLoad={() => { resolvedSource = src; setLoaded(true); }}
      onError={() => { setLoaded(false); setIndex((i) => i + 1); }}
      className={`object-contain select-none transition-opacity duration-150 ${loaded ? 'opacity-100' : 'opacity-0'} ${className}`}
      style={{ height: size, width: 'auto', minWidth: loaded ? undefined : size, maxWidth: maxWidth || size * 3 }}
    />
  );
};

export default BrandLogo;
