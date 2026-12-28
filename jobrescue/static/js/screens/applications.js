import {
  html, useApp, useLoad, useEffect, useRef, useState, useUid, PageHead, Loaded, Empty, ActionButton, ConfirmButton, SafeLink,
  Check, TextArea, TextField, SelectField, SaveBar, useDraft,
} from '../ui.js';
import { StatusChip } from './jobs.js';
import { formatDate, formatAgo, formatNumber, isActive, outcomeText, sourceLabel, applyModeInfo, asText, browserWords, VIEW_OFF_TEXT,
  STAGES, formatDay, followUpDue, filterApplications, queuePositions, isByHand, tokenCount, formatCost, recentCost, originLabel } from '../format.js';
import { screenshotUrl } from '../url.js';
import { concernsApplication } from '../state.js';

function Shot({ name, large }) {
  const src = screenshotUrl(name);
  if (!src) return null;
  return html`<a class=${`shot ${large ? 'large' : ''}`} href=${src} target="_blank" rel="noopener noreferrer">
    <img src=${src} loading="lazy" alt="Screenshot of the form. Opens larger in a new tab." /></a>`;
}

function FilledTable({ fields }) {
  return html`<div class="tablewrap" tabindex="0" role="region" aria-label="What Claude filled in"><table class="filled">
    <thead><tr><th scope="col">Field</th><th scope="col">Answer</th><th scope="col">Where it came from</th></tr></thead>
    <tbody>${fields.map((f, i) => html`<tr key=${i} class=${f.source === 'generated' ? 'generated' : ''}>
      <th scope="row">${f.label}</th><td class="pre">${f.value}</td><td>${sourceLabel(f.source)}</td></tr>`)}</tbody></table></div>`;
}

/** Raises this application's browser tab when there is something to do or see in it. */
export function useShowTab(id, pending) {
  const { api } = useApp();
  const key = pending && pending.kind !== 'answer' ? `${id}:${pending.kind}:${pending.prompt}` : '';
  useEffect(() => { if (key) api.focusApplication(id).catch(() => {}); }, [key]); // the step can be done without it
}

function rememberHint(pending, settings) {
  if (pending.sensitive) {
    return settings?.consent_reuse === 'same_wording'
      ? 'Claude will not ask you this again, here or on any site that uses exactly these words. You can delete it under Answers.'
      : 'Claude will not ask you this again on this site. You can delete it under Answers.';
  }
  return String(pending.remember_scope || '').startsWith('company:')
    ? 'Used only for applications to this employer, because the answer can be different for another one. You can change it under Answers.'
    : 'Claude uses it the next time a form asks. You can change it under Answers.';
}

export function AnswerCard({ app, pending, act }) {
  const [text, setText] = useState('');
  const { settings } = useApp();
  const canRemember = pending.remember_scope !== '';
  const [remember, setRemember] = useState(canRemember && !pending.sensitive);
  const group = useUid('q');
  return html`
    <h2 id="turn">${pending.sensitive ? 'Only you can agree to this' : 'Claude has a question'}</h2>
    ${pending.sensitive
      ? html`<p>The form asks for your consent or a legal statement. Read it before you answer.</p><blockquote id=${group}>${pending.prompt}</blockquote>`
      : html`<p class="question" id=${group}>${pending.prompt}</p>`}
    ${pending.field_label && html`<p class="muted">Field on the form: ${pending.field_label}</p>`}
    <${Shot} name=${pending.screenshot} />
    ${pending.options.length > 0 && html`<div class="options" role="group" aria-labelledby=${group}>
      ${pending.options.map((o, i) => html`<button type="button" key=${i} class="btn option" aria-pressed=${text === o ? 'true' : 'false'} onClick=${() => setText(o)}>${o}</button>`)}</div>`}
    <${TextArea} rows=${2} label=${pending.options.length ? 'Or write your own answer' : 'Your answer'} value=${text} onChange=${setText} />
    ${canRemember && html`<${Check} label="Remember this answer" checked=${remember} onChange=${setRemember} hint=${rememberHint(pending, settings)} />`}
    <div class="row"><${ActionButton} kind="primary" busyText="Sending…" disabled=${!text.trim()}
      onAct=${async () => { await act((api) => api.answerApplication(app.id, text.trim(), remember)); setText(''); }}>Send answer<//></div>`;
}

