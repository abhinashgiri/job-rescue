// Pure-module tests: no DOM, no network, no packages.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readdirSync, readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { createApi, ApiError, errorMessage } from '../../jobrescue/static/js/api.js';
import { safeUrl, screenshotUrl, hostOf } from '../../jobrescue/static/js/url.js';
import * as format from '../../jobrescue/static/js/format.js';
import * as state from '../../jobrescue/static/js/state.js';

const STATIC = fileURLToPath(new URL('../../jobrescue/static/', import.meta.url));

function stub(status = 200, body = {}) {
  const calls = [];
  const fetch = async (url, init) => {
    calls.push({ url, ...init });
    return new Response(typeof body === 'string' ? body : JSON.stringify(body), { status });
  };
  return { api: createApi(fetch), calls };
}

test('writes carry the guard header and JSON; reads do not', async () => {
  const { api, calls } = stub();
  await api.jobs({ view: 'matches', q: 'a&b', track_id: '', offset: 0 });
  await api.addJobUrl('https://example.com/j/1', 3);
  await api.deleteAnswer(4);
  await api.runSearch();
  assert.equal(calls[0].url, '/api/jobs?view=matches&q=a%26b&offset=0');
  assert.equal(calls[0].headers['X-JobRescue'], undefined);
  assert.deepEqual(JSON.parse(calls[1].body), { url: 'https://example.com/j/1', track_id: 3 });
  for (const call of calls.slice(1)) assert.equal(call.headers['X-JobRescue'], '1');
  assert.equal(calls[1].headers['Content-Type'], 'application/json');
  assert.equal(calls[3].body, '{}');
});

test('resume upload is multipart with field "file"', async () => {
  const { api, calls } = stub();
  await api.uploadResume(2, new File(['x'], 'asha.txt'));
  assert.equal(calls[0].url, '/api/tracks/2/resume');
  assert.equal(calls[0].headers['X-JobRescue'], '1');
  assert.equal(calls[0].headers['Content-Type'], undefined);
  assert.equal(calls[0].body.get('file').name, 'asha.txt');
});

test('failures become readable errors', async () => {
  await assert.rejects(stub(409, { detail: 'A search is already running.' }).api.runSearch(),
    (e) => e instanceof ApiError && e.status === 409 && e.message === 'A search is already running.');
  await assert.rejects(stub(500, '<h1>boom</h1>').api.health(), /returned an error \(500\)/);
  await assert.rejects(stub(200, '<html>').api.health(), /could not read/);
  await assert.rejects(createApi(async () => { throw new TypeError('x'); }).health(), /not responding/);
  assert.equal(errorMessage({ detail: [{ loc: ['body', 'pay_currency'], msg: 'too long' }] }, 422), 'pay currency: too long');
});

test('only plain http(s) addresses are clickable', () => {
  for (const bad of ['javascript:alert(1)', ' JavaScript:alert(1)', 'data:text/html,x', '/relative', 'https://a@evil.test/', '', null, 5]) {
    assert.equal(safeUrl(bad), '', String(bad));
  }
  assert.equal(safeUrl('https://jobs.example.com/1'), 'https://jobs.example.com/1');
  assert.equal(hostOf('http://127.0.0.1:8787/demo/'), '127.0.0.1:8787');
  assert.equal(screenshotUrl('12-ab.png'), '/files/screenshots/12-ab.png');
  for (const bad of ['../x.png', 'a/b.png', 'x..png', '//evil', '']) assert.equal(screenshotUrl(bad), '');
});

