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
  'GET /notifications': { configured: [], saved: ['telegram_bot_token'], notify_new_matches: false },
  'GET /email-access': { enabled: false, tested: false, saved: ['imap_host'], host: EVIL, port: 993, user_hint: '' },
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
const button = (label) => {
  const all = [...dom.window.document.querySelectorAll('button')];
  return all.find((b) => b.textContent.trim() === label) || all.find((b) => b.textContent.trim().startsWith(label));
};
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

test('while a search reads boards, progress shows and the list follows without a request per company', { skip }, async () => {
  const old = db['GET /search/status'];
  db['GET /search/status'] = { ...old, companies_total: 258, companies_done: 37, matched_so_far: 12, jobs_matched: 0 };
  await go('#/setup'); await go('#/jobs');
  assert.equal($('.searchinfo [role=status]').textContent, 'Searching: 37 of 258 companies, 12 matches so far');
  assert.doesNotMatch($('.counts').textContent, /matched/);
  const lists = () => calls.filter((c) => c.key === 'GET /jobs').length;
  calls.length = 0;
  globalThis.EventSource.last.on.jobs({ data: '{"changed":9,"matched_so_far":9}' });
  await wait(400);
  assert.equal(lists(), 1);
  for (let i = 0; i < 4; i += 1) { globalThis.EventSource.last.on.jobs({ data: '{"changed":1}' }); await wait(300); }
  assert.equal(lists(), 1);
  await wait(2200);
  assert.equal(lists(), 2);
  db['GET /search/status'] = old;
});

test('server errors show as a message', { skip }, async () => {
  await go('#/jobs');
  db['GET /search/status'] = { ...db['GET /search/status'], running: false, phase: 'done', finished_at: now };
  await go('#/setup'); await go('#/jobs');
  await click('Search now');
  assert.match($('.toast.error').textContent, /No stub for POST \/search\/run/);
});

// --- tracking, batch apply, costs, alerts ---------------------------------------------

const body = (key) => JSON.parse(calls.find((c) => c.key === key).body);
const labelled = (label) => [...dom.window.document.querySelectorAll('input, select, textarea')]
  .find((el) => el.getAttribute('aria-label') === label || el.labels?.[0]?.textContent.trim() === label);
const change = async (el, value) => { el.value = value; el.dispatchEvent(new dom.window.Event('change', { bubbles: true })); await wait(); };
const update = async (list) => { db['GET /applications'] = list; globalThis.EventSource.last.on.application({ data: '{}' }); await wait(400); };

test('the tracker sends only what changed, and keeps edits through a refetch', { skip }, async () => {
  const old = db['GET /applications/9'];
  const done = { ...old, status: 'submitted', pending: null, stage: 'applied', stage_updated_at: now, notes: 'Referred', next_step: '', follow_up_on: '',
    model: 'claude-opus-5-6', input_tokens: 1000, cache_read_tokens: 500, estimated_cost: 1.234 };
  db['GET /applications/9'] = done;
  await go('#/setup'); await go('#/applications/9');
  assert.match($('.usage').textContent, /1,500 tokens read, 50 written/);
  assert.match($('.usage').textContent, /About \$1\.23 \(estimate from token counts; your Claude Console has the real figure\)/);
  assert.equal(labelled('Notes').value, 'Referred');
  assert.equal(button('Save tracking').disabled, true);
  await change(labelled('Stage'), 'interview');
  type(labelled('Next step'), 'Call on Friday');
  type(labelled('Follow up on'), '2027-01-08');
  db['GET /applications/9'] = { ...done, notes: 'Changed elsewhere' };
  globalThis.EventSource.last.on.application({ data: '{"id":9}' });
  await wait(400);
  assert.equal(labelled('Next step').value, 'Call on Friday');
  assert.equal(labelled('Notes').value, 'Changed elsewhere');
  db['PUT /applications/9/tracking'] = done;
  calls.length = 0;
  await click('Save tracking');
  assert.deepEqual(body('PUT /applications/9/tracking'), { stage: 'interview', next_step: 'Call on Friday', follow_up_on: '2027-01-08' });
  assert.equal(button('Save tracking').disabled, true);
  db['GET /applications/9'] = { ...done, estimated_cost: null };
  await go('#/setup'); await go('#/applications/9');
  assert.match($('.usage').textContent, /No cost estimate for this model/);
  db['GET /applications/9'] = old;
});

