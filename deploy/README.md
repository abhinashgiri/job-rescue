# Running Job Rescue on a server

The image runs the app, the agent's Chromium on a virtual display, and a password-protected VNC server that only accepts connections from inside the container. You log in with one password, and watch and operate the browser inside the app's page.

**This image is untested.** It was written on a machine where it could not be built or run. The start script was only syntax-checked and tried with stand-in programs. Try it on your own computer first, and do a dry run on the practice job board before using it for real applications.

## Try it locally

From the repository root:

```sh
docker build -f deploy/Dockerfile -t jobrescue .

docker run --rm --name jobrescue \
  -e JOBRESCUE_PASSWORD='choose-a-long-password' \
  -e JOBRESCUE_PUBLIC_HOST=localhost \
  -v jobrescue-data:/data \
  -p 127.0.0.1:8787:8787 \
  jobrescue
```

Open http://localhost:8787 and log in. `docker stop jobrescue` stops it; your data stays in the `jobrescue-data` volume.

## Variables

| Variable | Meaning |
|---|---|
| `JOBRESCUE_PASSWORD` | Required. The login password, at least 12 characters. The app does not start without it. |
| `JOBRESCUE_PUBLIC_HOST` | Host names the app answers for, separated by commas, without `https://`. Requests for any other host get a 403. Not needed for `localhost`, or on Railway with its generated domain. |
| `PORT` | Port the app listens on. Default 8787. Most platforms set it for you. |
| `TZ` | Your time zone, for example `Asia/Kolkata`. Autopilot's daily limit and the daily token budget then start again at your local midnight. Without it, or with a name that does not exist, they do so at midnight UTC (05:30 in India). |
| `JOBRESCUE_BROWSER_VIEW` | Set to `0` to switch the browser view off. You then cannot step in for CAPTCHAs, codes and consent boxes. |
| `JOBRESCUE_VNC_PORT` | Internal port of the VNC server. Default 5900. Change it only if it clashes. Never publish it. |

The image already sets these; leave them alone unless you know why:

| Variable | Value in the image |
|---|---|
| `JOBRESCUE_MODE` | `server`: login required, browser view on |
| `JOBRESCUE_HOME` | `/data`: where everything is stored |
| `JOBRESCUE_CHROMIUM_NO_SANDBOX` | `1`: Chromium runs with `--no-sandbox` |
| `JOBRESCUE_NO_KEYRING` | `1`: a container has no keychain, so secrets go to a file |
| `JOBRESCUE_STARTUP_CHECK` | `1`: a system check runs once after every start and its result goes to the log. Set `0` to switch it off. |

Give the Claude API key as the environment variable `ANTHROPIC_API_KEY` on the host. You can also type it into the app under Settings, but then it is stored unencrypted in `/data/secrets.json`, on the volume and in its backups.

## On a container platform

You need:

- a build from `deploy/Dockerfile`, with the repository root as the build context
- a persistent volume mounted at `/data`; without it every restart loses your profile, applications and site passwords
- a public HTTPS domain that forwards to the app's port, WebSockets included; the browser view does not work over plain `http://` except on `localhost`
- `JOBRESCUE_PASSWORD`, and `JOBRESCUE_PUBLIC_HOST` set to that domain
- about 2 GB of RAM, because Chromium needs most of it
- exactly one instance, always on: a sleeping instance cannot search or apply, and two cannot share the volume

The container starts as root for one step: it gives the files in `/data` to the unprivileged `app` user (uid 10001), because platforms usually mount new volumes as root. Everything after that runs as `app`. If your platform forbids root, make the volume writable for the user it picks.

If the display, the VNC server or the app stops, the container exits so the platform can restart it. An application that was running then is marked as interrupted.

Restarting or redeploying, which includes changing a variable on most platforms, also ends every application that is waiting for you, so answer what is under **Needs you** first. Autopilot, when it is on, starts interrupted ones again after a later search, but only when nothing had been sent yet.

Each waiting application keeps a browser tab open. That can be up to `max_parked` + 1 tabs (7 by default), counting the one being filled in. On a small instance, if memory runs short, lower `max_parked`: it is **Most applications waiting for you at once** on the Autopilot screen.

Leave the platform's own HTTP health check unset. Its requests often carry a host name of their own, and the app answers 403 to any host name that is not listed in `JOBRESCUE_PUBLIC_HOST`. The image has its own `HEALTHCHECK`. If your platform insists on one, use the path `/api/health` and add the host name it sends to `JOBRESCUE_PUBLIC_HOST`.

### What the log shows

Twenty seconds after every start the app tries out its parts: the data folder, one company on each job board, Chromium, the browser view, and a complete application on the built-in practice board. It uses no Claude tokens and none of your data. Search the log for `SYSTEMCHECK`:

```
SYSTEMCHECK ok data: The data folder and the database can be written to; 4.6 GB free.
SYSTEMCHECK fail browser-launch: The browser did not start: ...
SYSTEMCHECK DONE ok=11 warn=2 fail=1 skipped=0
```

If there is no `DONE` line, the app stopped during the check, most likely because Chromium needed more memory than the container has. The next start then leaves the browser out, so the app can stay up, and says so.

The same log has one line per tool call and model turn of an application, and one line per company after a search. It never has passwords, keys, answers or page text.

To run a check by hand, log in and use **Get started > System check**. Inside the container it is:

```sh
docker exec -u app -e JOBRESCUE_VNC_PASSWORD_FILE=/tmp/jobrescue-run/vnc-password jobrescue python -m jobrescue check
```

Add `--claude` to also test Claude, which uses tokens. Leave this command alone while an application is being filled in: it runs beside the app and cannot make the app wait.

### Railway

1. Create a service from the repository and set its Dockerfile path to `deploy/Dockerfile`.
2. Attach a volume with the mount path `/data`.
3. Set the variable `JOBRESCUE_PASSWORD`, and `TZ` to your time zone. For a custom domain, also set `JOBRESCUE_PUBLIC_HOST`.
4. Generate a domain under Networking. The app picks it up through `RAILWAY_PUBLIC_DOMAIN`; redeploy if you generated it after the first deploy.
5. Allow about 2 GB of RAM, and keep serverless sleeping off.
6. After the deploy, look for `SYSTEMCHECK DONE` in the deploy log.

## What to expect

- **More blocked sites than at home.** Job sites' bot protection blocks server IP addresses more often than home connections. The app does not try to get around that; apply on those sites yourself.
- **Chromium runs with `--no-sandbox`.** Most containers do not allow its sandbox. A malicious page that breaks out of Chromium would reach the container's `app` user and `/data`.
- **Secrets are in a file.** The Claude key (if you save it in the app) and the site passwords are in `/data/secrets.json`, readable only by the `app` user but not encrypted. Anyone with access to the volume or its backups can read them.
- **The login password is the only lock.** It is all that stands between the internet and your resumes, your Claude key, your site passwords and every site the agent's browser is signed in to. Use a long random one you use nowhere else.
- **Others can lock the login for a while.** Anyone who can open the login page can keep guessing wrong, and that blocks new logins for everyone, up to 15 minutes at a time. Sessions that are already open are not affected.
- **A restart logs you out.** Sessions are kept in memory only.
- **The browser view has its own password.** Every start makes a new random VNC password and the app hands it to the browser view once you are logged in, so a web page open in the agent's browser cannot take over the screen; you never need to type it.
- **Pasting.** Your clipboard does not reach the remote browser by itself. Use **Paste text** above the browser view. Characters outside Western European alphabets may not survive.
- **Untested.** See the top of this page.
