import {
  html, useApp, useLoad, useDraft, useState, PageHead, Loaded, SaveBar, ActionButton,
  TextField, TextArea, NumberField, ChipsField,
} from '../ui.js';
import { mergeProfileDraft, trackReady, PROFILE_DEFAULTS } from '../state.js';
import { asText } from '../format.js';

const LABELS = {
  first_name: 'First name', last_name: 'Last name', email: 'Email', phone: 'Phone', address_line: 'Address',
  city: 'City', state: 'State', postal_code: 'Postal code', country: 'Country', linkedin_url: 'LinkedIn',
  github_url: 'GitHub', portfolio_url: 'Portfolio or website', current_company: 'Current company',
  current_title: 'Current title', years_experience: 'Years of experience', work_authorization: 'Work authorization',
  willing_to_relocate: 'Willing to relocate', notice_period: 'Notice period', current_ctc: 'Current pay',
  expected_ctc: 'Expected pay', education: 'Education', experience: 'Work history', skills: 'Skills',
  gender: 'Gender', disability_status: 'Disability status', veteran_status: 'Veteran status',
  ethnicity: 'Ethnicity', extra_facts: 'Extra facts', cover_letter: 'Default cover letter',
};
const EDUCATION = { school: '', degree: '', field: '', start_year: null, end_year: null, grade: '' };
const EXPERIENCE = { company: '', title: '', location: '', start: '', end: '', summary: '' };

function Group({ title, hint, children, stack }) {
  return html`<fieldset class="group"><legend>${title}</legend>
    ${hint && html`<p class="hint">${hint}</p>`}<div class=${stack ? 'stack' : 'grid'}>${children}</div></fieldset>`;
}

function Entries({ items, blank, name, onChange, children }) {
  const update = (index, patch) => onChange(items.map((item, i) => (i === index ? { ...item, ...patch } : item)));
  return html`${items.map((item, i) => html`<div class="entry" key=${i} role="group" aria-label=${`${name} ${i + 1}`}>
      <div class="grid">${children(item, (patch) => update(i, patch))}</div>
      <button type="button" class="btn quiet small" aria-label=${`Remove ${name} ${i + 1}`}
        onClick=${() => onChange(items.filter((_, j) => j !== i))}>Remove</button>
    </div>`)}
    <button type="button" class="btn" onClick=${() => onChange([...items, { ...blank }])}>Add ${name}</button>`;
}

function conflictText(key, value) {
  if (key === 'education') return value.map((e) => [e.degree, e.school].filter(Boolean).join(', ')).join('; ');
  if (key === 'experience') return value.map((e) => [e.title, e.company].filter(Boolean).join(', ')).join('; ');
  return asText(value);
}