test('the applications list: queue order, spend, filters, stage and CSV', { skip }, async () => {
  const old = db['GET /applications'];
  const base = { ...application, pending: null, filled: [], events: [], model: 'claude-opus-5-6', stage: '', notes: '', next_step: '', follow_up_on: '', cache_read_tokens: 0, estimated_cost: 0.5 };
  await go('#/applications');
  await update([
    { ...base, id: 14, status: 'queued', input_tokens: 0, output_tokens: 0, estimated_cost: 0, job: { ...base.job, title: 'Third' } },
    { ...base, id: 13, status: 'queued', input_tokens: 0, output_tokens: 0, estimated_cost: 0, job: { ...base.job, title: 'Second' } },
    { ...base, id: 12, status: 'submitted', stage: 'applied', follow_up_on: '2020-01-01', next_step: EVIL, job: { ...base.job, title: 'Sent one' } },
    { ...base, id: 11, status: 'failed', model: 'mystery', estimated_cost: null, job: { ...base.job, title: 'Odd one' } },
    { ...base, id: 10, status: 'failed', started_at: '2020-01-01T00:00:00Z', estimated_cost: 99, job: { ...base.job, title: 'Old one' } },
  ]);
  const rows = () => [...dom.window.document.querySelectorAll('tbody tr')].map((r) => r.textContent);
  assert.match(rows()[0], /Third.*Number 2 in the queue/s);
  assert.match(rows()[1], /Second.*Next in the queue/s);
  assert.match(rows()[2], /Follow-up due/);
  assert.match(rows()[3], /no estimate/);
  assert.match($('.spend').textContent, /Last 30 days: about \$0\.50 for 1 application .*estimate from token counts.*1 more used a model without a known price/s);
  assert.equal($('a[download]').getAttribute('href'), '/api/applications/export.csv');
  noInjection();
  await click('Show it');
  assert.equal(rows().length, 1);
  await change(labelled('Show'), '');
  type(labelled('Search applications'), 'odd');
  await wait();
  assert.equal(rows().length, 1);
  type(labelled('Search applications'), '');
  await wait();
  db['PUT /applications/12/tracking'] = {};
  calls.length = 0;
  await change(labelled('Stage of Sent one'), 'offer');
  assert.deepEqual(body('PUT /applications/12/tracking'), { stage: 'offer' });
  await update(old);
});

test('batch apply: choose, confirm with the mode, then a summary', { skip }, async () => {
  const old = db['GET /jobs'];
  const at = (id, patch) => ({ ...job, id, title: `Job ${id}`, ...patch });
  db['GET /jobs'] = { items: [at(21), at(22, { title: EVIL }), at(23, { application_id: 9, application_status: 'running' })], total: 3 };
  await go('#/setup'); await go('#/jobs?view=matches');
  assert.equal(button('Apply to selected (0)').disabled, true);
  assert.equal(labelled('Select Job 23 at Example').disabled, true);
  labelled('Select Job 21 at Example').click();
  await wait();
  assert.ok(button('Apply to selected (1)'));
  await click('Select all on this page');
  calls.length = 0;
  await click('Apply to selected (2)');
  assert.match($('.batch').textContent, /Apply to 2 jobs\?.*Dry run: only the final submit is held back.*one at a time/s);
  assert.equal(calls.some((c) => c.method === 'POST'), false);
  db['POST /jobs/apply-batch'] = { queued: [30], skipped: [{ job_id: 22, reason: `No resume ${EVIL}` }] };
  await click('Start 2 dry runs');
  assert.deepEqual(body('POST /jobs/apply-batch'), { job_ids: [21, 22], mode: 'review' });
  assert.match($('.batchresult').textContent, /1 application added to the queue, 1 skipped/);
  assert.ok($('.batchresult li').textContent.includes(`${EVIL}, Example: No resume ${EVIL}`));
  assert.ok(button('Apply to selected (0)'));
  noInjection();
  db['GET /jobs'] = old;
});