test('formatters', () => {
  assert.equal(format.formatPay({ min: 2800000, max: 3500000, currency: 'INR', period: 'year' }), 'INR 28,00,000 to 35,00,000 a year');
  assert.equal(format.formatPay({ min: 60, max: null, currency: 'USD', period: 'hour' }), 'from USD 60 an hour');
  assert.equal(format.formatPay({ min: null, max: null }), '');
  assert.equal(format.formatPay(null), '');
  assert.deepEqual(format.formatScore({ score: 82, verdict: 'strong' }), { score: '82', verdict: 'Strong fit', tone: 'strong' });
  assert.equal(format.formatScore(null).verdict, 'Not scored');
  assert.equal(format.formatScore({ score: 0, verdict: 'poor' }).score, '0');
  for (const s of format.ACTIVE) assert.equal(format.outcomeText({ status: s }), '');
  assert.equal(format.statusInfo('ready_to_submit').tone, 'you');
  assert.match(format.outcomeText({ status: 'filled_not_submitted', dry_run: true }), /dry run off in Settings/);
  assert.doesNotMatch(format.outcomeText({ status: 'filled_not_submitted', dry_run: false }), /dry run/i);
  assert.equal(format.formatAgo('2026-01-01T00:00:00+00:00', Date.parse('2026-01-03T00:00:00Z')), '2 days ago');
  assert.equal(format.formatAgo('nonsense'), '');
});

test('tracking helpers', () => {
  const list = [{ id: 3, status: 'queued' }, { id: 1, status: 'running' }, { id: 2, status: 'queued' }];
  assert.deepEqual([...format.queuePositions(list)], [[2, 1], [3, 2]]);
  assert.equal(format.formatCost(0.004), 'less than $0.01');
  assert.equal(format.formatCost(1.5), 'about $1.50');
  assert.equal(format.formatCost(null), '');
  assert.equal(format.followUpDue({ follow_up_on: '2026-12-28' }, '2026-12-28'), true);
  assert.equal(format.followUpDue({ follow_up_on: '2026-12-29' }, '2026-12-28'), false);
  assert.equal(format.followUpDue({ follow_up_on: '2026-12-01', stage: 'rejected' }, '2026-12-28'), false);
  assert.equal(format.localDay(new Date(2026, 0, 5)), '2026-01-05');
  assert.deepEqual(format.filterApplications([{ id: 1, stage: '' }, { id: 2, stage: 'offer' }], { stage: 'none' }).map((a) => a.id), [1]);
});

test('the apply mode shown is the one that will happen', () => {
  assert.equal(format.applyModeInfo({ dry_run: true, apply_mode: 'auto' }).key, 'dry');
  assert.equal(format.applyModeInfo(null).key, 'dry');
  assert.equal(format.applyModeInfo({ dry_run: false, apply_mode: 'auto' }).key, 'auto');
  assert.equal(format.applyModeInfo({ dry_run: false, apply_mode: 'review' }).key, 'review');
});

test('routes', () => {
  assert.deepEqual(state.parseRoute('#/jobs/12?view=saved'), { screen: 'jobs', arg: '12', params: { view: 'saved' } });
  assert.deepEqual(state.parseRoute(''), { screen: '', arg: '', params: {} });
});

test('live events: hints, reconnect with backoff, and a refetch after a gap', () => {
  const seen = [];
  const online = [];
  const timers = [];
  const sources = [];
  class Source {
    constructor() { this.on = {}; sources.push(this); }
    addEventListener(topic, fn) { this.on[topic] = fn; }
    close() { this.closed = true; }
  }
  const hub = state.createHub();
  hub.on(['application', 'jobs'], (topic, hint) => seen.push([topic, hint.id]));
  const stop = state.connectEvents({ hub, Source, onState: (s) => online.push(s), later: (fn, ms) => timers.push([fn, ms]), cancel() {} });
  sources[0].onopen();
  assert.deepEqual(seen, []);
  sources[0].on.application({ data: '{"id":7,"status":"running","x":1}' });
  sources[0].on.jobs({ data: 'not json' });
  assert.deepEqual(seen, [['application', 7], ['jobs', undefined]]);
  sources[0].onerror();
  assert.ok(sources[0].closed);
  timers[0][0]();
  sources[1].onerror();
  assert.deepEqual(timers.map((t) => t[1]), [1000, 2000]);
  timers[1][0]();
  seen.length = 0;
  sources[2].onopen();
  assert.deepEqual(seen.map((s) => s[0]).sort(), ['application', 'jobs']);
  assert.deepEqual(online, [true, false, false, true]);
  stop();
  assert.ok(sources[2].closed);
  assert.equal(state.concernsApplication({ id: 7 }, '7'), true);
  assert.equal(state.concernsApplication({ id: 8 }, '7'), false);
  assert.equal(state.concernsApplication({}, '7'), true);
});

