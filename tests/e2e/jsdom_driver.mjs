// A very small "browser" for the end-to-end tests: jsdom plus the parts of a browser that
// jsdom leaves out (navigation, form submission, cookies across pages, tabs, a layout stub).
// It reads one JSON command per line on stdin and writes one JSON reply per line on stdout.
//
//   node jsdom_driver.mjs <path to the jsdom package> <path to snapshot.js>
//
// It only ever talks to http://127.0.0.1. Nothing here belongs to the app itself.

import { createRequire } from 'node:module';
import { readFileSync } from 'node:fs';
import { basename } from 'node:path';
import { createInterface } from 'node:readline';

const [jsdomPath, snapshotPath] = process.argv.slice(2);
const { JSDOM, CookieJar, VirtualConsole } = createRequire(import.meta.url)(jsdomPath);
const SNAPSHOT = readFileSync(snapshotPath, 'utf8');

const jar = new CookieJar();
const tabs = [{ url: 'about:blank', dom: null, history: [] }];
let dialogs = [];
let pageErrors = [];
let styles = null; // computed styles, remembered only while one snapshot reads a page that stands still
let pending = null; // a navigation asked for by the page, carried out after the event

class Refused extends Error {}
const tab = () => tabs[tabs.length - 1];

// --- network -------------------------------------------------------------------

function checked(url) {
  const u = new URL(url);
  if (u.protocol !== 'http:' || u.hostname !== '127.0.0.1') throw new Refused(`This test browser only opens 127.0.0.1, not ${u.origin}`);
  return u;
}

async function request(url, options = {}) {
  let target = checked(url);
  let { method = 'GET', body } = options;
  for (let hop = 0; hop < 20; hop += 1) {
    const headers = { accept: 'text/html,*/*' };
    const cookie = await jar.getCookieString(target.href);
    if (cookie) headers.cookie = cookie;
    const response = await fetch(target.href, { method, body, headers, redirect: 'manual' });
    for (const line of response.headers.getSetCookie()) await jar.setCookie(line, target.href, { ignoreError: true });
    const next = response.headers.get('location');
    if (response.status < 300 || response.status >= 400 || !next) {
      return { url: target.href, status: response.status, html: await response.text() };
    }
    await response.arrayBuffer();
    if (response.status === 303 || (method === 'POST' && response.status < 303)) { method = 'GET'; body = undefined; }
    target = checked(new URL(next, target.href));
  }
  throw new Refused('Too many redirects');
}

async function open(where, url, options, { record = true } = {}) {
  const page = await request(url, options);
  if (where.dom) where.dom.window.close();
  where.dom = render(page.html, page.url, where);
  where.url = page.url;
  if (record) where.history.push(page.url);
  return { url: page.url, status: page.status };
}

// --- a page --------------------------------------------------------------------

const displayed = (window, el) => {
  for (let n = el; n; n = n.parentElement) if (window.getComputedStyle(n).display === 'none') return false;
  return true;
};

const BLOCK = /^(ADDRESS|ARTICLE|ASIDE|BR|DD|DIV|DL|DT|FIELDSET|FOOTER|FORM|H[1-6]|HEADER|LEGEND|LI|MAIN|NAV|OL|P|SECTION|TR|UL)$/;

function innerText(window, node) {
  if (node.nodeType === 3) return node.nodeValue.replace(/\s+/g, ' ');
  if (node.nodeType !== 1 || /^(SCRIPT|STYLE|NOSCRIPT|TEMPLATE|TEXTAREA)$/.test(node.tagName)) return '';
  if (window.getComputedStyle(node).display === 'none') return '';
  const inside = Array.from(node.childNodes, (n) => innerText(window, n)).join('');
  return BLOCK.test(node.tagName) ? `\n${inside}\n` : inside;
}

