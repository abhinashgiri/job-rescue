// Job Rescue UI: shell, hash routing, live events. Screens live in js/screens/.
import { render, Component } from './vendor/preact-htm.js';
import { html, ActionButton, AppContext, useApp, useLoad, useEffect, useRef, useState, useMemo } from './js/ui.js';
import { createApi } from './js/api.js';
import { SESSION_START, checkSession, nextSession } from './js/session.js';
import { createHub, connectEvents, parseRoute, setupProgress } from './js/state.js';
import { DRY_RUN_TEXT, isActive, isYourTurn, statusInfo } from './js/format.js';
import { Login, Unreachable } from './js/screens/login.js';
import { Setup } from './js/screens/setup.js';
import { Profile } from './js/screens/profile.js';
import { Tracks } from './js/screens/tracks.js';
import { Filters } from './js/screens/filters.js';
import { Jobs } from './js/screens/jobs.js';
import { Applications } from './js/screens/applications.js';
import { Inbox } from './js/screens/inbox.js';
import { Autopilot } from './js/screens/autopilot.js';
import { Answers, Accounts } from './js/screens/saved.js';
import { Settings } from './js/screens/settings.js';

const SCREENS = [
  ['setup', 'Get started', Setup], ['jobs', 'Jobs', Jobs], ['inbox', 'Needs you', Inbox], ['applications', 'Applications', Applications],
  ['autopilot', 'Autopilot', Autopilot],
  ['profile', 'Profile', Profile], ['tracks', 'Roles and resumes', Tracks], ['filters', 'Filters and companies', Filters],
  ['answers', 'Answers', Answers], ['accounts', 'Accounts', Accounts], ['settings', 'Settings', Settings],
];
const TESTED = 'jobrescue.claudeTested'; // a yes/no only; never the key

function readFlag() { try { return localStorage.getItem(TESTED) === '1'; } catch { return false; } }
function writeFlag(on) { try { if (on) localStorage.setItem(TESTED, '1'); else localStorage.removeItem(TESTED); } catch { /* private window */ } }

class Boundary extends Component {
  constructor() { super(); this.state = { error: null }; }
  static getDerivedStateFromError(error) { return { error }; }
  componentDidCatch(error) { console.error('Screen failed:', error?.message); }
  render({ children }, { error }) {
    if (!error) return children;
    return html`<div class="page"><div class="problem" role="alert"><h1>This screen stopped working</h1>
      <p>${error.message}</p><button type="button" class="btn" onClick=${() => this.setState({ error: null })}>Try again</button></div></div>`;
  }
}

function useToasts() {
  const [toasts, setToasts] = useState([]);
  const next = useRef(0);
  const dismiss = (id) => setToasts((list) => list.filter((t) => t.id !== id));
  const toast = useMemo(() => (message, kind = 'ok') => {
    const id = ++next.current;
    setToasts((list) => [...list.filter((t) => t.message !== message).slice(-3), { id, message, kind }]);
    if (kind !== 'error') setTimeout(() => dismiss(id), 5000); // problems stay until dismissed
  }, []);
  return { toasts, toast, dismiss };
}

function Toasts({ toasts, dismiss }) {
  const draw = (t) => html`<div key=${t.id} class=${`toast ${t.kind}`}><span>${t.message}</span>
    <button type="button" aria-label="Dismiss" onClick=${() => dismiss(t.id)}>×</button></div>`;
  return html`<div class="toasts">
    <div role="alert">${toasts.filter((t) => t.kind === 'error').map(draw)}</div>
    <div role="status">${toasts.filter((t) => t.kind !== 'error').map(draw)}</div></div>`;
}

