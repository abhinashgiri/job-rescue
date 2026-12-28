import {
  html, useApp, useLoad, useEffect, useRef, useState, useUid, PageHead, Loaded, Empty, ActionButton, SafeLink,
  TextField, TextArea, SelectField, Command,
} from '../ui.js';
import {
  formatPay, formatScore, formatAgo, formatNumber, statusInfo, applyModeInfo, searchLine, systemName, isActive, browserWords, localDay,
} from '../format.js';
import { safeUrl, linkUrl, linkSite } from '../url.js';
import { trackReady } from '../state.js';

const VIEWS = [['matches', 'Matches'], ['saved', 'Saved'], ['applied', 'Applied'], ['filtered', 'Filtered out'], ['hidden', 'Hidden'], ['all', 'All']];
const PAGE = 50;
const LIST_GAP_MS = 3000; // a search reports every company; the list follows at most this often
// Notes the server uses to mark a role the user set by hand; shown by the role selector instead.
const PINS = ['role chosen by you', 'added by hand'];
const EMPTY = {
  matches: ['No matches yet', 'Press Search now to read the job boards on your list. If a search has finished, look under Filtered out to see what your filters removed.'],
  saved: ['Nothing saved', 'Open a job and press Save to keep it here.'],
  applied: ['No applications yet', 'Jobs you apply to from this app show here.'],
  filtered: ['Nothing filtered out', 'Jobs that miss one of your filters show here, with the reason.'],
  hidden: ['Nothing hidden', 'Jobs you hide show here, so you can bring them back.'],
  all: ['No jobs yet', 'Press Search now, or add a job by its link.'],
};

export function StatusChip({ status }) {
  const { label, tone } = statusInfo(status);
  return html`<span class=${`status ${tone}`}>${label}</span>`;
}

function Score({ fit }) {
  const s = formatScore(fit);
  return html`<span class=${`score ${s.tone}`}>${s.score && html`<b>${s.score}</b>`}<span>${s.verdict}</span></span>`;
}

function SearchPanel({ status, onStarted }) {
  const { api } = useApp();
  const s = status.data;
  const running = Boolean(s?.running);
  const reading = running && s.phase === 'fetching';
  const counts = s && [
    !reading && [s.companies_done, `of ${formatNumber(s.companies_total)} companies`], [s.jobs_seen, 'roles read'], [s.jobs_new, 'new'],
    !reading && [running ? s.matched_so_far || 0 : s.jobs_matched, 'matched'], !reading && [s.jobs_scored, 'scored'],
  ].filter(Boolean);
  return html`<section class="search" aria-label="Search">
    <${ActionButton} kind="primary" disabled=${running} busyText="Starting…"
      onAct=${async () => { onStarted(await api.runSearch()); }}>${running ? 'Searching…' : 'Search now'}<//>
    <div class="searchinfo">
      <p role="status" aria-live=${reading ? 'off' : 'polite'}>${searchLine(s)}${!running && s?.finished_at ? ` ${formatAgo(s.finished_at)}` : ''}</p>
      ${running && html`<progress max=${Math.max(1, s.companies_total)} value=${s.companies_done} aria-label="Companies read"></progress>`}
      ${s && (running || s.finished_at) && html`<p class="counts">${counts.map(([n, text]) => html`<span key=${text}><b>${formatNumber(n)}</b> ${text}</span>`)}</p>`}
      ${s?.errors?.length > 0 && html`<details><summary>${s.errors.length === 1 ? '1 board had a problem' : `${s.errors.length} boards had a problem`}</summary>
        <ul>${s.errors.map((e, i) => html`<li key=${i}>${e}</li>`)}</ul></details>`}
      ${status.error && html`<p class="bad" role="alert">${status.error}</p>`}
    </div></section>`;
}