function render(html, url, where) {
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', (e) => {
    // jsdom reports navigation as "not implemented"; this driver does that part itself.
    if (e.type !== 'not-implemented' && !/not implemented/i.test(e.message)) pageErrors.push(String(e.message));
  });
  const dom = new JSDOM(html, {
    url, cookieJar: jar, virtualConsole, runScripts: 'dangerously', pretendToBeVisual: true,
    beforeParse(window) {
      const { Element, HTMLElement, HTMLFormElement } = window;
      // No layout in jsdom: whatever is not display:none gets a box.
      Element.prototype.getBoundingClientRect = function () {
        return displayed(window, this)
          ? { x: 10, y: 10, left: 10, top: 10, right: 110, bottom: 30, width: 100, height: 20 }
          : { x: 0, y: 0, left: 0, top: 0, right: 0, bottom: 0, width: 0, height: 0 };
      };
      Element.prototype.scrollIntoView = () => {};
      // jsdom works a style out from scratch on every call, which makes a listing take seconds.
      const compute = window.getComputedStyle.bind(window);
      window.getComputedStyle = (el, pseudo) => {
        if (!styles || pseudo) return compute(el, pseudo);
        if (!styles.has(el)) {
          const { display, visibility } = compute(el);
          styles.set(el, { display, visibility });
        }
        return styles.get(el);
      };
      Object.defineProperty(HTMLElement.prototype, 'innerText', { configurable: true, get() { return innerText(window, this); } });
      window.scrollTo = window.scrollBy = () => {};
      window.alert = (m) => { dialogs.push(`alert: ${m}`); };
      window.confirm = (m) => { dialogs.push(`confirm: ${m}`); return false; }; // dismissed, as the app does
      window.prompt = (m) => { dialogs.push(`prompt: ${m}`); return null; };
      HTMLFormElement.prototype.submit = function () { pending = { form: this, submitter: null, where }; };
    },
  });
  const { window } = dom;
  // Last in line, so the page's own handlers have had their chance to cancel.
  window.addEventListener('submit', (e) => {
    if (!e.defaultPrevented) pending = { form: e.target, submitter: e.submitter || null, where };
  });
  window.addEventListener('click', (e) => {
    const link = e.target.closest && e.target.closest('a[href]');
    if (!link || e.defaultPrevented) return;
    const to = new URL(link.href, window.location.href);
    if (!/^https?:$/.test(to.protocol)) return;
    if (to.hash && to.href.split('#')[0] === window.location.href.split('#')[0]) return; // jsdom does fragments
    pending = { url: to.href, blank: link.target === '_blank', where };
  });
  return dom;
}

// --- form submission, the way a browser does it ----------------------------------

function controls(form, submitter) {
  const out = [];
  for (const el of form.elements) {
    const type = (el.type || '').toLowerCase();
    if (!el.name || el.matches(':disabled') || el.tagName === 'FIELDSET' || el.tagName === 'OUTPUT') continue;
    if (el.tagName === 'BUTTON' || ['submit', 'button', 'reset', 'image'].includes(type)) {
      if (el === submitter) out.push([el.name, el.value]);
    } else if (type === 'checkbox' || type === 'radio') {
      if (el.checked) out.push([el.name, el.value]);
    } else if (el.tagName === 'SELECT') {
      for (const o of el.selectedOptions) if (!o.disabled) out.push([el.name, o.value]);
    } else if (type === 'file') {
      const files = el.jrFiles || [];
      if (files.length) for (const f of files) out.push([el.name, f]);
      else out.push([el.name, { name: '', type: 'application/octet-stream', bytes: Buffer.alloc(0) }]);
    } else {
      out.push([el.name, el.value.replace(/\r\n|\r|\n/g, '\r\n')]);
    }
  }
  return out;
}