function Form({ saved, onSaved }) {
  const { api, refresh } = useApp();
  const tracks = useLoad(() => api.tracks());
  const draft = useDraft('profile', saved);
  const [review, setReview] = useState(null);
  const p = { ...PROFILE_DEFAULTS, ...draft.value };
  const field = (key, props = {}) => html`<${TextField} key=${key} label=${LABELS[key]} value=${p[key]}
    onChange=${(v) => draft.set({ [key]: v })} ...${props} />`;

  async function fill(track) {
    const parsed = await api.profileFromResume(track.id);
    const result = mergeProfileDraft(draft.current(), parsed);
    draft.set(result.merged);
    setReview({ ...result, name: track.name });
  }
  function resolve(conflict, take) {
    if (take) draft.set({ [conflict.key]: conflict.draft });
    setReview({ ...review, conflicts: review.conflicts.filter((c) => c.key !== conflict.key) });
  }
  async function save() {
    const sent = draft.current();
    const next = await api.saveProfile(sent);
    draft.clear(sent);
    setReview(null);
    onSaved(next);
    refresh();
  }
  const ready = (tracks.data || []).filter(trackReady);

  return html`<form onSubmit=${(e) => e.preventDefault()}>
    <section class="fillbox"><h2>Fill from a resume</h2>
      <p>${ready.length ? 'Claude reads the resume and fills the empty fields below. Nothing is saved until you press Save profile.'
        : html`Upload a resume under <a href="#/tracks">Roles and resumes</a> and Claude can fill this form for you.`}</p>
      <div class="row">${ready.map((t) => html`<${ActionButton} key=${t.id} busyText="Reading resume…" onAct=${() => fill(t)}>Fill from resume: ${t.name}<//>`)}</div>
      <div role="status">${review && html`<p class="note">${review.filled.length
        ? `From the ${review.name} resume: ${review.filled.map((k) => LABELS[k]).join(', ')}. Read them before you save.`
        : `The ${review.name} resume had nothing new for the empty fields.`}</p>`}</div>
      ${review?.conflicts.length > 0 && html`<div class="conflicts"><h3>The resume says something different</h3>
        ${review.conflicts.map((c) => html`<div class="conflict" key=${c.key}><strong>${LABELS[c.key]}</strong>
          <p>Yours: ${conflictText(c.key, c.current)}</p><p>Resume: ${conflictText(c.key, c.draft)}</p>
          <div class="row"><button type="button" class="btn small" onClick=${() => resolve(c, false)}>Keep mine</button>
          <button type="button" class="btn small" onClick=${() => resolve(c, true)}>Use the resume’s</button></div></div>`)}</div>`}
    </section>
    <${Group} title="Contact">
      ${field('first_name', { autocomplete: 'given-name' })}${field('last_name', { autocomplete: 'family-name' })}
      ${field('email', { type: 'email', autocomplete: 'email', hint: 'Used for applications and for accounts Claude creates on employer sites.' })}
      ${field('phone', { type: 'tel', autocomplete: 'tel', hint: 'With country code.' })}
      ${field('address_line', { wide: true })}${field('city')}${field('state')}${field('postal_code')}${field('country')}<//>
    <${Group} title="Links">
      ${field('linkedin_url', { type: 'url' })}${field('github_url', { type: 'url' })}${field('portfolio_url', { type: 'url' })}<//>
    <${Group} title="Work">
      ${field('current_company')}${field('current_title')}
      <${NumberField} label=${LABELS.years_experience} step="0.5" value=${p.years_experience} onChange=${(v) => draft.set({ years_experience: v })} />
      ${field('willing_to_relocate', { hint: 'For example: Yes, within India.' })}
      ${field('work_authorization', { wide: true, hint: 'For example: Indian citizen; no sponsorship needed in India.' })}<//>
    <${Group} title="Pay and notice">
      ${field('current_ctc', { hint: 'For example: INR 28 LPA.' })}${field('expected_ctc')}
      ${field('notice_period', { hint: 'For example: 60 days.' })}<//>
    <${Group} title="Work history" stack>
      <${Entries} items=${p.experience} blank=${EXPERIENCE} name="job" onChange=${(experience) => draft.set({ experience })}>
        ${(item, set) => html`<${TextField} label="Company" value=${item.company} onChange=${(company) => set({ company })} />
          <${TextField} label="Title" value=${item.title} onChange=${(title) => set({ title })} />
          <${TextField} label="Location" value=${item.location} onChange=${(location) => set({ location })} />
          <${TextField} label="Start" hint="For example: 2023-07" value=${item.start} onChange=${(start) => set({ start })} />
          <${TextField} label="End" hint="Leave empty if this is your job now." value=${item.end} onChange=${(end) => set({ end })} />
          <${TextArea} label="What you did" rows=${3} value=${item.summary} onChange=${(summary) => set({ summary })} />`}<//><//>
    <${Group} title="Education" stack>
      <${Entries} items=${p.education} blank=${EDUCATION} name="education" onChange=${(education) => draft.set({ education })}>
        ${(item, set) => html`<${TextField} label="School" value=${item.school} onChange=${(school) => set({ school })} />
          <${TextField} label="Degree" value=${item.degree} onChange=${(degree) => set({ degree })} />
          <${TextField} label="Field of study" value=${item.field} onChange=${(f) => set({ field: f })} />
          <${NumberField} label="Start year" value=${item.start_year} onChange=${(start_year) => set({ start_year })} />
          <${NumberField} label="End year" value=${item.end_year} onChange=${(end_year) => set({ end_year })} />
          <${TextField} label="Grade" value=${item.grade} onChange=${(grade) => set({ grade })} />`}<//><//>
    <${Group} title="Skills" stack><${ChipsField} label="Skills" value=${p.skills} onChange=${(skills) => draft.set({ skills })} /><//>
    <${Group} title="Voluntary self-identification"
      hint="Employers may ask these, and you never have to answer. An empty field means “ask me each time”. You can also write “Prefer not to say”.">
      ${field('gender')}${field('ethnicity')}${field('disability_status')}${field('veteran_status')}<//>
    <${Group} title="Extra facts" stack hint="True statements Claude may use as they are, one in each box. For example: I have a valid passport.">
      ${p.extra_facts.map((fact, i) => html`<div class="factrow" key=${i}>
        <input type="text" aria-label=${`Fact ${i + 1}`} value=${fact}
          onInput=${(e) => draft.set({ extra_facts: p.extra_facts.map((f, j) => (j === i ? e.target.value : f)) })} />
        <button type="button" class="btn quiet small" aria-label=${`Remove fact ${i + 1}`}
          onClick=${() => draft.set({ extra_facts: p.extra_facts.filter((_, j) => j !== i) })}>Remove</button></div>`)}
      <button type="button" class="btn" onClick=${() => draft.set({ extra_facts: [...p.extra_facts, ''] })}>Add a fact</button><//>
    <${Group} title="Cover letter" stack><${TextArea} label=${LABELS.cover_letter} rows=${8} value=${p.cover_letter}
      hint="Claude may adapt this lightly to a job. You see the final text before anything is submitted in Review mode."
      onChange=${(cover_letter) => draft.set({ cover_letter })} /><//>
    <${SaveBar} draft=${draft} label="Save profile" onSave=${save} />
  </form>`;
}

export function Profile() {
  const { api } = useApp();
  const profile = useLoad(() => api.profile());
  return html`<div class="page narrow">
    <${PageHead} title="Profile">Claude fills applications only from this page, your resumes and your saved answers.
      Anything missing, it asks you.<//>
    <${Loaded} from=${profile}>${(data) => html`<${Form} saved=${data} onSaved=${profile.setData} />`}<//>
  </div>`;
}
