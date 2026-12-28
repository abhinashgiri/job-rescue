// Pure display helpers. They return plain strings; screens render them as text.

// The same names as sources/__init__.py; tests/test_core_setup.py compares them.
export const SYSTEMS = {
  greenhouse: 'Greenhouse', lever: 'Lever', ashby: 'Ashby', smartrecruiters: 'SmartRecruiters', workable: 'Workable',
  recruitee: 'Recruitee', workday: 'Workday', eightfold: 'Eightfold', oracle: 'Oracle Recruiting', amazon: 'Amazon jobs',
  atlassian: 'Atlassian careers', gem: 'Gem',
};
const NOT_SYSTEMS = { demo: 'Practice board', other: 'Other', auto: 'Not known yet', manual: 'Check by hand' };
export const systemName = (ats) => SYSTEMS[ats] || NOT_SYSTEMS[ats] || String(ats || '');

export function formatNumber(value, locale) {
  const n = Number(value);
  return Number.isFinite(n) ? new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(n) : '';
}

export function formatMoney(value, currency = '') {
  if (value === null || value === undefined || value === '' || !Number.isFinite(Number(value))) return '';
  const code = String(currency || '').toUpperCase();
  return `${code} ${formatNumber(value, code === 'INR' ? 'en-IN' : 'en-US')}`.trim();
}

/** "INR 28,00,000 to 35,00,000 a year", or "" when pay is unknown. */
export function formatPay(pay) {
  if (!pay || typeof pay !== 'object') return '';
  const has = (n) => n !== null && n !== undefined;
  if (!has(pay.min) && !has(pay.max)) return '';
  const period = { year: ' a year', month: ' a month', hour: ' an hour' }[pay.period] || '';
  if (has(pay.min) && has(pay.max) && pay.min !== pay.max) {
    return `${formatMoney(pay.min, pay.currency)} to ${formatMoney(pay.max, pay.currency).replace(/^[A-Z]+ /, '')}${period}`;
  }
  if (has(pay.min) && has(pay.max)) return `${formatMoney(pay.min, pay.currency)}${period}`;
  return has(pay.min)
    ? `from ${formatMoney(pay.min, pay.currency)}${period}`
    : `up to ${formatMoney(pay.max, pay.currency)}${period}`;
}

const VERDICTS = { strong: 'Strong fit', good: 'Good fit', stretch: 'Stretch', poor: 'Poor fit' };
export function formatScore(fit) {
  if (!fit || fit.score === null || fit.score === undefined) return { score: '', verdict: 'Not scored', tone: 'none' };
  return {
    score: String(Math.round(fit.score)),
    verdict: VERDICTS[fit.verdict] || 'Scored',
    tone: VERDICTS[fit.verdict] ? fit.verdict : 'none',
  };
}

export function formatDate(iso) {
  const date = iso ? new Date(iso) : null;
  if (!date || Number.isNaN(date.getTime())) return '';
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
}

export function formatAgo(iso, now = Date.now()) {
  const time = iso ? new Date(iso).getTime() : NaN;
  if (Number.isNaN(time)) return '';
  const minutes = Math.round((now - time) / 60000);
  if (minutes < 1) return 'just now';
  const plural = (n, unit) => `${n} ${unit}${n === 1 ? '' : 's'} ago`;
  if (minutes < 60) return plural(minutes, 'minute');
  if (minutes < 60 * 24) return plural(Math.round(minutes / 60), 'hour');
  const days = Math.round(minutes / 1440);
  return days < 60 ? plural(days, 'day') : plural(Math.round(days / 30), 'month');
}

export const ACTIVE = ['queued', 'running', 'needs_answer', 'needs_action', 'ready_to_submit', 'submitting'];
export const YOUR_TURN = ['needs_answer', 'needs_action', 'ready_to_submit'];
export const isActive = (status) => ACTIVE.includes(status);
export const isYourTurn = (status) => YOUR_TURN.includes(status);