function multipart(entries) {
  const boundary = `----jobrescuetest${Math.random().toString(16).slice(2)}`;
  const quote = (s) => String(s).replace(/\r?\n/g, '%0D%0A').replace(/"/g, '%22');
  const chunks = [];
  for (const [name, value] of entries) {
    if (typeof value === 'string') {
      chunks.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${quote(name)}"\r\n\r\n${value}\r\n`));
    } else {
      chunks.push(Buffer.from(`--${boundary}\r\nContent-Disposition: form-data; name="${quote(name)}"; filename="${quote(value.name)}"\r\n`
        + `Content-Type: ${value.type}\r\n\r\n`), value.bytes, Buffer.from('\r\n'));
    }
  }
  chunks.push(Buffer.from(`--${boundary}--\r\n`));
  // A Blob carries its own type (in lower case, hence the boundary), so fetch sends the matching Content-Type.
  return new Blob([Buffer.concat(chunks)], { type: `multipart/form-data; boundary=${boundary}` });
}

async function sendForm({ form, submitter, where }) {
  const from = (name, fallback) => (submitter && submitter.getAttribute(`form${name}`)) || form.getAttribute(name) || fallback;
  const method = from('method', 'get').toUpperCase();
  const action = new URL(from('action', where.url), where.url);
  const entries = controls(form, submitter);
  if (method === 'GET') {
    action.search = new URLSearchParams(entries.map(([k, v]) => [k, typeof v === 'string' ? v : v.name])).toString();
    return open(where, action.href);
  }
  const body = from('enctype', '').toLowerCase() === 'multipart/form-data'
    ? multipart(entries)
    : new URLSearchParams(entries.map(([k, v]) => [k, typeof v === 'string' ? v : v.name]));
  return open(where, action.href, { method: 'POST', body });
}

/** Let the page's own timers run, then follow whatever navigation it asked for. */
async function settle() {
  await new Promise((resolve) => setTimeout(resolve, 0));
  const next = pending;
  pending = null;
  if (!next) return;
  if (next.form) await sendForm(next);
  else if (next.blank) {
    const fresh = { url: 'about:blank', dom: null, history: [] };
    await open(fresh, next.url);
    tabs.push(fresh);
  } else await open(next.where, next.url);
}

// --- acting on elements ------------------------------------------------------------

const win = () => {
  if (!tab().dom) throw new Refused('No page is open.');
  return tab().dom.window;
};

function find(command) {
  const { document } = win();
  const el = command.ref ? document.querySelector(`[data-jr-ref="${command.ref}"]`) : document.querySelector(command.selector);
  if (!el) throw new Refused(`Element ${command.ref || command.selector} is no longer on the page. Take a snapshot and use a current ref.`);
  return el;
}

function describe(el) {
  const label = el.labels && el.labels.length ? el.labels[0].textContent : el.textContent || el.getAttribute('aria-label') || el.name || '';
  return label.replace(/\s+/g, ' ').trim().slice(0, 200);
}

function usable(el, what) {
  if (el.matches(':disabled')) throw new Refused(`${what}: it is disabled. Something else on the page must be done first.`);
  const labels = el.labels ? Array.from(el.labels) : [];
  if (![el, ...labels].some((e) => displayed(win(), e))) {
    throw new Refused(`${what}: it did not become ready in time. Take a snapshot to see what the page looks like now.`);
  }
}

const fire = (el, type, name, init = {}) => el.dispatchEvent(new (win()[type])(name, { bubbles: true, cancelable: true, composed: true, view: win(), ...init }));

function press(el) {
  const window = win();
  if (fire(el, 'MouseEvent', 'mousedown', { detail: 1 })) {
    const focusable = el.closest('input,select,textarea,button,a[href],summary,[tabindex],[contenteditable]');
    if (focusable) focusable.focus();
    else if (window.document.activeElement) window.document.activeElement.blur();
  }
  fire(el, 'MouseEvent', 'mouseup', { detail: 1 });
  fire(el, 'MouseEvent', 'click', { detail: 1 });
}

function setValue(el, value) {
  const proto = el.tagName === 'TEXTAREA' ? win().HTMLTextAreaElement.prototype : win().HTMLInputElement.prototype;
  Object.getOwnPropertyDescriptor(proto, 'value').set.call(el, value);
}

function typeKeys(el, text) {
  for (const key of text) {
    if (fire(el, 'KeyboardEvent', 'keydown', { key })) {
      setValue(el, el.value + key);
      fire(el, 'InputEvent', 'input', { data: key, inputType: 'insertText', cancelable: false });
    }
    fire(el, 'KeyboardEvent', 'keyup', { key });
  }
}

const MIME = { pdf: 'application/pdf', txt: 'text/plain', docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' };

const actions = {
  async goto({ url }) { return open(tab(), url); },
  async back() {
    const t = tab();
    if (t.history.length > 1) {
      t.history.pop();
      await open(t, t.history[t.history.length - 1], {}, { record: false });
    } else if (tabs.length > 1) tabs.pop().dom.window.close();
  },
  snapshot({ start }) {
    styles = new Map(); // snapshot.js reads `display` and `visibility` only
    try { return win().eval(SNAPSHOT)({ start }); } finally { styles = null; }
  },
  fill(command) {
    const el = find(command);
    usable(el, 'Could not fill the field');
    if (!/^(INPUT|TEXTAREA)$/.test(el.tagName)) throw new Refused('Could not fill the field: it is not a text field');
    if (el.type === 'number' && command.text && !Number.isFinite(Number(command.text))) {
      throw new Refused('Could not fill the field: Cannot type text into input[type=number]');
    }
    el.focus();
    setValue(el, command.text);
    fire(el, 'InputEvent', 'input', { inputType: 'insertReplacementText', cancelable: false });
    fire(el, 'Event', 'change', { cancelable: false });
    return { label: describe(el) };
  },
  type(command) {
    const el = find(command);
    usable(el, 'Could not type into the field');
    press(el);
    setValue(el, '');
    fire(el, 'InputEvent', 'input', { inputType: 'deleteContentBackward', cancelable: false });
    typeKeys(el, command.text);
    return { label: describe(el) };
  },
  options(command) {
    const el = find(command);
    return el.tagName !== 'SELECT' ? null : Array.from(el.options, (o) => ({
      label: (o.label || o.textContent || '').replace(/\s+/g, ' ').trim(), value: o.value, disabled: o.disabled,
    }));
  },
  choose(command) {
    const el = find(command);
    usable(el, 'Could not choose the option');
    el.focus();
    el.selectedIndex = command.index;
    fire(el, 'Event', 'input', { cancelable: false });
    fire(el, 'Event', 'change', { cancelable: false });
    return { label: describe(el) };
  },
  check(command) {
    const el = find(command);
    usable(el, 'Could not change the box');
    const state = () => (el.tagName === 'INPUT' ? el.checked : el.getAttribute('aria-checked') === 'true');
    if (state() !== command.checked) press(el);
    if (state() !== command.checked) throw new Refused('The box did not change. If it is a radio button, choose the other option instead.');
    return { label: describe(el) };
  },
  click(command) {
    const el = find(command);
    usable(el, 'Could not click it');
    const label = describe(el);
    press(el);
    return { label };
  },
  key({ key }) {
    const { document } = win();
    const el = document.activeElement || document.body;
    const allowed = fire(el, 'KeyboardEvent', 'keydown', { key });
    if (allowed && key === 'Enter' && el.form && el.tagName === 'INPUT') { // implicit submission
      const button = Array.from(el.form.elements).find((e) => e.type === 'submit' && !e.disabled);
      if (button) press(button); else el.form.requestSubmit();
    } else if (allowed && key === 'Enter' && /^(BUTTON|A)$/.test(el.tagName)) press(el);
    else if (allowed && key === 'Backspace' && 'value' in el) {
      setValue(el, el.value.slice(0, -1));
      fire(el, 'InputEvent', 'input', { inputType: 'deleteContentBackward', cancelable: false });
    } else if (allowed && key === 'Tab') {
      const stops = Array.from(document.querySelectorAll('a[href],button,input:not([type=hidden]),select,textarea')).filter((e) => !e.disabled && displayed(win(), e));
      const next = stops[stops.indexOf(el) + 1];
      if (next) next.focus(); else el.blur();
    }
    fire(el, 'KeyboardEvent', 'keyup', { key });
  },
  upload(command) {
    const el = find(command);
    if (el.tagName !== 'INPUT' || el.type !== 'file') throw new Refused('Could not attach the file: no file window opened');
    const name = command.name || basename(command.path);
    const bytes = readFileSync(command.path);
    const type = MIME[name.split('.').pop().toLowerCase()] || 'application/octet-stream';
    // jsdom has no way to put files into an input, so the property is replaced on this one element.
    el.jrFiles = [{ name, type, bytes }];
    Object.defineProperty(el, 'files', { configurable: true, value: [new (win().File)([bytes], name, { type })] });
    fire(el, 'Event', 'input', { cancelable: false });
    fire(el, 'Event', 'change', { cancelable: false });
    return { label: describe(el) };
  },
  /** For the test's "person at the keyboard" only: run a script in the page. */
  script({ code }) { return win().eval(code) ?? null; },
  /** The person reads another page in a second tab of the same browser, then closes it. */
  async read({ url }) {
    const other = { url: 'about:blank', dom: null, history: [] };
    await open(other, url);
    const text = other.dom.window.document.body.innerText;
    other.dom.window.close();
    return { text };
  },
};

for await (const line of createInterface({ input: process.stdin })) {
  const command = JSON.parse(line);
  let reply;
  try {
    pageErrors = [];
    const result = await actions[command.op](command);
    if (!['snapshot', 'options'].includes(command.op)) await settle();
    reply = { ok: true, result: result ?? null };
  } catch (e) {
    pending = null;
    reply = { ok: false, error: e instanceof Refused ? e.message : `driver: ${e.stack || e}` };
  }
  process.stdout.write(`${JSON.stringify({ ...reply, url: tab().url, dialogs, page_errors: pageErrors })}\n`);
  dialogs = [];
}
