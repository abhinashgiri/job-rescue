# Job Rescue

Job Rescue is a web app for one person. It runs on your own computer, or on a server of yours if you prefer. You give it a profile, one resume per role you are hunting for, and your filters; it reads public company job boards and lists the open jobs that match. When you press Apply, Claude fills in the application in a Chromium browser you can watch, and stops for you where a person is needed.

## Quick start

You need Python 3.11 or newer and a desktop session (the browser window is visible, not headless).

On macOS or Linux, one command sets everything up the first time and starts the app every time after:

```sh
./run.sh                           # extra arguments pass through, e.g. ./run.sh --port 9000
```

Or by hand (also the way on Windows):

```sh
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium
python -m jobrescue                # --port N, --no-open
```

Give it a Claude credential, either in the terminal:

```sh
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

or by pasting an API key under Settings once the app is running. A pasted key is stored in the OS keychain when one is usable, otherwise in `~/.jobrescue/secrets.json` with mode 0600. If there are several, the order is: key saved in the app, environment, `ant auth login`. Settings and the startup banner say which one is in use.

The app opens at http://127.0.0.1:8787 and answers only on this computer.

## Running it on a server

The same app can run in a container, so you can use it from any browser. [deploy/README.md](deploy/README.md) has the steps. Know this first:

- You log in with one password, which you set as `JOBRESCUE_PASSWORD`. The app does not start in server mode without it.
- There is no local browser window. You watch and use Claude's browser in a **browser view** inside the app's page.
- The image is untested: it has not been built or run yet.

The rest of this page describes the app on your own computer.

## First run: the practice board

The app has a pretend job board built in, with invented companies. Use it before you apply anywhere real.

1. **Profile**: fill in at least your first name and email. The more you fill in, the fewer questions you get later. After step 2 you can also fill it from a resume.
2. **Roles and resumes**: add a role, for example "Backend", upload a resume, and set the words to look for in job titles. For this walk-through use `backend, platform, site reliability, devops`, so the jobs below all match.
3. **Jobs**: press **Search now**. This also reads the starter companies, which can take ten minutes or more, and matches show once it ends. For a first search that is quick, switch every group off under **Filters and companies** and leave only the practice board. Practice jobs have "(practice)" in the company name.
4. Open *Senior Backend Engineer, Shipments* and press **Apply**, then **Start dry run**. Dry run is on by default. Answer the questions Claude asks; the run ends as "Filled, not submitted".
5. Do the same with *Platform Engineer, Developer Infrastructure*. It has an account wall: Claude creates a pretend account, then asks you to handle the emailed code. (On a real site a dry run asks you before it creates an account; the practice board skips that question.) The code is in the **Practice inbox** of the practice board, `/demo/inbox`, which you open in the Chromium window Job Rescue started.
6. Then *Site Reliability Engineer*. It has an "I'm not a robot" box, which you tick yourself.
7. Turn **Dry run** off in Settings, keep the mode on **Review**, and apply to the first job again. Read the filled answers, press **Submit application**, and look at http://127.0.0.1:8787/demo/submissions to see what arrived. The application is now under **Applications**, where you can set a stage, a follow-up date and notes.

To check the installation first, without any of this, press **Run system check** under **Get started**.

*DevOps Engineer* at Lanternfish Cloud contains a planted instruction to AI assistants, which Claude should ignore. *Backend Engineer, Payments* is listed but closed, which Claude should report.

## How search works

- It reads the public feeds of ten job-board systems (Greenhouse, Lever, Ashby, SmartRecruiters, Workable, Recruitee, Workday, Eightfold, Oracle Recruiting and Gem) and of Amazon's and Atlassian's own career sites. No login and no scraping of search sites.
- It searches the companies listed under **Filters and companies**. The starter list has 258:
  - 78 with a known board.
  - 106 whose board is still to be found. Each search tries up to 90 likely addresses for them and remembers how far it got, so the first full round takes many searches. When three rounds find nothing, the company switches off with "no public board found"; switch it on again to start over. Except on Greenhouse, a board found this way is matched by its short name only, so check once that it is the right company.
  - 74 without a public feed (Google, Microsoft, Apple, Meta and others). They are never read; they have links under **Check by hand**.
- The list comes from the owner's own job watcher. Its addresses are guesses until a search has read them. You can narrow it by name, system and status, and switch a whole group on or off.
- A board that answers "not found" in three searches in a row switches itself off, and the reason shows in the list. A company you remove stays removed.
- Workday, Eightfold, Oracle, Amazon and SmartRecruiters list thousands of jobs, so they are asked for India only, and all but SmartRecruiters only for software, platform, infrastructure, reliability and DevOps searches. A job that such a cut-short list has not shown for 14 days counts as closed.
- Workday sites share one rate limit, so they are read slowly. A search over the whole starter list can take ten minutes or more. The practice jobs come first, and each company's matches show as soon as it is read; fit scores follow at the end. A match can still drop out then, when its own page turns out to miss a filter.
- Add a company by pasting the address of its job board on any of these systems, such as `https://jobs.lever.co/company` or `https://company.wd5.myworkdayjobs.com/en-US/careers`. The app says which system it recognised. Other careers pages are not recognised.
- Add any single posting with **Add a job by link**. If it is on one of those systems the feed is used; otherwise the page itself is read.
- Each job gets a role from its title, then the filters run. Jobs that fail are kept under **Filtered out**, with the reasons.
- By default, titles for staff level and above, junior and intern level, management, and other kinds of work (frontend, mobile, QA, data, embedded, sales) are filtered out. A word in the role's own title keywords is never held against a job, so a role with the keyword "staff engineer" gets staff jobs. Each of these can be allowed under **Filters and companies**, and you can add your own patterns (regular expressions) to always keep or always skip a title. One sentence there says what the current filters keep.
- Years of experience that a posting calls preferred or nice to have do not count against you.
- With push alerts on (ntfy or Telegram), a search that finds new matches sends one message with the count and the best few. It holds job titles, companies and places, and nothing about you. Anyone who knows an ntfy topic can read it, so pick a long random one.
- You can change a job's role on the job itself. That decides which resume is used, and later searches leave it alone.
- Removing a company also removes its jobs, except those you applied to.

