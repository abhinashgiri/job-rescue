// REST client. Adds the X-JobRescue header to every state-changing request and
// turns every failure into an ApiError whose message can be shown to the user.

export class ApiError extends Error {
  constructor(message, status = 0, retryAfter = null) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.retryAfter = retryAfter; // the raw header, on 429 only
  }
}

/** FastAPI sends a string for app errors and a list for validation errors. */
export function errorMessage(payload, status, serverMode = false) {
  const detail = payload && typeof payload === 'object' ? payload.detail : undefined;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length) {
    return detail.map((item) => {
      if (!item || typeof item !== 'object') return String(item);
      const where = (Array.isArray(item.loc) ? item.loc : [])
        .filter((part) => part !== 'body' && part !== 'query').join(' ').replaceAll('_', ' ');
      const what = String(item.msg || 'is not valid');
      return where ? `${where}: ${what}` : what;
    }).join('; ');
  }
  if (status === 404) return 'Job Rescue could not find that. It may have been deleted.';
  return `The app returned an error (${status}). Check the ${serverMode ? 'server’s log' : 'terminal where Job Rescue is running'}.`;
}

export function queryString(params) {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params || {})) {
    if (value !== undefined && value !== null && value !== '') search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : '';
}

const OPEN_PATHS = ['/session', '/login']; // a 401 here is an answer, not the end of a session

/** `onUnauthorized` runs when a call finds that the session has ended (server mode). */
export function createApi(fetchImpl = (...args) => globalThis.fetch(...args), { serverMode = false, onUnauthorized = null } = {}) {
  async function request(method, path, { body, form, query } = {}) {
    const headers = { Accept: 'application/json' };
    const init = { method, headers };
    if (method !== 'GET') headers['X-JobRescue'] = '1';
    if (form) {
      init.body = form; // the browser sets the multipart boundary itself
    } else if (method !== 'GET' && method !== 'DELETE') {
      headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(body ?? {});
    }
    let response;
    try {
      response = await fetchImpl(`/api${path}${queryString(query)}`, init);
    } catch {
      throw new ApiError(`Job Rescue is not responding. Check ${serverMode ? 'your connection, and that the server is running' : 'that it is still running in your terminal'}.`, 0);
    }
    const text = await response.text();
    let payload = null;
    let parsed = true;
    if (text) {
      try { payload = JSON.parse(text); } catch { parsed = false; }
    }
    if (!response.ok) {
      if (response.status === 401 && !OPEN_PATHS.includes(path)) onUnauthorized?.();
      throw new ApiError(errorMessage(payload, response.status, serverMode), response.status,
        response.status === 429 ? response.headers.get('Retry-After') : null);
    }
    if (!parsed) throw new ApiError('The app sent a reply this page could not read.', response.status);
    return payload;
  }

  const get = (path, query) => request('GET', path, { query });
  const post = (path, body) => request('POST', path, { body });
  const put = (path, body) => request('PUT', path, { body });
  const del = (path) => request('DELETE', path);

  return {
    request,
    session: () => get('/session'),
    login: (password) => post('/login', { password }),
    logout: () => post('/logout'),
    health: () => get('/health'),
    settings: () => get('/settings'),
    saveSettings: (patch) => put('/settings', patch),
    saveKey: (key) => put('/settings/api-key', { api_key: key }),
    deleteKey: () => del('/settings/api-key'),
    testKey: () => post('/settings/test-key'),
    profile: () => get('/profile'),
    saveProfile: (profile) => put('/profile', profile),
    profileFromResume: (trackId) => post('/profile/from-resume', { track_id: trackId }),
    tracks: () => get('/tracks'),
    createTrack: (track) => post('/tracks', track),
    saveTrack: (id, track) => put(`/tracks/${id}`, track),
    deleteTrack: (id) => del(`/tracks/${id}`),
    uploadResume: (id, file) => {
      const form = new FormData();
      form.append('file', file);
      return request('POST', `/tracks/${id}/resume`, { form });
    },
    filters: () => get('/filters'),
    saveFilters: (filters) => put('/filters', filters),
    companies: () => get('/companies'),
    addCompany: (company) => post('/companies', company),
    setCompanyEnabled: (id, enabled) => put(`/companies/${id}`, { enabled }),
    enableCompanies: (ids, enabled) => post('/companies/enable', { ids, enabled }),
    deleteCompany: (id) => del(`/companies/${id}`),
    runSearch: () => post('/search/run'),
    searchStatus: () => get('/search/status'),
    jobs: (query) => get('/jobs', query),
    job: (id) => get(`/jobs/${id}`),
    setJobState: (id, state) => post(`/jobs/${id}/state`, { user_state: state }),
    setJobTrack: (id, trackId) => put(`/jobs/${id}/track`, { track_id: trackId }),
    scoreJob: (id) => post(`/jobs/${id}/score`),
    addJobUrl: (url, trackId) => post('/jobs/add-url', trackId ? { url, track_id: trackId } : { url }),
    apply: (id, body) => post(`/jobs/${id}/apply`, body),
    applyBatch: (jobIds, mode) => post('/jobs/apply-batch', { job_ids: jobIds, mode }),
    applications: (query) => get('/applications', query),
    recordApplication: (body) => post('/applications/manual', body),
    trackApplication: (id, patch) => put(`/applications/${id}/tracking`, patch),
    application: (id) => get(`/applications/${id}`),
    answerApplication: (id, answer, remember) => post(`/applications/${id}/answer`, { answer, remember }),
    resumeApplication: (id) => post(`/applications/${id}/resume`),
    submitApplication: (id) => post(`/applications/${id}/submit`),
    cancelApplication: (id) => post(`/applications/${id}/cancel`),
    focusApplication: (id) => post(`/applications/${id}/focus`),
    inbox: () => get('/inbox'),
    autopilot: () => get('/autopilot'),
    runAutopilot: () => post('/autopilot/run-now'),
    preflight: () => get('/preflight'),
    answerPreflight: (key, value) => post(`/preflight/${key}`, { value }),
    answers: () => get('/answers'),
    saveAnswer: (id, { question, answer, scope }) => put(`/answers/${id}`, { question, answer, scope }),
    deleteAnswer: (id) => del(`/answers/${id}`),
    accounts: () => get('/accounts'),
    revealAccount: (id) => post(`/accounts/${id}/reveal`),
    deleteAccount: (id) => del(`/accounts/${id}`),
    notifications: () => get('/notifications'),
    saveNotifications: (patch) => put('/notifications', patch),
    testNotifications: () => post('/notifications/test'),
    emailAccess: () => get('/email-access'),
    saveEmailAccess: (patch) => put('/email-access', patch),
    testEmailAccess: () => post('/email-access/test'),
    demoSubmissions: () => get('/demo/submissions'),
  };
}
