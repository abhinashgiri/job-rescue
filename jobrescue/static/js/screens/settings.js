import {
  html, useApp, useDraft, useLoad, useState, useUid, PageHead, Loaded, SaveBar, NumberField, SelectField, TextField, Check, ActionButton,
} from '../ui.js';
import { KeyPanel } from '../key.js';
import { isUnattended } from '../format.js';
import { EmailCodes } from './emailcodes.js';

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
  const [warned, setWarned] = useState(false);
  const s = draft.value;
  const put = (key) => (value) => draft.set({ [key]: value });
  async function save() {
    const sent = draft.current();
    // These two are saved by their own cards below; an old copy here must not undo them.
    // The same goes for what the Autopilot screen saves.
    const { api_key_set, credential_source, notify_new_matches, email_codes_enabled, notify_needs_you, autopilot_enabled, autopilot_min_fit, autopilot_max_per_day,
      max_parked, park_timeout_hours, ...patch } = sent;
    if (!patch.model.trim()) throw new Error('Enter a model name.');
    if (saved.autopilot_enabled && isUnattended(sent) && !isUnattended(saved) && !warned) {
      setWarned(true);
      throw new Error(`Autopilot is on. With these settings it submits up to ${saved.autopilot_max_per_day} applications a day that you have not seen. Press Save settings again if you want that.`);
    }
    setWarned(false);
    const next = await api.saveSettings({ ...patch, model: patch.model.trim(), scoring_model: (patch.scoring_model || '').trim() });
    draft.clear(sent);
    setSettings(next);
    refresh();
  }
  return html`<form onSubmit=${(e) => e.preventDefault()}>
    <fieldset class="group"><legend>Sending applications</legend>
      <div class=${`drybox ${s.dry_run ? 'on' : ''}`}><${Check} kind="switch" label="Dry run" checked=${s.dry_run} onChange=${put('dry_run')}
        hint="Holds back only the final submit, whatever you choose below. Earlier steps still reach the site: uploads, “Save and continue”, and an account if you agree to one." /></div>
      <${Mode} name="apply_mode" value="review" current=${s.apply_mode} onChange=${put('apply_mode')} title="Review">Claude stops before the final submit. You read every answer and a screenshot, then submit or stop. Recommended.<//>
      <${Mode} name="apply_mode" value="auto" current=${s.apply_mode} onChange=${put('apply_mode')} title="Auto">Claude submits without showing you the finished form. Mistakes go to the employer and can’t be taken back. It still stops for questions, consent boxes and CAPTCHAs.<//>
      ${s.apply_mode === 'auto' && !s.dry_run && html`<p class="note bad" role="status">With these settings, pressing Apply sends a real application without a last check from you.${saved.autopilot_enabled ? ' Autopilot is on, so it does that by itself too.' : ''}</p>`}</fieldset>
    <fieldset class="group"><legend>Consent boxes you agreed to before</legend>
      <p class="hint">Claude never ticks a consent or “I certify” box without your yes. This decides where a yes that you chose to remember counts.</p>
      <${Mode} name="consent_reuse" value="site" current=${s.consent_reuse || 'site'} onChange=${put('consent_reuse')} title="Only on the site where you gave it">Every new employer’s site asks you again. Recommended.<//>
      <${Mode} name="consent_reuse" value="same_wording" current=${s.consent_reuse || 'site'} onChange=${put('consent_reuse')} title="On any site that uses exactly the same words">Fewer stops, but the same words can point to a different document: “I agree to the privacy policy” means another policy at every employer, and you will not have read it. Each reuse is listed in that application’s summary.<//></fieldset>
    <fieldset class="group"><legend>Claude</legend><div class="grid">
      <div class="field"><label for=${model}>Model</label><input id=${model} list=${`${model}-l`} value=${s.model} spellcheck="false" onInput=${(e) => put('model')(e.target.value)} />
        <datalist id=${`${model}-l`}>${MODELS.map((m) => html`<option key=${m} value=${m}></option>`)}</datalist><p class="hint">Default: claude-opus-5-6</p></div>
      <${SelectField} label="Effort" value=${s.effort} options=${EFFORTS} onChange=${put('effort')} hint="Higher effort is slower and uses more tokens." />
      <${NumberField} label="Most steps in one application" min=${1} value=${s.max_agent_steps} empty=${80} onChange=${put('max_agent_steps')} hint="Claude stops after this many, which limits the cost of a form that goes wrong." />
      <${TextField} label="Model for fit scores and reading resumes" list=${`${model}-l`} spellcheck="false" value=${s.scoring_model} placeholder="Same as the model above" onChange=${put('scoring_model')}
        hint="Leave empty to use the model above. A smaller one such as claude-haiku-5-5 costs much less but judges less carefully. It is your choice." />
      <${NumberField} label="Daily token budget for applications" value=${s.daily_token_budget} empty=${0} onChange=${put('daily_token_budget')}
        hint="Empty means no limit. Once applications started today have used this many tokens, new ones are refused until tomorrow. Queued ones are not started then. One that is already running still finishes, so the total can go over. Fit scores do not count." /></div></fieldset>
    <fieldset class="group"><legend>Search</legend><div class="grid">
      <${Check} kind="switch" label="Score fit with Claude" checked=${s.score_with_claude} onChange=${put('score_with_claude')} hint="Compares each job that passes your filters with your resume. Uses API credit." />
      <${NumberField} label="Most jobs to score in one search" value=${s.max_scores_per_search} empty=${0} onChange=${put('max_scores_per_search')} />
      <${NumberField} label="Search again every (minutes)" value=${s.search_interval_minutes} empty=${0} onChange=${put('search_interval_minutes')} hint="Empty means only when you press Search now. The app must be running." />
      <${Check} kind="switch" label="Include the practice board" checked=${s.include_demo_board} onChange=${put('include_demo_board')} hint="Adds pretend jobs you can apply to safely." /></div></fieldset>
    <${SaveBar} draft=${draft} label="Save settings" onSave=${save} /></form>`;
}