/** Says who is in control right now: you, or Claude. Absent when nothing is running. */
function Handoff({ list, route }) {
  const yours = list.filter((a) => isYourTurn(a.status));
  const app = yours[0] || list.find((a) => a.status !== 'queued' && isActive(a.status)) || list.find((a) => isActive(a.status));
  let content = null;
  if (app) {
    const mine = isYourTurn(app.status);
    const job = [app.job?.title, app.job?.company].filter(Boolean).join(' at ') || `application ${app.id}`;
    const here = (route.screen === 'applications' && String(app.id) === route.arg) || (mine && route.screen === 'inbox');
    const target = yours.length > 1 ? '#/inbox' : `#/applications/${app.id}`;
    content = html`<div class=${`handoff ${mine ? 'you' : 'claude'}`}>
      <strong>${mine ? 'Your turn' : 'Claude’s turn'}</strong>
      <span>${statusInfo(app.status).label}: ${job}${yours.length > 1 ? `, and ${yours.length - 1} more` : ''}</span>
      ${!here && html`<a href=${target}>${mine ? 'Take over' : 'Watch'}</a>`}</div>`;
  }
  return html`<div role="status">${content}</div>`;
}

/** Unsaved edits live only in this page, so say so before dropping them. */
function LogOut() {
  const { drafts, logOut } = useApp();
  const [asking, setAsking] = useState(false);
  const act = async () => { if (drafts.size && !asking) setAsking(true); else await logOut(); };
  return html`<span class="logout"><${ActionButton} kind="small" busyText="Logging out…" onAct=${act}>${asking ? 'Log out and lose unsaved changes' : 'Log out'}<//>
    ${asking && html`<button type="button" class="btn quiet small" onClick=${() => setAsking(false)}>Stay</button>`}</span>`;
}

function Shell({ route, online, toasts, dismiss }) {
  const app = useApp();
  const list = app.applications.data || [];
  const waiting = list.filter((a) => isYourTurn(a.status)).length;
  const main = useRef(null);
  const first = useRef(true);

  const known = SCREENS.some(([key]) => key === route.screen);
  const progress = setupProgress({ health: app.health, tracks: app.tracks.data, claudeTested: app.claudeTested });
  const booted = app.healthLoad.data && app.tracks.data;
  // With no route, open Get started until setup is complete, then Jobs.
  useEffect(() => { if (!known && booted) location.replace(`#/${progress.complete ? 'jobs' : 'setup'}`); }, [known, booted]);

  const screen = SCREENS.find(([key]) => key === route.screen);
  useEffect(() => {
    document.title = `${waiting ? `(${waiting}) Your turn, ` : ''}${screen ? `${screen[1]}, ` : ''}Job Rescue`;
  }, [waiting, route.screen]);
  useEffect(() => {
    if (!known) return;
    if (first.current) { first.current = false; return; }
    window.scrollTo?.(0, 0);
    main.current?.querySelector('h1')?.focus();
  }, [route.screen]);

  const loadError = app.healthLoad.error || app.settingsLoad.error || app.applications.error;
  const Screen = screen?.[2];
  return html`<a class="skip" href="#main" onClick=${(e) => { e.preventDefault(); main.current?.focus(); }}>Skip to content</a>
    <header class="top"><a class="brand" href="#/jobs"><img src="/icon.svg" alt="" width="28" height="28" />Job Rescue</a>
      ${app.settings?.dry_run && html`<a class="dryrun" href="#/settings" title=${`Dry run: ${DRY_RUN_TEXT} Change this in Settings.`}>DRY RUN</a>`}
      ${app.serverMode && html`<span class="hosted" title="This copy of Job Rescue runs on a server and keeps your data there.">Hosted</span><${LogOut} />`}
    </header>
    <nav class="side" aria-label="Main">${SCREENS.map(([key, label]) => html`<a key=${key} href=${`#/${key}`} aria-current=${route.screen === key ? 'page' : null}>
      <span>${label}</span>${key === 'inbox' && waiting > 0 && html`<span class="badge">${waiting}<span class="sr"> waiting for you</span></span>`}</a>`)}</nav>
    <main id="main" tabindex="-1" ref=${main}>
      <${Handoff} list=${list} route=${route} />
      ${loadError ? html`<div class="offline" role="alert"><span>${loadError}</span><button type="button" class="btn small" onClick=${app.refresh}>Try again</button></div>`
        : !online && html`<div class="offline" role="status">Live updates stopped. Reconnecting…</div>`}
      <${Boundary} key=${route.screen}>${Screen ? html`<${Screen} route=${route} />` : !loadError && html`<p class="muted loading">Loading…</p>`}<//>
    </main>
    <${Toasts} toasts=${toasts} dismiss=${dismiss} />`;
}

