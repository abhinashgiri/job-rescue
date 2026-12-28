import { html, useApp, useLoad, PageHead, Command, Problem } from '../ui.js';
import { setupProgress } from '../state.js';
import { KeyPanel } from '../key.js';
import { browserWords } from '../format.js';
import { SystemCheck } from './systemcheck.js';

function Step({ done, optional, title, children }) {
  return html`<li class=${`step ${done ? 'done' : ''}`}>
    <span class="tick" aria-hidden="true">${done ? '✓' : ''}</span>
    <div><h2>${title}<span class="stepstate">${done ? 'Done' : optional ? 'Optional' : 'To do'}</span></h2>${children}</div>
  </li>`;
}

export function Setup() {
  const app = useApp();
  const profile = useLoad(() => app.api.profile());
  const tracks = useLoad(() => app.api.tracks());
  const filters = useLoad(() => app.api.filters());
  const p = setupProgress({
    health: app.health, profile: profile.data, tracks: tracks.data, filters: filters.data, claudeTested: app.claudeTested,
  });
  const words = browserWords(app);
  const error = profile.error || tracks.error || filters.error;

  return html`<div class="page narrow">
    <${PageHead} title=${p.complete ? 'You’re set up' : 'Set up Job Rescue'}>
      Fill in your details once. After that you pick a job, press Apply, and Claude fills the form ${words.setup}.
    <//>
    ${error && html`<${Problem} message=${error} onRetry=${() => { profile.reload(); tracks.reload(); filters.reload(); }} />`}
    <ol class="steps">
      <${Step} done=${p.claude} title="Connect Claude"><${KeyPanel} /><//>
      <${Step} done=${p.profile} title="Fill in your profile">
        <p>Contact details, work history, pay and notice. Claude answers forms only from what you write here and in your resumes.</p>
        <a class="btn" href="#/profile">${p.profile ? 'Edit profile' : 'Fill in profile'}</a><//>
      <${Step} done=${p.tracks} title="Add a role and its resume">
        <p>One role for each kind of job you want, such as “Backend” or “Platform”, each with its own resume.</p>
        <a class="btn" href="#/tracks">${p.tracks ? 'Edit roles and resumes' : 'Add a role'}</a><//>
      <${Step} done=${p.filters} optional title="Set your filters">
        <p>Places, minimum pay, companies to skip. With no filters, every role that fits one of your resumes is shown.</p>
        <a class="btn" href="#/filters">Set filters</a><//>
      ${app.serverMode ? html`<${Step} done=${p.browser} title="The browser Claude uses">
        ${p.browser ? html`<p>The browser is ready on the server.</p>` : html`
          <p>The browser is not ready on the server. Check the server’s log.</p>
          <button type="button" class="btn" onClick=${app.refresh}>Check again</button>`}<//>`
      : html`<${Step} done=${p.browser} title="Install the browser Claude uses">
        ${p.browser ? html`<p>The browser is installed.</p>` : html`
          <p>Run this once in a terminal, in the Job Rescue folder. It downloads Chromium.</p>
          <${Command} text="python -m playwright install chromium" />
          <button type="button" class="btn" onClick=${app.refresh}>Check again</button>`}<//>`}
      <${Step} optional title="Try it on the practice board">
        <p>The app has a pretend job board built in. Apply there first to see how it works; nothing reaches a real employer.</p>
        <a class="btn" href="#/jobs">Find practice jobs</a>${' '}
        <a href="/demo/" target="_blank" rel="noopener noreferrer">Look at the practice board</a><//>
    </ol>
    <${SystemCheck} />
    <section class="limits" aria-labelledby="limits"><h2 id="limits">What this can and can’t do</h2>
      <ul>
        <li>It searches the public job boards of the companies on your list (12 systems, among them Greenhouse, Lever, Ashby and Workday), plus any posting you add by link.</li>
        <li>It does not search or automate LinkedIn, Naukri or Indeed.</li>
        <li>CAPTCHAs, email codes and consent boxes are handed to you.</li>
        <li>Some sites block automated browsers. When that happens, you apply there yourself.</li>
        ${app.serverMode && html`<li>On a server, job sites block automated browsers more often than from a home connection.</li>`}
      </ul></section>
  </div>`;
}