test('a duplicate is announced first and needs "Apply again anyway"', { skip }, async () => {
  const old = db['GET /jobs/5'];
  db['GET /jobs/5'] = { ...old, duplicate_warning: 'You already applied for this job on 2026-12-01.' };
  await go('#/setup'); await go('#/jobs/5?view=all');
  await click('Apply');
  assert.match($('.duplicate').textContent, /You already applied for this job on 2026-12-01/);
  assert.equal(button('Start dry run'), undefined);
  calls.length = 0;
  await click('Apply again anyway');
  assert.deepEqual(body('POST /jobs/5/apply'), { track_id: 1, mode: 'review', again: true });
  db['GET /jobs/5'] = old;
});

test('an application made by hand can be recorded', { skip }, async () => {
  await go('#/setup'); await go('#/jobs/5?view=all');
  await click('I applied myself');
  type(labelled('Date you applied'), '2026-12-01');
  type(labelled('Notes'), 'By email');
  await wait();
  db['POST /applications/manual'] = application;
  calls.length = 0;
  await click('Record it');
  assert.deepEqual(body('POST /applications/manual'), { job_id: 5, applied_on: '2026-12-01', notes: 'By email' });
  assert.equal(dom.window.location.hash, '#/applications/9');
});

test('settings: scoring model, token budget, and alerts that are write-only', { skip }, async () => {
  await go('#/settings');
  assert.match(text(), /claude-haiku-5-5 costs much less.*It is your choice/);
  type(labelled('Model for fit scores and reading resumes'), ' claude-haiku-5-5 ');
  type(labelled('Daily token budget for applications'), '2000000');
  await wait();
  db['PUT /settings'] = settings;
  calls.length = 0;
  await click('Save settings');
  const sent = body('PUT /settings');
  assert.equal(sent.scoring_model, 'claude-haiku-5-5');
  assert.equal(sent.daily_token_budget, 2000000);
  assert.equal('notify_new_matches' in sent, false);

  assert.equal(button('Send a test').disabled, true);
  assert.equal(labelled('Telegram bot token').placeholder, 'Saved. Type to replace it');
  assert.equal(labelled('ntfy topic').type, 'password');
  type(labelled('ntfy topic'), 'asha-example-topic');
  await wait();
  db['PUT /notifications'] = { configured: ['ntfy'], saved: ['ntfy_topic'], notify_new_matches: false };
  await click('Save alerts');
  assert.deepEqual(body('PUT /notifications'), { ntfy_topic: 'asha-example-topic' });
  assert.equal(labelled('ntfy topic').value, '');
  assert.equal(dom.window.document.documentElement.outerHTML.includes('asha-example-topic'), false);
  assert.match($('.channels').textContent, /Set up: ntfy\./);
  db['POST /notifications/test'] = { ok: true };
  await click('Send a test');
  assert.ok(calls.some((c) => c.key === 'POST /notifications/test'));
  calls.length = 0;
  labelled('Tell me about new matches').click();
  await wait();
  assert.deepEqual(body('PUT /settings'), { notify_new_matches: true });
  calls.length = 0;
  await click('Remove');
  assert.deepEqual(body('PUT /notifications'), { ntfy_topic: '' });
});

// --- filters and companies --------------------------------------------------------------