const STATUSES = {
  queued: ['Waiting to start', 'claude'],
  running: ['Claude is filling', 'claude'],
  needs_answer: ['Needs your answer', 'you'],
  needs_action: ['Needs you in the browser', 'you'],
  ready_to_submit: ['Ready for your approval', 'you'],
  submitting: ['Submitting', 'claude'],
  submitted: ['Submitted', 'good'],
  filled_not_submitted: ['Filled, not submitted', 'quiet'],
  failed: ['Failed', 'bad'],
  cancelled: ['Cancelled', 'quiet'],
};
export function statusInfo(status) {
  const [label, tone] = STATUSES[status] || [String(status || '').replaceAll('_', ' ') || 'Unknown', 'quiet'];
  return { label, tone };
}

/** What happened, in words, once an application has ended. "" while it is active. */
export function outcomeText(app) {
  switch (app?.status) {
    case 'submitted': return 'The application was submitted. Look for a confirmation email from the employer.';
    case 'filled_not_submitted':
      return app.dry_run
        ? 'The form was filled, and the final submit was not pressed because dry run was on. The site may still have what was entered on earlier steps. To send real applications, turn dry run off in Settings, then apply again.'
        : 'The form was filled but not submitted.';
    case 'failed': return 'The application stopped before it was submitted.';
    case 'cancelled': return app.error ? 'This application was cancelled.' : 'This application was cancelled. It was not submitted.';
    default: return '';
  }
}

export const DRY_RUN_TEXT = 'only the final submit is held back. Earlier steps, such as creating an account, uploading your resume or “Save and continue”, still reach the site.';
export function applyModeInfo(settings) {
  if (settings?.dry_run !== false) {
    return { key: 'dry', title: 'Dry run', text: DRY_RUN_TEXT };
  }
  if (settings.apply_mode === 'auto') {
    return { key: 'auto', title: 'Auto', text: 'submits without stopping' };
  }
  return { key: 'review', title: 'Review', text: 'stops before the final submit for your OK' };
}

/** Sends real applications that nobody looked at first. */
export const isUnattended = (settings) => applyModeInfo(settings).key === 'auto';

export function everyText(minutes) {
  if (minutes % 60) return `Every ${minutes} minutes`;
  return minutes === 60 ? 'Every hour' : `Every ${minutes / 60} hours`;
}

/** Exactly what autopilot does with these settings. */
export function autopilotText(settings) {
  const max = settings.autopilot_max_per_day;
  const each = {
    dry: 'Dry run is on, so this is a rehearsal: Claude fills in the forms and never presses the final submit. Earlier steps, such as uploads, still reach the site.',
    review: 'Each stops for your OK before the final submit.',
    auto: 'Each is submitted without showing it to you first. It still stops for questions, consent boxes and human checks.',
  }[applyModeInfo(settings).key];
  return `${everyText(settings.search_interval_minutes || 180)}: search, score, and start up to ${max === 1 ? '1 application' : `${max} applications`} a day for roles scoring ${settings.autopilot_min_fit} or more. ${each}`;
}

export const AUTOPILOT_STATES = {
  off: 'Off', idle: 'On, waiting for the next search', searching: 'Searching for jobs', applying: 'Filling in applications',
  waiting_for_you: 'Waiting for you', blocked: 'Blocked',
};
const ORIGINS = { autopilot: 'Started by autopilot', batch: 'Started with others' };
export const originLabel = (app) => ORIGINS[app.origin] || '';

/** Which Claude credential the app is using. */
const CREDENTIALS = {
  saved: 'A key is saved in the app.',
  environment: 'Using ANTHROPIC_API_KEY from your environment.',
  profile: 'Using your `ant auth login` sign-in.',
};
const SERVER_CREDENTIALS = {
  saved: 'A key is saved on the server.',
  environment: 'Using the ANTHROPIC_API_KEY set on the server.',
  profile: 'Using a Claude sign-in found on the server.',
};
export const credentialText = (source, serverMode = false) => (serverMode
  ? SERVER_CREDENTIALS[source] || 'No Claude key was found yet.'
  : CREDENTIALS[source] || 'No Claude key or sign-in was found yet.');

