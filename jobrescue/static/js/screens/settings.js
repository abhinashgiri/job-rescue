import {
  html, useApp, useDraft, useUid, PageHead, Loaded, SaveBar, NumberField, SelectField, Check,
} from '../ui.js';
import { KeyPanel } from '../key.js';

const MODELS = ['claude-opus-5-6', 'claude-fable-5-2', 'claude-sonnet-5-6', 'claude-haiku-5-5'];
const EFFORTS = [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'Extra high'], ['max', 'Max']];

function Mode({ name, value, current, onChange, title, children }) {
  const id = useUid('mode');
  return html`<div class="check"><input type="radio" id=${id} name=${name} checked=${current === value} aria-describedby=${`${id}-h`} onChange=${() => onChange(value)} />
    <div><label for=${id}>${title}</label><p class="hint" id=${`${id}-h`}>${children}</p></div></div>`;
}

function Form({ saved }) {
  const { api, setSettings, refresh } = useApp();
  const draft = useDraft('settings', saved);
  const model = useUid('model');
  const s = draft.value;
  const put = (key) => (value) => draft.set({ [key]: value });
  async function save() {
    const sent = draft.current();
    const { api_key_set, ...patch } = sent;
    if (!patch.model.trim()) throw new Error('Enter a model name.');
    const next = await api.saveSettings({ ...patch, model: patch.model.trim() });
    draft.clear(sent);
    setSettings(next);
    refresh();
  }
  return html`<form onSubmit=${(e) => e.preventDefault()}>
    <fieldset class="group"><legend>Sending applications</legend>
      <div class=${`drybox ${s.dry_run ? 'on' : ''}`}><${Check} kind="switch" label="Dry run" checked=${s.dry_run} onChange=${put('dry_run')}
        hint="Claude opens the real site and fills the form, but never submits it, whatever you choose below. It may still create an account on the site to reach the form. Turn this off when you are ready to send real applications." /></div>
      <${Mode} name="apply_mode" value="review" current=${s.apply_mode} onChange=${put('apply_mode')} title="Review">Claude stops before the final submit. You read every answer and a screenshot, then submit or stop. Recommended.<//>
      <${Mode} name="apply_mode" value="auto" current=${s.apply_mode} onChange=${put('apply_mode')} title="Auto">Claude submits without showing you the finished form. Mistakes go to the employer and can’t be taken back. It still stops for questions, consent boxes and CAPTCHAs.<//>
      ${s.apply_mode === 'auto' && !s.dry_run && html`<p class="note bad" role="status">With these settings, pressing Apply sends a real application without a last check from you.</p>`}</fieldset>
    <fieldset class="group"><legend>Claude</legend><div class="grid">
      <div class="field"><label for=${model}>Model</label><input id=${model} list=${`${model}-l`} value=${s.model} spellcheck="false" onInput=${(e) => put('model')(e.target.value)} />
        <datalist id=${`${model}-l`}>${MODELS.map((m) => html`<option key=${m} value=${m}></option>`)}</datalist><p class="hint">Default: claude-opus-5-6</p></div>
      <${SelectField} label="Effort" value=${s.effort} options=${EFFORTS} onChange=${put('effort')} hint="Higher effort is slower and uses more tokens." />
      <${NumberField} label="Most steps in one application" min=${1} value=${s.max_agent_steps} empty=${80} onChange=${put('max_agent_steps')} hint="Claude stops after this many, which limits the cost of a form that goes wrong." /></div></fieldset>
    <fieldset class="group"><legend>Search</legend><div class="grid">
      <${Check} kind="switch" label="Score fit with Claude" checked=${s.score_with_claude} onChange=${put('score_with_claude')} hint="Compares each job that passes your filters with your resume. Uses API credit." />
      <${NumberField} label="Most jobs to score in one search" value=${s.max_scores_per_search} empty=${0} onChange=${put('max_scores_per_search')} />
      <${NumberField} label="Search again every (minutes)" value=${s.search_interval_minutes} empty=${0} onChange=${put('search_interval_minutes')} hint="Empty means only when you press Search now. The app must be running." />
      <${Check} kind="switch" label="Include the practice board" checked=${s.include_demo_board} onChange=${put('include_demo_board')} hint="Adds pretend jobs you can apply to safely." /></div></fieldset>
    <${SaveBar} draft=${draft} label="Save settings" onSave=${save} /></form>`;
}

export function Settings() {
  const { settings, settingsLoad, health } = useApp();
  return html`<div class="page narrow"><${PageHead} title="Settings" />
    <${Loaded} from=${settingsLoad}>${() => html`<${Form} saved=${settings} />`}<//>
    <section class="group"><h2>Claude API key</h2><${KeyPanel} /></section>
    ${health && html`<p class="muted usage">Job Rescue ${health.version}. Your data is in ${health.data_dir}</p>`}</div>`;
}
