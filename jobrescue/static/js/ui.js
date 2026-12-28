// Shared components and hooks. No component ever inserts HTML from the server.
import {
  html, createContext, useContext, useState, useEffect, useRef, useCallback, useMemo,
} from '../vendor/preact-htm.js';
import { addChips, coalesce } from './state.js';
import { linkUrl, linkSite } from './url.js';

export { html, useState, useEffect, useRef, useCallback, useMemo };

export const AppContext = createContext(null);
export const useApp = () => useContext(AppContext);

let nextId = 0;
export function useUid(prefix = 'f') {
  const ref = useRef(null);
  if (ref.current === null) ref.current = `${prefix}${++nextId}`;
  return ref.current;
}

function useMounted() {
  const mounted = useRef(true);
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; }; }, []);
  return mounted;
}

/**
 * Load data, and load it again when one of `topics` fires. Late replies to an older
 * request are dropped. Data from the previous key is cleared when `deps` change
 * unless `keep` is set. Events reload at most once per `gapMs`.
 */
export function useLoad(load, deps = [], { topics = [], when = null, pollMs = 0, keep = false, gapMs = 0 } = {}) {
  const { hub } = useApp();
  const mounted = useMounted();
  const [state, setState] = useState({ data: null, error: '', loading: true });
  const sequence = useRef(0);
  const loadRef = useRef(load);
  loadRef.current = load;
  const whenRef = useRef(when);
  whenRef.current = when;

  const reload = useCallback(async () => {
    const mine = ++sequence.current;
    try {
      const data = await loadRef.current();
      if (mounted.current && mine === sequence.current) setState({ data, error: '', loading: false });
    } catch (error) {
      if (mounted.current && mine === sequence.current) {
        setState((prev) => ({ ...prev, error: error.message, loading: false }));
      }
    }
  }, []);
  const setData = useCallback((data) => {
    sequence.current += 1; // an older in-flight reply must not undo this
    setState({ data, error: '', loading: false });
  }, []);

  useEffect(() => {
    setState((prev) => ({ data: keep ? prev.data : null, error: '', loading: true }));
    reload();
  }, deps);
  useEffect(() => {
    if (!topics.length) return undefined;
    const soon = coalesce(reload, 250, gapMs);
    const off = hub.on(topics, (topic, hint) => {
      if (!whenRef.current || whenRef.current(hint)) soon();
    });
    return () => { off(); soon.cancel(); };
  }, [topics.join()]);
  useEffect(() => {
    if (!pollMs) return undefined;
    const timer = setInterval(reload, pollMs);
    return () => clearInterval(timer);
  }, [pollMs]);

  return { ...state, reload, setData };
}

/** Unsaved form edits, kept in memory so that changing screens does not lose them. */
export function useDraft(key, saved) {
  const { drafts } = useApp();
  const [, bump] = useState(0);
  const value = drafts.has(key) ? drafts.get(key) : saved;
  const current = () => (drafts.has(key) ? drafts.get(key) : saved);
  const set = (patch) => {
    const next = { ...current(), ...patch };
    if (JSON.stringify(next) === JSON.stringify(saved)) drafts.delete(key); else drafts.set(key, next);
    bump((n) => n + 1);
  };
  const clear = (sent) => {
    if (sent === undefined || drafts.get(key) === sent) drafts.delete(key);
    bump((n) => n + 1);
  };
  return { value, current, set, clear, dirty: drafts.has(key) };
}

// --- buttons and links -----------------------------------------------------------

/** A button that shows it is working, blocks double clicks and reports failures. */
export function ActionButton({ onAct, children, busyText, disabled, kind = '', done, ...rest }) {
  const { toast } = useApp();
  const mounted = useMounted();
  const lock = useRef(false);
  const [busy, setBusy] = useState(false);
  async function act() {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    try {
      await onAct();
      if (done) toast(done);
    } catch (error) {
      toast(error.message || String(error), 'error');
    } finally {
      lock.current = false;
      if (mounted.current) setBusy(false);
    }
  }
  return html`<button type="button" ...${rest} class=${`btn ${kind}`} disabled=${disabled || busy} aria-busy=${busy ? 'true' : null}
    onClick=${act}>${busy ? busyText || 'Working…' : children}</button>`;
}

