// The "System check" card on the setup screen: the app tries out its own parts.
import { html, useApp, useLoad, useState, ActionButton, Check, Problem } from '../ui.js';
import { formatAgo } from '../format.js';

const WORDS = { ok: ['OK', 'good'], warn: ['Look at this', 'claude'], fail: ['Failed', 'bad'], skipped: ['Skipped', ''] };

/** One sentence on what to do about a failed check. */
export function whatToDo(id, serverMode = false) {
  if (id.startsWith('source-')) return 'Try again later. If it keeps failing, search for jobs with a company on another board, and add single jobs by link.';
  const [local, hosted] = {
    data: ['Free some disk space, and make sure this account may write to the data folder.', 'Check that the volume is attached at /data and is not full, then redeploy.'],
    secrets: ['Unlock the system keychain, then run the check again.', 'Check that the volume at /data can be written to, then redeploy.'],
    'claude-call': ['Check the API key, your credit balance and the chosen model in Settings.'],
    'browser-installed': ['Run “python -m playwright install chromium” in the Job Rescue folder.', 'Redeploy the image; it brings the browser with it.'],
    'browser-launch': ['Close any browser window Job Rescue left open, then run “python -m playwright install chromium” again.', 'Redeploy the image, and give the server about 2 GB of memory.'],
    'browser-view': ['Restart Job Rescue.', 'Restart the server; the browser view starts with it.'],
    'practice-run': ['Fix the browser checks above first, then run the check again.'],
    'practice-run-claude': ['Fix the checks above first, then run the check again.'],
  }[id] || ['Run the check again.'];
  return (serverMode && hosted) || local;
}

function Result({ check, serverMode }) {
  const [word, kind] = WORDS[check.status] || [String(check.status), ''];
  return html`<li><p><span class=${`status ${kind}`}>${word}</span>${' '}<strong>${check.title}</strong></p>
    ${check.detail && html`<p class="muted">${check.detail}</p>`}
    ${check.status === 'fail' && html`<p><strong>What to do:</strong> ${whatToDo(check.id, serverMode)}</p>`}</li>`;
}

function Verdict({ report }) {
  if (report.running) return html`<p>Checking${report.current ? `: ${report.current}` : ''}…</p>`;
  if (!report.started_at) return html`<p class="muted">Not run yet.</p>`;
  const failed = report.checks.filter((c) => c.status === 'fail').length;
  const when = formatAgo(report.finished_at || report.started_at);
  if (report.interrupted) return html`<p>The last check (${when}) was cut off before it finished.</p>`;
  return html`<p>Last run ${when}: ${failed ? `${failed} ${failed === 1 ? 'check' : 'checks'} failed.` : 'nothing failed.'}</p>`;
}

export function SystemCheck() {
  const { api, serverMode } = useApp();
  const [live, setLive] = useState(false);
  // Polling covers events lost while the stream reconnects.
  const load = useLoad(() => api.request('GET', '/system-check'), [], { topics: ['system-check'], pollMs: live ? 5000 : 0 });
  const report = load.data;
  const running = Boolean(report?.running);
  if (running !== live) setLive(running);
  const [options, setOptions] = useState({ include_sources: true, include_browser: true, include_claude: false });
  const box = (key, label, hint) => html`<${Check} label=${label} hint=${hint} checked=${options[key]}
    onChange=${(on) => setOptions((all) => ({ ...all, [key]: on }))} />`;
  const run = async () => { await api.request('POST', '/system-check', { body: options }); await load.reload(); };

  return html`<section class="limits systemcheck" aria-labelledby="systemcheck"><h2 id="systemcheck">System check</h2>
    <p>Tries out each part of the app ${serverMode ? 'on the server' : 'on this computer'} and shows what works. Nothing is sent to an employer, and your profile and resumes are not used.</p>
    ${box('include_sources', 'Job boards', 'Reads one company on each board.')}
    ${box('include_browser', 'Browser', 'Opens it and fills in a practice application.')}
    ${box('include_claude', 'Also test Claude (uses a few tokens)', 'With the browser ticked, Claude also fills in a practice form, which uses more tokens than a single question.')}
    <p><${ActionButton} disabled=${running} busyText="Starting…" onAct=${run}>${running ? 'Check is running' : 'Run system check'}<//></p>
    ${load.error && html`<${Problem} message=${load.error} onRetry=${load.reload} />`}
    ${report && html`<div role="status"><${Verdict} report=${report} /></div>
      ${report.checks.length > 0 && html`<ul class="checkresults">${report.checks.map((check) => html`<${Result} key=${check.id} check=${check} serverMode=${serverMode} />`)}</ul>`}`}
  </section>`;
}