function Data({ base, route, online, toasts, dismiss }) {
  const { api } = base;
  const healthLoad = useLoad(() => api.health());
  const settingsLoad = useLoad(() => api.settings());
  const tracks = useLoad(() => api.tracks());
  const [running, setRunning] = useState(false);
  const applications = useLoad(() => api.applications(), [], { topics: ['application'], pollMs: running ? 10000 : 0 });
  useEffect(() => { setRunning((applications.data || []).some((a) => isActive(a.status))); }, [applications.data]);
  const [claudeTested, setTested] = useState(readFlag);
  const app = {
    ...base, healthLoad, settingsLoad, tracks, applications, claudeTested,
    health: healthLoad.data, browserView: Boolean(healthLoad.data?.browser_view), settings: settingsLoad.data, setSettings: settingsLoad.setData,
    setClaudeTested: (on) => { writeFlag(on); setTested(on); },
    refresh: () => Promise.all([healthLoad.reload(), settingsLoad.reload(), tracks.reload(), applications.reload()]),
  };
  return html`<${AppContext.Provider} value=${app}><${Shell} route=${route} online=${online} toasts=${toasts} dismiss=${dismiss} /><//>`;
}

export function App({ serverMode = false, onExpired, onLoggedOut }) {
  const [route, setRoute] = useState(() => parseRoute(location.hash));
  const [online, setOnline] = useState(true);
  const { toasts, toast, dismiss } = useToasts();
  const base = useMemo(() => ({ api: serverMode ? createApi(undefined, { serverMode, onUnauthorized: onExpired }) : createApi(), serverMode, hub: createHub(), drafts: new Map(), memo: {}, toast,
    logOut: async () => { await base.api.logout(); onLoggedOut(); } }), []);
  useEffect(() => {
    const onHash = () => setRoute(parseRoute(location.hash));
    const onLeave = (e) => { if (base.drafts.size) { e.preventDefault(); e.returnValue = ''; } };
    window.addEventListener('hashchange', onHash);
    window.addEventListener('beforeunload', onLeave);
    const onState = (up) => {
      setOnline(up);
      // A closed stream does not say why; ask whether the session is what ended.
      if (!up && serverMode) checkSession(base.api).then((s) => { if (s.server_mode && !s.authenticated) onExpired(); });
    };
    const stop = connectEvents({ hub: base.hub, onState });
    return () => { stop(); window.removeEventListener('hashchange', onHash); window.removeEventListener('beforeunload', onLeave); };
  }, []);
  return html`<${AppContext.Provider} value=${base}><${Data} base=${base} route=${route} online=${online} toasts=${toasts} dismiss=${dismiss} /><//>`;
}

/** Nothing of the app, its live events included, exists until this lets it through. */
function Gate() {
  const [session, setSession] = useState(SESSION_START);
  const api = useMemo(() => createApi(undefined, { serverMode: session.serverMode }), [session.serverMode]);
  const send = (event) => setSession((state) => nextSession(state, event));
  const check = async () => { send({ type: 'checking' }); send(await checkSession(api)); };
  useEffect(() => { check(); }, []);
  const { phase, serverMode, notice, epoch } = session;
  if (phase === 'checking') return html`<p class="boot">Loading Job Rescue…</p>`;
  if (phase === 'error') return html`<${Unreachable} message=${notice} onRetry=${check} />`;
  if (phase === 'login') return html`<${Login} api=${api} notice=${notice} onLoggedIn=${() => send({ type: 'loggedIn' })} />`;
  return html`<${App} key=${epoch} serverMode=${serverMode}
    onExpired=${() => send({ type: 'expired', epoch })} onLoggedOut=${() => send({ type: 'loggedOut', epoch })} />`;
}

const root = document.getElementById('app');
root.replaceChildren();
render(html`<${Gate} />`, root);
