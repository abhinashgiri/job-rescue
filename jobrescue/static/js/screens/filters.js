import {
  html, useApp, useLoad, useDraft, useState, PageHead, Loaded, SaveBar, ActionButton, ConfirmButton, SafeLink,
  TextField, NumberField, SelectField, ChipsField, Check,
} from '../ui.js';
import { formatMoney, formatAgo, systemName } from '../format.js';
import { safeUrl } from '../url.js';

function FilterForm({ saved, onSaved }) {
  const { api } = useApp();
  const draft = useDraft('filters', saved);
  const f = draft.value;
  const put = (key) => (value) => draft.set({ [key]: value });
  async function save() {
    const sent = draft.current();
    const next = await api.saveFilters({ ...sent, pay_currency: (sent.pay_currency || 'INR').trim().toUpperCase() });
    draft.clear(sent);
    onSaved(next);
  }
  return html`<form onSubmit=${(e) => e.preventDefault()}>
    <fieldset class="group"><legend>Where</legend><div class="grid">
      <${ChipsField} label="Places" value=${f.locations} placeholder="Bengaluru, Hyderabad" onChange=${put('locations')}
        hint="A job passes when its location has any of these. Empty means anywhere. Add spelling variants, such as Bangalore." />
      <${Check} label="Also show remote roles" checked=${f.allow_remote} onChange=${put('allow_remote')} /></div></fieldset>
    <fieldset class="group"><legend>Pay</legend><div class="grid">
      <${NumberField} label="Minimum base pay, per year" value=${f.min_base_pay} empty=${0} step="any" onChange=${put('min_base_pay')}
        hint=${f.min_base_pay > 0 ? formatMoney(f.min_base_pay, f.pay_currency) : 'The full amount: 2800000 for 28 lakh. Empty means no minimum.'} />
      <${TextField} label="Currency" value=${f.pay_currency} maxlength="3" placeholder="INR" onChange=${put('pay_currency')} />
      <${Check} label="Include roles that do not list pay" checked=${f.include_unknown_pay} onChange=${put('include_unknown_pay')}
        hint="Many postings, especially in India, list no pay. Turning this off hides most of them." /></div></fieldset>
    <fieldset class="group"><legend>Role</legend><div class="grid">
      <${ChipsField} label="Skip titles with these words" value=${f.title_exclude} placeholder="intern, manager" onChange=${put('title_exclude')} />
      <${NumberField} label="Most years of experience asked for" value=${f.max_years_required} onChange=${put('max_years_required')}
        hint="Skips roles that ask for more. Empty means no limit." />
      <${NumberField} label="Posted in the last (days)" value=${f.posted_within_days} empty=${0} onChange=${put('posted_within_days')} hint="Empty means any date." />
      <${NumberField} label="Lowest fit score to show" value=${f.min_fit_score} empty=${0} max="100" onChange=${put('min_fit_score')}
        hint="0 to 100. Empty shows all matches." /></div></fieldset>
    <fieldset class="group"><legend>Companies</legend><div class="grid">
      <${ChipsField} label="Only these companies" value=${f.companies_include} onChange=${put('companies_include')} hint="Empty means any company on your list below." />
      <${ChipsField} label="Never these companies" value=${f.companies_exclude} onChange=${put('companies_exclude')} hint="For example, your current employer." /></div></fieldset>
    <${SaveBar} draft=${draft} label="Save filters" onSave=${save} />
  </form>`;
}

