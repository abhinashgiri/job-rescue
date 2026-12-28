// Connect Claude: used on the setup screen and in Settings. The key is write-only.
import { html, useApp, useState, useRef, useUid, ActionButton, ConfirmButton } from './ui.js';

export function KeyPanel() {
  const app = useApp();
  const id = useUid('key');
  const input = useRef(null);
  const [filled, setFilled] = useState(false); // whether something is typed, never the key itself
  const [result, setResult] = useState(null);

  async function save() {
    const key = input.current.value.trim();
    if (!key) throw new Error('Paste your API key first.');
    try {
      await app.api.saveKey(key);
    } finally {
      if (input.current) input.current.value = '';
      setFilled(false);
    }
    app.setClaudeTested(false);
    setResult(null);
    await app.refresh();
  }
  async function test() {
    setResult(null);
    const outcome = await app.api.testKey();
    app.setClaudeTested(Boolean(outcome?.ok));
    setResult(outcome);
  }
  const set = Boolean(app.settings?.api_key_set || app.health?.api_key_set);

  return html`<div class="keypanel">
    <p class="keystate">${set ? 'A key is saved (or set in your environment).' : 'No key is saved yet.'}</p>
    <form class="inline" onSubmit=${(e) => e.preventDefault()}>
      <div class="field grow"><label for=${id}>${set ? 'Replace the API key' : 'Claude API key'}</label>
        <input id=${id} ref=${input} type="password" autocomplete="off" spellcheck="false" placeholder="sk-ant-…"
          onInput=${(e) => setFilled(Boolean(e.target.value.trim()))} /></div>
      <${ActionButton} type="submit" kind=${set ? '' : 'primary'} disabled=${!filled} busyText="Saving…" done="Key saved" onAct=${save}>Save key<//>
      <${ActionButton} busyText="Testing…" onAct=${test}>Test<//>
      ${set && html`<${ConfirmButton} confirm="Remove saved key" done="Key removed"
        onAct=${async () => { await app.api.deleteKey(); app.setClaudeTested(false); setResult(null); await app.refresh(); }}>Remove<//>`}
    </form>
    <div role="status">${result && html`<p class=${result.ok ? 'note good' : 'note bad'}>
      ${result.ok ? `Claude answered. Model: ${result.model || 'default'}.` : `Claude did not answer. ${result.detail || 'Check the key and your credit balance.'}`}</p>`}</div>
    <p class="hint">The key stays on this computer and is never shown again. The app also picks up
      ${' '}<code>ANTHROPIC_API_KEY</code> or an <code>ant auth login</code> profile from the environment it was started in: press Test to check.</p>
  </div>`;
}