/** Destructive steps ask once more, in place. */
export function ConfirmButton({ children, confirm, onAct, done, label, kind = 'quiet' }) {
  const [asking, setAsking] = useState(false);
  const sure = useRef(null);
  const first = useRef(null);
  const wasAsking = useRef(false);
  useEffect(() => {
    if (asking) sure.current?.querySelector('button')?.focus();
    else if (wasAsking.current) first.current?.focus();
    wasAsking.current = asking;
  }, [asking]);
  if (!asking) {
    return html`<button type="button" class=${`btn ${kind}`} ref=${first} aria-label=${label} onClick=${() => setAsking(true)}>${children}</button>`;
  }
  return html`<span class="confirm" ref=${sure} role="group" aria-label=${label || confirm}>
    <${ActionButton} kind="danger" done=${done} onAct=${async () => { await onAct(); setAsking(false); }}>${confirm}<//>
    <button type="button" class="btn quiet" onClick=${() => setAsking(false)}>Keep</button>
  </span>`;
}

/** Opens in a new tab. Anything that is not plain http(s) is shown as text only. */
export function SafeLink({ href, children, class: cls = '' }) {
  const url = linkUrl(href, useApp()?.serverMode);
  if (!url) return html`<span class=${cls}>${children || href}</span>`;
  return html`<a class=${cls} href=${url} target="_blank" rel="noopener noreferrer" title=${`Opens ${linkSite(url)} in a new tab`}>${children || url}</a>`;
}

// --- form fields -------------------------------------------------------------------

function Wrap({ id, label, hint, wide, children }) {
  return html`<div class=${`field ${wide ? 'wide' : ''}`}>
    <label for=${id}>${label}</label>${children}
    ${hint && html`<p class="hint" id=${`${id}-hint`}>${hint}</p>`}
  </div>`;
}

export function TextField({ label, hint, value, onChange, wide, type = 'text', ...rest }) {
  const id = useUid();
  return html`<${Wrap} id=${id} label=${label} hint=${hint} wide=${wide}>
    <input id=${id} type=${type} value=${value ?? ''} aria-describedby=${hint ? `${id}-hint` : null}
      onInput=${(e) => onChange(e.target.value)} ...${rest} /><//>`;
}

export function TextArea({ label, hint, value, onChange, rows = 4, wide = true, ...rest }) {
  const id = useUid();
  return html`<${Wrap} id=${id} label=${label} hint=${hint} wide=${wide}>
    <textarea id=${id} rows=${rows} value=${value ?? ''} aria-describedby=${hint ? `${id}-hint` : null}
      onInput=${(e) => onChange(e.target.value)} ...${rest}></textarea><//>`;
}

/** Empty input becomes `empty` (null or 0), never NaN. */
export function NumberField({ label, hint, value, onChange, empty = null, wide, step = 1, min = 0, ...rest }) {
  const id = useUid();
  const shown = value === null || value === undefined || (empty === 0 && value === 0) ? '' : value;
  return html`<${Wrap} id=${id} label=${label} hint=${hint} wide=${wide}>
    <input id=${id} type="number" min=${min} step=${step} value=${shown} aria-describedby=${hint ? `${id}-hint` : null}
      onInput=${(e) => {
        const text = e.target.value;
        const n = Number(text);
        if (text === '' ? !e.target.validity?.badInput : Number.isFinite(n)) onChange(text === '' ? empty : n);
      }} ...${rest} /><//>`;
}

export function SelectField({ label, hint, value, onChange, options, wide }) {
  const id = useUid();
  return html`<${Wrap} id=${id} label=${label} hint=${hint} wide=${wide}>
    <select id=${id} value=${value} aria-describedby=${hint ? `${id}-hint` : null} onChange=${(e) => onChange(e.target.value)}>
      ${options.map(([key, text]) => html`<option key=${key} value=${key} selected=${String(key) === String(value)}>${text}</option>`)}
    </select><//>`;
}