function AddByLink({ tracks, onClose }) {
  const { api } = useApp();
  const [url, setUrl] = useState('');
  const [track, setTrack] = useState('');
  async function add() {
    if (!safeUrl(url)) throw new Error('Paste the full address of the job page, starting with https://');
    const job = await api.addJobUrl(safeUrl(url), track ? Number(track) : null);
    onClose();
    location.hash = `#/jobs/${job.id}?view=all`;
  }
  return html`<form class="addbox" onSubmit=${(e) => e.preventDefault()} aria-label="Add a job by link"><div class="inline">
    <${TextField} wide type="url" label="Job page address" value=${url} placeholder="https://" onChange=${setUrl} />
    <${SelectField} label="Role" value=${track} onChange=${setTrack} options=${[['', 'Choose for me'], ...tracks.map((t) => [t.id, t.name])]} />
    <${ActionButton} type="submit" kind="primary" busyText="Reading the page…" done="Job added" onAct=${add}>Add job<//>
    <button type="button" class="btn quiet" onClick=${onClose}>Cancel</button></div></form>`;
}

function JobRow({ job, selected, href, picked, onPick }) {
  const busy = isActive(job.application_status);
  return html`<li><label class="pick" title=${busy ? 'An application is already in progress' : null}>
    <input type="checkbox" checked=${picked} disabled=${busy} aria-label=${`Select ${job.title} at ${job.company}`} onChange=${(e) => onPick(e.target.checked)} /></label><a class="job" href=${href} aria-current=${selected ? 'true' : null}>
    <span class="jobmain"><span class="jobtitle">${job.title}</span>
      <span class="jobwhere">${job.company}${job.location ? `, ${job.location}` : ''}</span>
      ${formatPay(job.pay) && html`<span class="jobpay">${formatPay(job.pay)}</span>`}
      <span class="jobmeta">${[job.track_name, job.first_seen_at && `found ${formatAgo(job.first_seen_at)}`, job.closed_at && 'closed'].filter(Boolean).join(', ')}</span></span>
    <span class="jobside"><${Score} fit=${job.fit} />${job.application_status && html`<${StatusChip} status=${job.application_status} />`}</span>
  </a></li>`;
}

/** What pressing Start will do, in the words of the current settings. */
function ModeNote({ mode, demoOnly }) {
  return html`<p class=${`mode ${mode.key}`}><strong>${mode.title}</strong>: ${mode.text}</p>
    <p>${demoOnly ? 'Accounts on the practice board are pretend ones.' : mode.key === 'dry' ? 'If a site requires an account, Claude asks you before creating a real one.' : 'If a site requires an account, Claude creates one with your profile email.'}</p>`;
}

const plural = (n, word) => `${n} ${word}${n === 1 ? '' : 's'}`;

function BatchPanel({ jobs, onClose, onDone }) {
  const { api } = useApp();
  const settings = useLoad(() => api.settings());
  const head = useRef(null);
  useEffect(() => { head.current?.focus(); }, []);
  return html`<section class="applypanel batch" aria-labelledby="batch-head">
    <h3 id="batch-head" tabindex="-1" ref=${head}>Apply to ${plural(jobs.length, 'job')}?</h3>
    <${Loaded} from=${settings}>${(s) => {
      const mode = applyModeInfo(s);
      return html`<${ModeNote} mode=${mode} demoOnly=${jobs.every((j) => j.ats === 'demo')} />
        <p>Claude works through them one at a time, each with the resume of the job’s role. Jobs without a resume, or that you already applied to, are skipped. Each application uses API credit.</p>
        <ul>${jobs.map((j) => html`<li key=${j.id}>${j.title}, ${j.company}</li>`)}</ul>
        <div class="row"><${ActionButton} kind="primary" busyText="Adding to the queue…" onAct=${async () => {
            onDone(await api.applyBatch(jobs.map((j) => j.id), s.apply_mode));
          }}>${mode.key === 'dry' ? `Start ${plural(jobs.length, 'dry run')}` : `Start ${plural(jobs.length, 'application')}`}<//>
          <button type="button" class="btn quiet" onClick=${onClose}>Not now</button>
          <a href="#/settings">Change the mode in Settings</a></div>`;
    }}<//></section>`;
}

