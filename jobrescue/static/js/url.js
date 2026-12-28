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

export function hostOf(value) {
  const safe = safeUrl(value);
  return safe ? new URL(safe).host : '';
}

/** Path for a screenshot file name, or "" if the name is not a plain file name. */
export function screenshotUrl(name) {
  if (typeof name !== 'string' || !/^[\w][\w.-]*$/.test(name) || name.includes('..')) return '';
  return `/files/screenshots/${encodeURIComponent(name)}`;
}
