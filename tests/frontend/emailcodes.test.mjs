// The "Email codes" card in Settings, against a stubbed fetch.
//   JSDOM_DIR=/tmp/fe-scratch node --test tests/frontend/emailcodes.test.mjs
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';

let JSDOM = null;
try { ({ JSDOM } = createRequire(join(process.env.JSDOM_DIR || process.cwd(), 'x.js'))('jsdom')); } catch { /* skipped */ }
const skip = JSDOM ? false : 'jsdom not found (set JSDOM_DIR)';

const EVIL = '<img src=x onerror=alert(1)>';
const PASSWORD = 'example-mail-password';
const none = { enabled: false, tested: false, saved: [], host: '', port: 993, user_hint: '' };
const saved = { enabled: false, tested: false, saved: ['imap_host', 'imap_user', 'imap_password'], host: EVIL, port: 993, user_hint: `as…@${EVIL}` };
const replies = {
  'GET /session': { server_mode: false, authenticated: true },
  'GET /health': { ok: true, version: '1', data_dir: '/tmp/x', api_key_set: true, credential_source: 'profile', has_profile: true, tracks: 1, playwright_ready: true },
  'GET /settings': { model: 'm', effort: 'medium', apply_mode: 'review', dry_run: true, scoring_model: '', email_codes_enabled: false },
  'GET /tracks': [], 'GET /applications': [], 'GET /profile': {}, 'GET /filters': {},
  'GET /notifications': { configured: [], saved: [], notify_new_matches: false },
  'GET /email-access': none,
};
const calls = [];
let dom;
const wait = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
const card = () => dom.window.document.querySelector('.emailcodes');
const button = (label) => [...card().querySelectorAll('button')].find((b) => b.textContent.trim() === label);
const field = (label) => [...card().querySelectorAll('input')].find((i) => i.labels[0].textContent === label);
const toggle = () => card().querySelector('[role=switch]');
const type = (el, value) => { el.value = value; el.dispatchEvent(new dom.window.Event('input', { bubbles: true })); };
const body = (key) => JSON.parse(calls.findLast((c) => c.key === key).body);
async function mount(serverMode) {
  replies['GET /session'].server_mode = serverMode;
  dom = new JSDOM('<!doctype html><body><div id="app"></div></body>', { url: 'http://127.0.0.1:8787/#/settings', pretendToBeVisual: true });
  class Source { constructor() { setTimeout(() => this.onopen?.()); } addEventListener() {} close() {} }
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, location: dom.window.location, localStorage: dom.window.localStorage, EventSource: Source });
  dom.window.scrollTo = () => {};
  globalThis.requestAnimationFrame = dom.window.requestAnimationFrame;
  globalThis.cancelAnimationFrame = dom.window.cancelAnimationFrame;
  globalThis.fetch = async (url, init) => {
    const key = `${init.method} ${url.replace('/api', '').split('?')[0]}`;
    calls.push({ key, ...init });
    const reply = replies[key];
    return reply ? new Response(JSON.stringify(reply)) : new Response(JSON.stringify({ detail: `No stub for ${key}` }), { status: 404 });
  };
  await import(`../../jobrescue/static/app.js?email=${serverMode}`);
  await wait(150);
}
if (!skip) {
  await mount(false);
  after(() => { dom.window.close(); setTimeout(() => process.exit(process.exitCode || 0), 50); });
}

test('off and empty: says what it does, and offers no switch', { skip }, () => {
  assert.match(card().textContent, /Not set up yet/);
  assert.match(card().textContent, /never marks, moves or deletes/);
  assert.match(card().textContent, /stored on this computer/);
  assert.match(card().textContent, /2-Step Verification/);
  assert.equal(toggle(), null);
  assert.ok(button('Save mailbox').disabled && button('Test the mailbox').disabled);
  assert.equal(field('Mailbox password').type, 'password');
});

test('saves only what was typed, and the password leaves the page', { skip }, async () => {
  type(field('Mail server (IMAP)'), 'imap.example.com');
  type(field('Mailbox user name'), 'asha.rao@example.com');
  type(field('Mailbox password'), PASSWORD);
  await wait();
  replies['PUT /email-access'] = saved;
  button('Save mailbox').click();
  await wait();
  assert.deepEqual(body('PUT /email-access'), { imap_host: 'imap.example.com', imap_user: 'asha.rao@example.com', imap_password: PASSWORD });
  assert.equal(field('Mailbox password').value, '');
  assert.equal(field('Mailbox password').placeholder, 'Saved. Type to replace it');
  assert.equal(dom.window.document.documentElement.outerHTML.includes(PASSWORD), false);
  assert.ok(card().textContent.includes(EVIL)); // the server's text is shown as text
  assert.equal(card().querySelector('img'), null);
  assert.equal(toggle(), null);
});

test('a failed test keeps it off; a passed one brings the switch', { skip }, async () => {
  replies['POST /email-access/test'] = { ok: false, detail: `Refused ${EVIL}` };
  replies['GET /email-access'] = saved;
  button('Test the mailbox').click();
  await wait();
  assert.ok(card().textContent.includes(`The test failed. Refused ${EVIL}`));
  assert.equal(toggle() || card().querySelector('img'), null);
  replies['POST /email-access/test'] = { ok: true, detail: 'Logged in, and the inbox can be read.' };
  replies['GET /email-access'] = { ...saved, tested: true };
  button('Test the mailbox').click();
  await wait();
  assert.match(card().textContent, /The test passed\./);
  assert.equal(toggle().checked, false);
  replies['PUT /email-access'] = { ...saved, tested: true, enabled: true };
  toggle().click();
  await wait();
  assert.deepEqual(body('PUT /email-access'), { enabled: true });
  assert.equal(toggle().checked, true);
});

test('Remove asks once more, then clears everything', { skip }, async () => {
  button('Remove').click();
  await wait();
  replies['PUT /email-access'] = none;
  button('Remove mailbox').click();
  await wait();
  assert.deepEqual(body('PUT /email-access'), { imap_host: '', imap_port: '', imap_user: '', imap_password: '' });
  assert.match(card().textContent, /Not set up yet/);
});

test('in server mode it says where the password is kept', { skip }, async () => {
  dom.window.close();
  await mount(true);
  assert.match(card().textContent, /stored on the server/);
});
