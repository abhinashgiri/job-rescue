// Autopilot: on or off, its limits, what it is doing, and the facts that save questions later.
import {
  html, useApp, useDraft, useLoad, useState, PageHead, Loaded, SaveBar, NumberField, Check, ActionButton, TextField,
} from '../ui.js';
import { AUTOPILOT_STATES, autopilotText, everyText, formatDate, isUnattended } from '../format.js';

const LIMITS = ['autopilot_min_fit', 'autopilot_max_per_day', 'max_parked', 'park_timeout_hours'];

function Switch({ settings, reload }) {
  const { api, setSettings } = useApp();
  const [asking, setAsking] = useState(false);
  const on = Boolean(settings.autopilot_enabled);
  async function set(value) {
    setSettings(await api.saveSettings({ autopilot_enabled: value }));
    setAsking(false);
    await reload();
  }
  if (asking) {
    const max = settings.autopilot_max_per_day;
    return html`<div class="note bad" role="alert"><p><strong>Autopilot will submit applications that you have not seen.</strong> The mode is Auto and dry run is off, so up to ${max === 1 ? '1 real application' : `${max} real applications`} a day ${max === 1 ? 'goes' : 'go'} to employers in your name without a review. What is sent can’t be taken back.</p>
      <p>To read each one first, choose Review in <a href="#/settings">Settings</a>.</p>
      <div class="row"><${ActionButton} kind="danger" busyText="Turning on…" done="Autopilot is on" onAct=${() => set(true)}>Turn on, submit without review<//>
        <button type="button" class="btn quiet" onClick=${() => setAsking(false)}>Keep it off</button></div></div>`;
  }
  return on
    ? html`<${ActionButton} busyText="Turning off…" done="Autopilot is off. Applications already started go on." onAct=${() => set(false)}>Turn autopilot off<//>`
    : html`<${ActionButton} kind="primary" busyText="Turning on…" onAct=${async () => { if (isUnattended(settings)) setAsking(true); else await set(true); }}>Turn autopilot on<//>`;
}

function Live({ status, reload }) {
  const { api } = useApp();
  const waiting = status.parked;
  return html`<dl class="facts"><dt>State</dt><dd class="pilotstate"><strong>${AUTOPILOT_STATES[status.state] || status.state}</strong></dd>
      ${status.reason && html`<dt>${status.state === 'blocked' ? 'Why' : 'Note'}</dt><dd class="pilotreason">${status.reason}</dd>`}
      <dt>Next search</dt><dd>${formatDate(status.next_search_at) || (status.interval_minutes ? everyText(status.interval_minutes) : 'Only when you press Search')}</dd>
      ${status.last_result && html`<dt>After the last search</dt><dd>${status.last_result}</dd>`}
      <dt>Started today</dt><dd>${status.started_today} of ${status.max_per_day}</dd>
      <dt>In the queue</dt><dd>${status.queued}</dd>
      <dt>Waiting for you</dt><dd>${waiting} ${waiting > 0 && html`<a href="#/inbox">Open “Needs you”</a>`}</dd></dl>
    ${status.enabled && html`<div class="row"><${ActionButton} busyText="Starting…" done="Search started" onAct=${async () => { await api.runAutopilot(); await reload(); }}>Search and start now<//></div>`}`;
}

function Limits({ settings }) {
  const { api, setSettings } = useApp();
  const draft = useDraft('autopilot', Object.fromEntries(LIMITS.map((key) => [key, settings[key]])));
  const s = draft.value;
  const put = (key) => (value) => draft.set({ [key]: value });
  async function save() {
    const sent = draft.current();
    const next = await api.saveSettings(sent);
    draft.clear(sent);
    setSettings(next);
  }
  return html`<form class="group" onSubmit=${(e) => e.preventDefault()} aria-labelledby="limits-head"><h2 id="limits-head">Limits</h2><div class="grid">
      <${NumberField} label="Lowest fit score" min=${0} max=${100} value=${s.autopilot_min_fit} onChange=${put('autopilot_min_fit')} hint="0 to 100. Claude scores each match against your resume." />
      <${NumberField} label="Most applications a day" min=${1} max=${50} value=${s.autopilot_max_per_day} onChange=${put('autopilot_max_per_day')} hint="Only ones that autopilot starts. Each uses Claude tokens." />
      <${NumberField} label="Most applications waiting for you at once" min=${1} max=${20} value=${s.max_parked} onChange=${put('max_parked')} hint="Each keeps a browser tab open. At this number nothing new starts until you reply to one." />
      <${NumberField} label="Give up on a reply after (hours)" min=${1} max=${720} value=${s.park_timeout_hours} onChange=${put('park_timeout_hours')} hint="The application is then cancelled. To go on, you apply again." /></div>
    <p class="hint">How often it searches, the daily token budget, dry run and Review or Auto are in <a href="#/settings">Settings</a>.</p>
    <${SaveBar} draft=${draft} label="Save limits" onSave=${save} /></form>`;
}