function AddCompany({ onAdded }) {
  const { api } = useApp();
  const [manual, setManual] = useState(false);
  const [url, setUrl] = useState('');
  const [name, setName] = useState('');
  const [ats, setAts] = useState('greenhouse');
  const [token, setToken] = useState('');
  async function add() {
    if (manual) {
      if (!name.trim() || !token.trim()) throw new Error('Fill in the company name and its board name.');
      await api.addCompany({ name: name.trim(), ats, token: token.trim() });
    } else {
      if (!safeUrl(url)) throw new Error('Paste a full web address that starts with https://');
      await api.addCompany({ url: safeUrl(url) });
    }
    setUrl(''); setName(''); setToken('');
    await onAdded();
  }
  return html`<form class="addbox" onSubmit=${(e) => e.preventDefault()} aria-label="Add company">
    <div class="inline">${manual ? html`
        <${TextField} label="Company name" value=${name} onChange=${setName} />
        <${SelectField} label="Job board system" value=${ats} onChange=${setAts}
          options=${['greenhouse', 'lever', 'ashby', 'smartrecruiters'].map((k) => [k, systemName(k)])} />
        <${TextField} label="Board name" value=${token} onChange=${setToken} hint="The part of the board’s address that names the company." />`
      : html`<${TextField} wide type="url" label="Careers page address" value=${url} placeholder="https://jobs.lever.co/company" onChange=${setUrl} />`}
      <${ActionButton} type="submit" busyText="Checking…" done="Company added" onAct=${add}>Add company<//></div>
    <button type="button" class="linkish" onClick=${() => setManual(!manual)}>${manual ? 'Paste an address instead' : 'Enter the details yourself'}</button>
  </form>`;
}

function CompanyRow({ company, onChange }) {
  const { api, toast } = useApp();
  async function toggle(e) {
    const wanted = e.target.checked;
    try { await api.setCompanyEnabled(company.id, wanted); } catch (error) { toast(error.message, 'error'); }
    onChange();
  }
  return html`<tr>
    <th scope="row">${company.careers_url ? html`<${SafeLink} href=${company.careers_url}>${company.name}<//>` : company.name}</th>
    <td>${systemName(company.ats)}</td>
    <td><input type="checkbox" role="switch" checked=${company.enabled} aria-label=${`Search ${company.name}`} onChange=${toggle} /></td>
    <td class="num">${company.last_ok_at ? company.last_job_count : ''}</td>
    <td>${company.last_error ? html`<span class="bad">${company.last_error}</span>`
      : company.last_ok_at ? `Read ${formatAgo(company.last_ok_at)}` : html`<span class="muted">Not searched yet</span>`}</td>
    <td><${ConfirmButton} label=${`Remove ${company.name}`} confirm="Remove company" done="Company removed"
      onAct=${async () => { await api.deleteCompany(company.id); await onChange(); }}>Remove<//></td></tr>`;
}

function Companies() {
  const { api } = useApp();
  const companies = useLoad(() => api.companies(), [], { topics: ['search'] });
  const [find, setFind] = useState('');
  return html`<section class="companies"><h2>Companies to search</h2>
    <p class="muted">The starter list has not been checked: some boards may have moved. A board that no longer exists switches itself off, and the reason shows here.</p>
    <${AddCompany} onAdded=${companies.reload} />
    <${Loaded} from=${companies}>${(list) => {
      const shown = list.filter((c) => c.name.toLowerCase().includes(find.trim().toLowerCase()));
      return html`<div class="tablehead"><${TextField} label="Find a company" type="search" value=${find} onChange=${setFind} />
          <p>${list.filter((c) => c.enabled).length} of ${list.length} switched on</p></div>
        <div class="tablewrap" tabindex="0" role="region" aria-label="Companies"><table>
          <thead><tr><th scope="col">Company</th><th scope="col">System</th><th scope="col">Search</th><th scope="col" class="num">Open jobs</th><th scope="col">Last result</th><th><span class="sr">Remove</span></th></tr></thead>
          <tbody>${shown.map((c) => html`<${CompanyRow} key=${c.id} company=${c} onChange=${companies.reload} />`)}</tbody></table></div>
        ${!shown.length && html`<p class="muted">${list.length ? 'No company has that name.' : 'No companies yet. Paste a careers page address above.'}</p>`}`;
    }}<//></section>`;
}

export function Filters() {
  const { api } = useApp();
  const filters = useLoad(() => api.filters());
  return html`<div class="page narrow">
    <${PageHead} title="Filters and companies">A job must pass every filter to show under Matches. Jobs that don’t are kept under Filtered out, with the reason.<//>
    <${Loaded} from=${filters}>${(data) => html`<${FilterForm} saved=${data} onSaved=${filters.setData} />`}<//>
    <${Companies} />
  </div>`;
}
