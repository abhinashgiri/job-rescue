// The "Needs you" and Autopilot screens, against a stubbed fetch.
//   JSDOM_DIR=/tmp/fe-scratch node --test tests/frontend/autopilot.test.mjs
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';
import * as format from '../../jobrescue/static/js/format.js';

let JSDOM = null;
try { ({ JSDOM } = createRequire(join(process.env.JSDOM_DIR || process.cwd(), 'x.js'))('jsdom')); } catch { /* skipped */ }
const skip = JSDOM ? false : 'jsdom not found (set JSDOM_DIR)';

const EVIL = '<img src=x onerror=alert(1)>';
const now = new Date().toISOString();
const base = { model: 'claude-opus-5-6', effort: 'medium', apply_mode: 'review', dry_run: true, score_with_claude: true, max_scores_per_search: 40, max_agent_steps: 80,
  search_interval_minutes: 0, include_demo_board: true, scoring_model: '', daily_token_budget: 0, autopilot_enabled: false, autopilot_min_fit: 75, autopilot_max_per_day: 5,
  max_parked: 6, park_timeout_hours: 48, notify_needs_you: false, consent_reuse: 'site' };
let settings = { ...base };
const waiting = (id, title, status, pending, more = {}) => ({ id, job_id: id, status, mode: 'review', dry_run: false, origin: 'autopilot', started_at: now, updated_at: now, summary: '', error: '',
  filled: [], steps: 1, events: [], job: { id, title, company: 'Example', location: '', url: 'https://example.com/1' },
  pending: { options: [], field_label: '', sensitive: false, screenshot: '', remember_scope: 'global', ...pending }, ...more });
const question = waiting(1, `Backend ${EVIL}`, 'needs_answer', { kind: 'answer', prompt: 'Have you worked here before?', options: ['Yes', 'No'], remember_scope: 'company:example' });
const consent = waiting(2, 'Platform', 'needs_answer', { kind: 'answer', prompt: 'I agree to the terms', sensitive: true, remember_scope: 'jobs.example.com' });
const step = waiting(3, 'SRE', 'needs_action', { kind: 'action', prompt: 'Tick the box' });
const review = waiting(4, 'DevOps', 'ready_to_submit', { kind: 'submit', prompt: 'All filled in.' }, { filled: [{ label: 'Why us', value: EVIL, source: 'generated' }] });
let list = [];
const pilot = { enabled: false, state: 'off', reason: '', next_search_at: '', interval_minutes: 0, started_today: 0, max_per_day: 5, parked: 0, queued: 0, last_result: '' };
let status = pilot;
const facts = [{ key: 'notice_period', label: 'Notice period', hint: 'For example: 60 days.', options: [], answered: false, skipped: false },
  { key: 'self_identification', label: 'Gender and so on', hint: '', options: ['Prefer not to say'], answered: false, skipped: false },
  { key: 'relocation', label: 'Relocation', hint: '', options: [], answered: true, skipped: false },
  { key: 'current_pay', label: 'Current pay', hint: '', options: [], answered: false, skipped: true }];
const health = { ok: true, api_key_set: true, credential_source: 'profile', has_profile: true, tracks: 1, playwright_ready: true };
const replies = {
  'GET /session': () => ({ server_mode: serverMode, authenticated: true }),
  'GET /health': () => ({ ...health, server_mode: serverMode, browser_view: serverMode }),
  'GET /settings': () => settings,
  'PUT /settings': (body) => { settings = { ...settings, ...body }; return settings; },
  'GET /tracks': () => [], 'GET /applications': () => list, 'GET /inbox': () => list,
  'GET /notifications': () => ({ configured: [], saved: [], notify_new_matches: false }),
  'GET /autopilot': () => ({ ...status, enabled: settings.autopilot_enabled }),
  'POST /autopilot/run-now': () => status,
  'GET /preflight': () => facts,
};
const calls = [];
let serverMode = false;
let dom;
const wait = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
const $ = (selector) => dom.window.document.querySelector(selector);
const text = () => $('main').textContent;
const button = (label) => [...dom.window.document.querySelectorAll('button')].find((b) => b.textContent.trim() === label || b.getAttribute('aria-label') === label);
async function click(label) { const b = button(label); assert.ok(b, `button ${label}: ${text()}`); b.click(); await wait(); }
function type(el, value) { el.value = value; el.dispatchEvent(new dom.window.Event('input', { bubbles: true })); }
const sent = (key) => calls.filter((c) => c.key === key).map((c) => JSON.parse(c.body));
const labelled = (label) => [...dom.window.document.querySelectorAll('input, textarea')].find((el) => el.labels?.[0]?.textContent.trim() === label);
const go = (hash) => mount(serverMode, hash); // a fresh page, so that it reads `settings` and `list` again
const gone = (id) => () => { list = list.filter((a) => a.id !== id); return {}; };