function Alert({ settings }) {
  const { api, setSettings } = useApp();
  const alerts = useLoad(() => api.notifications());
  const missing = alerts.data && !alerts.data.configured.length;
  const { toast } = useApp();
  return html`<section class="group" aria-labelledby="needs-head"><h2 id="needs-head">When it needs you</h2>
    <${Check} kind="switch" label="Send me a push when applications wait for me" checked=${settings.notify_needs_you}
      hint="At most one every 20 minutes. It holds the number, and one job title and company. Never a question or an answer."
      onChange=${async (on) => { try { setSettings(await api.saveSettings({ notify_needs_you: on })); } catch (error) { toast(error.message, 'error'); } }} />
    ${missing && html`<p class="note">Push alerts are not set up yet. Add ntfy or Telegram under <a href="#/settings">Settings</a>.</p>`}</section>`;
}

function Fact({ item, save }) {
  const [text, setText] = useState('');
  return html`<li><form onSubmit=${(e) => e.preventDefault()}>
    ${item.options.length ? html`<strong>${item.label}</strong><p class="hint">${item.hint}</p>`
      : html`<${TextField} label=${item.label} hint=${item.hint} value=${text} onChange=${setText} />`}
    <div class="row">${item.options.map((o) => html`<${ActionButton} key=${o} kind="small" busyText="Saving…" aria-label=${`Always answer ${o}: ${item.label}`} onAct=${() => save(item.key, o)}>Always answer “${o}”<//>`)}
      ${!item.options.length && html`<${ActionButton} type="submit" kind="small primary" busyText="Saving…" disabled=${!text.trim()} aria-label=${`Save: ${item.label}`} onAct=${() => save(item.key, text.trim())}>Save<//>`}
      <${ActionButton} kind="quiet small" aria-label=${`Ask me each time: ${item.label}`} onAct=${() => save(item.key, null)}>Ask me each time<//></div></form></li>`;
}

function Preflight() {
  const { api } = useApp();
  const load = useLoad(() => api.preflight());
  const save = async (key, value) => load.setData(await api.answerPreflight(key, value));
  return html`<section class="group" aria-labelledby="pre-head"><h2 id="pre-head">Before you start</h2>
    <p class="hint">Forms ask these all the time. Answer each once and Claude does not have to stop for it. Answers go to your profile or your saved answers.</p>
    <${Loaded} from=${load}>${(items) => {
      const open = items.filter((i) => !i.answered && !i.skipped);
      return html`<p class="precount" role="status">${open.length ? `${open.length} of ${items.length} still unanswered.` : 'Nothing is missing.'}</p>
        ${open.length > 0 && html`<ul class="preflight">${open.map((i) => html`<${Fact} key=${i.key} item=${i} save=${save} />`)}</ul>`}`;
    }}<//></section>`;
}

export function Autopilot() {
  const { api, settings, settingsLoad } = useApp();
  const status = useLoad(() => api.autopilot(), [], { topics: ['search', 'application'], pollMs: 15000 });
  return html`<div class="page narrow"><${PageHead} title="Autopilot">Finds matching jobs and starts the applications, so that you only answer what Claude can’t.<//>
    <${Loaded} from=${settingsLoad}>${() => html`
      <section class="group pilot" aria-label="Autopilot"><p class="does">${autopilotText(settings)}</p>
        <div><${Switch} settings=${settings} reload=${status.reload} /></div>
        <${Loaded} from=${status}>${(data) => html`<${Live} status=${data} reload=${status.reload} />`}<//></section>
      <${Preflight} />
      <${Limits} settings=${settings} />
      <${Alert} settings=${settings} />`}<//></div>`;
}