function BatchResult({ result, names, onClose }) {
  const head = useRef(null);
  useEffect(() => { head.current?.focus(); }, []);
  const { queued, skipped } = result;
  return html`<section class="applypanel batchresult" aria-labelledby="result-head">
    <h3 id="result-head" tabindex="-1" ref=${head}>${plural(queued.length, 'application')} added to the queue${skipped.length ? `, ${skipped.length} skipped` : ''}</h3>
    ${skipped.length > 0 && html`<ul>${skipped.map((s) => html`<li key=${s.job_id}><strong>${names.get(s.job_id) || `Job ${s.job_id}`}</strong>: ${s.reason}</li>`)}</ul>`}
    <div class="row">${queued.length > 0 && html`<a class="btn" href="#/applications">Watch them in Applications</a>`}
      <button type="button" class="btn quiet" onClick=${onClose}>Close</button></div></section>`;
}

function ManualPanel({ job, onClose }) {
  const { api, hub } = useApp();
  const [day, setDay] = useState(localDay());
  const [notes, setNotes] = useState('');
  return html`<form class="applypanel" onSubmit=${(e) => e.preventDefault()} aria-label="Record an application you made yourself">
    <h3>Record an application you made yourself</h3>
    <p>Nothing is sent. The job goes into your Applications list so you can track it.</p>
    <${TextField} type="date" label="Date you applied" max=${localDay()} value=${day} onChange=${setDay} />
    <${TextArea} rows=${2} label="Notes" value=${notes} onChange=${setNotes} />
    <div class="row"><${ActionButton} kind="primary" busyText="Saving…" done="Recorded" onAct=${async () => {
        const app = await api.recordApplication({ job_id: job.id, applied_on: day || null, notes });
        hub.emit('application', { id: app.id });
        location.hash = `#/applications/${app.id}`;
      }}>Record it<//>
      <button type="button" class="btn quiet" onClick=${onClose}>Not now</button></div></form>`;
}

function ApplyPanel({ job, tracks, trackId, onClose, onRefused }) {
  const { api, health, serverMode, browserView } = useApp();
  const settings = useLoad(() => api.settings()); // read again now: the mode may have changed since the page opened
  const head = useRef(null);
  useEffect(() => { head.current?.focus(); }, []);
  const track = tracks.find((t) => t.id === Number(trackId));
  return html`<section class="applypanel" aria-labelledby="apply-head">
    <h3 id="apply-head" tabindex="-1" ref=${head}>Apply for this job?</h3>
    <${Loaded} from=${settings}>${(s) => {
      const mode = applyModeInfo(s);
      const blocked = !track ? 'Choose a role above first, so Claude knows which resume to use.'
        : !trackReady(track) ? 'This role has no resume yet.' : '';
      return html`<${ModeNote} mode=${mode} demoOnly=${job.ats === 'demo'} />
        ${track && trackReady(track) && html`<p>${browserWords({ serverMode, browserView }).apply} the resume “${track.resume_filename}”.</p>`}
        ${job.duplicate_warning ? html`<p class="note bad duplicate" role="alert">${job.duplicate_warning} Applying twice can count against you.</p>` : job.application_id && html`<p class="note">You already have an application for this job. Applying again starts a new one.</p>`}
        ${health && !health.playwright_ready && (serverMode ? html`<p class="note">The browser is not ready on the server. Check the server’s log.</p>` : html`<div class="note"><p>The browser is not installed yet. Run this once in a terminal:</p><${Command} text="python -m playwright install chromium" /></div>`)}
        ${blocked && html`<p class="note bad">${blocked} <a href="#/tracks">Open Roles and resumes</a></p>`}
        <div class="row"><${ActionButton} kind="primary" disabled=${Boolean(blocked)} busyText="Starting…" onAct=${async () => {
            const body = { track_id: Number(trackId), mode: s.apply_mode };
            try {
              const app = await api.apply(job.id, job.duplicate_warning ? { ...body, again: true } : body);
              location.hash = `#/applications/${app.id}`;
            } catch (error) {
              if (error.status === 409) onRefused(); // read the job again: the reason may be new
              throw error;
            }
          }}>${job.duplicate_warning ? 'Apply again anyway' : mode.key === 'dry' ? 'Start dry run' : 'Start application'}<//>
          <button type="button" class="btn quiet" onClick=${onClose}>Not now</button>
          <a href="#/settings">Change the mode in Settings</a></div>`;
    }}<//></section>`;
}

const Bullets = ({ title, items }) => (items?.length ? html`<div><h4>${title}</h4><ul>${items.map((x, i) => html`<li key=${i}>${x}</li>`)}</ul></div>` : null);

