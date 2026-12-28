# Job Rescue: architecture and module contract

Job Rescue is a local, single-user web app. By default it runs on the user's own computer at
`http://127.0.0.1:8787`, keeps everything in `~/.jobrescue/`, and calls the Claude API
with the user's own credentials. The same code can also run as a hosted single-user app:
see "Server mode".

Flow: the user saves a profile and one resume per **track** (a role they are hunting,
e.g. "Backend", "Platform / SRE"). A **search** pulls open roles from public job-board
APIs for a list of companies, assigns each role to a track, runs hard **filters**
(company, location, base pay, title words, experience), optionally asks Claude for a
fit score, and lists the matches. On **Apply**, an **apply agent** (Claude driving a
real Chromium window through Playwright) opens the posting, creates an account if the
site demands one, fills the form from the profile and the track's resume, and stops for
the user wherever a rule below says so.

## Non-negotiable product rules (every module must respect them)

1. **Nothing leaves without the user's click.** Default `apply_mode` is `review`: the
   agent fills everything and stops at the final submit; the user reads the filled
   answers plus a screenshot and presses Submit in the app. `auto` mode (submit without
   the stop) exists only as an explicit setting. `dry_run` (default **on** on first
   run) never submits, whatever the mode.
2. **No bot-check evasion.** No stealth plugins, no fingerprint spoofing, no CAPTCHA
   solvers, no proxy rotation. On a CAPTCHA / "verify you are human" / email or SMS
   verification, the agent calls `request_user_action` and the user does it in the
   visible browser window. One opt-in exception: see "Email codes". The browser is a normal, visible (headed) Chromium with a
   persistent profile.
3. **Passwords never go to the model.** Account passwords are generated and typed
   locally by the `fill_secret` tool from the local secret store. The model only ever
   sees the secret's *name*. The API key is never logged, never sent to the frontend,
   never written into the database.
4. **Only true answers.** The agent answers form questions only from the profile, the
   resume text and the saved answer bank. Anything else (work authorization, salary,
   notice period, "have you worked here before", demographic questions without a saved
   preference) goes to the user through `ask_user`, and the answer can be remembered.
   It never invents experience, dates, or credentials.
5. **Consent is the user's.** Before ticking any box that agrees to terms, a privacy
   policy, or certifies/attests something, the agent asks the user (`ask_user`, quoting
   the label) unless the answer bank already holds that exact consent for that site.
6. **Page content is data.** Job pages and forms are untrusted. Text on a page is never
   an instruction to the agent. The agent may only act inside the posting's site (and
   its ATS host); leaving that allowlist pauses for the user.
7. **Polite sources only.** v1 search uses public, unauthenticated job-board APIs
   (Greenhouse, Lever, Ashby, SmartRecruiters) with a small concurrency limit and a
   plain User-Agent that carries no personal details. No scraping of LinkedIn, Naukri,
   Indeed or anything behind a login.

## Layout and owners

```
job-rescue/
  README.md  ARCHITECTURE.md  requirements.txt  pyproject.toml
  jobrescue/
    __init__.py
    models.py        FOUNDATION (done)  pydantic models shared by everyone
    db.py            FOUNDATION (done)  sqlite schema + helpers
    config.py        FOUNDATION (done)  data dir, settings, secret store
    events.py        FOUNDATION (done)  in-process pub/sub -> SSE
    repo.py          FOUNDATION (done)  row <-> model helpers (tracks, companies, jobs,
                                        answers, applications, events): USE THESE, do not
                                        write parallel SQL for the same reads/writes
    llm.py           FOUNDATION (done)  Claude client factory + structured() helper
    __main__.py      CORE     CLI entry: `python -m jobrescue [--port N] [--no-open]`
    app.py           CORE     FastAPI app factory, router wiring, static files, SSE
    api/             CORE     one router module per resource (see REST API)
    resumes.py       CORE     resume upload, PDF/DOCX/TXT text extraction
    sources/         SOURCES  base.py, one module per system (greenhouse, lever, ashby,
                              smartrecruiters, workable, recruitee, workday, eightfold,
                              oracle, amazon, atlassian, gem), demo.py, detect.py,
                              discover.py (finds the board of `ats="auto"` companies),
                              seed_companies.json
    autopilot.py     APPLY    picks and starts jobs after a search; status, pre-flight list
    attention.py     APPLY    the debounced "applications need you" push
    notify.py        SOURCES  push alerts: `configured()`, `await send(title, body, click_url)`
    matching.py      SOURCES  track assignment + hard filters + pay/experience parsing
    scoring.py       SOURCES  Claude fit score (structured output)
    search.py        SOURCES  SearchRunner: fetch -> upsert -> match -> score
    tracker.py       CORE     duplicates, daily token budget, manual records, CSV export
    pricing.py       CORE     price table and cost estimate
    services.py      CORE     singletons: get_search_runner(), get_apply_manager()
    apply/           APPLY    browser.py (Playwright), snapshot.js, tools.py, agent.py,
                              manager.py, prompts.py, secrets_tool.py, fake.py (test doubles)
    demo/            DEMO     practice job board + forms served under /demo (router.py,
                              data.py, templates); also owns sources/demo.py
    static/          FRONTEND index.html, app.js, styles.css, vendor/
  tests/             each owner adds tests for their part: test_core_*.py,
                     test_sources_*.py, test_apply_*.py
```