## How apply works

Claude drives a visible Chromium with its own profile. It works from a text listing of the page's fields and buttons, and asks for a screenshot when the listing is not enough.

Its tools: `snapshot`, `fill`, `type_text`, `select_option`, `set_checked`, `click`, `press_key`, `upload_file`, `fill_secret`, `scroll`, `wait`, `screenshot`, `ask_user`, `request_user_action`, `ready_to_submit`, `finish`, `fill_email_code`, `open_email_link`.

It stops for you at:

- questions it cannot answer truthfully from your profile, resume or saved answers (you can have an answer remembered)
- boxes that give consent or certify something
- CAPTCHAs, and codes or links sent by email or text (emailed ones can be automated, see below)
- pages outside the job's own site
- the final submit, in Review mode

Site passwords are generated and typed by the app and are never sent to the model. The **Accounts** screen lists the accounts and can show each password.

### Email codes (optional)

Many sites email a code or link when an account is created. Under **Settings > Email codes** you can give the app a mailbox (IMAP) so that it reads that one email itself. It is off until you enter a mailbox, pass the test and switch it on.

- It only reads. It looks at the sender, subject and time of the newest messages while an application waits for a code, and opens only those that your mail provider marks as really coming from the site being applied to (or its job-board system). Otherwise you are asked as before. The code is never sent to Claude.
- The password can open your whole mailbox, so use an app password (Gmail needs 2-Step Verification for one) or a mailbox kept for job hunting. It is stored with your other secrets, in server mode on the server.
- It must be the mailbox that gets mail for the address in your profile.
- When it is not sure (unknown or unverified sender, several codes, one box per digit), it asks you as before. It has not been tried with a real mailbox or a real site's email yet.

## Autopilot

Autopilot does the searching, choosing and starting for you. It is off by default. The **Autopilot** screen says in one sentence what it will do with your settings.