function JobDetail({ id, tracks, onChanged, back }) {
  const { api, toast, serverMode } = useApp();
  const load = useLoad(() => api.job(id), [id], { topics: ['jobs', 'application'], gapMs: LIST_GAP_MS });
  const [applying, setApplying] = useState(false);
  const [recording, setRecording] = useState(false);
  const [moving, setMoving] = useState(false);
  const head = useRef(null);
  const trackField = useUid('track');
  const loaded = Boolean(load.data);
  async function setRole(value) {
    setMoving(true);
    try {
      load.setData(await api.setJobTrack(id, value ? Number(value) : null));
      onChanged();
    } catch (error) { toast(error.message, 'error'); }
    setMoving(false);
  }
  // On a narrow window the list is replaced by this panel, so move focus into it.
  useEffect(() => { if (loaded && globalThis.matchMedia?.('(max-width: 1099px)').matches) head.current?.focus(); }, [loaded]);

  return html`<article class="detail" aria-label="Job">
    <a class="back" href=${back}>Back to the list</a>
    <${Loaded} from=${load}>${(job) => {
      const trackId = job.track_id ?? '';
      const pinned = job.track_id && job.filter_notes.some((note) => PINS.includes(note));
      const notes = job.filter_notes.filter((note) => !PINS.includes(note));
      const setState = (state) => async () => { load.setData(await api.setJobState(job.id, state)); onChanged(); };
      const active = isActive(job.application_status);
      const posting = linkUrl(job.url, serverMode);
      return html`
      <h2 tabindex="-1" ref=${head}>${job.title}</h2>
      <p class="where">${job.company}${job.department ? `, ${job.department}` : ''}</p>
      <dl class="facts">
        <dt>Place</dt><dd>${job.location || 'Not listed'}${job.remote && !/remote/i.test(job.location) ? ' (remote)' : ''}</dd>
        <dt>Base pay</dt><dd>${formatPay(job.pay) || job.fit?.pay_mentioned || 'Not listed'}</dd>
        <dt>Posted</dt><dd>${formatAgo(job.posted_at) || 'Date not listed'}</dd>
        <dt>Posting</dt><dd>${posting ? html`<${SafeLink} href=${job.url}>View on ${linkSite(posting)}<//>` : 'No web address'}${job.ats === 'demo' ? (posting.startsWith('/') ? ' (not a real employer)' : ' (practice board, not a real employer)') : job.ats !== 'other' ? ` (${systemName(job.ats)})` : ''}</dd>
      </dl>
      ${job.closed_at && html`<p class="note bad">Closed ${formatAgo(job.closed_at)}: this job left the company’s board, or you removed the company from your list.</p>`}
      <div class="resumepick"><label for=${trackField}>Role for this job (sets which resume is used)</label>
        <select id=${trackField} value=${trackId} disabled=${moving || !tracks.length} aria-describedby=${`${trackField}-hint`} onChange=${(e) => setRole(e.target.value)}>
          ${(trackId === '' || pinned) && html`<option value="" selected=${trackId === ''}>${trackId === '' ? 'Choose a role' : 'Match automatically'}</option>`}
          ${tracks.map((t) => html`<option key=${t.id} value=${t.id} selected=${t.id === Number(trackId)}>${t.name}${trackReady(t) ? ` (${t.resume_filename})` : ' (no resume)'}</option>`)}
        </select>${!tracks.length && html`<a href="#/tracks">Add a role first</a>`}
        <p class="hint" id=${`${trackField}-hint`}>${pinned ? 'You chose this role. Searches will not change it.' : trackId === '' ? 'The title matches none of your roles.' : 'Matched from the job title. Change it to use another resume.'}</p></div>
      ${applying && !active ? html`<${ApplyPanel} job=${job} tracks=${tracks} trackId=${trackId} onClose=${() => setApplying(false)} onRefused=${load.reload} />`
        : recording && !active ? html`<${ManualPanel} job=${job} onClose=${() => setRecording(false)} />` : html`
      <div class="row main">
        ${active
          ? html`<a class="btn primary" href=${`#/applications/${job.application_id}`}>Open the application</a>`
          : html`<button type="button" class="btn primary big" onClick=${() => setApplying(true)}>Apply</button>`}
        ${job.user_state === 'saved' ? html`<${ActionButton} onAct=${setState('new')} done="Removed from Saved">Unsave<//>`
          : html`<${ActionButton} onAct=${setState('saved')} done="Saved">Save<//>`}
        ${job.user_state === 'hidden' ? html`<${ActionButton} onAct=${setState('new')} done="Back in your lists">Unhide<//>`
          : html`<${ActionButton} onAct=${setState('hidden')} done="Hidden">Hide<//>`}
        ${!active && job.application_status !== 'submitted' && html`<button type="button" class="btn quiet" onClick=${() => setRecording(true)}>I applied myself</button>`}
        ${job.application_id && !active && html`<a href=${`#/applications/${job.application_id}`}>Last application: ${statusInfo(job.application_status).label}</a>`}
      </div>`}
      ${!job.passed_filters && job.filter_reasons.length > 0 && html`<section class="note bad"><${Bullets} title="Why it was filtered out" items=${job.filter_reasons} /></section>`}
      ${notes.length > 0 && html`<section class="note"><${Bullets} title="Worth checking" items=${notes} /></section>`}
      <section class="fit"><div class="fithead"><h3>Fit</h3><${Score} fit=${job.fit} />
        <${ActionButton} kind="small" disabled=${!job.track_id} busyText="Scoring…" onAct=${async () => { load.setData(await api.scoreJob(job.id)); onChanged(); }}>${job.fit ? 'Score again' : 'Score fit'}<//></div>
        ${job.fit ? html`<p>${job.fit.summary}</p><div class="twocol"><${Bullets} title="Strengths" items=${job.fit.strengths} /><${Bullets} title="Gaps" items=${job.fit.gaps} /></div>`
          : html`<p class="muted">${job.track_id ? 'Claude can compare this job with your resume and list strengths and gaps.'
            : 'Choose a role above, and Claude can compare this job with its resume.'}</p>`}</section>
      <section><h3>Job description</h3><div class="description">${job.description_text || 'The posting has no description text. Open it to read more.'}</div></section>`;
    }}<//></article>`;
}