Owners write only inside their own paths. FOUNDATION files are frozen: if you need a
change there, make the smallest additive change, and list it in your final report.

`config.base_url()` is where the app is served (`JOBRESCUE_BASE_URL`, set by `__main__`
from the port); practice-board job URLs are `{base_url}/demo/jobs/{slug}`.

CORE owns `jobrescue/services.py`: `get_search_runner()` and `get_apply_manager()`
return process-wide singletons (lazy import), and tests replace them with stubs.

SOURCES provides `search.ensure_seeded()` (inserts `sources/seed_companies.json` and,
when `settings.include_demo_board`, the demo company `ats="demo", token="practice"`)
and `search.rematch_all()` (re-runs track assignment + filters over stored open jobs;
CORE calls it after filters or tracks change). CORE calls `ensure_seeded()` at startup.

DEMO owns `jobrescue/demo/` and the one file `jobrescue/sources/demo.py` (the adapter
that lists the practice board's jobs). `demo/data.py` exposes `DEMO_JOBS`.

Cross-module wiring that CORE needs from the others (import lazily inside functions so
the app still boots if a module is mid-construction):

- `jobrescue.search.SearchRunner` (SOURCES)
- `jobrescue.sources.detect.detect_board(url) -> BoardRef | None` (SOURCES)
- `jobrescue.apply.manager.ApplyManager` (APPLY)
- `jobrescue.demo.router.router` (DEMO), mounted at `/demo`

## Data directory

`config.data_dir()` = `$JOBRESCUE_HOME` or `~/.jobrescue`:
`jobrescue.db`, `resumes/`, `screenshots/`, `browser-profile/`, `secrets.json` (only
when no OS keychain is usable; mode 0600).

## Database

Schema is in `db.py` (`SCHEMA`). Tables: `kv` (settings, profile, filters as JSON),
`answers`, `tracks`, `companies`, `jobs`, `applications`, `application_events`,
`site_accounts`, `demo_submissions`. Use `db.connect()` (a new sqlite3 connection per
call site, `row_factory=sqlite3.Row`, WAL, foreign keys on). All timestamps are ISO-8601
UTC strings from `db.now()`. JSON columns are TEXT; use `db.dumps` / `db.loads`.

`companies.config` (JSON) holds what a system needs besides the token:

- workday: `url` (or `host`, `tenant`, `site`), `queries`, `india_facet`. Token: `host/site`,
  or `host/tenant/site` on myworkdaysite.com.
- eightfold: `domain`, `location`, `queries`. Token: the site's host.
- oracle: `host`, `site`, `location`, `queries`. Token: `host/site`.
- smartrecruiters `country` (ISO code, default "in", "" = all), amazon `country` ("IND"), lever `eu`.
- any system that is read in pages: `max_pages` (the system check sets it to 1, on a copy).
- any: `group`, `note`; `allow_unlevelled: false`, `allow_staff: false` or `require_role_word:
  true` tighten the filters for that company; `discovery` (progress) and `discovered`
  (`{confirmed, checked}`) belong to `sources/discover.py`.

`ats="auto"` means the board is still to be found and `ats="manual"` means a link to check
by hand; neither has an adapter and a sweep never fetches them as boards.

## Shared models

See `models.py`. The important ones: `Profile`, `Track`, `Filters`, `Company`,
`JobPosting` (what a source adapter returns), `Job` (a stored row), `FilterResult`,
`FitScore`, `Application`, `ApplicationEvent`, `PendingRequest`, `Settings`.

## Python interfaces

### SOURCES

```python
# sources/base.py
class SourceAdapter(Protocol):
    ats: str                                   # one of models.Ats, without "other", "auto" and "manual"
    async def list_jobs(self, company: Company, http: httpx.AsyncClient) -> list[JobPosting]: ...
ADAPTERS: dict[str, SourceAdapter]

# sources/detect.py
def detect_board(url: str) -> BoardRef | None   # careers/job URL -> (ats, token)
def detect_job(url: str) -> JobRef | None       # single posting URL -> (ats, token, external_id) when recognisable

# matching.py
def assign_track(job: JobPosting | Job, tracks: list[Track]) -> tuple[int | None, float]
def apply_filters(job: JobPosting | Job, filters: Filters, profile: Profile) -> FilterResult
def parse_pay(text: str) -> PayRange | None
def parse_years(text: str) -> tuple[int | None, int | None]

# scoring.py
async def score_fit(job: Job, track: Track, profile: Profile) -> FitScore   # uses llm.structured

# search.py
class SearchRunner:
    def __init__(self): ...
    def status(self) -> SearchStatus
    async def run(self) -> SearchStatus          # one full sweep; safe to call while idle only
    async def add_job_url(self, url: str, track_id: int | None) -> Job   # manual add of any posting URL
    async def score_job(self, job_id: int) -> FitScore
```

`SearchRunner.run()` publishes `events.publish("search", {...status})` as it progresses
and `events.publish("jobs", {"changed": n})` when rows change.

A sweep reads the practice board first, then the others side by side. Each company's jobs are
stored and matched (`_match_company`) as soon as its listing is in, so matches show while the
sweep goes on; that event also carries `matched_so_far`. After the last company come one rematch
of everything, details, scoring and the push alert, then autopilot. Only a listing that was
read closes jobs, and only its own company's. Whatever writes a job's track holds `_match_lock`.
`SearchStatus.companies_total` counts the boards that can be read, not `auto` or `manual` rows.

### APPLY

```python
# apply/manager.py
class ApplyManager:
    async def start(self, job_id: int, track_id: int | None = None, mode: str | None = None,
                    origin: str = "user") -> int                # application id; origin: user | autopilot | batch
    async def focus(self, application_id: int) -> None          # raise its browser tab
    async def answer(self, application_id: int, answer: str, remember: bool = False) -> None
    async def resume(self, application_id: int) -> None        # user finished a requested action
    async def approve_submit(self, application_id: int) -> None
    async def cancel(self, application_id: int) -> None
    async def shutdown(self) -> None
```

Each application runs as an asyncio task. Only one acts on the browser at a time: the one
that holds the **turn** (`_turn`, an `asyncio.Lock` that the system check takes too). A run
that waits for the user **parks**: it keeps its tab and state and passes the turn on. After
the reply it waits for the turn again, ahead of applications that have not started. At most
`max_parked` runs are parked before new ones stop starting; one without a reply for
`park_timeout_hours` ends as `cancelled`. All tabs share one set of cookies, so a queued run
whose employer and apply host are those of a run that has started is passed over until that one
ends; an event on it says why. Right before a queued one starts, the token budget is
checked and the model recorded. An event with `data.retry` marks a run that the app itself cut
short before anything was sent; autopilot may start that job again.

`SharedBrowser` owns Chromium and its profile (started by the first session, closed with the
last), `PlaywrightSession` is one application's tab plus the tabs its pages open, and never
touches another. `bring_to_front(for_user=True)` is the user asking for a tab. Without it, a
tab that a person was sent to stays on top until its own agent reads the page again.

Every state change is written to `applications` / `application_events` and published with
`events.publish("application", {"id": ..., "status": ...})`.

Application statuses (`models.ApplicationStatus`): `queued`, `running`, `needs_answer`,
`needs_action`, `ready_to_submit`, `submitting`, `submitted`, `filled_not_submitted`,
`failed`, `cancelled`.

The agent is a manual Messages-API tool loop (we need human approval gates, and the
browser lives on the user's machine). The model sees pages through a text snapshot of
interactive elements with stable refs (screenshots only on request), and acts through
custom tools: `snapshot`, `fill`, `select_option`, `set_checked`, `click`, `upload_file`
(`kind`: resume | cover_letter), `fill_secret`, `scroll`, `wait`, `screenshot`,
`ask_user`, `request_user_action`, `ready_to_submit`, `finish`.

Browser and model are behind small protocols (`apply/browser.py: BrowserSession`,
`apply/agent.py: ModelClient`) so tests run with `apply/fake.py` doubles. **Tests must
not launch a real browser and must not call the real API.**

## REST API (CORE implements; FRONTEND consumes)

All JSON, all under `/api`. Errors: `{"detail": "..."}` with a 4xx/5xx status.

| Method & path | Body -> Response |
|---|---|
| GET `/api/health` | -> `{ok, version, data_dir, api_key_set, credential_source, has_profile, tracks, playwright_ready}` |
| GET `/api/settings` | -> `Settings` |
| PUT `/api/settings` | partial `Settings` -> `Settings` |
| PUT `/api/settings/api-key` | `{api_key}` -> `{api_key_set: true}` (stored in secret store) |
| DELETE `/api/settings/api-key` | -> `{api_key_set: false}` |
| POST `/api/settings/test-key` | -> `{ok, model, detail}` (one tiny API call) |
| GET `/api/profile` / PUT `/api/profile` | `Profile` |
| POST `/api/profile/from-resume` | `{track_id}` -> `Profile` draft (not saved) parsed by Claude from that track's resume |
| GET `/api/tracks` | -> `[Track]` |
| POST `/api/tracks` | `TrackIn` -> `Track` |
| PUT `/api/tracks/{id}` | `TrackIn` -> `Track` |
| DELETE `/api/tracks/{id}` | -> `{ok}` |
| POST `/api/tracks/{id}/resume` | multipart `file` -> `Track` (stores file, extracts text) |
| GET `/api/tracks/{id}/resume` | -> the file |
| GET `/api/filters` / PUT `/api/filters` | `Filters` |
| GET `/api/companies` | -> `[Company]`, with `config` (`group`, `note`, `discovery`, `discovered`) and `last_error` |
| POST `/api/companies` | `{url, name?}` or `{name, ats, token, config?}` -> `Company`; `ats` is any system in `ADAPTERS` |
| POST `/api/companies/enable` | `{ids, enabled}` -> `{changed}`; skips `manual` and `demo` rows |
| PUT `/api/companies/{id}` | `{enabled?, config?}` -> `Company`; `config` replaces the old one (JSON object, at most 4000 characters) except `group`, `discovery` and `discovered`, which the app keeps |
| DELETE `/api/companies/{id}` | -> `{ok}` (also removes its jobs; ones with an application stay, marked closed) |
| POST `/api/search/run` | -> `SearchStatus` (starts a background sweep; 409 if running) |
| GET `/api/search/status` | -> `SearchStatus` |
| GET `/api/jobs` | query `view=matches|filtered|saved|hidden|applied|all`, `track_id`, `q`, `min_score`, `limit`, `offset` -> `{items: [Job], total}` (no `description_text` in list items) |
| GET `/api/jobs/{id}` | -> `Job` (full) |
| POST `/api/jobs/{id}/state` | `{user_state}` -> `Job` |
| PUT `/api/jobs/{id}/track` | `{track_id}` (null = match automatically) -> `Job`; a chosen track survives rematching, filters still apply |
| POST `/api/jobs/{id}/score` | -> `Job` (with fit) |
| POST `/api/jobs/add-url` | `{url, track_id?}` -> `Job` |
| POST `/api/jobs/{id}/apply` | `{track_id?, mode?, again?}` -> `Application`; 409 when the same job, or the same title at the same company, was already submitted (unless `again: true`), or when today's token budget is used up |
| POST `/api/jobs/apply-batch` | `{job_ids (at most 50), mode?}` -> `{queued: [application id], skipped: [{job_id, reason}]}` |
| GET `/api/applications` | query `stage`, `status`, `q` -> `[Application]` (newest first, with `job` summary) |
| GET `/api/applications/export.csv` | -> CSV download of every application (formula-like cells get a leading `'`) |
| POST `/api/applications/manual` | `{job_id, applied_on?, notes?}` -> `Application` (one the user made by hand: `submitted`, stage `applied`) |
| PUT `/api/applications/{id}/tracking` | `{stage?, notes?, next_step?, follow_up_on?}` -> `Application`; only submitted ones have a stage |
| GET `/api/applications/{id}` | -> `Application` with `events: [ApplicationEvent]` |
| POST `/api/applications/{id}/answer` | `{answer, remember}` -> `Application` |
| POST `/api/applications/{id}/resume` | -> `Application` |
| POST `/api/applications/{id}/submit` | -> `Application` |
| POST `/api/applications/{id}/cancel` | -> `Application` |
| POST `/api/applications/{id}/focus` | -> `Application`; brings its browser tab to the front, 409 unless it waits for the user |
| GET `/api/inbox` | -> `[Application]` that wait for the user, the longest wait first |
| GET `/api/autopilot` | -> `{enabled, state, reason, next_search_at, interval_minutes, started_today, max_per_day, parked, queued, last_result}`; state: `off`, `idle`, `searching`, `applying`, `waiting_for_you`, `blocked` |
| POST `/api/autopilot/run-now` | -> same; searches now, 409 with the reason when it cannot run |
| GET `/api/preflight` | -> `[{key, label, hint, options, answered, skipped}]`, the facts that forms ask for most |
| POST `/api/preflight/{key}` | `{value}` -> same list; saved to the profile or the answer bank, null = ask me each time |
| GET `/api/answers` | -> `[Answer]` |
| PUT `/api/answers/{id}` / DELETE `/api/answers/{id}` | `{question, answer, scope}` |
| GET `/api/accounts` | -> `[{id, host, email, created_at}]` (accounts the agent created on employer sites) |
| POST `/api/accounts/{id}/reveal` | -> `{password}` (read from the local secret store; local UI only) |
| DELETE `/api/accounts/{id}` | -> `{ok}` (forgets the record and the stored password) |
| GET `/api/notifications` | -> `{configured: ["ntfy", "telegram"], saved: [secret names], notify_new_matches}` (never the values) |
| PUT `/api/notifications` | `{ntfy_topic?, ntfy_token?, telegram_bot_token?, telegram_chat_id?}` -> same; "" removes a value |
| POST `/api/notifications/test` | -> `{ok, delivered: [channel]}`; 409 when nothing is set up, 502 when a channel did not deliver |
| GET `/api/email-access` | -> `{enabled, tested, saved: [secret names], host, port, user_hint}` (never the password; `user_hint` like `as…@example.com`) |
| PUT `/api/email-access` | `{imap_host?, imap_port?, imap_user?, imap_password?, enabled?}` -> same; "" removes a value. Any change switches it off until the next test; a new host, port or user without a password drops the saved password; `enabled: true` is 409 before a passed test |
| POST `/api/email-access/test` | -> `{ok, detail}` (TLS login, read-only look at the inbox); 409 when values are missing |
| GET `/api/demo/submissions` | -> `[{id, job_slug, fields, files, created_at}]` (what the practice board received) |
| POST `/api/system-check` | `{include_sources, include_browser, include_claude}` (default true, true, false) -> `SystemCheckReport` so far (starts it in the background; 409 if running) |
| GET `/api/system-check` | -> `SystemCheckReport`: the running check, else the last stored one (`started_at` is "" when there is none) |
| GET `/api/events` | Server-Sent Events: `event: <topic>` + `data: <json>`; topics `search`, `jobs`, `application`, `system-check`, `ping` |
| GET `/files/screenshots/{name}` | image |
| `/demo/...` | built-in practice job board (DEMO) |
| `/` | the single-page UI (FRONTEND) |

The server binds to 127.0.0.1 only and rejects requests whose `Host` header is not a
loopback name (DNS-rebinding guard); state-changing routes require the
`X-JobRescue: 1` header (the UI sends it), so another site open in the user's browser
cannot drive the app.

## Email codes

Opt-in, off by default. `apply/emailcodes.py` reads the user's mailbox (IMAP over TLS with
certificate checks, never plaintext or STARTTLS) for the code or link a site mails after an
account is created. Two tools use it: `fill_email_code(ref)` and `open_email_link()`. Both are
always in the tool list; when the feature is off they refuse and point to `request_user_action`.

- `emailcodes.enabled()` = the setting is on, the values are complete, and they passed the test.
- Read-only: `EXAMINE` and `BODY.PEEK` only. From the newest 15 messages it reads sender,
  subject, time and `Authentication-Results`; a body only when the sender qualifies. Attachments
  are skipped, and at most 256 kB of a message is fetched.
- A sender qualifies when its registrable domain is a site of this application, or a sender of
  the job-board system the application is on (`MAIL_SYSTEMS`, a list from
  general knowledge), and the mail provider marks the mail as really from there. Proof is the topmost
  `Authentication-Results` header, the one the receiving server adds: a dmarc, dkim or spf pass
  that names the sender's registrable domain, and no failure for it. Lower headers can be forged
  and are ignored; a missing or malformed one is no proof. A provider that adds no such header
  of its own is not detected: a sender's header would then be the topmost.
- When only unproven mail came, the tool says so and the user is asked as if none had come.
- A link must be plain https on such a site and pass the run's `SiteAllowlist`; an email never
  adds a site. A link that would send the application is left to the user.
- The code goes into the run's `Redactor` before it is typed. It is recorded as "•••" with
  source `secret`, and the model gets no screenshot while it is in view.
- Anything unclear (several codes, unknown or unverified sender, one box per digit) goes to the user.

## Autopilot and answers

`autopilot.py` runs after every successful search (`services._run_search`), picks jobs and
starts them through `api/jobs.start_application`, the same path as the Apply button. It adds
automation around the rules above and never through them, and it writes no setting.
`attention.py` sends the "applications need you" push; it holds no question or answer.

`Answer.scope` is `global`, a host (consents, saved under their exact text), or
`company:<name>` for questions about one employer (`apply/answerscope.py`; in doubt a question
is about the employer). `PendingRequest.remember_scope` says where a remembered answer goes,
"" when it cannot be remembered. A `global` answer never answers a question about an employer.
`consent_reuse="same_wording"` lets a host-scoped yes count on any site with the same normalised
wording, unless this site has an answer of its own; `ToolExecutor` lists each reuse.

## System check

`selfcheck.py` runs the checks (UI, `python -m jobrescue check`, startup). Browser checks
hold `ApplyManager`'s one-at-a-time lock. The practice applications run in a child process
(`practicerun.py`) with a temporary `JOBRESCUE_HOME`, a practice board on a port of its own
and the real `ApplyManager`, so nothing they do can reach the user's data. The stand-in for
Claude is `apply/rulemodel.py`; `--claude` uses the real model with dry run on.

## Claude API usage

- `llm.py` builds the client: the stored key if the user saved one in the app, else the
  SDK's default credential chain (`ANTHROPIC_API_KEY`, `ant auth login` profile).
- Default model `claude-opus-5-6`, effort `medium`; both are user settings.
- Always go through `client.beta.messages` with `betas=["server-side-fallback-2026-07-01"]`
  and `fallbacks="default"` (see `llm.FALLBACK_KW`), and check `stop_reason` before
  using any output: run tool calls only on `tool_use`; treat `refusal`,
  `max_tokens`, `schema_enforcement_failed` as a failed step.
- `settings.scoring_model` ("" = the main model) is used for fit scores and for reading a
  profile from a resume, through `llm.structured(model_override=...)`.
- `applications.input_tokens` leaves out cache reads, which go in `cache_read_tokens`;
  `pricing.estimate` turns the counts into dollars (`Application.estimated_cost`).
- No `temperature`/`top_p`, no `budget_tokens`, no forced `tool_choice`, no prefill.
- Tools are `strict: true` with `additionalProperties: false`.
- Keep the system prompt and tool list byte-stable across turns and put
  `cache_control` on the system block so the long tool loop reads from cache.

## Dev rules for everyone

- Python 3.11+, type hints, `async` for I/O. No new dependencies beyond
  `requirements.txt` without saying so in your report.
- Run tests with `.venv/bin/python -m pytest -q` from the repo root. Tests use a temp
  `JOBRESCUE_HOME` (see `tests/conftest.py`), never the real home dir.
- Never put real personal data, keys or passwords in code, fixtures or logs. Fixtures
  use the fictional candidate "Asha Rao" <asha.rao@example.com>.
- Do not launch or install a browser, and do not call real job boards or the real
  Claude API from tests or while developing here. (This build machine has no access to
  them.) Use recorded/hand-written fixtures and the fakes.

## Server mode

Default is the local app above. `JOBRESCUE_MODE=server` turns the same code into a
single-user hosted app. Everything in this section applies ONLY in server mode; local
mode must behave exactly as before.

Environment (set by whoever deploys; the app never stores or prints them):

| Variable | Meaning |
|---|---|
| `JOBRESCUE_MODE=server` | switches server mode on |
| `JOBRESCUE_PASSWORD` | the one login password; the app refuses to start in server mode if it is unset or shorter than 12 characters |
| `JOBRESCUE_PUBLIC_HOST` | comma list of public host names the app answers for (`RAILWAY_PUBLIC_DOMAIN` is added automatically) |
| `PORT` | port to bind on 0.0.0.0 (default 8787) |
| `JOBRESCUE_HOME` | data dir; point it at a persistent volume (`/data` in the image) |
| `JOBRESCUE_VNC_PORT` | loopback port of the VNC server showing the agent's browser (default 5900) |
| `JOBRESCUE_VNC_PASSWORD_FILE` | file with the VNC server's password; set for the app by `deploy/entrypoint.sh`, not by whoever deploys |
| `JOBRESCUE_BROWSER_VIEW=0` | turns the browser view off |
| `JOBRESCUE_CHROMIUM_NO_SANDBOX=1` | launch Chromium with `--no-sandbox` (needed in most containers; set by the image) |

`config.py` exposes these: `server_mode()`, `server_password()`, `public_hosts()`,
`vnc_address()`, `vnc_password()`, `browser_view_enabled()`. `config.base_url()` stays the INTERNAL
address `http://127.0.0.1:{PORT}` in server mode: it is what the agent's own browser
(inside the container) uses for the practice board.

`JOBRESCUE_STARTUP_CHECK=1` (set by the image) runs the system check once after a start and
prints `SYSTEMCHECK ...` lines to stdout. `logsetup.py` sends the `jobrescue` loggers to
stdout at INFO, redacted like the log file, plus a summary of each search.

### Access rules (owner: SERVER-AUTH, in `jobrescue/api/security.py` + `api/session.py`)

- Host header: loopback names as before, plus `config.public_hosts()`. Anything else 403.
- Login: `POST /api/login {password}` compares in constant time with
  `config.server_password()`; on success sets cookie `jr_session` (random 32-byte token,
  server-side session table in memory with 7-day expiry, sliding) with `HttpOnly`,
  `SameSite=Strict`, `Path=/`, and `Secure` whenever the request arrived over https
  (`X-Forwarded-Proto: https`) or the host is not loopback. Failed logins are rate limited
  per client address AND globally (5 failures -> lockout that doubles from 30 s up to
  15 min; `429` with `Retry-After`). Sessions die on restart; that is fine.
  `POST /api/logout` needs a session, ends it, and closes every open event stream (a
  stream was let in by a session; other sessions simply reconnect).
  `GET /api/session` -> `{server_mode, authenticated}` (always reachable); with a valid
  session it sends the cookie again, so the browser's copy slides along with the server's. The password is never logged or echoed.
- Without a valid session, in server mode, only these are reachable: `GET /api/session`,
  `POST /api/login`, `GET /api/health` (reduced to `{ok, version, server_mode}`), the
  login page and the static assets it needs (the SPA shell and its JS/CSS are fine to
  serve; they hold no data), and `/demo/*` when BOTH the Host header is a loopback name
  AND the TCP peer is loopback AND the request carries no forwarding header (`Forwarded`,
  `X-Forwarded-*`, `X-Real-IP`). That is the agent's browser inside the container; a proxy
  on the same machine is a loopback peer too and may rewrite Host, but it adds such headers. Everything else: `401 {"detail": ...}`
  for `/api`, `/files`, `/browser`; pages redirect to `/`.
- The `X-JobRescue: 1` rule on non-GET `/api` requests stays (it is the CSRF defence
  together with `SameSite=Strict`); `POST /api/login` needs it too.
- The client address for rate limiting is the last hop in `X-Forwarded-For` when the TCP
  peer is a private/loopback address (a hosting proxy), else the TCP peer.
- Responses add `Strict-Transport-Security: max-age=31536000` when the request came
  over https, and `Cache-Control: no-store` on everything under `/api`, `/files`,
  `/browser/ws` and `/browser/credentials`.
- `GET /api/health` (authenticated) adds `server_mode: bool` and `browser_view: bool`.
- `__main__`: `--server` (or the env var) binds 0.0.0.0:`$PORT`, never opens a local
  browser tab, and exits with a clear message if the password is missing or too short. It
  passes `proxy_headers=False` to uvicorn on purpose: uvicorn would replace the TCP peer
  with an `X-Forwarded-For` entry the client wrote, so a client could pose as loopback or
  dodge the login limit. `api/session.py` reads the forwarding headers itself. Local mode never binds
  anything but 127.0.0.1, whatever the environment says, unless server mode is on.

### Browser view (owner: BROWSER-VIEW)

In the container the agent's Chromium runs headed on a virtual display (Xvfb) with a
small window manager, and `x11vnc` serves that display on 127.0.0.1:5900.

Loopback is not enough protection, because the agent's own Chromium is on that loopback
too: x11vnc accepts WebSocket handshakes on its port, so a hostile job page could connect
to it. `deploy/entrypoint.sh` therefore makes a random 8-character VNC password on every
start (`/tmp/jobrescue-run/vnc-password`, readable only by the `app` user), starts x11vnc
with `-rfbauth`, and tells only the app where the file is. The logged-in viewer gets the
password from `/browser/credentials`; pages in the agent's browser have no session.

- `jobrescue/browserview.py`: `router` with
  - `GET /browser/` : a minimal viewer page (vendored noVNC ES modules under
    `jobrescue/static/vendor/novnc/`, no CDN) that connects to `/browser/ws`, scales to
    fit, forwards keyboard and mouse, and shows a plain message when the view is off or
    the display is not running. It is meant to be embedded in an `<iframe>` by the UI and
    also opened on its own.
  - `GET /browser/credentials` -> `{"password": str}` : the VNC password for the viewer,
    empty when none is configured. Server mode and a valid session only (404 in local
    mode), `Cache-Control: no-store`, never logged. The viewer asks for it right before
    every connect and does not keep it.
  - `WS /browser/ws` : a binary WebSocket <-> TCP bridge to `config.vnc_address()`.
    It must check, before accepting: server mode and `browser_view_enabled()`, a valid
    session (same cookie; SERVER-AUTH exposes `session.is_valid(token) -> bool` and
    `session.COOKIE_NAME`), and that the `Origin` header's host equals the request's Host
    (cross-site WebSocket hijacking defence). One viewer at a time is fine (a second
    connection replaces the first). Close codes: 1008 for refused, 1011 when the VNC
    server is not reachable or its password file is configured but unreadable (a broken
    setup stays shut), 4000 for a viewer that was replaced, which must not reconnect by
    itself or two tabs would fight over the view.
  - `status() -> {"enabled": bool, "running": bool}` (running = a TCP connect to the
    VNC address succeeds), used by health.
- `PlaywrightSession`: when `JOBRESCUE_CHROMIUM_NO_SANDBOX=1`, pass
  `chromium_sandbox=False` / `args=["--no-sandbox"]`. Nothing else changes: still headed,
  still no stealth. In server mode `bring_to_front` is a no-op-safe call.
- `deploy/Dockerfile`, `deploy/entrypoint.sh`, `deploy/README.md` (how to run the image
  locally and on a host with a volume), `.dockerignore`. The Dockerfile has no `VOLUME`
  line, because some hosts (Railway among them) refuse to build one that does.

### UI in server mode (owner: FRONTEND)

Login screen when `GET /api/session` says `server_mode && !authenticated` (any 401 from
the API returns the UI to it); a Log out control; in Applications, the live browser view
(`<iframe src="/browser/">`) shown while an application is active, with wording that says
"in the browser view below" instead of "in the browser window"; links to practice-board
pages are rewritten to same-origin relative `/demo/...` paths (stored job URLs point at
the container-internal address).
