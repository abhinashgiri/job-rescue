// "Needs you": every application that waits for the user, one after the other.
import { html, useApp, useLoad, useEffect, useRef, useState, PageHead, Loaded, Empty, ConfirmButton } from '../ui.js';
import { AnswerCard, ActionNeeded, SubmitCard, BrowserView, useShowTab } from './applications.js';
import { applyModeInfo, formatAgo, statusInfo } from '../format.js';

const CARDS = { answer: AnswerCard, action: ActionNeeded, submit: SubmitCard };
const jobName = (app) => [app.job?.title || `Application ${app.id}`, app.job?.company].filter(Boolean).join(' at ');

function Item({ app, act }) {
  const { serverMode } = useApp();
  const { pending } = app;
  const box = useRef(null);
  const first = useRef(true);
  const key = `${app.id}:${pending.kind}:${pending.prompt}`;
  useShowTab(app.id, pending);
  useEffect(() => { // the next one took the place of the one just answered
    if (first.current) { first.current = false; return; }
    box.current?.focus();
  }, [key]);
  const Card = CARDS[pending.kind];
  const mode = applyModeInfo({ dry_run: app.dry_run, apply_mode: app.mode });
  return html`<section class=${`turn ${pending.sensitive ? 'sensitive' : ''}`} tabindex="-1" ref=${box} aria-labelledby="turn">
      <div class="inboxjob"><strong>${jobName(app)}</strong><span class="muted">${mode.title}. Started waiting ${formatAgo(app.updated_at)}. <a href=${`#/applications/${app.id}`}>See everything</a></span></div>
      <${Card} key=${key} app=${app} pending=${pending} act=${act} />
      ${pending.kind !== 'submit' && html`<div class="row"><${ConfirmButton} confirm="Cancel application" done="Application cancelled" onAct=${() => act((api) => api.cancelApplication(app.id))}>Cancel this application<//></div>`}</section>
    ${serverMode && pending.kind !== 'answer' && html`<${BrowserView} key="view" />`}`;
}

export function Inbox() {
  const { api, hub } = useApp();
  const inbox = useLoad(() => api.inbox(), [], { topics: ['application'], pollMs: 10000 });
  const [chosen, setChosen] = useState(null);
  const shown = useRef(null);
  async function act(call) {
    await call(api);
    setChosen(null);
    await inbox.reload();
    hub.emit('application', {});
  }
  return html`<div class="page"><${PageHead} title="Needs you">Applications that wait for you. Claude goes on with others meanwhile, and with these as soon as you reply.<//>
    <${Loaded} from=${inbox}>${(data) => {
      const list = data.filter((a) => a.pending && CARDS[a.pending.kind]);
      if (!list.length) return html`<${Empty} title="Nothing needs you"><p>When Claude has a question, needs you in the browser or has a form ready to send, it shows here.</p><a class="btn" href="#/jobs">Go to jobs</a><//>`;
      // New ones joining the list must not pull away the one being answered.
      const app = list.find((a) => a.id === (chosen ?? shown.current)) || list[0];
      shown.current = app.id;
      return html`<p class="total" role="status">${list.length === 1 ? '1 application waits for you.' : `${list.length} applications wait for you. The next one shows after each reply.`}</p>
        ${list.length > 1 && html`<ul class="waitlist">${list.map((a) => html`<li key=${a.id}><button type="button" class="btn" aria-current=${a.id === app.id ? 'true' : null} onClick=${() => setChosen(a.id)}>
          ${jobName(a)}<span class="sub">${statusInfo(a.status).label}</span></button></li>`)}</ul>`}
        <${Item} app=${app} act=${act} />`;
    }}<//></div>`;
}