export function Check({ label, hint, checked, onChange, kind = '' }) {
  const id = useUid();
  return html`<div class=${`check ${kind}`}>
    <input id=${id} type="checkbox" role=${kind === 'switch' ? 'switch' : null} checked=${!!checked}
      aria-describedby=${hint ? `${id}-hint` : null} onChange=${(e) => onChange(e.target.checked)} />
    <div><label for=${id}>${label}</label>${hint && html`<p class="hint" id=${`${id}-hint`}>${hint}</p>`}</div>
  </div>`;
}

export function ChipsField({ label, hint, value = [], onChange, placeholder, wide = true }) {
  const id = useUid();
  const input = useRef(null);
  const [text, setText] = useState('');
  function commit() {
    if (!text.trim()) return;
    onChange(addChips(value, text));
    setText('');
  }
  function remove(item) {
    onChange(value.filter((other) => other !== item));
    input.current?.focus();
  }
  return html`<${Wrap} id=${id} label=${label} hint=${hint} wide=${wide}>
    <div class="chips">
      ${value.map((item) => html`<span class="chip" key=${item}>${item}
        <button type="button" aria-label=${`Remove ${item}`} onClick=${() => remove(item)}>×</button></span>`)}
      <input id=${id} ref=${input} type="text" value=${text} placeholder=${placeholder || 'Type and press Enter'}
        aria-describedby=${hint ? `${id}-hint` : null}
        onInput=${(e) => { if (/[,\n]/.test(e.target.value)) { onChange(addChips(value, e.target.value)); setText(''); e.target.value = ''; } else setText(e.target.value); }}
        onKeyDown=${(e) => {
          if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); commit(); }
          if (e.key === 'Backspace' && !text && value.length) onChange(value.slice(0, -1));
        }}
        onBlur=${commit} />
    </div><//>`;
}

/** Stays at the bottom of the window while a form has edits that are not saved. */
export function SaveBar({ draft, onSave, label = 'Save changes', disabled }) {
  return html`<div class=${`savebar ${draft.dirty ? 'dirty' : ''}`}>
    <${ActionButton} kind="primary" onAct=${onSave} busyText="Saving…" disabled=${disabled || !draft.dirty} done="Saved">${label}<//>
    ${draft.dirty
      ? html`<button type="button" class="btn quiet" onClick=${() => draft.clear()}>Discard changes</button><span>You have unsaved changes.</span>`
      : html`<span class="muted">Everything is saved.</span>`}
  </div>`;
}

// --- states --------------------------------------------------------------------------

export function Problem({ message, onRetry }) {
  return html`<div class="problem" role="alert"><p>${message}</p>
    ${onRetry && html`<button type="button" class="btn" onClick=${onRetry}>Try again</button>`}</div>`;
}

/** Shows loading, failure, or the content once data exists. */
export function Loaded({ from, children }) {
  if (from.data === null || from.data === undefined) {
    return from.error
      ? html`<${Problem} message=${from.error} onRetry=${from.reload} />`
      : html`<p class="muted loading" role="status">Loading…</p>`;
  }
  return html`${from.error && html`<${Problem} message=${from.error} onRetry=${from.reload} />`}${children(from.data)}`;
}

export function Empty({ title, children }) {
  return html`<div class="empty"><h2>${title}</h2><div>${children}</div></div>`;
}

export function PageHead({ title, children, actions }) {
  return html`<header class="pagehead"><div><h1 tabindex="-1">${title}</h1>
    ${children && html`<div class="lede">${children}</div>`}</div>
    ${actions && html`<div class="actions">${actions}</div>`}</header>`;
}

export function Command({ text }) {
  const { toast } = useApp();
  return html`<div class="command"><code>${text}</code>
    <button type="button" class="btn small" onClick=${async () => {
      try { await navigator.clipboard.writeText(text); toast('Command copied'); }
      catch { toast('Copying was blocked. Select the command and copy it yourself.', 'error'); }
    }}>Copy</button></div>`;
}
