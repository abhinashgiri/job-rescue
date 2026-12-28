// The browser view's script: where the VNC password comes from and where it goes. The DOM,
// noVNC, fetch and WebSocket are stand-ins, so this needs no jsdom and no server.
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const file = new URL('../../jobrescue/static/browser-view/viewer.js', import.meta.url);
const settle = () => new Promise((resolve) => setImmediate(resolve));
let runs = 0;

/** Runs a fresh copy of viewer.js. `answer(path)` is what the server says. */
async function start(t, answer) {
  const elements = {};
  const element = () => Object.assign(new EventTarget(), {
    dataset: {}, textContent: '', replaceChildren() {}, setAttribute() {}, focus() {},
  });
  const seen = { views: [], sockets: [], requests: [], timers: [], element: (id) => (elements[id] ??= element()) };
  class RFB extends EventTarget {
    constructor(_target, socket, options) { super(); seen.views.push(this); this.socket = socket; this.options = options; this.sent = []; }
    sendCredentials(value) { this.sent.push(value); }
    disconnect() {}
  }
  const fakes = {
    RFB,
    document: { getElementById: seen.element, body: { dataset: { view: 'on' } } },
    location: { protocol: 'https:', host: 'jobs.example.test' },
    WebSocket: class extends EventTarget { constructor(url) { super(); this.url = url; seen.sockets.push(this); } },
    fetch: async (path, options) => { seen.requests.push({ path, options }); return answer(path); },
    setTimeout: (run) => seen.timers.push(run),
    clearTimeout: () => {},
  };
  const source = (await readFile(file, 'utf8')).replace(/^import RFB .*$/m, '');
  assert.ok(!source.includes('import '));
  const key = `viewerTest${runs += 1}`;
  globalThis[key] = fakes;
  t.after(() => { delete globalThis[key]; });
  await import(`data:text/javascript,${encodeURIComponent(`const { ${Object.keys(fakes)} } = globalThis.${key};\n${source}`)}`);
  await settle();
  return seen;
}

const json = (body, status = 200) => new Response(JSON.stringify(body), { status });

test('the password is fetched before every connect and handed to noVNC', async (t) => {
  let password = 'Abcd1234';
  const seen = await start(t, () => json({ password }));
  assert.deepEqual(seen.requests, [{ path: '/browser/credentials', options: { credentials: 'same-origin', cache: 'no-store' } }]);
  assert.deepEqual(seen.views[0].options, { shared: true, credentials: { password: 'Abcd1234' } });
  assert.equal(seen.sockets[0].url, 'wss://jobs.example.test/browser/ws');
  password = 'Wxyz5678'; // the server restarted
  seen.element('reconnect').dispatchEvent(new Event('click'));
  await settle();
  assert.equal(seen.views[1].options.credentials.password, 'Wxyz5678');
  seen.views[1].dispatchEvent(new Event('credentialsrequired'));
  await settle();
  assert.deepEqual(seen.views[1].sent, [{ password: 'Wxyz5678' }]);
  seen.views[0].dispatchEvent(new Event('credentialsrequired')); // an older connection
  await settle();
  assert.deepEqual(seen.views[0].sent, []);
});

test('an empty password means connecting without one', async (t) => {
  const seen = await start(t, () => json({ password: '' }));
  assert.deepEqual(seen.views[0].options, { shared: true, credentials: undefined });
});

test('two connects at once open one view', async (t) => {
  const seen = await start(t, () => json({ password: 'Abcd1234' }));
  for (let i = 0; i < 2; i += 1) seen.element('reconnect').dispatchEvent(new Event('click'));
  await settle();
  assert.equal(seen.views.length, 2); // the first one, and one for both clicks
});

test('without a session it says so; without a network it tries again', async (t) => {
  const out = await start(t, (path) => (path === '/api/session' ? json({ authenticated: false }) : json({}, 401)));
  assert.equal(out.sockets.length, 0);
  assert.match(out.element('status').textContent, /You are logged out/);
  assert.equal(out.timers.length, 0);
  const down = await start(t, () => { throw new TypeError('network'); });
  assert.equal(down.sockets.length, 0);
  assert.match(down.element('status').textContent, /reconnecting/);
  assert.equal(down.timers.length, 1);
});
