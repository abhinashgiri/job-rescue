import {
  html, useApp, useLoad, useDraft, PageHead, Loaded, SaveBar, TextField, TextArea, NumberField, ChipsField, Check,
} from '../ui.js';
import { formatMoney, filterSummary, patternProblem, cleanLines } from '../format.js';
import { Companies } from './companies.js';

const PATTERNS = ['title_include_patterns', 'title_exclude_patterns'];
const firstProblem = (lines) => cleanLines(lines).map(patternProblem).find(Boolean) || '';

/** One regular expression per line. Not chips: a pattern may hold a comma. */
function PatternField({ label, hint, value, onChange }) {
  const problem = firstProblem(value);
  return html`<div class="wide"><${TextArea} rows=${2} label=${label} hint=${hint} spellcheck="false" aria-invalid=${problem ? 'true' : null}
      value=${(value || []).join('\n')} onChange=${(text) => onChange(text ? text.split('\n') : [])} />
    <p class="bad" role="status">${problem}</p></div>`;
}

function FilterForm({ saved, onSaved }) {
  const { api } = useApp();
  const draft = useDraft('filters', saved);
  const f = draft.value;
  const put = (key) => (value) => draft.set({ [key]: value });
  async function save() {
    const sent = draft.current();
    const problem = PATTERNS.map((key) => firstProblem(sent[key])).find(Boolean);
    if (problem) throw new Error(problem);
    const patterns = Object.fromEntries(PATTERNS.map((key) => [key, cleanLines(sent[key])]));
    const next = await api.saveFilters({ ...sent, ...patterns, pay_currency: (sent.pay_currency || 'INR').trim().toUpperCase() });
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
    <fieldset class="group"><legend>Titles</legend>
      <p class="hint">Words that a role’s own title keywords contain are never held against a job: a role with the keyword “staff engineer” still gets staff jobs.</p><div class="grid">
      <${Check} label="Allow titles with no level" checked=${f.allow_unlevelled !== false} onChange=${put('allow_unlevelled')} hint="For example “Software Engineer, Payments”, which could be any level." />
      <${Check} label="Allow staff, principal and architect titles" checked=${f.allow_staff} onChange=${put('allow_staff')} />
      <${Check} label="Allow junior and intern titles" checked=${f.allow_junior} onChange=${put('allow_junior')} hint="Also associate, graduate and level 1." />
      <${Check} label="Allow manager titles" checked=${f.allow_managers} onChange=${put('allow_managers')} hint="Also director, head of and vice president." />
      <${Check} label="Allow other kinds of work" checked=${f.allow_other_disciplines} onChange=${put('allow_other_disciplines')} hint="Frontend, mobile, QA, data, embedded, sales and similar." />
      <${Check} label="Require a role word in the title" checked=${f.require_role_word} onChange=${put('require_role_word')}
        hint="Keeps only titles that name backend, platform, infrastructure, SRE, DevOps, cloud or similar work. A plain “Senior Software Engineer” is then left out." />
      <${PatternField} label="Always keep titles that match" value=${f.title_include_patterns} onChange=${put('title_include_patterns')}
        hint="Regular expressions, one per line; upper and lower case are the same. A match skips every title rule here, but the job still needs a role. Example: \\bSDE[ -]?(2|II)\\b" />
      <${PatternField} label="Skip titles that match" value=${f.title_exclude_patterns} onChange=${put('title_exclude_patterns')}
        hint="Regular expressions, one per line. Example: \\b(java|\\.net)\\b" /></div></fieldset>
    <fieldset class="group"><legend>Companies</legend><div class="grid">
      <${ChipsField} label="Only these companies" value=${f.companies_include} onChange=${put('companies_include')} hint="Empty means any company on your list below." />
      <${ChipsField} label="Never these companies" value=${f.companies_exclude} onChange=${put('companies_exclude')} hint="For example, your current employer." /></div></fieldset>
    <p class="note" id="filter-summary"><b>${draft.dirty ? 'With these changes: ' : 'Now: '}</b>${filterSummary(f)}</p>
    <${SaveBar} draft=${draft} label="Save filters" onSave=${save} />
  </form>`;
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