test('title filters: patterns are checked here, then saved one per line', { skip }, async () => {
  const old = db['GET /filters'];
  db['GET /filters'] = { ...old, allow_unlevelled: true, allow_staff: false, allow_junior: false, allow_managers: false, allow_other_disciplines: false, require_role_word: false, title_include_patterns: [], title_exclude_patterns: [] };
  await go('#/setup'); await go('#/filters');
  assert.match($('#filter-summary').textContent, /^Now: Keeps jobs in Bengaluru, or remote\. Leaves out: junior and intern, staff/);
  assert.ok(text().includes('Example: \\bSDE[ -]?(2|II)\\b'));
  labelled('Allow staff, principal and architect titles').click();
  type(labelled('Skip titles that match'), '(java');
  await wait();
  assert.match(text(), /“\(java” is not a valid pattern/);
  assert.equal(labelled('Skip titles that match').getAttribute('aria-invalid'), 'true');
  calls.length = 0;
  await click('Save filters');
  assert.equal(calls.length, 0);
  assert.match($('.toast.error').textContent, /not a valid pattern/);
  $('.toast.error button').click();
  type(labelled('Skip titles that match'), 'java{1,2}\n\n .net ');
  await wait();
  assert.match($('#filter-summary').textContent, /^With these changes: .*Skips titles with java\{1,2\} or \.net/);
  assert.doesNotMatch($('#filter-summary').textContent, /staff and above/);
  db['PUT /filters'] = db['GET /filters'];
  await click('Save filters');
  const sent = body('PUT /filters');
  assert.deepEqual([sent.title_exclude_patterns, sent.title_include_patterns, sent.allow_staff, sent.allow_unlevelled], [['java{1,2}', '.net'], [], true, true]);
  db['GET /filters'] = old;
});

test('companies: groups, filters, states, links to check by hand, and bulk switches', { skip }, async () => {
  const old = db['GET /companies'];
  const make = (id, patch) => ({ id, name: `Company ${id}`, ats: 'lever', token: `t${id}`, careers_url: '', config: { group: 'Big' }, enabled: true, source: 'seed', last_ok_at: now, last_error: '', last_job_count: 7, ...patch });
  db['GET /companies'] = [
    ...Array.from({ length: 40 }, (_, i) => make(100 + i, {})),
    make(1, { name: 'Wanda', ats: 'workday', config: { group: 'Small' }, last_error: `down ${EVIL}` }),
    make(2, { name: 'Lost', ats: 'auto', config: { group: 'Small' }, last_ok_at: '' }),
    make(3, { name: 'Gone', ats: 'auto', config: { group: 'Small' }, last_ok_at: '', enabled: false, last_error: 'no public board found (tried Greenhouse)' }),
    make(4, { name: 'Guess', ats: 'ashby', config: { group: 'Small', discovered: { confirmed: false } } }),
    make(5, { name: 'Handy', ats: 'manual', careers_url: 'https://handy.example/careers', config: { group: 'Small', note: `note ${EVIL}` } }),
    make(6, { name: 'Trap', ats: 'manual', careers_url: 'javascript:alert(1)' }),
    make(7, { name: 'Practice', ats: 'demo', source: 'demo', config: {} }),
  ];
  await go('#/setup'); await go('#/filters');
  const rows = () => [...dom.window.document.querySelectorAll('.companies tbody tr:not(.grouphead)')];
  const row = (name) => rows().find((r) => r.querySelector('th').textContent.includes(name))?.textContent;
  assert.match(text(), /comes from your own job watcher/);
  assert.doesNotMatch(text(), /has not been checked/);
  assert.equal(rows().length, 0, 'a long list starts closed');
  assert.deepEqual([...dom.window.document.querySelectorAll('.grouphead .linkish')].map((b) => b.textContent.trim().replace(/^\S+\s+/, '')), ['Big (40)', 'Small (4)', 'Practice board (1)']);
  const small = [...dom.window.document.querySelectorAll('.grouphead .linkish')][1];
  assert.equal(small.getAttribute('aria-expanded'), 'false');
  small.click();
  await wait();
  assert.equal(rows().length, 4);
  assert.match(row('Wanda'), /Workday.*7Down <img/);
  assert.match(row('Lost'), /Board not found yet \(still looking\)/);
  assert.match(row('Gone'), /No public board found/);
  assert.match(row('Guess'), /check once that it is this company’s/);

  const hand = $('.byhand');
  assert.match(hand.textContent, /Check by hand \(2\)/);
  assert.equal(hand.querySelector('input'), null);
  const links = [...hand.querySelectorAll('a')];
  assert.deepEqual(links.map((a) => [a.textContent, a.href, a.target, a.rel]), [['Handy', 'https://handy.example/careers', '_blank', 'noopener noreferrer']]);
  assert.ok(hand.textContent.includes(`note ${EVIL}`) && hand.textContent.includes('Trap'));
  noInjection();

  await change(labelled('System'), 'workday');
  assert.equal(rows().length, 1);
  assert.equal($('.byhand'), null);
  await change(labelled('System'), '');
  await change(labelled('Status'), 'hand');
  assert.equal(rows().length, 0);
  assert.ok($('.byhand'));
  await change(labelled('Status'), 'notfound');
  assert.deepEqual(rows().map((r) => r.querySelector('th').textContent.trim()), ['Lost', 'Gone']);
  await change(labelled('Status'), '');
  type(labelled('Find a company'), 'company 10');
  await wait();
  assert.equal(rows().length, 10);

  db['POST /companies/enable'] = { changed: 10 };
  calls.length = 0;
  [...dom.window.document.querySelectorAll('.grouphead .btn')].find((b) => b.getAttribute('aria-label') === 'Switch off 10 in Big').click();
  await wait();
  assert.deepEqual(body('POST /companies/enable'), { ids: Array.from({ length: 10 }, (_, i) => 100 + i), enabled: false });

  db['POST /companies'] = make(50, { name: 'Newco', ats: 'oracle' });
  calls.length = 0;
  type(labelled('Address of its job board'), 'https://newco.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1');
  await wait();
  await click('Add company');
  assert.equal(body('POST /companies').url, 'https://newco.fa.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1');
  assert.match($('.added').textContent, /Newco is on your list\. System recognised: Oracle Recruiting/);
  db['GET /companies'] = old;
});

// --- server mode: the same page, mounted again behind the login -------------------------

const PASSWORD = 'correct-horse-battery-staple-test';
const session = { server_mode: true, authenticated: false };
let expired = false; // every data call answers 401
let loginReply = null;
let streams = 0;
const live = { id: 9, status: 'running', pending: null };
const setApplication = (patch) => { Object.assign(live, patch); db['GET /applications/9'] = { ...application, ...live }; db['GET /applications'] = [db['GET /applications/9']]; };
const refetch = async () => { globalThis.EventSource.last.on.application({ data: '{"id":9}' }); await wait(400); };
const submitPassword = async () => {
  type($('.login input'), PASSWORD);
  $('.login form').dispatchEvent(new dom.window.Event('submit', { bubbles: true, cancelable: true }));
  await wait(150);
};
const onlyLogin = () => {
  assert.ok($('.login input[type=password]'));
  assert.equal($('.top') || $('.side') || $('iframe'), null);
  assert.equal(text().includes(EVIL), false);
};

async function mountServer() {
  const { render } = await import('../../jobrescue/static/vendor/preact-htm.js');
  const local = globalThis.fetch;
  render(null, $('#app'));
  const Local = globalThis.EventSource;
  globalThis.EventSource = class extends Local { constructor(url) { super(url); streams += 1; Local.last = this; } static get last() { return Local.last; } close() { this.closed = true; } };
  globalThis.fetch = async (url, init) => {
    const path = url.replace('/api', '');
    const answer = (status, body = {}, headers = {}) => { calls.push({ key: `${init.method} ${path}`, url, ...init }); return new Response(JSON.stringify(body), { status, headers }); };
    if (path === '/session') return answer(200, session);
    if (path === '/login') { const [status, headers] = loginReply; session.authenticated = status === 200; return answer(status, {}, headers); }
    if (path === '/logout') { session.authenticated = false; return answer(200); }
    if (expired || !session.authenticated) { session.authenticated = false; return answer(401, { detail: 'Not logged in.' }); }
    return local(url, init);
  };
  calls.length = 0;
  dom.window.location.hash = '#/applications/9';
  await import('../../jobrescue/static/app.js?server');
  await wait(150);
}

test('server mode, not logged in: only the login screen, no data calls, no live stream', { skip }, async () => {
  db['GET /health'] = { ...db['GET /health'], server_mode: true, browser_view: true };
  setApplication({});
  assert.equal($('.hosted') || $('.logout'), null, 'local mode shows no server controls');
  await mountServer();
  onlyLogin();
  const input = $('.login input');
  assert.equal(input.getAttribute('autocomplete'), 'current-password');
  assert.equal(input.labels[0].textContent, 'Password');
  assert.equal(dom.window.document.activeElement, input);
  assert.deepEqual(calls.map((c) => c.key), ['GET /session']);
  assert.equal(streams, 0);
});

test('a wrong password says so and clears the field; a lockout disables the button until it ends', { skip }, async () => {
  loginReply = [401];
  await submitPassword();
  assert.equal($('.login [role=alert]').textContent, 'Wrong password.');
  assert.equal($('.login input').value, '');
  loginReply = [429, { 'Retry-After': '1' }];
  await submitPassword();
  assert.match(text(), /Too many attempts\. Try again in 1 second\./);
  assert.equal(button('Log in').disabled, true);
  calls.length = 0;
  await submitPassword(); // Enter in the field must not get past the lock
  assert.equal(calls.length, 0);
  await wait(1500);
  assert.equal(button('Log in').disabled, false);
  assert.doesNotMatch(text(), /Too many attempts/);
  assert.equal(streams, 0);
});

test('a login the browser did not keep is explained', { skip }, async () => {
  loginReply = [200];
  const real = globalThis.fetch;
  globalThis.fetch = async (url, init) => { const r = await real(url, init); if (url === '/api/login') session.authenticated = false; return r; };
  await submitPassword();
  globalThis.fetch = real;
  onlyLogin();
  assert.match($('.login [role=alert]').textContent, /did not keep the login/);
});

test('logging in opens the app with the Hosted marker and Log out, and keeps no password', { skip }, async () => {
  loginReply = [200];
  await submitPassword();
  assert.equal($('.login'), null);
  assert.equal($('.hosted').textContent, 'Hosted');
  assert.match($('.hosted').title, /runs on a server/);
  assert.equal($('.dryrun').textContent, 'DRY RUN');
  assert.ok(button('Log out'));
  assert.equal(streams, 1);
  assert.equal(dom.window.document.documentElement.outerHTML.includes(PASSWORD), false);
  assert.equal(JSON.stringify(dom.window.localStorage).includes(PASSWORD), false);
});

test('the browser view stays the same frame while an active application changes', { skip }, async () => {
  const frame = $('iframe');
  assert.equal(frame.getAttribute('src'), '/browser/');
  assert.equal(frame.title, 'The browser Claude is using');
  assert.equal($('.viewhead a').getAttribute('href'), '/browser/');
  let removed = 0;
  const watch = new dom.window.MutationObserver((list) => list.forEach((m) => m.removedNodes.forEach((n) => { if (n === frame || n.contains(frame)) removed += 1; })));
  watch.observe($('#app'), { childList: true, subtree: true });
  setApplication({ status: 'needs_action', pending: { ...application.pending, kind: 'action', prompt: 'Solve the CAPTCHA' } });
  await refetch();
  assert.equal($('#turn').textContent, 'Do this in the browser view below, then press Continue');
  assert.equal($('.turn').nextElementSibling, $('.browserview'));
  assert.ok(button('Continue'));
  assert.doesNotMatch(text(), /browser window|Chromium window/);
  for (const status of ['running', 'submitting', 'queued']) { setApplication({ status, pending: null, filled: [] }); await refetch(); assert.equal($('iframe'), frame, status); }
  assert.match($('.browserview').textContent, /has not started/);
  // the record cannot be read for a moment
  delete db['GET /applications/9'];
  await refetch();
  assert.equal($('iframe'), frame, 'a failed refetch keeps the view');
  setApplication({ status: 'ready_to_submit', pending: application.pending });
  await refetch();
  assert.equal($('iframe'), frame);
  assert.equal(removed, 0);
  watch.disconnect();
  setApplication({ status: 'submitted', pending: null });
  await refetch();
  assert.equal($('iframe'), null);
});

test('with the browser view off, the app says what cannot be done', { skip }, async () => {
  db['GET /health'] = { ...db['GET /health'], browser_view: false, playwright_ready: false };
  setApplication({ status: 'needs_action', pending: { ...application.pending, kind: 'action', prompt: 'Solve the CAPTCHA' } });
  await go('#/setup');
  await click('Check again');
  await go('#/applications/9');
  assert.equal($('iframe'), null);
  assert.match($('.viewoff').textContent, /browser view is off on this server, so steps that need you in the browser cannot be done here/);
  assert.doesNotMatch(text(), /browser view below/);
});

test('server mode setup and links', { skip }, async () => {
  await go('#/setup');
  assert.doesNotMatch(text(), /playwright install|ant auth login|this computer|terminal/);
  assert.match(text(), /here or under Settings, and it is stored on the server/);
  assert.match(text(), /On a server, job sites block automated browsers more often than from a home connection/);
  const old = db['GET /jobs/5'];
  const posting = async (url) => { db['GET /jobs/5'] = { ...old, ats: 'demo', url }; await go('#/setup'); await go('#/jobs/5?view=all'); return $('.facts a')?.getAttribute('href'); };
  assert.equal(await posting('http://127.0.0.1:8787/demo/jobs/backend'), '/demo/jobs/backend');
  assert.match($('.facts').textContent, /View on the practice board \(not a real employer\)/);
  assert.equal(await posting('http://127.0.0.1@evil.example/demo/x'), undefined);
  assert.equal(await posting('http://127.0.0.1:5900/'), undefined);
  noInjection();
  await click('Apply');
  assert.doesNotMatch(text(), /playwright install|browser window/);
  db['GET /jobs/5'] = old;
});

test('a later 401 returns to login, drops what was loaded, and logging in works again', { skip }, async () => {
  await go('#/profile');
  type([...dom.window.document.querySelectorAll('input')].find((i) => i.value === 'Asha'), 'Unsaved');
  await wait();
  expired = true;
  await go('#/answers');
  onlyLogin();
  assert.match(text(), /Please log in again\./);
  assert.ok(globalThis.EventSource.last.closed);
  calls.length = 0;
  await wait(300);
  assert.equal(calls.length, 0);
  expired = false;
  await submitPassword();
  assert.equal($('.login'), null);
  await go('#/profile');
  assert.equal([...dom.window.document.querySelectorAll('input')].some((i) => i.value === 'Unsaved'), false);
});

test('a dropped live stream finds out that the session ended', { skip }, async () => {
  session.authenticated = false;
  globalThis.EventSource.last.onerror();
  await wait();
  onlyLogin();
  assert.match(text(), /Please log in again\./);
  await submitPassword();
});

test('Log out warns about unsaved edits, then shows the login screen', { skip }, async () => {
  await go('#/profile');
  type([...dom.window.document.querySelectorAll('input')].find((i) => i.value === 'Asha'), 'Unsaved');
  await wait();
  calls.length = 0;
  await click('Log out');
  assert.equal(calls.some((c) => c.key === 'POST /logout'), false);
  await click('Log out and lose unsaved changes');
  assert.equal(calls.find((c) => c.key === 'POST /logout').headers['X-JobRescue'], '1');
  onlyLogin();
  assert.doesNotMatch(text(), /Please log in again/);
  assert.ok(globalThis.EventSource.last.closed);
});