/** The agent's browser is a window on your screen, or, on a server, a view inside this page. */
const LOCAL_WORDS = {
  setup: 'in a browser window you can watch',
  apply: 'Claude opens a browser window and uses',
  action: 'Do this in the browser window',
  check: 'Check the browser window before you submit.',
  proceed: 'I’ve done it, continue',
  stored: 'on this computer',
  removed: 'from this computer',
};
const SERVER_WORDS = {
  setup: 'in a browser on the server, which you can watch in the browser view',
  apply: 'Claude works in the browser view and uses',
  action: 'Do this in the browser view below, then press Continue',
  check: 'Check the browser view below before you submit.',
  proceed: 'Continue',
  stored: 'on the server',
  removed: 'from the server',
};
const VIEW_OFF_WORDS = {
  ...SERVER_WORDS,
  setup: 'in a browser on the server',
  apply: 'Claude opens a browser on the server and uses',
  action: 'This step needs you in the browser',
  check: 'The browser view is off, so you cannot check the form yourself.',
  proceed: 'Continue anyway',
};
export const VIEW_OFF_TEXT = 'The browser view is off on this server, so steps that need you in the browser cannot be done here.';
export function browserWords({ serverMode = false, browserView = true } = {}) {
  if (!serverMode) return LOCAL_WORDS;
  return browserView ? SERVER_WORDS : VIEW_OFF_WORDS;
}

const SOURCES = {
  profile: 'Your profile', resume: 'Your resume', answer_bank: 'Saved answer', user: 'You, just now',
  generated: 'Written by Claude: read before you approve', secret: 'Stored password', file: 'File',
};
export const sourceLabel = (source) => SOURCES[source] || String(source || '');

const PHASES = {
  fetching: 'Reading company job boards', matching: 'Checking your filters',
  scoring: 'Scoring fit with Claude', done: 'Search finished', error: 'Search stopped with an error',
};
export const phaseLabel = (status) =>
  PHASES[status?.phase] || (status?.running ? 'Starting the search' : 'No search has run yet');

/** How far a search has come: its matches show in the list while it is still reading. */
export function searchLine(status) {
  if (!status?.running || status.phase !== 'fetching' || !status.companies_total) return phaseLabel(status);
  const matches = status.matched_so_far || 0;
  return `Searching: ${formatNumber(status.companies_done)} of ${formatNumber(status.companies_total)} companies, ${
    formatNumber(matches)} ${matches === 1 ? 'match' : 'matches'} so far`;
}

/** Any JSON value as readable text (practice-board fields can be nested). */
export function asText(value) {
  if (value === null || value === undefined) return '';
  if (Array.isArray(value)) return value.map(asText).join(', ');
  if (typeof value === 'object') return JSON.stringify(value);
  return String(value);
}

// --- tracking applications --------------------------------------------------------

export const STAGES = [
  ['applied', 'Applied'], ['heard_back', 'Heard back'], ['interview', 'Interview'], ['offer', 'Offer'],
  ['rejected', 'Rejected'], ['withdrawn', 'Withdrawn'],
];

/** Today as YYYY-MM-DD on this device's calendar. */
export const localDay = (date = new Date()) =>
  `${date.getFullYear()}-${String(date.getMonth() + 1).padStart(2, '0')}-${String(date.getDate()).padStart(2, '0')}`;
export const followUpDue = (app, today = localDay()) =>
  Boolean(app.follow_up_on) && app.follow_up_on <= today && !['rejected', 'withdrawn'].includes(app.stage);

