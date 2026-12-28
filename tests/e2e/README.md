# End-to-end tests

These run the real app (`create_app()` under uvicorn on a free 127.0.0.1 port) through its own
HTTP API, with the real apply manager, agent loop, tools, `snapshot.js` and practice board. Two
things are stand-ins:

- **The browser** is `JsdomBrowser`: a Node process (`jsdom_driver.mjs`) that loads the practice
  board's real pages over HTTP into [jsdom](https://github.com/jsdom/jsdom) and adds navigation,
  form submission and cookies. It opens nothing but 127.0.0.1.
- **Claude** is `jobrescue/apply/rulemodel.py`: fixed rules that read the same page listing.

## Running them

You need Node.js 20 or newer and jsdom. jsdom is needed only here, never by the app, so install
it in any folder outside this repo:

```sh
mkdir -p /tmp/jsdom && cd /tmp/jsdom && npm install jsdom
```

Then, from the repo root:

```sh
JSDOM_DIR=/tmp/jsdom .venv/bin/python -m pytest -q tests/e2e
```

Without Node.js or jsdom every test here is skipped, with the reason (`pytest -rs`).

## What these tests cannot show

- Layout: everything that is not `display: none` counts as visible and clickable. Overlapping
  banners, scrolling and off-screen elements are not covered.
- Real input: events are not trusted (`event.isTrusted` is false), so the "I'm not a robot" test
  sets by hand what a person's click would have set. See `test_e2e_human_check.py`.
- Playwright itself: `PlaywrightSession` has its own tests, against mocked Playwright classes.
- Scripts that navigate by setting `location`, frames, dialogs that block, and pages that load
  data in the background.
- Claude's judgement. A pass says that the app works when the model behaves, not that Claude will.
