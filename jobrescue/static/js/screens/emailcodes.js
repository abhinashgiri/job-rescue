// The "Email codes" card in Settings: a mailbox the app may read a site's verification email from.
import { html, useApp, useLoad, useState, Loaded, TextField, Check, ActionButton, ConfirmButton } from '../ui.js';

const FIELDS = [
  ['imap_host', 'Mail server (IMAP)', { placeholder: 'imap.example.com', hint: 'For Gmail: imap.gmail.com' }],
  ['imap_port', 'Port', { placeholder: '993', inputmode: 'numeric', hint: 'Leave empty for 993. The connection is always encrypted.' }],
  ['imap_user', 'Mailbox user name', { hint: 'Usually the email address. Use the mailbox that gets mail for the address in your profile.' }],
  ['imap_password', 'Mailbox password', { type: 'password', hint: 'Use an app password if your provider has them. For Gmail that needs 2-Step Verification.' }],
];

/** Values go in and never come back: the server only says which ones it holds. */
export function EmailCodes() {
  const { api, serverMode, toast } = useApp();
  const load = useLoad(() => api.emailAccess());
  const [typed, setTyped] = useState({});
  const [result, setResult] = useState(null);
  const filled = Object.fromEntries(Object.entries(typed).filter(([, value]) => value.trim()));
  const unsaved = Object.keys(filled).length > 0;
  async function save() {
    const next = await api.saveEmailAccess(filled);
    load.setData(next);
    setTyped({});
    setResult(null);
  }
  async function test() {
    setResult(null);
    setResult(await api.testEmailAccess());
    load.setData(await api.emailAccess());
  }
  async function toggle(data, on) {
    load.setData({ ...data, enabled: on });
    try { load.setData(await api.saveEmailAccess({ enabled: on })); } catch (error) {
      load.setData(data);
      toast(error.message, 'error');
    }
  }
  async function remove() {
    load.setData(await api.saveEmailAccess(Object.fromEntries(FIELDS.map(([key]) => [key, '']))));
    setTyped({});
    setResult(null);
  }
  return html`<section class="group emailcodes" aria-labelledby="emailcodes-head"><h2 id="emailcodes-head">Email codes</h2>
    <p class="hint">Many sites email a code or a link when an account is created. Job Rescue can read that email itself instead of stopping to ask you.</p>
    <p class="hint">This gives Job Rescue access to the mailbox you enter here. It only reads, and never marks, moves or deletes anything. While an application waits for a code, it looks at the sender, subject and time of the newest messages, and opens only those that arrived during that application and that your mail provider marks as really coming from the site being applied to (or its job-board system). Otherwise you are asked as before. Claude never sees the email or the code.</p>
    <p class="hint">The password is stored ${serverMode ? 'on the server, next to your other secrets' : 'on this computer'}. It opens the whole mailbox to anyone who gets hold of it, so use an app password, or a mailbox kept only for job hunting.</p>
    <${Loaded} from=${load}>${(data) => {
      const complete = ['imap_host', 'imap_user', 'imap_password'].every((key) => data.saved.includes(key));
      return html`
      <p role="status">${!data.saved.length ? 'Not set up yet.' : `Saved: ${[data.user_hint, data.host].filter(Boolean).join(' on ') || 'some values'}. ${
        !complete ? 'Some values are missing.' : data.tested ? 'The test has passed.' : 'Not tested yet.'}`}</p>
      ${data.tested || data.enabled
        ? html`<${Check} kind="switch" label="Read emailed codes for me" checked=${data.enabled} hint="Applies from the next code a site asks for." onChange=${(on) => toggle(data, on)} />`
        : html`<p class="hint">You can switch this on once a test has passed.</p>`}
      <form onSubmit=${(e) => e.preventDefault()}><div class="grid">${FIELDS.map(([key, label, { hint, placeholder, ...rest }]) => html`<${TextField} key=${key} label=${label} hint=${hint}
          autocomplete="off" spellcheck="false" ...${rest} value=${typed[key] || ''} placeholder=${data.saved.includes(key) ? 'Saved. Type to replace it' : placeholder || ''}
          onChange=${(value) => setTyped((old) => ({ ...old, [key]: value }))} />`)}</div>
      <p class="hint">If you change the server, port or user name, enter the password again too.</p>
      <div class="row"><${ActionButton} kind="primary" busyText="Saving…" done="Saved" disabled=${!unsaved} onAct=${save}>Save mailbox<//>
        <${ActionButton} busyText="Testing…" disabled=${!complete || unsaved} onAct=${test}>Test the mailbox<//>
        ${data.saved.length > 0 && html`<${ConfirmButton} label="Remove the mailbox" confirm="Remove mailbox" done="Removed" onAct=${remove}>Remove<//>`}</div></form>
      ${result && html`<p class=${`note ${result.ok ? '' : 'bad'}`} role="status">${result.ok ? 'The test passed. ' : 'The test failed. '}${result.detail}</p>`}`;
    }}<//></section>`;
}