const ALERT_FIELDS = [
  ['ntfy_topic', 'ntfy topic', 'Pick a name nobody could guess: anyone who knows it can read your alerts.'],
  ['ntfy_token', 'ntfy access token', 'Only if your topic needs one.'],
  ['telegram_bot_token', 'Telegram bot token', 'From @BotFather in Telegram.'],
  ['telegram_chat_id', 'Telegram chat ID', 'The chat your bot writes to.'],
];
const CHANNELS = { ntfy: 'ntfy', telegram: 'Telegram' };

/** Values go in and never come back: the server only says which ones it holds. */
function Alerts() {
  const { api, setSettings, toast } = useApp();
  const load = useLoad(() => api.notifications());
  const [typed, setTyped] = useState({});
  const filled = Object.fromEntries(Object.entries(typed).filter(([, value]) => value.trim()));
  async function save() {
    load.setData(await api.saveNotifications(filled));
    setTyped({});
  }
  async function toggle(data, on) {
    load.setData({ ...data, notify_new_matches: on });
    try { setSettings(await api.saveSettings({ notify_new_matches: on })); } catch (error) {
      load.setData(data);
      toast(error.message, 'error');
    }
  }
  return html`<section class="group alerts" aria-labelledby="alerts-head"><h2 id="alerts-head">Push alerts</h2>
    <p class="hint">Get a message on your phone through ntfy or a Telegram bot. The text of each alert passes through that service.</p>
    <${Loaded} from=${load}>${(data) => html`
      <p class="channels" role="status">${data.configured.length ? `Set up: ${data.configured.map((c) => CHANNELS[c] || c).join(' and ')}.` : 'Not set up yet.'}</p>
      <${Check} kind="switch" label="Tell me about new matches" checked=${data.notify_new_matches} hint="Sends an alert when a search finds new jobs that match."
        onChange=${(on) => toggle(data, on)} />
      <form onSubmit=${(e) => e.preventDefault()}><div class="grid">${ALERT_FIELDS.map(([key, label, hint]) => {
        const has = data.saved?.includes(key);
        return html`<div key=${key}><${TextField} type="password" autocomplete="off" label=${label} hint=${hint} value=${typed[key] || ''}
            placeholder=${has ? 'Saved. Type to replace it' : ''} onChange=${(value) => setTyped((old) => ({ ...old, [key]: value }))} />
          ${has && html`<${ActionButton} kind="quiet small" done="Removed" aria-label=${`Remove ${label}`} onAct=${async () => { load.setData(await api.saveNotifications({ [key]: '' })); }}>Remove<//>`}</div>`;
      })}</div>
      <div class="row"><${ActionButton} kind="primary" busyText="Saving…" done="Saved" disabled=${!Object.keys(filled).length} onAct=${save}>Save alerts<//>
        <${ActionButton} busyText="Sending…" done="Test alert sent. Check your phone." disabled=${!data.configured.length} onAct=${() => api.testNotifications()}>Send a test<//></div></form>`}<//></section>`;
}

export function Settings() {
  const { settings, settingsLoad, health } = useApp();
  return html`<div class="page narrow"><${PageHead} title="Settings" />
    <${Loaded} from=${settingsLoad}>${() => html`<${Form} saved=${settings} />`}<//>
    <section class="group"><h2>Claude credentials</h2><${KeyPanel} /></section>
    <${Alerts} />
    <${EmailCodes} />
    ${health && html`<p class="muted usage">Job Rescue ${health.version}. Your data is in ${health.data_dir}</p>`}</div>`;
}
