import {
  html, useApp, useLoad, useDraft, useState, useRef, useUid, PageHead, Loaded, Empty, ActionButton, ConfirmButton,
  TextField, TextArea, ChipsField,
} from '../ui.js';
import { trackReady } from '../state.js';

const BLANK = { name: '', title_keywords: [], exclude_keywords: [], notes: '' };
const ACCEPT = '.pdf,.docx,.txt,.md';
const input = ({ name, title_keywords, exclude_keywords, notes }) => ({ name, title_keywords, exclude_keywords, notes });

function Editor({ track, onDone, onChange }) {
  const { api, toast, refresh } = useApp();
  const draft = useDraft(track ? `track-${track.id}` : 'track-new', track ? input(track) : BLANK);
  const file = useRef(null);
  const fileId = useUid('file');
  const t = draft.value;
  async function save() {
    const sent = draft.current();
    if (!sent.name.trim()) throw new Error('Give the role a name.');
    const chosen = file.current?.files?.[0];
    const saved = track ? await api.saveTrack(track.id, sent) : await api.createTrack(sent);
    draft.clear(sent);
    if (chosen) {
      try { await api.uploadResume(saved.id, chosen); }
      catch (error) { toast(`The role was saved, but the resume was not: ${error.message}`, 'error'); }
    }
    await onChange();
    refresh();
    onDone();
  }
  return html`<form class="editor" onSubmit=${(e) => e.preventDefault()} aria-label=${track ? `Edit ${track.name}` : 'New role'}>
    <div class="grid">
      <${TextField} wide label="Role name" value=${t.name} placeholder="Backend" onChange=${(name) => draft.set({ name })} />
      <${ChipsField} label="Words in the job title" value=${t.title_keywords} placeholder="backend, software engineer"
        hint="A job belongs to this role when its title has any of these. Left empty on a new role, its name is used." onChange=${(title_keywords) => draft.set({ title_keywords })} />
      <${ChipsField} label="Words that rule a title out" value=${t.exclude_keywords} placeholder="frontend, intern"
        onChange=${(exclude_keywords) => draft.set({ exclude_keywords })} />
      <${TextArea} label="Notes for Claude" rows=${3} value=${t.notes}
        hint="What matters to you in this role. Used for the fit score and for filling forms." onChange=${(notes) => draft.set({ notes })} />
      ${!track && html`<div class="field wide"><label for=${fileId}>Resume</label>
        <input id=${fileId} ref=${file} type="file" accept=${ACCEPT} /><p class="hint">PDF, Word (.docx) or plain text, up to 10 MB.</p></div>`}
    </div>
    <div class="row"><${ActionButton} type="submit" kind="primary" busyText="Saving…" done="Role saved" onAct=${save}>Save role<//>
      <button type="button" class="btn quiet" onClick=${() => { draft.clear(); onDone(); }}>Cancel</button></div>
  </form>`;
}

function TrackItem({ track, onChange }) {
  const { api, toast, refresh } = useApp();
  const [editing, setEditing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const picker = useRef(null);
  const ready = trackReady(track);
  async function upload(e) {
    const chosen = e.target.files[0];
    e.target.value = '';
    if (!chosen) return;
    setUploading(true);
    try {
      await api.uploadResume(track.id, chosen);
      toast('Resume uploaded');
      await onChange();
      refresh();
    } catch (error) { toast(error.message, 'error'); }
    setUploading(false);
  }
  if (editing) return html`<li class="track"><${Editor} track=${track} onChange=${onChange} onDone=${() => setEditing(false)} /></li>`;
  return html`<li class="track">
    <div class="trackhead"><h2>${track.name}</h2><div class="row">
      <button type="button" class="btn small" aria-label=${`Edit ${track.name}`} onClick=${() => setEditing(true)}>Edit</button>
      <${ConfirmButton} label=${`Delete ${track.name}`} confirm="Delete role and resume" done="Role deleted"
        onAct=${async () => { await api.deleteTrack(track.id); await onChange(); refresh(); }}>Delete<//></div></div>
    <dl class="facts">
      <dt>Titles with</dt><dd>${track.title_keywords.join(', ') || 'No words set, so no job is matched to this role automatically'}</dd>
      ${track.exclude_keywords.length > 0 && html`<dt>But not</dt><dd>${track.exclude_keywords.join(', ')}</dd>`}
      ${track.notes && html`<dt>Notes</dt><dd class="pre">${track.notes}</dd>`}
      <dt>Resume</dt><dd>${ready
        ? html`<a href=${`/api/tracks/${track.id}/resume`} target="_blank" rel="noopener noreferrer">${track.resume_filename || 'Open resume'}</a>`
        : html`<strong class="warn">No resume yet. Claude can’t apply for this role until you add one.</strong>`}</dd>
    </dl>
    <input ref=${picker} type="file" accept=${ACCEPT} hidden onChange=${upload} aria-label=${`Resume file for ${track.name}`} />
    <button type="button" class=${`btn ${ready ? '' : 'primary'}`} disabled=${uploading} onClick=${() => picker.current.click()}>
      ${uploading ? 'Uploading…' : ready ? 'Replace resume' : 'Upload resume'}</button>
    ${ready && html`<details class="preview"><summary>See the text Claude reads</summary>
      ${track.resume_text ? html`<pre>${track.resume_text}</pre>`
        : html`<p class="note bad">No text could be read from this file. If it is a scan, upload a version with selectable text.</p>`}</details>`}
  </li>`;
}

export function Tracks() {
  const { api, drafts } = useApp();
  const tracks = useLoad(() => api.tracks());
  const [adding, setAdding] = useState(drafts.has('track-new'));
  const add = html`<button type="button" class="btn primary" onClick=${() => setAdding(true)}>Add role</button>`;
  return html`<div class="page narrow">
    <${PageHead} title="Roles and resumes" actions=${!adding && add}>One role for each kind of job you want. Each has its own resume, and Claude uploads the one that matches the job.<//>
    ${adding && html`<${Editor} onChange=${tracks.reload} onDone=${() => setAdding(false)} />`}
    <${Loaded} from=${tracks}>${(list) => (list.length
      ? html`<ul class="tracks">${list.map((t) => html`<${TrackItem} key=${t.id} track=${t} onChange=${tracks.reload} />`)}</ul>`
      : !adding && html`<${Empty} title="No roles yet"><p>Add the first kind of job you want and upload the resume for it.</p><//>`)}<//>
  </div>`;
}
