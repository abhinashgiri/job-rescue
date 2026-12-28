// Session gate, without DOM: who may see the app, and how login failures read.
// Local mode has no login; the gate then opens straight away.

export const SESSION_START = { phase: 'checking', serverMode: false, notice: '', epoch: 0 };
export const EXPIRED_TEXT = 'Please log in again.';

/**
 * phase: checking | error | login | open. `epoch` counts openings, so that a late 401
 * from before a new login cannot end the new session.
 */
export function nextSession(state, event) {
  const open = (serverMode) => ({ phase: 'open', serverMode, notice: '', epoch: state.epoch + 1 });
  const live = state.phase === 'open' && state.serverMode && event.epoch === state.epoch;
  switch (event.type) {
    case 'checking': return { ...state, phase: 'checking', notice: '' };
    case 'checked':
      if (!event.server_mode) return open(false);
      return event.authenticated ? open(true) : { ...state, phase: 'login', serverMode: true, notice: '' };
    case 'unreachable': return { ...state, phase: 'error', notice: event.message };
    case 'loggedIn': return state.phase === 'login' ? open(true) : state;
    case 'expired': return live ? { ...state, phase: 'login', notice: EXPIRED_TEXT } : state;
    case 'loggedOut': // may come just after 'expired', since logging out also ends the live stream
      return state.serverMode && event.epoch === state.epoch ? { ...state, phase: 'login', notice: '' } : state;
    default: return state;
  }
}

/** Ask the server which mode it is in. An older backend has no such endpoint: local mode. */
export async function checkSession(api) {
  try {
    const reply = await api.session();
    return { type: 'checked', server_mode: Boolean(reply?.server_mode), authenticated: Boolean(reply?.authenticated) };
  } catch (error) {
    if (error.status === 404) return { type: 'checked', server_mode: false, authenticated: false };
    return { type: 'unreachable', message: error.message };
  }
}

const DEFAULT_WAIT = 30;
const LONGEST_WAIT = 3600;

/** Retry-After (seconds, or an HTTP date) as whole seconds from 1 to an hour. */
export function retryAfterSeconds(value, now = Date.now()) {
  const text = String(value ?? '').trim();
  let seconds = NaN;
  if (/^\d+$/.test(text)) seconds = Number(text);
  else if (/^[A-Za-z]{3},/.test(text)) seconds = Math.ceil((Date.parse(text) - now) / 1000);
  if (Number.isNaN(seconds)) return DEFAULT_WAIT;
  return Math.min(LONGEST_WAIT, Math.max(1, seconds));
}

export function waitText(seconds) {
  const [n, unit] = seconds < 60 ? [seconds, 'second'] : [Math.ceil(seconds / 60), 'minute'];
  return `Too many attempts. Try again in ${n} ${unit}${n === 1 ? '' : 's'}.`;
}

/** What the login form shows for a failed attempt; `wait` is 0 unless it is locked. */
export function loginFailure(error, now = Date.now()) {
  if (error?.status === 401) return { message: 'Wrong password.', wait: 0 };
  if (error?.status === 429) {
    const wait = retryAfterSeconds(error.retryAfter, now);
    return { message: waitText(wait), wait };
  }
  return { message: error?.message || 'Logging in failed. Try again.', wait: 0 };
}