export function ActionNeeded({ app, pending, act }) {
  const { serverMode, browserView } = useApp();
  const words = browserWords({ serverMode, browserView });
  return html`<h2 id="turn">${words.action}</h2>
    <p class="question pre">${pending.prompt}</p>
    ${!serverMode ? html`<p class="muted">Use the Chromium window Job Rescue opened, not this one. Claude waits until you press the button.</p>`
      : browserView ? html`<p class="muted">Claude waits until you press Continue.</p>`
        : html`<p class="muted">The browser view is off, so you cannot do this step here. Continue only if you finished this step somewhere else. Otherwise cancel, and apply on the employer’s site yourself.</p>`}
    <${Shot} name=${pending.screenshot} />
    <div class="row"><${ActionButton} kind="primary" busyText="Continuing…" onAct=${() => act((api) => api.resumeApplication(app.id))}>${words.proceed}<//></div>`;
}

export function SubmitCard({ app, pending, act }) {
  const words = browserWords(useApp());
  const written = app.filled.filter((f) => f.source === 'generated').length;
  return html`<h2 id="turn">Read this before it goes out</h2>
    <p class="pre">${pending.prompt}</p>
    ${written > 0 && html`<p class="note">${written === 1 ? 'One answer was' : `${written} answers were`} written by Claude and marked below. Check that ${written === 1 ? 'it is' : 'they are'} true.</p>`}
    ${app.filled.length > 0 ? html`<${FilledTable} fields=${app.filled} />` : html`<p class="note bad">No list of filled fields came with this form. ${words.check}</p>`}
    <${Shot} name=${pending.screenshot} large />
    ${app.dry_run && html`<p class="note">Dry run is on for this application, so the final submit will not be pressed.</p>`}
    <div class="row"><${ActionButton} kind="primary big" busyText="Submitting…" onAct=${() => act((api) => api.submitApplication(app.id))}>Submit application<//>
      <${ActionButton} busyText="Stopping…" onAct=${() => act((api) => api.cancelApplication(app.id))}>Don’t submit<//></div>`;
}

/**
 * The agent's own browser, live. Drawn from fixed values and a stable key: a remount
 * would drop the connection. A second viewer replaces the first.
 */
export function BrowserView({ queued }) {
  const { browserView, health } = useApp();
  if (!health) return null;
  if (!browserView) return html`<p class="note viewoff">${VIEW_OFF_TEXT}</p>`;
  return html`<section class="browserview" aria-labelledby="view-head">
    <div class="viewhead"><h2 id="view-head">Browser view</h2>
      <a href="/browser/" target="_blank" rel="noopener noreferrer">Open in a new tab</a></div>
    <p class="muted">${queued ? 'This application has not started, so the view may show another one or nothing.' : 'It shows in one place at a time: opening it elsewhere disconnects it here.'}</p>
    <iframe src="/browser/" title="The browser Claude is using"></iframe></section>`;
}

const KIND = { status: 'Status', tool: '', note: 'Note', question: 'Asked you', answer: 'You answered', error: 'Problem', screenshot: 'Screenshot' };
function Timeline({ events }) {
  const list = [...events].reverse();
  return html`<section class="timeline"><h2>What happened</h2>
    ${list.length ? html`<p class="muted">Newest first.</p><ol>${list.map((e, i) => html`<li key=${e.id ?? `i${i}`} class=${`ev-${/^[a-z]+$/.test(e.kind) ? e.kind : 'note'}`}>
      <time datetime=${e.ts} title=${formatDate(e.ts)}>${e.ts && !Number.isNaN(Date.parse(e.ts)) ? new Date(e.ts).toLocaleTimeString() : ''}</time>
      <div>${KIND[e.kind] && html`<strong>${KIND[e.kind]}</strong> `}<span>${e.message}</span><${Shot} name=${e.screenshot} /></div></li>`)}</ol>`
      : html`<p class="muted">Nothing yet. Steps show here as Claude works.</p>`}</section>`;
}