let mounts = 0;
async function mount(server, hash = '#/inbox') {
  serverMode = server;
  if (dom) {
    const { render } = await import('../../jobrescue/static/vendor/preact-htm.js');
    render(null, $('#app')); // stops its timers
    dom.window.close();
  }
  calls.length = 0;
  dom = new JSDOM('<!doctype html><body><div id="app"></div></body>', { url: `http://127.0.0.1:8787/${hash}`, pretendToBeVisual: true });
  const Source = class { constructor() { Source.last = this; this.on = {}; setTimeout(() => this.onopen?.()); } addEventListener(t, f) { this.on[t] = f; } close() {} };
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, location: dom.window.location, localStorage: dom.window.localStorage, EventSource: Source });
  dom.window.scrollTo = () => {};
  globalThis.requestAnimationFrame = dom.window.requestAnimationFrame;
  globalThis.cancelAnimationFrame = dom.window.cancelAnimationFrame;
  globalThis.fetch = async (url, init) => {
    const key = `${init.method} ${url.replace('/api', '').split('?')[0]}`;
    calls.push({ key, ...init });
    const reply = replies[key];
    return reply ? new Response(JSON.stringify(reply(init.body && JSON.parse(init.body)))) : new Response(JSON.stringify({ detail: `No stub for ${key}` }), { status: 404 });
  };
  await import(`../../jobrescue/static/app.js?pilot=${++mounts}`);
  await wait(150);
}
if (!skip) {
  await mount(false);
  after(() => { dom.window.close(); setTimeout(() => process.exit(process.exitCode || 0), 50); });
}

test('the description says exactly what will happen', () => {
  assert.equal(format.autopilotText({ ...base, dry_run: false }),
    'Every 3 hours: search, score, and start up to 5 applications a day for roles scoring 75 or more. Each stops for your OK before the final submit.');
  assert.match(format.autopilotText({ ...base, dry_run: false, apply_mode: 'auto', search_interval_minutes: 60, autopilot_max_per_day: 1 }),
    /^Every hour: .* up to 1 application a day .*submitted without showing it to you first\./);
  assert.match(format.autopilotText({ ...base, apply_mode: 'auto', search_interval_minutes: 90 }), /^Every 90 minutes: .*never presses the final submit/);
});

test('an empty inbox says so', { skip }, () => {
  assert.match(text(), /Nothing needs you/);
  assert.equal($('.badge'), null);
});

test('answering one shows the next, each in place', { skip }, async () => {
  list = [question, consent, step, review];
  await go('#/inbox');
  assert.match(text(), /4 applications wait for you/);
  assert.equal($('.badge').textContent, '4 waiting for you');
  assert.equal($('.badge').closest('a').getAttribute('href'), '#/inbox');
  assert.equal($('[onerror]'), null);
  assert.equal(calls.some((c) => c.key.endsWith('/focus')), false, 'a question needs no browser');

  // An ordinary question: remembered unless unticked, and it says for whom.
  assert.match($('.turn').textContent, /Have you worked here before\?/);
  assert.equal(labelled('Remember this answer').checked, true);
  assert.match($('.turn').textContent, /Used only for applications to this employer/);
  replies['POST /applications/1/answer'] = gone(1);
  await click('No');
  await click('Send answer');
  assert.deepEqual(sent('POST /applications/1/answer'), [{ answer: 'No', remember: true }]);

  // A consent: not remembered unless ticked.
  assert.equal($('.turn.sensitive blockquote').textContent, 'I agree to the terms');
  assert.equal(labelled('Remember this answer').checked, false);
  assert.match($('.turn').textContent, /on this site/);
  replies['POST /applications/2/answer'] = gone(2);
  replies['POST /applications/3/focus'] = () => step;
  type(labelled('Your answer'), 'Yes, I agree');
  await wait();
  await click('Send answer');
  assert.deepEqual(sent('POST /applications/2/answer'), [{ answer: 'Yes, I agree', remember: false }]);

  // A step in the browser: its tab is brought up once.
  assert.equal(sent('POST /applications/3/focus').length, 1);
  assert.match($('.turn').textContent, /Use the Chromium window Job Rescue opened/);
  replies['POST /applications/3/resume'] = gone(3);
  await click('I’ve done it, continue');

  // A review: what was filled in, then Submit or not.
  assert.equal($('.filled .pre').textContent, EVIL);
  assert.ok(button('Don’t submit'));
  replies['POST /applications/4/submit'] = gone(4);
  await click('Submit application');
  assert.equal(sent('POST /applications/4/submit').length, 1);
  assert.match(text(), /Nothing needs you/);
});

test('any waiting one can be picked, and a new arrival does not take its place', { skip }, async () => {
  list = [question, consent];
  await go('#/inbox');
  await click(`Platform at ExampleNeeds your answer`);
  assert.equal($('.turn blockquote').textContent, 'I agree to the terms');
  type(labelled('Your answer'), 'half typed');
  list = [step, question, consent];
  globalThis.EventSource.last.on.application({ data: '{"id":3}' });
  await wait(400);
  assert.equal(dom.window.document.querySelectorAll('.waitlist button').length, 3);
  assert.equal(labelled('Your answer').value, 'half typed');
  list = [{ ...question, pending: { ...question.pending, remember_scope: '' } }];
  await go('#/inbox');
  assert.equal(labelled('Remember this answer'), undefined, 'the app’s own questions cannot be remembered');
  list = [];
});

