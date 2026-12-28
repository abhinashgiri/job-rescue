// Server mode, pure logic: the session gate, 401 and 429 handling, link rewriting, wording.
import test from 'node:test';
import assert from 'node:assert/strict';
import { createApi } from '../../jobrescue/static/js/api.js';
import { SESSION_START, checkSession, loginFailure, nextSession, retryAfterSeconds, waitText } from '../../jobrescue/static/js/session.js';
import { linkSite, linkUrl } from '../../jobrescue/static/js/url.js';
import { browserWords, credentialText } from '../../jobrescue/static/js/format.js';

const PASSWORD = 'correct-horse-battery-staple-test';
const reply = (status, body = {}, headers = {}) => async () => new Response(JSON.stringify(body), { status, headers });
const run = (...events) => events.reduce(nextSession, SESSION_START);
const checked = (server_mode, authenticated) => ({ type: 'checked', server_mode, authenticated });

test('the gate opens in local mode and asks for a login in server mode', () => {
  assert.equal(SESSION_START.phase, 'checking');
  assert.deepEqual(run(checked(false, false)), { phase: 'open', serverMode: false, notice: '', epoch: 1 });
  assert.equal(run(checked(true, true)).phase, 'open');
  const login = run(checked(true, false));
  assert.deepEqual([login.phase, login.serverMode, login.notice], ['login', true, '']);
  assert.equal(nextSession(login, { type: 'loggedIn' }).phase, 'open');
  const down = run({ type: 'unreachable', message: 'Not responding' });
  assert.deepEqual([down.phase, down.notice], ['error', 'Not responding']);
  assert.equal(nextSession(down, { type: 'loggedIn' }).phase, 'error');
});

test('an ended session returns to login, and a late 401 cannot end the next one', () => {
  const open = run(checked(true, true));
  const ended = nextSession(open, { type: 'expired', epoch: open.epoch });
  assert.deepEqual([ended.phase, ended.notice], ['login', 'Please log in again.']);
  assert.equal(nextSession(ended, { type: 'expired', epoch: open.epoch }), ended);
  const again = nextSession(ended, { type: 'loggedIn' });
  assert.equal(nextSession(ended, { type: 'loggedOut', epoch: open.epoch }).notice, '');
  assert.equal(nextSession(again, { type: 'loggedOut', epoch: open.epoch }), again);
  assert.equal(again.notice, '');
  assert.equal(nextSession(again, { type: 'expired', epoch: open.epoch }), again);
  assert.equal(nextSession(again, { type: 'loggedOut', epoch: again.epoch }).notice, '');
  const local = run(checked(false, false));
  assert.equal(nextSession(local, { type: 'expired', epoch: local.epoch }), local);
});

test('checkSession: a missing endpoint is local mode, any other failure is not', async () => {
  assert.deepEqual(await checkSession(createApi(reply(404))), checked(false, false));
  assert.deepEqual(await checkSession(createApi(reply(200, { server_mode: true, authenticated: false }))), checked(true, false));
  assert.equal((await checkSession(createApi(reply(500)))).type, 'unreachable');
  assert.equal((await checkSession(createApi(async () => { throw new TypeError('x'); }))).type, 'unreachable');
});

test('only a 401 from a data call ends the session', async () => {
  let ended = 0;
  const api = (status) => createApi(reply(status), { serverMode: true, onUnauthorized: () => { ended += 1; } });
  await assert.rejects(api(401).login(PASSWORD));
  await assert.rejects(api(401).session());
  await assert.rejects(api(403).jobs());
  assert.equal(ended, 0);
  await assert.rejects(api(401).jobs(), (e) => e.status === 401);
  await assert.rejects(api(401).saveSettings({}));
  assert.equal(ended, 2);
});

test('login sends the guard header and only the password', async () => {
  const calls = [];
  await createApi(async (url, init) => { calls.push({ url, ...init }); return new Response('{}'); }).login(PASSWORD);
  assert.equal(calls[0].url, '/api/login');
  assert.equal(calls[0].method, 'POST');
  assert.equal(calls[0].headers['X-JobRescue'], '1');
  assert.deepEqual(JSON.parse(calls[0].body), { password: PASSWORD });
});

