// Mounts every screen in jsdom against a stubbed fetch. jsdom is not a dependency of this
// repo: install it elsewhere and point JSDOM_DIR at that folder, or these tests are skipped.
//   JSDOM_DIR=/tmp/fe-scratch node --test tests/frontend/
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
import { join } from 'node:path';

let JSDOM = null;
try { ({ JSDOM } = createRequire(join(process.env.JSDOM_DIR || process.cwd(), 'x.js'))('jsdom')); } catch { /* skipped */ }
const skip = JSDOM ? false : 'jsdom not found (set JSDOM_DIR)';

const EVIL = '<img src=x onerror=alert(1)>';
const now = new Date().toISOString();
const track = { id: 1, name: 'Backend', title_keywords: ['backend'], exclude_keywords: [], notes: '', resume_filename: 'asha.pdf', resume_path: '/x', resume_text: `Asha Rao ${EVIL}` };
const settings = { model: 'claude-opus-5-6', effort: 'medium', apply_mode: 'review', dry_run: true, score_with_claude: true, max_scores_per_search: 40, max_agent_steps: 80, search_interval_minutes: 0, include_demo_board: true, api_key_set: true, credential_source: 'profile' };
const job = { id: 5, ats: 'greenhouse', company: 'Example', company_token: 'ex', external_id: '1', title: EVIL, location: 'Bengaluru', remote: null, url: 'javascript:alert(1)', description_text: `Hi ${EVIL}`, department: '', posted_at: now, pay: { min: 100, max: 200, currency: 'USD', period: 'year' }, first_seen_at: now, closed_at: '', track_id: 1, track_name: 'Backend', passed_filters: false, filter_reasons: [EVIL], filter_notes: ['pay not listed'], fit: { score: 82, verdict: 'strong', summary: EVIL, strengths: [EVIL], gaps: [], pay_mentioned: '' }, user_state: 'new', application_id: null, application_status: '' };
const application = { id: 9, job_id: 5, track_id: 1, status: 'ready_to_submit', mode: 'review', dry_run: false, started_at: now, updated_at: now, finished_at: '', summary: '', error: '', steps: 3, input_tokens: 1000, output_tokens: 50,
  pending: { kind: 'submit', prompt: `Check ${EVIL}`, options: [], field_label: '', sensitive: false, screenshot: 'a.png' },
  filled: [{ label: EVIL, value: 'Asha', source: 'profile' }, { label: 'Why us', value: EVIL, source: 'generated' }],
  job: { id: 5, title: EVIL, company: 'Example', location: '', url: 'https://example.com/1' },
  events: [{ id: 1, application_id: 9, ts: now, kind: 'tool', message: EVIL, data: {}, screenshot: '../bad' }, { id: 2, application_id: 9, ts: now, kind: 'screenshot', message: '', data: {}, screenshot: 'b.png' }] };
const db = {
  'GET /health': { ok: true, version: '0.1.0', data_dir: '/tmp/x', api_key_set: true, credential_source: 'profile', has_profile: true, tracks: 1, playwright_ready: false },
  'GET /settings': settings,
  'GET /profile': { first_name: 'Asha', last_name: '', email: 'asha.rao@example.com', education: [{ school: EVIL, start_year: 2019 }], experience: [{ company: 'Example' }], skills: ['Python', EVIL], extra_facts: ['One, two'] },
  'POST /profile/from-resume': { first_name: 'Asha', last_name: 'Rao', email: 'other@example.com', skills: ['Go'] },
  'GET /tracks': [track, { ...track, id: 2, name: EVIL, resume_filename: '', resume_path: '', resume_text: '' }],
  'GET /filters': { companies_include: [], companies_exclude: [], locations: ['Bengaluru'], allow_remote: true, min_base_pay: 0, pay_currency: 'INR', include_unknown_pay: true, title_exclude: [], max_years_required: null, posted_within_days: 0, min_fit_score: 0 },
  'GET /companies': [{ id: 1, name: EVIL, ats: 'lever', token: 'x', careers_url: 'javascript:alert(1)', enabled: true, source: 'seed', last_ok_at: '', last_error: EVIL, last_job_count: 0 }],
  'GET /search/status': { running: true, started_at: now, finished_at: '', phase: 'fetching', companies_total: 4, companies_done: 1, jobs_seen: 10, jobs_new: 2, jobs_matched: 1, jobs_scored: 0, errors: [EVIL] },
  'GET /jobs': { items: [job], total: 1 },
  'GET /jobs/5': job,
  'POST /jobs/5/apply': application,
  'GET /applications': [application],
  'GET /applications/9': application,
  'GET /answers': [{ id: 1, question: EVIL, answer: 'Yes', scope: 'global', created_at: now }],
  'GET /accounts': [{ id: 3, host: 'jobs.example.com', email: 'asha.rao@example.com', created_at: now }],
  'POST /accounts/3/reveal': { password: 'example-only-password' },
  'GET /demo/submissions': [{ id: 1, job_slug: 'backend', fields: { name: EVIL, nested: { a: [1] } }, files: ['asha.pdf'], created_at: now }],
};

