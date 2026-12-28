import {
  html, useApp, useLoad, useState, Loaded, ActionButton, ConfirmButton, SafeLink, TextField, SelectField,
} from '../ui.js';
import {
  SYSTEMS, systemName, COMPANY_STATUSES, companyState, groupCompanies, filterCompanies,
} from '../format.js';
import { safeUrl } from '../url.js';

// Systems on which a company is known by one short name. The others need their address.
const BY_NAME = ['greenhouse', 'lever', 'ashby', 'smartrecruiters', 'workable', 'recruitee', 'gem'];
const OPEN_BELOW = 30; // a short list starts with every group open

function AddCompany({ onAdded }) {
  const { api } = useApp();
  const [byName, setByName] = useState(false);
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [ats, setAts] = useState('greenhouse');
  const [token, setToken] = useState('');
  const [added, setAdded] = useState(null);
  async function add() {
    setAdded(null);
    let company;
    if (byName) {
      if (!name.trim() || !token.trim()) throw new Error('Fill in the company name and its board name.');
      company = await api.addCompany({ name: name.trim(), ats, token: token.trim() });
    } else {
      if (!safeUrl(url)) throw new Error('Paste a full web address that starts with https://');
      company = await api.addCompany({ url: safeUrl(url), name: name.trim() });
    }
    setUrl(''); setName(''); setToken('');
    setAdded(company);
    await onAdded();
  }
  return html`<form class="addbox" onSubmit=${(e) => e.preventDefault()} aria-label="Add company">
    <div class="inline">${byName ? html`
        <${TextField} label="Company name" value=${name} onChange=${setName} />
        <${SelectField} label="Job board system" value=${ats} onChange=${setAts} options=${BY_NAME.map((k) => [k, systemName(k)])} />
        <${TextField} label="Board name" value=${token} onChange=${setToken} hint="The part of the board’s address that names the company." />`
      : html`<${TextField} wide type="url" label="Address of its job board" value=${url} placeholder="https://jobs.lever.co/company" onChange=${setUrl} />
        <${TextField} label="Company name (optional)" value=${name} onChange=${setName} />`}
      <${ActionButton} type="submit" busyText="Checking…" onAct=${add}>Add company<//></div>
    <p class="hint">Works with ${Object.values(SYSTEMS).join(', ')}.</p>
    <p role="status" class="added">${added && html`${added.name} is on your list. System recognised: <b>${systemName(added.ats)}</b>. The next search reads it.`}</p>
    <button type="button" class="linkish" onClick=${() => setByName(!byName)}>${byName ? 'Paste an address instead' : 'Enter the details yourself'}</button>
  </form>`;
}

function Remove({ company, onChange }) {
  const { api } = useApp();
  return html`<${ConfirmButton} label=${`Remove ${company.name}`} confirm="Remove company" done="Company removed"
    onAct=${async () => { await api.deleteCompany(company.id); await onChange(); }}>Remove<//>`;
}