const TRACKED = ['stage', 'next_step', 'follow_up_on', 'notes'];
function Tracker({ app, onSaved }) {
  const { api } = useApp();
  const saved = Object.fromEntries(TRACKED.map((key) => [key, app[key] || '']));
  // The draft holds only the edited fields, so a stage changed elsewhere meanwhile is not undone.
  const draft = useDraft(`tracking-${app.id}`, {});
  const t = Object.fromEntries(TRACKED.map((key) => [key, draft.value[key] ?? saved[key]]));
  const put = (key) => (value) => draft.set({ [key]: value === saved[key] ? undefined : value });
  async function save() {
    const sent = draft.current();
    await api.trackApplication(app.id, sent);
    await onSaved();
    draft.clear(sent);
  }
  return html`<form class="group tracker" onSubmit=${(e) => e.preventDefault()} aria-labelledby="tracker-head">
    <h2 id="tracker-head">What happens next</h2>
    ${app.status === 'submitted' && html`<${SelectField} label="Stage" value=${t.stage} options=${STAGES} onChange=${put('stage')}
      hint=${app.stage_updated_at ? `Last changed ${formatAgo(app.stage_updated_at)}.` : ''} />`}
    <div class="grid"><${TextField} label="Next step" maxlength="500" value=${t.next_step} placeholder="For example: send work samples" onChange=${put('next_step')} />
      <${TextField} type="date" label="Follow up on" value=${t.follow_up_on} onChange=${put('follow_up_on')} hint=${followUpDue(app) ? 'This follow-up is due.' : ''} />
      <${TextArea} rows=${3} label="Notes" value=${t.notes} onChange=${put('notes')} hint="Only for you. Claude does not read them." /></div>
    <${SaveBar} draft=${draft} label="Save tracking" onSave=${save} /></form>`;
}

function Detail({ id }) {
  const { api, hub, serverMode } = useApp();
  const [live, setLive] = useState(true);
  const load = useLoad(() => api.application(id), [id], {
    topics: ['application'], when: (hint) => concernsApplication(hint, id), pollMs: live ? 5000 : 0,
  });
  const app = load.data;
  const status = app?.status;
  useEffect(() => { if (status) setLive(isActive(status)); }, [status]);
  useShowTab(id, app?.pending);
  const card = useRef(null);
  const pendingKey = app?.pending ? `${app.status}:${app.pending.kind}:${app.pending.prompt}` : '';
  useEffect(() => { if (pendingKey) card.current?.scrollIntoView?.({ block: 'nearest' }); }, [pendingKey]);

  async function act(call) {
    await call(api);
    await load.reload(); // the reply has no events, so read the full record
    hub.emit('application', { id });
  }

  return html`<div class="page">
    <a class="back always" href="#/applications">All applications</a>
    <${Loaded} from=${load}>${(a) => {
      const active = isActive(a.status);
      const mode = applyModeInfo({ dry_run: a.dry_run, apply_mode: a.mode });
      const Card = { answer: AnswerCard, action: ActionNeeded, submit: SubmitCard }[a.pending?.kind];
      const waiting = active && a.pending && Card;
      return html`<${PageHead} title=${a.job?.title || `Application ${a.id}`}
          actions=${active && !(waiting && a.pending.kind === 'submit') && html`<${ConfirmButton} confirm="Cancel application" done="Application cancelled"
            onAct=${() => act((x) => x.cancelApplication(a.id))}>Cancel<//>`}>
          ${a.job?.company}${a.job?.location ? `, ${a.job.location}` : ''}<//>
        <div class="appstate"><span role="status"><${StatusChip} status=${a.status} /></span>
          <span>${isByHand(a) ? 'Recorded by hand' : html`<strong>${mode.title}</strong>: ${mode.text}`}</span>
          ${originLabel(a) && html`<span>${originLabel(a)}</span>`}
          <a href=${`#/jobs/${a.job_id}?view=all`}>Job details</a>
          ${a.job?.url && html`<${SafeLink} href=${a.job.url}>Open the posting<//>`}</div>
        ${waiting && html`<section ref=${card} class=${`turn ${a.pending.sensitive ? 'sensitive' : ''}`} aria-labelledby="turn">
          <${Card} key=${pendingKey} app=${a} pending=${a.pending} act=${act} /></section>`}
        ${serverMode && active && html`<${BrowserView} key="view" queued=${a.status === 'queued'} />`}
        ${!active && html`<section class=${`outcome ${a.status}`}>${!isByHand(a) && html`<p><strong>${outcomeText(a)}</strong></p>`}
          ${a.error && html`<p class="pre bad">${a.error}</p>`}${a.summary && html`<p class="pre">${a.summary}</p>`}
          <div class="row">${a.status === 'filled_not_submitted' && a.dry_run && html`<a class="btn" href="#/settings">Open Settings</a>`}
            ${a.status !== 'submitted' && html`<a class="btn" href=${`#/jobs/${a.job_id}?view=all`}>Go to the job to apply again</a>`}</div></section>`}
        ${!active && html`<${Tracker} app=${a} onSaved=${() => act(async () => {})} />`}
        ${a.filled.length > 0 && a.pending?.kind !== 'submit' && html`<details class="filledbox" open=${!active}><summary>What Claude filled in (${a.filled.length})</summary><${FilledTable} fields=${a.filled} /></details>`}
        <${Timeline} events=${a.events} />
        <p class="muted usage">Started ${formatDate(a.started_at) || 'not yet'}. ${!isByHand(a) && html`${formatNumber(a.steps)} steps, ${formatNumber((a.input_tokens || 0) + (a.cache_read_tokens || 0))} tokens read, ${formatNumber(a.output_tokens)} written.
          <span class="cost">${formatCost(a.estimated_cost) ? ` ${formatCost(a.estimated_cost).replace(/^./, (c) => c.toUpperCase())} (estimate from token counts; your Claude Console has the real figure).` : ' No cost estimate for this model.'}</span>`}</p>`;
    }}<//></div>`;
}