test('autopilot: turned on in review mode without further ado', { skip }, async () => {
  settings = { ...base, dry_run: false };
  status = { ...pilot, state: 'idle', next_search_at: now, interval_minutes: 180, parked: 2, started_today: 1 };
  await go('#/autopilot');
  assert.match(text(), /Every 3 hours: search, score, and start up to 5/);
  await click('Turn autopilot on');
  assert.deepEqual(sent('PUT /settings'), [{ autopilot_enabled: true }]);
  assert.ok(button('Turn autopilot off'));
  assert.match($('.pilotstate').textContent, /waiting for the next search/);
  assert.ok([...dom.window.document.querySelectorAll('.pilot a')].some((a) => a.getAttribute('href') === '#/inbox'));
  await click('Search and start now');
  assert.equal(sent('POST /autopilot/run-now').length, 1);
});

test('autopilot: sending without a review needs a second, explicit yes', { skip }, async () => {
  settings = { ...base, dry_run: false, apply_mode: 'auto' };
  await go('#/autopilot');
  await click('Turn autopilot on');
  assert.equal(calls.some((c) => c.key === 'PUT /settings'), false);
  assert.match($('.note.bad').textContent, /submit applications that you have not seen.*up to 5 real applications a day.*without a review.*can’t be taken back/s);
  await click('Keep it off');
  assert.equal(settings.autopilot_enabled, false);
  await click('Turn autopilot on');
  await click('Turn on, submit without review');
  assert.equal(settings.autopilot_enabled, true);
});

test('autopilot: why it is blocked, limits, alerts', { skip }, async () => {
  settings = { ...base, autopilot_enabled: true };
  status = { ...pilot, state: 'blocked', reason: 'Scoring is switched off.' };
  await go('#/autopilot');
  assert.match($('.pilotstate').textContent, /Blocked/);
  assert.equal($('.pilotreason').textContent, 'Scoring is switched off.');
  type(labelled('Lowest fit score'), '85');
  await wait();
  await click('Save limits');
  assert.deepEqual(sent('PUT /settings'), [{ autopilot_min_fit: 85, autopilot_max_per_day: 5, max_parked: 6, park_timeout_hours: 48 }]);
  assert.match(text(), /scoring 85 or more/);
  assert.match(text(), /Push alerts are not set up yet/);
  labelled('Send me a push when applications wait for me').click();
  await wait();
  assert.equal(settings.notify_needs_you, true);
});

test('before you start: counted, answered once, or left to ask each time', { skip }, async () => {
  await go('#/autopilot');
  assert.equal($('.precount').textContent, '2 of 4 still unanswered.');
  replies['POST /preflight/notice_period'] = () => { facts[0].answered = true; return [...facts]; };
  replies['POST /preflight/self_identification'] = () => { facts[1].answered = true; return [...facts]; };
  type(labelled('Notice period'), ' 60 days ');
  await wait();
  await click('Save: Notice period');
  assert.deepEqual(sent('POST /preflight/notice_period'), [{ value: '60 days' }]);
  await click('Always answer Prefer not to say: Gender and so on');
  assert.deepEqual(sent('POST /preflight/self_identification'), [{ value: 'Prefer not to say' }]);
  assert.equal($('.precount').textContent, 'Nothing is missing.');
  facts[0].answered = false;
  await go('#/autopilot');
  await click('Ask me each time: Notice period');
  assert.deepEqual(sent('POST /preflight/notice_period'), [{ value: null }]);
});

test('settings: autopilot’s own values stay out of the form, and switching to Auto under it warns first', { skip }, async () => {
  settings = { ...base, autopilot_enabled: true, dry_run: false };
  await go('#/settings');
  labelled('Auto').click();
  await wait();
  assert.match(text(), /Autopilot is on, so it does that by itself too/);
  await click('Save settings');
  assert.equal(calls.some((c) => c.key === 'PUT /settings'), false);
  assert.match(dom.window.document.body.textContent, /submits up to 5 applications a day that you have not seen/);
  labelled('On any site that uses exactly the same words').click();
  await wait();
  await click('Save settings');
  const [body] = sent('PUT /settings');
  assert.equal(body.apply_mode, 'auto');
  assert.equal(body.consent_reuse, 'same_wording');
  for (const key of ['autopilot_enabled', 'autopilot_min_fit', 'max_parked', 'notify_needs_you']) assert.equal(key in body, false, key);
});

test('on a server the browser view is right there for a step in the browser', { skip }, async () => {
  list = [step];
  settings = { ...base };
  await mount(true);
  assert.equal($('iframe').getAttribute('src'), '/browser/');
  assert.match($('.turn').textContent, /Do this in the browser view below/);
  assert.ok(button('Continue'));
});