/** A calendar date with no time; read as local, or it can show the day before. */
export function formatDay(day) {
  const date = /^\d{4}-\d\d-\d\d$/.test(day || '') ? new Date(`${day}T00:00:00`) : null;
  return date && !Number.isNaN(date.getTime()) ? date.toLocaleDateString(undefined, { dateStyle: 'medium' }) : '';
}

export function filterApplications(list, { q = '', stage = '' } = {}) {
  const words = q.trim().toLowerCase();
  return list.filter((a) => {
    if (stage === 'none' ? a.stage : stage === 'due' ? !followUpDue(a) : stage && a.stage !== stage) return false;
    return !words || [a.job?.title, a.job?.company, a.job?.location, a.notes, a.next_step]
      .some((text) => String(text || '').toLowerCase().includes(words));
  });
}

/** Application id -> place in the queue, 1 = next. The oldest one starts first. */
export function queuePositions(list) {
  const waiting = list.filter((a) => a.status === 'queued').map((a) => a.id).sort((a, b) => a - b);
  return new Map(waiting.map((id, i) => [id, i + 1]));
}

/** Entered by the user, not run by Claude. */
export const isByHand = (app) => app.status === 'submitted' && !app.model && !app.steps;
export const tokenCount = (app) => (app.input_tokens || 0) + (app.cache_read_tokens || 0) + (app.output_tokens || 0);

export function formatCost(usd) {
  if (usd === null || usd === undefined || !Number.isFinite(Number(usd))) return '';
  return usd > 0 && usd < 0.01 ? 'less than $0.01' : `about $${Number(usd).toFixed(2)}`;
}

/** Estimated spend of applications started in the last `days`; `unknown` ones have no estimate. */
export function recentCost(list, days = 30, now = Date.now()) {
  const recent = list.filter((a) => tokenCount(a) > 0 && now - Date.parse(a.started_at) <= days * 86400000);
  const known = recent.filter((a) => typeof a.estimated_cost === 'number');
  return { total: known.reduce((sum, a) => sum + a.estimated_cost, 0), count: recent.length, unknown: recent.length - known.length };
}

// --- companies ----------------------------------------------------------------------

const sentence = (text) => (text ? text[0].toUpperCase() + text.slice(1) : '');

export const COMPANY_STATUSES = [
  ['', 'Any status'], ['working', 'Working'], ['error', 'Error'], ['new', 'Not searched yet'],
  ['notfound', 'Board not found'], ['hand', 'Check by hand'], ['off', 'Switched off'],
];

/** The last result of a company in words, and the statuses it counts under. */
export function companyState(company) {
  const error = sentence(String(company.last_error || ''));
  const off = company.enabled ? [] : ['off'];
  if (company.ats === 'manual') return { text: '', bad: false, keys: ['hand'] };
  if (company.ats === 'auto') {
    if (company.enabled) return { text: 'Board not found yet (still looking)', bad: false, keys: ['notfound'] };
    const text = company.last_error?.startsWith('no public board found') ? 'No public board found' : error || 'Switched off before a board was found';
    return { text, bad: false, keys: ['notfound', 'off'] };
  }
  if (error) return { text: company.enabled ? error : `Switched off: ${error}`, bad: true, keys: ['error', ...off] };
  if (!company.enabled) return { text: 'Switched off', bad: false, keys: off };
  if (company.last_ok_at) return { text: `Read ${formatAgo(company.last_ok_at)}`, bad: false, keys: ['working'] };
  return { text: 'Not searched yet', bad: false, keys: ['new'] };
}

export function companyGroup(company) {
  if (company.ats === 'demo') return 'Practice board';
  const group = company.config?.group;
  if (typeof group === 'string' && group.trim()) return group.trim();
  return company.source === 'user' ? 'Added by you' : 'Other companies';
}