function Practice() {
  const { api } = useApp();
  const list = useLoad(() => api.demoSubmissions(), [], { topics: ['application'] });
  const rows = (fields) => (Array.isArray(fields) ? fields.map((f, i) => [String(i + 1), f]) : Object.entries(fields || {}));
  return html`<div class="page narrow"><a class="back always" href="#/applications">All applications</a>
    <${PageHead} title="What the practice board received">This is what an employer would see. Use it to check Claude’s work before you apply for real.<//>
    <${Loaded} from=${list}>${(data) => (data.length ? data.map((s) => html`<section class="received" key=${s.id}>
        <h2>${s.job_slug}</h2><p class="muted">${formatDate(s.created_at)}</p>
        <dl class="facts">${rows(s.fields).map(([k, v]) => html`<dt key=${`k${k}`}>${k}</dt><dd key=${`v${k}`} class="pre">${asText(v) || 'Empty'}</dd>`)}
          ${rows(s.files).map(([k, v]) => html`<dt key=${`fk${k}`}>File: ${k}</dt><dd key=${`fv${k}`}>${asText(v)}</dd>`)}</dl></section>`)
      : html`<${Empty} title="Nothing received yet"><p>A dry run never presses the final submit, so nothing arrives here while dry run is on. Turn it off in Settings and apply to a practice job.</p><//>`)}<//></div>`;
}

const STAGE_FILTERS = [['', 'All'], ['due', 'Follow-up due'], ['none', 'Not submitted'], ...STAGES];

function StagePicker({ app }) {
  const { api, hub, toast } = useApp();
  const [busy, setBusy] = useState(false);
  async function change(event) {
    const select = event.target;
    setBusy(true);
    try {
      await api.trackApplication(app.id, { stage: select.value });
      hub.emit('application', { id: app.id });
    } catch (error) {
      select.value = app.stage;
      toast(error.message, 'error');
    }
    setBusy(false);
  }
  return html`<select value=${app.stage} disabled=${busy} aria-label=${`Stage of ${app.job?.title || `application ${app.id}`}`} onChange=${change}>
    ${STAGES.map(([key, label]) => html`<option key=${key} value=${key} selected=${key === app.stage}>${label}</option>`)}</select>`;
}