const calls = [];
let dom;
const wait = (ms = 60) => new Promise((resolve) => setTimeout(resolve, ms));
const text = () => dom.window.document.body.textContent;
const $ = (selector) => dom.window.document.querySelector(selector);
const button = (label) => [...dom.window.document.querySelectorAll('button')].find((b) => b.textContent.trim().startsWith(label));
async function go(hash) { dom.window.location.hash = hash; await wait(); }
async function click(label) { const b = button(label); assert.ok(b, `button ${label}`); b.click(); await wait(); }
function type(el, value) { el.value = value; el.dispatchEvent(new dom.window.Event('input', { bubbles: true })); }
function noInjection() {
  for (const img of dom.window.document.querySelectorAll('img')) assert.match(img.getAttribute('src'), /^\/(icon\.svg|files\/screenshots\/[\w.-]+)$/);
  assert.equal($('[onerror]'), null);
  for (const a of dom.window.document.querySelectorAll('a[href]')) {
    assert.match(a.getAttribute('href'), /^(#|\/|https?:)/);
    if (a.target === '_blank') assert.equal(a.rel, 'noopener noreferrer');
  }
  assert.equal($('.problem h1'), null, text());
}

if (JSDOM) {
  dom = new JSDOM('<!doctype html><body><div id="app"></div></body>', { url: 'http://127.0.0.1:8787/', pretendToBeVisual: true });
  class Source { constructor() { Source.last = this; this.on = {}; setTimeout(() => this.onopen?.()); } addEventListener(t, f) { this.on[t] = f; } close() {} }
  Object.assign(globalThis, { window: dom.window, document: dom.window.document, location: dom.window.location, localStorage: dom.window.localStorage, EventSource: Source });
  dom.window.scrollTo = () => {};
  globalThis.requestAnimationFrame = dom.window.requestAnimationFrame;
  globalThis.cancelAnimationFrame = dom.window.cancelAnimationFrame;
  globalThis.fetch = async (url, init) => {
    const key = `${init.method} ${url.replace('/api', '').split('?')[0]}`;
    calls.push({ key, url, ...init });
    return key in db ? new Response(JSON.stringify(db[key])) : new Response(JSON.stringify({ detail: `No stub for ${key}` }), { status: 404 });
  };
  await import('../../jobrescue/static/app.js');
  await wait(150);
  after(() => { dom.window.close(); setTimeout(() => process.exit(process.exitCode || 0), 50); });
}

test('opens on setup until setup is complete', { skip }, () => {
  assert.equal(dom.window.location.hash, '#/setup');
  assert.match(text(), /python -m playwright install chromium/);
  assert.match(text(), /does not search or automate LinkedIn, Naukri or Indeed/);
  assert.equal($('.dryrun').textContent, 'DRY RUN');
});

for (const [hash, expected] of [['#/setup', 'Connect Claude'], ['#/jobs?view=matches', EVIL], ['#/jobs/5?view=all', 'Why it was filtered out'],
  ['#/applications', EVIL], ['#/applications/9', 'Read this before it goes out'], ['#/applications/practice', '{"a":[1]}'], ['#/profile', 'Voluntary self-identification'],
  ['#/tracks', 'No resume yet'], ['#/filters', 'switches itself off'], ['#/answers', EVIL], ['#/accounts', 'jobs.example.com'], ['#/settings', 'Dry run']]) {
  test(`mounts ${hash} and keeps untrusted text as text`, { skip }, async () => {
    await go(hash);
    assert.ok(text().includes(expected), `${hash}: ${text().slice(0, 400)}`);
    assert.equal($('.loading'), null);
    assert.equal($('.toast.error'), null);
    noInjection();
  });
}

test('labels: every form control has a name', { skip }, async () => {
  for (const hash of ['#/profile', '#/filters', '#/settings', '#/jobs/5', '#/setup']) {
    await go(hash);
    for (const el of dom.window.document.querySelectorAll('input:not([hidden]), select, textarea')) {
      assert.ok(el.getAttribute('aria-label') || el.labels?.length, `${hash} ${el.outerHTML}`);
    }
    const ids = [...dom.window.document.querySelectorAll('[id]')].map((e) => e.id);
    assert.equal(new Set(ids).size, ids.length, `${hash} duplicate ids`);
  }
});

test('apply asks first, says the mode, then opens the application', { skip }, async () => {
  await go('#/jobs/5?view=all');
  calls.length = 0;
  await click('Apply');
  assert.equal(calls.some((c) => c.key === 'POST /jobs/5/apply'), false);
  assert.match(text(), /Dry run: only the final submit is held back\. Earlier steps.*still reach the site.*asks you before creating a real one/);
  await click('Start dry run');
  const sent = calls.find((c) => c.key === 'POST /jobs/5/apply');
  assert.deepEqual(JSON.parse(sent.body), { track_id: 1, mode: 'review' });
  assert.equal(dom.window.location.hash, '#/applications/9');
});

test('changing the role on a job saves it, unlocks scoring, and a failure puts it back', { skip }, async () => {
  const old = db['GET /jobs/5'];
  const select = () => $('.resumepick select');
  const pick = async (value) => { select().value = value; select().dispatchEvent(new dom.window.Event('change', { bubbles: true })); await wait(); };
  db['GET /jobs/5'] = { ...old, track_id: null, track_name: '', fit: null };
  await go('#/setup'); await go('#/jobs/5?view=all');
  assert.match($('.resumepick label').textContent, /sets which resume is used/);
  assert.equal(select().value, '');
  assert.equal(button('Score fit').disabled, true);
  await pick('1'); // no stub: the server refuses
  assert.match($('.toast.error').textContent, /No stub for PUT \/jobs\/5\/track/);
  assert.equal(select().value, '');
  $('.toast.error button').click();
  db['PUT /jobs/5/track'] = { ...db['GET /jobs/5'], track_id: 1, filter_notes: ['role chosen by you', 'pay not listed'] };
  calls.length = 0;
  await pick('1');
  assert.deepEqual(JSON.parse(calls.find((c) => c.key === 'PUT /jobs/5/track').body), { track_id: 1 });
  assert.equal(select().value, '1');
  assert.equal(button('Score fit').disabled, false);
  assert.match($('.resumepick').textContent, /You chose this role/);
  assert.doesNotMatch($('.detail').textContent, /role chosen by you/);
  calls.length = 0;
  await pick('');
  assert.deepEqual(JSON.parse(calls.find((c) => c.key === 'PUT /jobs/5/track').body), { track_id: null });
  db['GET /jobs/5'] = old;
});

test('the credential in use is named, and only a saved key can be removed', { skip }, async () => {
  for (const [source, words] of [['saved', 'A key is saved in the app'], ['environment', 'Using ANTHROPIC_API_KEY from your environment'],
    ['profile', 'Using your `ant auth login` sign-in'], ['', 'No Claude key or sign-in was found yet']]) {
    db['GET /health'] = { ...db['GET /health'], credential_source: source };
    await go('#/setup'); await click('Check again');
    for (const hash of ['#/setup', '#/settings']) {
      await go(hash);
      assert.ok($('.keystate').textContent.includes(words), `${source}: ${$('.keystate').textContent}`);
      assert.equal([...dom.window.document.querySelectorAll('.keypanel button')].some((b) => b.textContent === 'Remove'), source === 'saved');
    }
  }
  assert.match($('.dryrun').title, /only the final submit is held back/);
});

test('sensitive question, typed answer survives a live refetch, then is sent', { skip }, async () => {
  const old = db['GET /applications/9'];
  db['GET /applications/9'] = { ...old, status: 'needs_answer', pending: { kind: 'answer', prompt: 'I agree to the privacy policy', options: ['Yes', 'No'], field_label: 'Consent', sensitive: true, screenshot: '' } };
  db['POST /applications/9/answer'] = db['GET /applications/9'];
  await go('#/setup'); await go('#/applications/9');
  assert.equal($('.turn.sensitive blockquote').textContent, 'I agree to the privacy policy');
  assert.equal(button('Send answer').disabled, true);
  type($('.turn textarea'), 'Only for this job');
  globalThis.EventSource.last.on.application({ data: '{"id":9}' });
  await wait(400);
  assert.equal($('.turn textarea').value, 'Only for this job');
  await click('Send answer');
  const sent = calls.find((c) => c.key === 'POST /applications/9/answer');
  assert.deepEqual(JSON.parse(sent.body), { answer: 'Only for this job', remember: false });
  db['GET /applications/9'] = old;
});

test('browser step and finished application', { skip }, async () => {
  const old = db['GET /applications/9'];
  db['GET /applications/9'] = { ...old, status: 'needs_action', pending: { ...old.pending, kind: 'action', prompt: 'Solve the CAPTCHA' } };
  await go('#/setup'); await go('#/applications/9');
  assert.ok(button('I’ve done it, continue'));
  db['GET /applications/9'] = { ...old, status: 'filled_not_submitted', dry_run: true, pending: null };
  await go('#/setup'); await go('#/applications/9');
  assert.match(text(), /final submit was not pressed because dry run was on/);
  assert.equal(button('Cancel'), undefined);
  db['GET /applications/9'] = old;
});

test('fill from resume is a reviewed draft, kept across screens, saved only on Save', { skip }, async () => {
  await go('#/profile');
  calls.length = 0;
  await click('Fill from resume: Backend');
  assert.match(text(), /The resume says something different/);
  assert.match(text(), /Yours: asha\.rao@example\.com/);
  await go('#/jobs'); await go('#/profile');
  assert.ok([...dom.window.document.querySelectorAll('input')].some((i) => i.value === 'Rao'));
  assert.equal(calls.some((c) => c.method === 'PUT'), false);
  db['PUT /profile'] = db['GET /profile'];
  await click('Save profile');
  const body = JSON.parse(calls.find((c) => c.key === 'PUT /profile').body);
  assert.equal(body.last_name, 'Rao');
  assert.equal(body.email, 'asha.rao@example.com');
});

test('password shows only after Reveal and hides on blur', { skip }, async () => {
  await go('#/accounts');
  await click('Reveal password');
  assert.equal($('.reveal input').value, 'example-only-password');
  $('.side a').focus();
  await wait();
  assert.equal($('.reveal'), null);
});

test('the API key leaves the page once it is saved', { skip }, async () => {
  await go('#/setup');
  db['PUT /settings/api-key'] = { api_key_set: true };
  type($('.keypanel input'), 'sk-ant-example');
  await wait();
  await click('Save key');
  assert.equal($('.keypanel input').value, '');
  assert.equal(dom.window.document.documentElement.outerHTML.includes('sk-ant-example'), false);
  assert.equal(JSON.stringify(dom.window.localStorage).includes('sk-ant'), false);
});

test('server errors show as a message', { skip }, async () => {
  await go('#/jobs');
  db['GET /search/status'] = { ...db['GET /search/status'], running: false, phase: 'done', finished_at: now };
  await go('#/setup'); await go('#/jobs');
  await click('Search now');
  assert.match($('.toast.error').textContent, /No stub for POST \/search\/run/);
});
