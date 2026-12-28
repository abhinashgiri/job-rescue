// Non-DOM state helpers: routing, live events, setup progress, profile merging.

// --- routes ------------------------------------------------------------------

export function parseRoute(hash) {
  const [path, query = ''] = String(hash || '').replace(/^#\/?/, '').split('?');
  const [screen = '', arg = ''] = path.split('/');
  return { screen, arg, params: Object.fromEntries(new URLSearchParams(query)) };
}

// --- live events ---------------------------------------------------------------

export const TOPICS = ['search', 'jobs', 'application', 'system-check'];

export function createHub() {
  const listeners = new Map(TOPICS.map((topic) => [topic, new Set()]));
  return {
    on(topics, fn) {
      topics.forEach((topic) => listeners.get(topic)?.add(fn));
      return () => topics.forEach((topic) => listeners.get(topic)?.delete(fn));
    },
    emit(topic, hint = {}) {
      [...(listeners.get(topic) || [])].forEach((fn) => fn(topic, hint));
    },
  };
}

/** Only `id` and `status` of a payload are used; anything else is refetched. */
export function eventHint(data) {
  try {
    const value = JSON.parse(data);
    return value && typeof value === 'object' ? { id: value.id, status: value.status } : {};
  } catch { return {}; }
}

/**
 * Keep one EventSource open. Events were missed while it was down, so every
 * reconnect emits all topics once and the screens refetch.
 */
export function connectEvents({ hub, onState = () => {}, Source = globalThis.EventSource, url = '/api/events',
  later = (fn, ms) => setTimeout(fn, ms), cancel = (t) => clearTimeout(t) }) {
  if (!Source) return () => {};
  let source = null;
  let timer = null;
  let attempts = 0;
  let wasDown = false;
  let stopped = false;

  function open() {
    if (stopped) return;
    source = new Source(url);
    source.onopen = () => {
      attempts = 0;
      onState(true);
      if (wasDown) TOPICS.forEach((topic) => hub.emit(topic));
      wasDown = false;
    };
    source.onerror = () => {
      wasDown = true;
      onState(false);
      source.close(); // own the retry: browsers give up for good on some errors
      if (stopped) return;
      cancel(timer);
      timer = later(open, Math.min(15000, 1000 * 2 ** attempts));
      attempts += 1;
    };
    TOPICS.forEach((topic) => source.addEventListener(topic, (event) => hub.emit(topic, eventHint(event.data))));
  }
  open();
  return () => { stopped = true; cancel(timer); source?.close(); };
}

/** Should an application detail view refetch for this event? */
export const concernsApplication = (hint, id) => hint?.id === undefined || Number(hint.id) === Number(id);

/** Run fn `ms` after the first call, at most once per `gapMs`, always once more after the last call. */
export function coalesce(fn, ms = 250, gapMs = 0) {
  let timer = null;
  let last = -Infinity;
  const run = () => {
    if (timer !== null) return;
    const delay = Math.max(ms, last + gapMs - Date.now());
    timer = setTimeout(() => { timer = null; last = Date.now(); fn(); }, delay);
  };
  run.cancel = () => { clearTimeout(timer); timer = null; };
  return run;
}

// --- setup ---------------------------------------------------------------------

export const profileReady = (profile) => Boolean(profile?.first_name && profile?.email);
export const trackReady = (track) => Boolean(track?.resume_filename || track?.resume_path);
export function filtersTouched(filters) {
  if (!filters) return false;
  return ['companies_include', 'companies_exclude', 'locations', 'title_exclude'].some((k) => filters[k]?.length)
    || filters.min_base_pay > 0 || filters.max_years_required != null || filters.posted_within_days > 0
    || filters.min_fit_score > 0 || filters.allow_remote === false || filters.include_unknown_pay === false
    || ['title_include_patterns', 'title_exclude_patterns'].some((k) => filters[k]?.length)
    || filters.allow_unlevelled === false
    || ['allow_staff', 'allow_junior', 'allow_managers', 'allow_other_disciplines', 'require_role_word'].some((k) => filters[k]);
}

export function setupProgress({ health, tracks, profile, filters, claudeTested }) {
  const done = {
    claude: Boolean(health?.api_key_set || claudeTested),
    profile: profile ? profileReady(profile) : Boolean(health?.has_profile),
    tracks: (tracks || []).some(trackReady),
    filters: filtersTouched(filters),
    browser: Boolean(health?.playwright_ready),
  };
  // Filters are optional: no filters is a valid choice.
  return { ...done, complete: done.claude && done.profile && done.tracks && done.browser };
}

// --- profile -------------------------------------------------------------------

export const PROFILE_DEFAULTS = {
  first_name: '', last_name: '', email: '', phone: '', city: '', state: '', country: '', postal_code: '',
  address_line: '', linkedin_url: '', github_url: '', portfolio_url: '', current_company: '', current_title: '',
  years_experience: null, notice_period: '', current_ctc: '', expected_ctc: '', work_authorization: '',
  willing_to_relocate: '', education: [], experience: [], skills: [], gender: '', disability_status: '',
  veteran_status: '', ethnicity: '', extra_facts: [], cover_letter: '',
};
const isEmpty = (v) => v === null || v === undefined || (typeof v === 'string' && !v.trim()) || (Array.isArray(v) && !v.length);
const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

/**
 * Merge a profile parsed from a resume into the form. What the user typed is never
 * overwritten: empty fields are filled, skills and facts are added, and a differing
 * value comes back in `conflicts` for the user to choose.
 */
export function mergeProfileDraft(current, draft) {
  const merged = { ...PROFILE_DEFAULTS, ...current };
  const filled = [];
  const conflicts = [];
  for (const key of Object.keys(PROFILE_DEFAULTS)) {
    const next = draft?.[key];
    if (isEmpty(next) || same(next, merged[key])) continue;
    if (isEmpty(merged[key])) {
      merged[key] = next;
      filled.push(key);
    } else if (key === 'skills' || key === 'extra_facts') {
      const known = new Set(merged[key].map((s) => s.toLowerCase()));
      const extra = next.filter((s) => !known.has(String(s).toLowerCase()));
      if (extra.length) { merged[key] = [...merged[key], ...extra]; filled.push(key); }
    } else {
      conflicts.push({ key, current: merged[key], draft: next });
    }
  }
  return { merged, filled, conflicts };
}

// --- lists ---------------------------------------------------------------------

/** Add typed text to a chip list: splits on commas and newlines, drops duplicates. */
export function addChips(list, text) {
  const out = [...list];
  for (const part of String(text).split(/[,\n]/)) {
    const value = part.trim();
    if (value && !out.some((item) => item.toLowerCase() === value.toLowerCase())) out.push(value);
  }
  return out;
}