test('Retry-After: seconds, dates and nonsense', async () => {
  const now = Date.parse('2026-01-01T00:00:00Z');
  for (const [value, expected] of [['45', 45], [' 7 ', 7], ['0', 1], ['999999999', 3600], ['Thu, 01 Jan 2026 00:02:00 GMT', 120],
    ['Wed, 31 Dec 2025 00:00:00 GMT', 1], [null, 30], ['', 30], ['soon', 30], ['-5', 30], ['1e3', 30], ['Thu, nonsense', 30]]) {
    assert.equal(retryAfterSeconds(value, now), expected, String(value));
  }
  assert.equal(waitText(1), 'Too many attempts. Try again in 1 second.');
  assert.equal(waitText(59), 'Too many attempts. Try again in 59 seconds.');
  assert.equal(waitText(60), 'Too many attempts. Try again in 1 minute.');
  assert.equal(waitText(61), 'Too many attempts. Try again in 2 minutes.');
  const locked = await createApi(reply(429, {}, { 'Retry-After': '90' })).login(PASSWORD).catch((e) => e);
  assert.deepEqual(loginFailure(locked), { message: 'Too many attempts. Try again in 2 minutes.', wait: 90 });
  const wrong = await createApi(reply(401, { detail: 'nope' })).login(PASSWORD).catch((e) => e);
  assert.deepEqual(loginFailure(wrong), { message: 'Wrong password.', wait: 0 });
});

test('practice-board links are rewritten in server mode only', () => {
  const inside = 'http://127.0.0.1:8787/demo/jobs/backend?a=1#apply';
  assert.equal(linkUrl(inside), inside);
  assert.equal(linkUrl(inside, true), '/demo/jobs/backend?a=1#apply');
  assert.equal(linkUrl('https://localhost/demo', true), '/demo');
  assert.equal(linkSite('/demo/jobs/backend'), 'the practice board');
  assert.equal(linkUrl('https://jobs.example.com/demo/1', true), 'https://jobs.example.com/demo/1');
});

test('hostile or unreachable addresses are never clickable in server mode', () => {
  for (const bad of ['http://127.0.0.1@evil.example/demo/x', 'http://127.0.0.1:80@evil.example/demo/x', 'http://user@127.0.0.1/demo/x',
    'javascript:alert(1)//127.0.0.1/demo/', 'data:text/html,/demo/', '/demo/x', '//evil.example/demo/x',
    'http://127.0.0.1:8787/', 'http://127.0.0.1:8787/api/health', 'http://127.0.0.1/demonstration', 'http://127.0.0.1/demo/../api/health',
    'http://127.0.0.1/demo/%2e%2e/files/x', 'http://127.0.0.1//evil.example/demo', 'http://localhost:5900/', 'http://localhost./x', 'http://a.localhost/x',
    'http://127.0.0.2/demo/x', 'http://2130706433/x', 'http://0.0.0.0/demo/', 'http://[::1]/demo/', 'http://[::ffff:127.0.0.1]/x', null, 5]) {
    assert.equal(linkUrl(bad, true), '', String(bad));
  }
  // Look-alike hosts are ordinary outside sites, never rewritten to a path here.
  assert.equal(linkUrl('http://127.0.0.1.evil.example/demo/x', true), 'http://127.0.0.1.evil.example/demo/x');
  assert.equal(linkUrl('http://localhost.evil.example/demo/x', true), 'http://localhost.evil.example/demo/x');
});

test('wording follows the mode', () => {
  const local = browserWords();
  const server = browserWords({ serverMode: true, browserView: true });
  const off = browserWords({ serverMode: true, browserView: false });
  assert.equal(local.action, 'Do this in the browser window');
  assert.equal(local.proceed, 'I’ve done it, continue');
  assert.equal(server.action, 'Do this in the browser view below, then press Continue');
  assert.equal(server.proceed, 'Continue');
  assert.doesNotMatch(JSON.stringify([server, off]), /window|this computer/);
  assert.doesNotMatch(JSON.stringify(off), /browser view below/);
  assert.match(credentialText('profile'), /ant auth login/);
  for (const source of ['saved', 'environment', 'profile', '']) assert.doesNotMatch(credentialText(source, true), /ant auth|your environment/);
});