function Row({ app: a, place }) {
  const due = followUpDue(a);
  return html`<tr><th scope="row"><a href=${`#/applications/${a.id}`}>${a.job?.title || `Application ${a.id}`}</a><span class="sub">${a.job?.company}</span></th>
    <td><${StatusChip} status=${a.status} />${place && html`<span class="sub queueplace">${place === 1 ? 'Next in the queue' : `Number ${place} in the queue`}</span>`}
      ${a.dry_run && html`<span class="sub">Dry run</span>`}${isByHand(a) && html`<span class="sub">Recorded by hand</span>`}
      ${a.origin === 'autopilot' && html`<span class="sub">Autopilot</span>`}</td>
    <td>${a.status === 'submitted' && html`<${StagePicker} app=${a} />`}${a.next_step && html`<span class="sub">${a.next_step}</span>`}
      ${a.follow_up_on && html`<span class=${`sub ${due ? 'due' : ''}`}>${due ? 'Follow-up due' : 'Follow up'} ${formatDay(a.follow_up_on)}</span>`}</td>
    <td title=${formatDate(a.started_at)}>${formatAgo(a.started_at)}</td>
    <td class="num">${!isByHand(a) && html`${formatNumber(tokenCount(a))}<span class="sub">${tokenCount(a) > 0 && (formatCost(a.estimated_cost) || 'no estimate')}</span>`}</td></tr>`;
}

function Spend({ list }) {
  const { total, count, unknown } = recentCost(list);
  if (!count) return null;
  return html`<p class="muted spend">${count > unknown ? html`Last 30 days: <strong>${formatCost(total)}</strong> for ${count - unknown === 1 ? '1 application' : `${count - unknown} applications`} (estimate from token counts; your Claude Console has the real figure). Fit scores are not included.` : 'Last 30 days: no cost estimate for the models used.'}
    ${count > unknown && unknown > 0 && ` ${unknown} more used a model without a known price.`}</p>`;
}

export function Applications({ route }) {
  const { applications, memo } = useApp();
  const [q, setQ] = useState(memo.applications?.q || '');
  const [stage, setStage] = useState(memo.applications?.stage || '');
  memo.applications = { q, stage };
  if (route.arg === 'practice') return html`<${Practice} />`;
  if (/^\d+$/.test(route.arg)) return html`<${Detail} key=${route.arg} id=${route.arg} />`;
  const actions = html`<a href="/api/applications/export.csv" download>Download as CSV</a> <a href="#/applications/practice">What the practice board received</a>`;
  return html`<div class="page"><${PageHead} title="Applications" actions=${actions}>Claude works on one application at a time. While one waits for you, the next one starts.<//>
    <${Loaded} from=${applications}>${(list) => {
      if (!list.length) return html`<${Empty} title="No applications yet"><p>Open a job and press Apply. You can watch each step here.</p><a class="btn" href="#/jobs">Go to jobs</a><//>`;
      const places = queuePositions(list);
      const shown = filterApplications(list, { q, stage });
      const due = list.filter((a) => followUpDue(a)).length;
      return html`<${Spend} list=${list} />
        ${due > 0 && stage !== 'due' && html`<p class="note followups">${due === 1 ? '1 follow-up is due.' : `${due} follow-ups are due.`} <button type="button" class="linkish" onClick=${() => { setStage('due'); setQ(''); }}>Show ${due === 1 ? 'it' : 'them'}</button></p>`}
        <div class="listtools apptools"><${TextField} type="search" label="Search applications" value=${q} onChange=${setQ} />
          <${SelectField} label="Show" value=${stage} onChange=${setStage} options=${STAGE_FILTERS} /></div>
        ${shown.length ? html`<div class="tablewrap" tabindex="0" role="region" aria-label="Applications"><table>
          <thead><tr><th scope="col">Job</th><th scope="col">Status</th><th scope="col">Stage and next step</th><th scope="col">Started</th><th scope="col" class="num">Tokens and cost</th></tr></thead>
          <tbody>${shown.map((a) => html`<${Row} key=${a.id} app=${a} place=${places.get(a.id)} />`)}</tbody></table></div>`
          : html`<${Empty} title="Nothing found"><p>No application fits that search or stage.</p><//>`}`;
    }}<//></div>`;
}