export function Jobs({ route }) {
  const { api, memo, hub } = useApp();
  const view = VIEWS.some(([k]) => k === route.params.view) ? route.params.view : (memo.jobs?.view || 'matches');
  const [q, setQ] = useState(memo.jobs?.q || '');
  const [query, setQuery] = useState(memo.jobs?.q || '');
  const [track, setTrack] = useState(memo.jobs?.track || '');
  const [page, setPage] = useState(memo.jobs?.view === view ? memo.jobs?.page || 0 : 0);
  const [adding, setAdding] = useState(false);
  memo.jobs = { view, q, track, page };
  const [picked, setPicked] = useState(() => new Map()); // job id -> job; kept across pages of one list
  const [asking, setAsking] = useState(false);
  const [result, setResult] = useState(null);
  useEffect(() => { setPicked(new Map()); setAsking(false); }, [view]);
  const pick = (list, on) => setPicked((old) => {
    const next = new Map(old);
    list.forEach((job) => { if (on) next.set(job.id, job); else next.delete(job.id); });
    return next;
  });
  const chosen = [...picked.values()];

  const tracks = useLoad(() => api.tracks());
  const [searching, setSearching] = useState(false);
  const status = useLoad(() => api.searchStatus(), [], { topics: ['search'], pollMs: searching ? 4000 : 0 });
  useEffect(() => { setSearching(Boolean(status.data?.running)); }, [status.data?.running]);
  const jobs = useLoad(() => api.jobs({ view, q: query.trim(), track_id: track, limit: PAGE, offset: page * PAGE }),
    [view, query, track, page], { topics: ['jobs', 'application'], keep: true, gapMs: LIST_GAP_MS });
  useEffect(() => {
    if (q === query) return undefined;
    const timer = setTimeout(() => { setPage(0); setQuery(q); }, 300);
    return () => clearTimeout(timer);
  }, [q, query]);
  // The list must be current when a search ends, even if live updates are down.
  const finished = status.data?.finished_at || '';
  const lastFinished = useRef(null);
  useEffect(() => {
    if (!status.data) return;
    if (lastFinished.current !== null && finished && finished !== lastFinished.current) jobs.reload();
    lastFinished.current = finished;
  }, [finished, Boolean(status.data)]);
  const total = jobs.data?.total;
  useEffect(() => { if (total !== undefined && page > 0 && page * PAGE >= total) setPage(0); }, [total, page]);

  const trackList = tracks.data || [];
  const id = /^\d+$/.test(route.arg) ? route.arg : '';
  const listHref = `#/jobs?view=${view}`;
  return html`<div class=${`page jobs ${id ? 'open' : ''}`}>
    <${PageHead} title="Jobs" actions=${html`<button type="button" class="btn" aria-expanded=${adding ? 'true' : 'false'} onClick=${() => setAdding(!adding)}>Add a job by link</button>`} />
    <${SearchPanel} status=${status} onStarted=${status.setData} />
    ${adding && html`<${AddByLink} tracks=${trackList} onClose=${() => setAdding(false)} />`}
    ${tracks.error && html`<p class="note bad" role="alert">${tracks.error}</p>`}
    <nav class="views" aria-label="Job lists">${VIEWS.map(([key, text]) => html`<a key=${key} href=${`#/jobs?view=${key}`}
      aria-current=${key === view ? 'page' : null} onClick=${() => setPage(0)}>${text}</a>`)}</nav>
    <div class="split"><section class="list" aria-label="Job list">
      <div class="listtools"><${TextField} type="search" label="Search these jobs" value=${q} onChange=${setQ} />
        <${SelectField} label="Role" value=${track} onChange=${(v) => { setTrack(v); setPage(0); }} options=${[['', 'All roles'], ...trackList.map((t) => [t.id, t.name])]} /></div>
      ${result && html`<${BatchResult} result=${result.reply} names=${result.names} onClose=${() => setResult(null)} />`}
      <${Loaded} from=${jobs}>${(data) => (data.items.length ? html`
        <p class="muted total" role="status">${data.total === 1 ? '1 job' : `${formatNumber(data.total)} jobs`}</p>
        <div class="row picktools">
          <button type="button" class="btn primary small" disabled=${!chosen.length || asking} onClick=${() => { setResult(null); setAsking(true); }}>Apply to selected (${chosen.length})</button>
          <button type="button" class="btn small" onClick=${() => pick(data.items.filter((job) => !isActive(job.application_status)), true)}>Select all on this page</button>
          ${chosen.length > 0 && html`<button type="button" class="btn quiet small" onClick=${() => { setPicked(new Map()); setAsking(false); }}>Clear</button>`}</div>
        ${asking && chosen.length > 0 && html`<${BatchPanel} jobs=${chosen} onClose=${() => setAsking(false)} onDone=${(reply) => {
          setResult({ reply, names: new Map(chosen.map((job) => [job.id, `${job.title}, ${job.company}`])) });
          setPicked(new Map()); setAsking(false); hub.emit('application');
        }} />`}
        <ul class="joblist">${data.items.map((job) => html`<${JobRow} key=${job.id} job=${job} selected=${String(job.id) === id} picked=${picked.has(job.id)} onPick=${(on) => pick([job], on)} href=${`#/jobs/${job.id}?view=${view}`} />`)}</ul>
        ${data.total > PAGE && html`<div class="row pager"><button type="button" class="btn" disabled=${page === 0} onClick=${() => setPage(page - 1)}>Previous</button>
          <span>${page * PAGE + 1} to ${Math.min(data.total, (page + 1) * PAGE)}</span>
          <button type="button" class="btn" disabled=${(page + 1) * PAGE >= data.total} onClick=${() => setPage(page + 1)}>Next</button></div>`}`
        : query || track ? html`<${Empty} title="Nothing found"><p>No job in this list fits that search or role.</p><//>`
          : html`<${Empty} title=${EMPTY[view][0]}><p>${EMPTY[view][1]}</p><//>`)}<//>
    </section>
    ${id ? html`<${JobDetail} key=${id} id=${id} tracks=${trackList} onChanged=${jobs.reload} back=${listHref} />`
      : html`<aside class="detail blank"><p class="muted">Choose a job to read it here.</p></aside>`}</div>
  </div>`;
}