test('events reload at once, then at most once per gap, and never miss the last one', async () => {
  const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  let runs = 0;
  const run = state.coalesce(() => { runs += 1; }, 5, 400);
  run(); await wait(60);
  assert.equal(runs, 1);
  for (let i = 0; i < 10; i += 1) { run(); await wait(10); }
  assert.equal(runs, 1);
  await wait(450);
  assert.equal(runs, 2);
});

test('the search line counts companies and matches while boards are read', () => {
  const s = { running: true, phase: 'fetching', companies_total: 258, companies_done: 37, matched_so_far: 12 };
  assert.equal(format.searchLine(s), 'Searching: 37 of 258 companies, 12 matches so far');
  assert.match(format.searchLine({ ...s, matched_so_far: 1 }), /, 1 match so far$/);
  assert.equal(format.searchLine({ ...s, phase: 'scoring' }), 'Scoring fit with Claude');
  assert.equal(format.searchLine({ ...s, running: false, phase: 'done' }), 'Search finished');
  assert.equal(format.searchLine(null), 'No search has run yet');
});

test('a resume draft fills gaps and never overwrites what the user typed', () => {
  const mine = { first_name: 'Asha', phone: '', skills: ['Python'], experience: [], notice_period: '60 days' };
  const { merged, filled, conflicts } = state.mergeProfileDraft(mine, {
    first_name: 'A.', last_name: 'Rao', skills: ['python', 'Go'], experience: [{ company: 'Example Ltd' }], notice_period: '',
  });
  assert.equal(merged.first_name, 'Asha');
  assert.equal(merged.last_name, 'Rao');
  assert.equal(merged.notice_period, '60 days');
  assert.deepEqual(merged.skills, ['Python', 'Go']);
  assert.deepEqual(filled.sort(), ['experience', 'last_name', 'skills']);
  assert.deepEqual(conflicts, [{ key: 'first_name', current: 'Asha', draft: 'A.' }]);
  assert.deepEqual(mine.skills, ['Python']);
});

test('setup progress', () => {
  const ready = { health: { api_key_set: false, playwright_ready: true }, profile: { first_name: 'Asha', email: 'asha.rao@example.com' },
    tracks: [{ resume_filename: 'asha.pdf' }], filters: {} };
  assert.equal(state.setupProgress(ready).complete, false);
  assert.equal(state.setupProgress({ ...ready, claudeTested: true }).complete, true);
  assert.equal(state.setupProgress({ ...ready, claudeTested: true, tracks: [{ resume_filename: '' }] }).complete, false);
  assert.equal(state.filtersTouched({ locations: ['Bengaluru'] }), true);
  assert.deepEqual(state.addChips(['a'], 'A, b,, c '), ['a', 'b', 'c']);
});

test('sources never insert HTML and never reach the network', () => {
  const files = readdirSync(STATIC, { recursive: true }).map(String).filter((f) => /\.(js|css|html)$/.test(f) && !f.startsWith('vendor'));
  assert.ok(files.length > 10);
  for (const file of files) {
    const text = readFileSync(STATIC + file, 'utf8');
    assert.doesNotMatch(text, /innerHTML|dangerouslySet|insertAdjacentHTML|document\.write|\beval\(|(^|[^.\w])alert\(/, file);
    assert.doesNotMatch(text, /(src|href|import|from|url\()\s*=?\s*["'(]?https?:\/\//, file);
  }
});