/** [[group, companies]]: yours first, the practice board last, the rest by name. */
export function groupCompanies(list) {
  const groups = new Map();
  for (const company of list) {
    const name = companyGroup(company);
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name).push(company);
  }
  const rank = (name) => ({ 'Added by you': 0, 'Other companies': 2, 'Practice board': 3 }[name] ?? 1);
  return [...groups].sort(([a], [b]) => rank(a) - rank(b) || a.localeCompare(b));
}

export function filterCompanies(list, { q = '', system = '', status = '' } = {}) {
  const words = q.trim().toLowerCase();
  return list.filter((c) => (!words || c.name.toLowerCase().includes(words))
    && (!system || c.ats === system) && (!status || companyState(c).keys.includes(status)));
}

// --- filters ------------------------------------------------------------------------

/**
 * Why a title pattern cannot work, or "". Patterns run in Python: what only Python knows
 * (such as "(?i)" or "a++") is left for the server to judge.
 */
export function patternProblem(pattern) {
  const known = pattern.replace(/\(\?P</g, '(?<');
  if (/\(\?(?![:=!<])|[+*?}]\+/.test(known)) return '';
  try {
    new RegExp(known);
    return '';
  } catch (error) {
    const reason = String(error.message).split(': ').pop();
    return `“${pattern}” is not a valid pattern (${reason}).`;
  }
}

/** One value per line, without the empty ones. */
export const cleanLines = (lines) => (lines || []).map((line) => line.trim()).filter(Boolean);

function wordList(items, joiner = 'or') {
  const list = items.filter(Boolean);
  return list.length < 2 ? list.join('') : `${list.slice(0, -1).join(', ')} ${joiner} ${list.at(-1)}`;
}
function some(items, most = 4) {
  return items.length > most ? `${items.slice(0, most).join(', ')} or ${items.length - most} more` : wordList(items);
}

/** What the filters keep, as one sentence. */
export function filterSummary(f) {
  const parts = [];
  const places = f.locations || [];
  if (places.length) parts.push(`in ${some(places)}${f.allow_remote ? ', or remote' : ', not remote'}`);
  else parts.push(f.allow_remote ? 'anywhere' : 'anywhere, but not remote');
  if (f.companies_include?.length) parts.push(`at ${some(f.companies_include)}`);
  if (f.companies_exclude?.length) parts.push(`not at ${some(f.companies_exclude)}`);
  if (f.min_base_pay > 0) {
    parts.push(`paying at least ${formatMoney(f.min_base_pay, f.pay_currency)} a year${f.include_unknown_pay ? ' or listing no pay' : ', with pay listed'}`);
  } else if (f.include_unknown_pay === false) parts.push('that list their pay');
  if (f.max_years_required !== null && f.max_years_required !== undefined) parts.push(`asking for ${f.max_years_required} years of experience at most`);
  if (f.posted_within_days > 0) parts.push(`posted in the last ${f.posted_within_days} ${f.posted_within_days === 1 ? 'day' : 'days'}`);
  if (f.min_fit_score > 0) parts.push(`with a fit score of ${f.min_fit_score} or more`);
  if (f.require_role_word) parts.push('whose title names backend, platform, infrastructure, SRE, DevOps or cloud work');
  const dropped = [
    f.allow_unlevelled === false && 'titles without a level', !f.allow_junior && 'junior and intern', !f.allow_staff && 'staff and above',
    !f.allow_managers && 'manager', !f.allow_other_disciplines && 'other kinds of work (frontend, mobile, QA, data)',
  ];
  let text = `Keeps jobs ${parts.join('; ')}.`;
  if (dropped.some(Boolean)) text += ` Leaves out: ${wordList(dropped, 'and')}.`;
  const skipped = [...(f.title_exclude || []), ...cleanLines(f.title_exclude_patterns)];
  if (skipped.length) text += ` Skips titles with ${some(skipped)}.`;
  if (cleanLines(f.title_include_patterns).length) text += ' Titles that match your “always keep” patterns skip the title rules.';
  return text;
}
