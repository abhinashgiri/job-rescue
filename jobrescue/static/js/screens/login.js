// Everything shown before the app itself: checking, unreachable, and the login form.
import { html, useEffect, useRef, useState, useUid } from '../ui.js';
import { checkSession, loginFailure, waitText } from '../session.js';

const NOT_KEPT = 'The password was right, but your browser did not keep the login. Open this page over https and allow cookies for it, then try again.';

export function Login({ api, notice, onLoggedIn }) {
  const id = useUid('login');
  const input = useRef(null); // the password lives only in this field, never in state
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [until, setUntil] = useState(0);
  const [left, setLeft] = useState(0);

  useEffect(() => { document.title = 'Log in, Job Rescue'; input.current?.focus(); }, []);
  useEffect(() => {
    if (!until) return undefined;
    const timer = setInterval(() => {
      const seconds = Math.ceil((until - Date.now()) / 1000);
      setLeft(Math.max(0, seconds));
      if (seconds <= 0) { setUntil(0); setError(''); }
    }, 500);
    return () => clearInterval(timer);
  }, [until]);

  async function submit(event) {
    event.preventDefault();
    if (busy || until) return;
    if (!input.current.value) { setError('Enter the password.'); input.current.focus(); return; }
    setBusy(true);
    setError('');
    try {
      const sent = api.login(input.current.value);
      input.current.value = '';
      await sent;
      const session = await checkSession(api);
      if (session.type === 'unreachable') throw new Error(session.message);
      if (session.server_mode && !session.authenticated) throw new Error(NOT_KEPT);
      onLoggedIn();
    } catch (failure) {
      const { message, wait } = loginFailure(failure);
      setError(message);
      setLeft(wait);
      setUntil(wait ? Date.now() + wait * 1000 : 0);
      setBusy(false);
      input.current?.focus();
    }
  }

  return html`<main class="login"><form onSubmit=${submit} aria-labelledby=${`${id}-title`}>
    <h1 id=${`${id}-title`}><img src="/icon.svg" alt="" width="36" height="36" />Job Rescue</h1>
    ${notice && !error && html`<p class="note" role="status">${notice}</p>`}
    <div class="field"><label for=${id}>Password</label>
      <input id=${id} ref=${input} type="password" autocomplete="current-password" aria-invalid=${error && !until ? 'true' : null}
        aria-describedby=${error ? `${id}-error` : null} /></div>
    <div role="alert" id=${`${id}-error`}>${error && html`<p class=${`note bad ${until ? 'sr' : ''}`}>${error}</p>`}</div>
    ${until > 0 && html`<p class="note bad countdown" aria-hidden="true">${waitText(Math.max(1, left))}</p>`}
    <button type="submit" class="btn primary big" disabled=${busy || until > 0} aria-busy=${busy ? 'true' : null}>${busy ? 'Logging in…' : 'Log in'}</button>
  </form></main>`;
}

export function Unreachable({ message, onRetry }) {
  return html`<main class="login"><div class="problem" role="alert"><h1>Job Rescue</h1><p>${message}</p>
    <button type="button" class="btn" onClick=${onRetry}>Try again</button></div></main>`;
}
