// The "System check" card on the setup screen, against a stubbed fetch.
//   JSDOM_DIR=/tmp/fe-scratch node --test tests/frontend/systemcheck.test.mjs
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';

let JSDOM = null;
try { ({ JSDOM } = createRequire(join(process.env.JSDOM_DIR || process.cwd(), 'x.js'))('jsdom')); } catch { /* skipped */ }
const skip = JSDOM ? false : 'jsdom not found (set JSDOM_DIR)';

const EVIL = '<img src=x onerror=alert(1)>';
const never = { status: '', running: false, interrupted: false, started_at: '', finished_at: '', current: '', options: {}, checks: [] };
const replies = {
  'GET /session': { server_mode: false, authenticated: true },
  'GET /health': { ok: true, api_key_set: true, credential_source: 'profile', has_profile: true, tracks: 1, playwright_ready: true },
  'GET /settings': { dry_run: true }, 'GET /tracks': [], 'GET /applications': [], 'GET /profile': {}, 'GET /filters': {},
  'GET /system-check': never,
};
const calls = [];
let dom;
let Source;
const wait = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
const card = () => dom.window.document.querySelector('.systemcheck');
const button = () => card().querySelector('button');
const boxes = () => [...card().querySelectorAll('input[type=checkbox]')];
async function mount(serverMode) {
  replies['GET /session'].server_mode = serverMode;
  dom = new JSDOM('<!doctype html><body><div id="app"></div></body>', { url: 'http://127.0.0.1:8787/#/setup', pretendToBeVisual: true });
  Source = class { constructor() { Source.last = this; this.on = {}; setTimeout(() => this.onopen?.()); } addEventListener(t, f) { this.on[t] = f; } close() {} };
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, location: dom.window.location, localStorage: dom.window.localStorage, EventSource: Source });
  dom.window.scrollTo = () => {};
  globalThis.requestAnimationFrame = dom.window.requestAnimationFrame;
  globalThis.cancelAnimationFrame = dom.window.cancelAnimationFrame;
  globalThis.fetch = async (url, init) => {
    const key = `${init.method} ${url.replace('/api', '').split('?')[0]}`;
    calls.push({ key, ...init });
    const reply = replies[key];
    if (reply instanceof Response) return reply.clone();
    return reply ? new Response(JSON.stringify(reply)) : new Response(JSON.stringify({ detail: `No stub for ${key}` }), { status: 404 });
  };
  await import(`../../jobrescue/static/app.js?server=${serverMode}`);
  await wait(150);
}
if (!skip) {
  await mount(false);
  after(() => { dom.window.close(); setTimeout(() => process.exit(process.exitCode || 0), 50); });
}

test('shows three choices, with Claude off, and no result yet', { skip }, () => {
  assert.match(card().textContent, /Not run yet/);
  assert.deepEqual(boxes().map((b) => [b.labels[0].textContent, b.checked]),
    [['Job boards', true], ['Browser', true], ['Also test Claude (uses a few tokens)', false]]);
});

test('starts with the chosen parts, shows results as they arrive, and locks the button', { skip }, async () => {
  boxes()[0].click();
  boxes()[2].click();
  await wait();
  const running = { ...never, running: true, status: 'ok', started_at: new Date().toISOString(), current: 'Browser opens a page',
    checks: [{ id: 'data', title: 'Data folder', status: 'ok', detail: EVIL, seconds: 0.1 }] };
  replies['POST /system-check'] = running;
  replies['GET /system-check'] = running;
  button().click();
  await wait();
  const sent = calls.find((c) => c.key === 'POST /system-check');
  assert.deepEqual(JSON.parse(sent.body), { include_sources: false, include_browser: true, include_claude: true });
  assert.equal(sent.headers['X-JobRescue'], '1');
  assert.match(card().textContent, /Checking: Browser opens a page/);
  assert.ok(card().textContent.includes(EVIL));
  assert.equal(button().disabled, true);

  replies['GET /system-check'] = { ...running, running: false, current: '', status: 'fail', finished_at: new Date().toISOString(), checks: [
    ...running.checks,
    { id: 'browser-installed', title: EVIL, status: 'fail', detail: 'Its Chromium is not installed.', seconds: 0 },
    { id: 'practice-run', title: 'Practice application', status: 'skipped', detail: 'An application is running.', seconds: 0 }] };
  Source.last.on['system-check']({ data: '{"id":"browser-installed","status":"fail"}' });
  await wait(400);
  assert.match(card().textContent, /Last run just now: 1 check failed/);
  assert.match(card().textContent, /What to do: Run “python -m playwright install chromium”/);
  assert.equal(card().textContent.split('What to do').length, 2); // for the failed check only
  assert.equal(card().querySelector('img'), null);
  assert.equal(button().disabled, false);
});

test('a refusal is shown', { skip }, async () => {
  replies['POST /system-check'] = new Response(JSON.stringify({ detail: 'A system check is already running.' }), { status: 409 });
  button().click();
  await wait();
  assert.match(dom.window.document.querySelector('.toast.error').textContent, /already running/);
});

test('an interrupted check says so, and server advice differs', { skip }, async () => {
  dom.window.close();
  replies['GET /system-check'] = { ...replies['GET /system-check'], interrupted: true, finished_at: '' };
  await mount(true);
  assert.match(card().textContent, /was cut off before it finished/);
  assert.match(card().textContent, /Redeploy the image; it brings the browser with it/);
  assert.doesNotMatch(card().textContent, /playwright install/);
});