- **When**: on a schedule, every three hours unless you set another interval in Settings, and after any search you start yourself. The app must be running.
- **What it starts**: open jobs that pass your filters, whose role has a resume, and that Claude scored at or above your limit (75 by default), best first, up to a number a day (5 by default). It needs fit scores and a Claude credential. It skips jobs that you hid, that you applied to, and any job that already had an application, whatever became of it. Once your search has real jobs, it leaves the practice board alone.
- **How**: with your own mode. In Review each application stops for your OK. In a dry run it only rehearses. In Auto it sends applications that you have not seen, so the app asks you to confirm that first. It never changes your settings.
- **Before you start** lists the facts that forms ask for most and that your profile lacks. Answering them once saves the most interruptions.

### Needs you

When Claude needs you, that application waits in its own browser tab and the next one starts. **Needs you** lists everything that waits, and you answer one after the other. After you reply, an application continues as soon as Claude has finished with, or is waiting in, the one it is working on.

- At most 6 applications wait at once; then nothing new starts until you reply to one.
- After 48 hours without a reply an application is cancelled. Its question cannot be answered any more: apply again to continue.
- **Send me a push when applications wait for me** (on the Autopilot screen) sends at most one alert in 20 minutes, with the number and one job title and company.
- An application that waited more than a few minutes costs a little more, because Claude has to read the whole conversation again.

### Remembered answers

- An answer about you (notice period, relocation) is used for every employer.
- An answer about one employer ("Have you worked here before?", "How did you hear about us?") is used only for that employer. When the app cannot tell, it treats the question as one about the employer and asks again elsewhere.
- A yes to a consent box counts only on the site where you gave it. In Settings you can let it count on any site that uses exactly the same words. That means fewer stops, but the same words can point to a different document that you have not read. Each reuse is listed in the application's summary.

## Modes

- **Dry run** (on by default, and overrides the other two): only the final submit is held back. Earlier steps still reach the site: uploads, "Save and continue", and an account if you agree to one. In a dry run Claude asks before it creates a new account on a real site.
- **Review** (the default once dry run is off): Claude fills everything and stops. You read the answers and a screenshot, then submit or not.
- **Auto**: Claude submits without showing you the finished form. It still stops for the other items above.

## Keeping track

- **Several at once**: tick jobs in the list and press **Apply to selected**. Claude does them one after the other. Jobs without a resume, or that you already applied to, are skipped and listed with the reason.
- **Applied twice?** The app warns when you already submitted an application for the same job, or for the same title at the same company. You can still apply again.
- **After applying**, set a stage (heard back, interview, offer and so on), a next step, a follow-up date and notes under **Applications**. Follow-ups that are due show at the top. **Download as CSV** gives you everything in a spreadsheet.
- **Applied somewhere yourself?** Open the job and press **I applied myself** to add it to the list.
- **Push alerts** through ntfy or Telegram are set up under **Settings**.

## Known limits

- No LinkedIn, Naukri, Indeed or any other board behind a login.
- Companies with their own career site and no public feed can be reached only through **Add a job by link**.
- Filling in applications on Workday, Oracle and similar portals is untested.
- The searches on Workday, Eightfold, Oracle and Amazon are set up for software jobs in India. For another country or field, their search terms have to be changed in the company's `config` through the API (see [ARCHITECTURE.md](ARCHITECTURE.md)); there is no screen for that.
- Sites with bot protection may block an automated browser. The app does not try to get around that; apply there yourself.
- Automated account creation and form filling can be against a site's terms of use. Whether to use it on a given site is your call.
- Indian postings rarely list pay, so the pay filter mostly decides what to do with unknowns (kept by default). Pay in a different currency is not compared.
- Claude acts in one application at a time. Ones that wait for you keep their browser tab, and others go on meanwhile.
- A site can sign you out or empty its form while an application waits for you for hours. Claude reads the page again when you reply, but may have to stop there.
- JavaScript confirm dialogs are dismissed, so a site that needs "OK" in one cannot be completed.
- Closing or restarting the app ends every application that is running or waiting for you. Autopilot starts those again after a later search, unless the final submit had been pressed.

When a run stops with an error, the details are in `~/.jobrescue/logs/jobrescue.log` (one line per tool call and model turn, plus tracebacks; passwords and API keys are masked).

## Costs

You pay for Claude API usage on your own account.

