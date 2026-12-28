// URL safety. Everything that arrives from a job board is untrusted.

/** Returns a normalised http(s) URL, or "" when the value must not be clickable. */
export function safeUrl(value) {
  if (typeof value !== 'string') return '';
  let url;
  try { url = new URL(value.trim()); } catch { return ''; }
  if (url.protocol !== 'http:' && url.protocol !== 'https:') return '';
  if (url.username || url.password || !url.hostname) return '';
  return url.href;
}

const isLoopback = (host) => /^127(\.\d+){3}$|^0\.0\.0\.0$|^\[::1?\]$|^\[::ffff:7f|(^|\.)localhost$/.test(host.replace(/\.$/, ''));

/**
 * The address to link to, or "". On a server, loopback means the inside of the server:
 * its practice-board pages are served to you under /demo here, the rest is unreachable.
 */
export function linkUrl(value, serverMode = false) {
  const safe = safeUrl(value);
  if (!safe || !serverMode) return safe;
  const { hostname, pathname, search, hash } = new URL(safe);
  if (!isLoopback(hostname)) return safe;
  const practice = /^(127\.0\.0\.1|localhost)$/.test(hostname) && /^\/demo(\/|$)/.test(pathname);
  return practice ? pathname + search + hash : '';
}

/** How to name the site a link opens. */
export const linkSite = (url) => (url.startsWith('/') ? 'the practice board' : hostOf(url));

export function hostOf(value) {
  const safe = safeUrl(value);
  return safe ? new URL(safe).host : '';
}

/** Path for a screenshot file name, or "" if the name is not a plain file name. */
export function screenshotUrl(name) {
  if (typeof name !== 'string' || !/^[\w][\w.-]*$/.test(name) || name.includes('..')) return '';
  return `/files/screenshots/${encodeURIComponent(name)}`;
}