function CompanyRow({ company, onChange }) {
  const { api, toast } = useApp();
  const state = companyState(company);
  // Found by its short name alone, so it may be another company's board.
  const guessed = company.config?.discovered && !company.config.discovered.confirmed;
  async function toggle(e) {
    const wanted = e.target.checked;
    try { await api.setCompanyEnabled(company.id, wanted); } catch (error) { toast(error.message, 'error'); }
    onChange();
  }
  return html`<tr>
    <th scope="row">${company.careers_url ? html`<${SafeLink} href=${company.careers_url}>${company.name}<//>` : company.name}
      ${guessed && html`<span class="sub">Board found by name: check once that it is this company’s.</span>`}
      ${company.config?.note && html`<span class="sub">${String(company.config.note)}</span>`}</th>
    <td>${systemName(company.ats)}</td>
    <td>${company.ats === 'demo' ? html`<a href="#/settings">In Settings</a>`
      : html`<input type="checkbox" role="switch" checked=${company.enabled} aria-label=${`Search ${company.name}`} onChange=${toggle} />`}</td>
    <td class="num">${company.last_ok_at ? company.last_job_count : ''}</td>
    <td><span class=${state.bad ? 'bad' : company.last_ok_at ? '' : 'muted'}>${state.text}</span></td>
    <td><${Remove} company=${company} onChange=${onChange} /></td></tr>`;
}

function Group({ name, companies, open, onToggle, onChange }) {
  const { api } = useApp();
  const errors = companies.filter((c) => companyState(c).bad).length;
  const switchable = companies.filter((c) => c.ats !== 'demo');
  const off = switchable.filter((c) => !c.enabled);
  const on = switchable.filter((c) => c.enabled);
  const all = (list, enabled) => async () => { await api.enableCompanies(list.map((c) => c.id), enabled); await onChange(); };
  return html`<tbody>
    <tr class="grouphead"><th colspan="6" scope="rowgroup"><div class="row">
      <button type="button" class="linkish" aria-expanded=${open ? 'true' : 'false'} onClick=${onToggle}>
        <span aria-hidden="true">${open ? '▾' : '▸'} </span>${name} (${companies.length})</button>
      <span class="muted">${on.length} on${errors ? `, ${errors} with an error` : ''}</span>
      ${switchable.length > 0 && html`<span class="row">
        <${ActionButton} kind="quiet small" disabled=${!off.length} aria-label=${`Switch on ${off.length} in ${name}`} onAct=${all(off, true)}>Switch on ${off.length}<//>
        <${ActionButton} kind="quiet small" disabled=${!on.length} aria-label=${`Switch off ${on.length} in ${name}`} onAct=${all(on, false)}>Switch off ${on.length}<//></span>`}
    </div></th></tr>
    ${open && companies.map((c) => html`<${CompanyRow} key=${c.id} company=${c} onChange=${onChange} />`)}</tbody>`;
}

function ByHand({ companies, onChange }) {
  return html`<section class="byhand" aria-labelledby="byhand"><h3 id="byhand">Check by hand (${companies.length})</h3>
    <p class="muted">These have no public feed, so a search never reads them. Open their careers page yourself; a job you find there can be added on the Jobs screen by its link.</p>
    ${groupCompanies(companies).map(([name, list]) => html`<details key=${name} open=${companies.length <= OPEN_BELOW}><summary>${name} (${list.length})</summary>
      <ul>${list.map((c) => html`<li key=${c.id}><${SafeLink} href=${c.careers_url}>${c.name}<//>
        ${c.config?.note && html`<span class="sub">${String(c.config.note)}</span>`} <${Remove} company=${c} onChange=${onChange} /></li>`)}</ul></details>`)}
  </section>`;
}

function CompanyList({ list, onChange }) {
  const [q, setQ] = useState('');
  const [system, setSystem] = useState('');
  const [status, setStatus] = useState('');
  const [flipped, setFlipped] = useState({}); // groups the user opened or closed
  const systems = Object.keys(SYSTEMS).filter((k) => list.some((c) => c.ats === k));
  const shown = filterCompanies(list, { q, system, status });
  const hand = shown.filter((c) => c.ats === 'manual');
  const boards = shown.filter((c) => c.ats !== 'manual');
  const narrowed = Boolean(q.trim() || system || status);
  const startOpen = narrowed || boards.length <= OPEN_BELOW;
  const readable = list.filter((c) => c.ats !== 'manual');
  const narrow = (set) => (value) => { set(value); setFlipped({}); };
  return html`<div class="companytools">
      <${TextField} label="Find a company" type="search" value=${q} onChange=${narrow(setQ)} />
      <${SelectField} label="System" value=${system} onChange=${narrow(setSystem)}
        options=${[['', 'Any system'], ...systems.map((k) => [k, systemName(k)])]} />
      <${SelectField} label="Status" value=${status} onChange=${narrow(setStatus)} options=${COMPANY_STATUSES} /></div>
    <p class="total" role="status">${narrowed ? `${shown.length} of ${list.length} companies shown. ` : ''}${readable.filter((c) => c.enabled).length} of ${readable.length} are switched on.${narrowed ? ' The buttons on a group act on the companies shown.' : ''}</p>
    ${boards.length > 0 && html`<div class="tablewrap" tabindex="0" role="region" aria-label="Companies"><table>
      <thead><tr><th scope="col">Company</th><th scope="col">System</th><th scope="col">Search</th><th scope="col" class="num">Open jobs</th><th scope="col">Last result</th><th><span class="sr">Remove</span></th></tr></thead>
      ${groupCompanies(boards).map(([name, companies]) => html`<${Group} key=${name} name=${name} companies=${companies} onChange=${onChange}
        open=${name in flipped ? flipped[name] : startOpen}
        onToggle=${() => setFlipped({ ...flipped, [name]: !(name in flipped ? flipped[name] : startOpen) })} />`)}</table></div>`}
    ${!shown.length && html`<p class="muted">${list.length ? 'No company matches these choices.' : 'No companies yet. Paste the address of a job board above.'}</p>`}
    ${hand.length > 0 && html`<${ByHand} companies=${hand} onChange=${onChange} />`}`;
}

export function Companies() {
  const { api } = useApp();
  const companies = useLoad(() => api.companies(), [], { topics: ['search'] });
  return html`<section class="companies"><h2>Companies to search</h2>
    <p class="muted">The starter list comes from your own job watcher. Its board addresses, and any board the app found by a company’s name, are guesses until a search has read them. A board that keeps answering “not found” switches itself off, and the reason shows here.</p>
    <${AddCompany} onAdded=${companies.reload} />
    <${Loaded} from=${companies}>${(list) => html`<${CompanyList} list=${list} onChange=${companies.reload} />`}<//></section>`;
}