- Each fit score is one call. A search scores at most 40 jobs by default; you can lower that or switch scoring off.
- Filling the profile from a resume is one call, and so is the credential test.
- Each application is a loop of many calls, up to 80 steps by default. Its token counts and a cost estimate are shown on the application's page, with a 30-day total on the **Applications** screen. The estimate uses list prices built into the app; your Claude Console has the real figure.
- **Model for fit scores and reading resumes** can be a cheaper model than the one that fills in applications.
- **Daily token budget** refuses new applications once the ones started today have used that many tokens. Queued ones are then cancelled instead of started. One that is already running still finishes, so the total can go over.
- Model and effort are settings; the defaults are `claude-opus-5-6` and `medium`. If the model declines a request, the API may rerun it on a fallback model.
- Opus 5.6 needs 30-day data retention on the API account. With zero data retention, choose another model in Settings.

## Privacy

Everything is stored under `~/.jobrescue` (or `$JOBRESCUE_HOME`): the database, resumes, screenshots and the browser profile. Passwords and a pasted API key go to the OS keychain when there is one.

Sent to the Claude API:

- applying: your profile, the resume text, your notes for the role, saved answers, the job, the page listings, your replies, and the screenshots Claude asks for
- fit scores: the posting, the resume text, your notes, and a few profile facts (experience, title, city and country, work authorization, relocation, skills)
- filling the profile: the resume text

The app itself sends nothing else off the machine except push alerts, if you set them up (through ntfy or Telegram), requests to the job boards, to links you add, and to the sites you apply to.

## Testing

```sh
python -m pytest -q
node --test tests/frontend/                          # helpers only
JSDOM_DIR=/path/to/folder node --test tests/frontend/ # also mounts every screen
```

`JSDOM_DIR` is a folder where you ran `npm install jsdom`; it is not a dependency of this repo.

### System check

The app can try out its own parts on the machine it runs on. Press **Run system check** under **Get started**, or:

```sh
python -m jobrescue check               # --no-sources, --no-browser, --claude
```

It checks the data folder, the password store, your setup, one company on each job-board system, and Chromium, and then fills in and submits a complete application on the practice board. That application uses an invented person in a temporary folder, so your profile, resumes and applications are not touched. From the large systems (Workday, Eightfold, Oracle, Amazon, SmartRecruiters) it reads one page only; if one of them runs out of time that is a warning, since the full search may still work. A simple rule-based stand-in takes Claude's place, so it costs nothing. With `--claude` it also tests your credential and lets Claude fill in the practice form as a dry run, which uses tokens.

The command prints one line per check and exits with 1 if something failed. Do not run it while an application is being filled in.

### End-to-end tests

`tests/e2e` starts the real app and lets it apply on the practice board through its own API, with two stand-ins: jsdom instead of Chromium, and fixed rules instead of Claude. It shows that the queue, the agent loop, the page listing, the forms, the pretend account and the handing over to you work together. It shows nothing about page layout, Playwright, real employer sites or Claude's judgement. It needs Node.js and jsdom and is skipped without them; see [tests/e2e/README.md](tests/e2e/README.md).

### State of testing

Nothing here has yet run against a live job board, a real browser or the Claude API. The code was built and tested on a machine that had none of them. The browser layer (every Playwright call), all 12 board adapters, the search for unknown boards, push alerts and every Claude call are covered by fakes and hand-written fixtures only. Expect to find problems. Start with the [system check](#system-check), with Claude included: it gives a first real run to all three, though only on the practice board and one company per board. Then check these by hand:

1. **Settings > Test** gets an answer from Claude.
2. Fill the profile from a resume, and score one job. These use structured output.
3. A dry run on the first practice job: Chromium opens, fields fill, the resume attaches, and the run ends as "Filled, not submitted".
4. The account-wall and human-check practice jobs, including handing over to you and back.
5. One submission in Review mode that shows up under `/demo/submissions`.
6. A search with one known company on each system. Compare a few jobs with the live board: title, place, pay, description. Then set the status filter of the company list to **Error** to see which starter companies failed.
7. A dry run on one real posting per board, watching the browser throughout.

## Layout

See [ARCHITECTURE.md](ARCHITECTURE.md) for the modules, the REST API and the rules every part has to keep.
