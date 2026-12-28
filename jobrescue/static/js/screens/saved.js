// Answers (saved answer bank) and Accounts (created on employer sites).
import {
  html, useApp, useLoad, useEffect, useRef, useState, PageHead, Loaded, Empty, ActionButton, ConfirmButton, TextField, TextArea,
} from '../ui.js';
import { formatDate, browserWords } from '../format.js';

function AnswerItem({ item, onChange }) {
  const { api } = useApp();
  const [edit, setEdit] = useState(null);
  const company = item.scope.startsWith('company:') ? item.scope.slice(8) : '';
  const where = item.scope === 'global' ? 'Used on every site' : company ? `Used only for applications to ${company}` : `Used only on ${item.scope}`;
  if (edit) {
    return html`<li class="saved"><form onSubmit=${(e) => e.preventDefault()}>
      <${TextArea} label="Question" rows=${2} value=${edit.question} onChange=${(question) => setEdit({ ...edit, question })} />
      <${TextArea} label="Answer" rows=${3} value=${edit.answer} onChange=${(answer) => setEdit({ ...edit, answer })} />
      <${TextField} label="Where to use it" value=${edit.scope} hint="“global” for every site, “company:” and a name for one employer, or one site’s host name. Answers about one employer, like how you heard about it, are never used for another." onChange=${(scope) => setEdit({ ...edit, scope })} />
      <div class="row"><${ActionButton} type="submit" kind="primary" busyText="Saving…" done="Answer saved" disabled=${!edit.question.trim() || !edit.answer.trim()}
          onAct=${async () => { await api.saveAnswer(item.id, { ...edit, scope: edit.scope.trim() || 'global' }); await onChange(); setEdit(null); }}>Save answer<//>
        <button type="button" class="btn quiet" onClick=${() => setEdit(null)}>Cancel</button></div></form></li>`;
  }
  return html`<li class="saved"><div><h2>${item.question}</h2><p class="pre">${item.answer}</p><p class="muted">${where}</p></div>
    <div class="row"><button type="button" class="btn small" aria-label=${`Edit answer to ${item.question}`} onClick=${() => setEdit({ question: item.question, answer: item.answer, scope: item.scope })}>Edit</button>
      <${ConfirmButton} label=${`Delete answer to ${item.question}`} confirm="Delete answer" done="Answer deleted" onAct=${async () => { await api.deleteAnswer(item.id); await onChange(); }}>Delete<//></div></li>`;
}

export function Answers() {
  const { api } = useApp();
  const answers = useLoad(() => api.answers(), [], { topics: ['application'] });
  return html`<div class="page narrow"><${PageHead} title="Answers">Answers you asked Claude to remember. It reuses them when a form asks the same thing.<//>
    <${Loaded} from=${answers}>${(list) => (list.length ? html`<ul class="savedlist">${list.map((a) => html`<${AnswerItem} key=${a.id} item=${a} onChange=${answers.reload} />`)}</ul>`
      : html`<${Empty} title="No saved answers"><p>When Claude asks you something during an application, tick “Remember this answer” and it shows here.</p><//>`)}<//></div>`;
}

export const REVEAL_MS = 30000;

function Password({ account }) {
  const { api, toast } = useApp();
  const [password, setPassword] = useState(null); // only ever in this component, only while shown
  const box = useRef(null);
  const alive = useRef(true);
  useEffect(() => () => { alive.current = false; }, []);
  useEffect(() => {
    if (password === null) return undefined;
    const input = box.current?.querySelector('input');
    input?.focus();
    input?.select();
    const hide = () => setPassword(null);
    const timer = setTimeout(hide, REVEAL_MS);
    window.addEventListener('blur', hide);
    return () => { clearTimeout(timer); window.removeEventListener('blur', hide); };
  }, [password]);
  if (password === null) {
    return html`<${ActionButton} kind="small" busyText="Reading…" onAct=${async () => {
      const reply = await api.revealAccount(account.id);
      if (!reply?.password) throw new Error('No password is stored for this account.');
      if (alive.current) setPassword(reply.password);
    }}>Reveal password<//>`;
  }
  return html`<span class="reveal" ref=${box} onfocusout=${(e) => { if (!box.current?.contains(e.relatedTarget)) setPassword(null); }}>
    <input type="text" readonly value=${password} aria-label=${`Password for ${account.host}. Hides after 30 seconds.`} autocomplete="off" />
    <button type="button" class="btn small" onMouseDown=${(e) => e.preventDefault()} onClick=${async () => {
      try { await navigator.clipboard.writeText(password); toast('Password copied'); } catch { toast('Copying was blocked. Select the password and copy it.', 'error'); }
    }}>Copy</button></span>`;
}

export function Accounts() {
  const { api, serverMode } = useApp();
  const words = browserWords({ serverMode });
  const accounts = useLoad(() => api.accounts(), [], { topics: ['application'] });
  return html`<div class="page"><${PageHead} title="Accounts">Employer sites where Claude created an account for you. The passwords are stored ${words.stored} and are never sent to Claude.<//>
    <${Loaded} from=${accounts}>${(list) => (list.length ? html`<div class="tablewrap" tabindex="0" role="region" aria-label="Accounts"><table>
      <thead><tr><th scope="col">Site</th><th scope="col">Email</th><th scope="col">Created</th><th scope="col">Password</th><th><span class="sr">Forget</span></th></tr></thead>
      <tbody>${list.map((a) => html`<tr key=${a.id}><th scope="row">${a.host}</th><td>${a.email}</td><td>${formatDate(a.created_at)}</td><td><${Password} account=${a} /></td>
        <td><${ConfirmButton} label=${`Forget ${a.host}`} confirm="Forget account and password" done="Account forgotten" onAct=${async () => { await api.deleteAccount(a.id); await accounts.reload(); }}>Forget<//></td></tr>`)}</tbody></table></div>
      <p class="muted">Forgetting removes the record and password ${words.removed}. The account on the employer’s site stays open.</p>`
      : html`<${Empty} title="No accounts yet"><p>If an employer’s site needs an account, Claude creates one and it shows here.</p><//>`)}<//></div>`;
}
