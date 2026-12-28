// The remote view of the agent's browser: noVNC over this app's own WebSocket.

import RFB from "/vendor/novnc/core/rfb.js";

const TEXT = {
  connecting: "Connecting",
  connected: "Connected. If the screen is empty, no application is running.",
  notRunning: "The browser is not running right now. It starts when an application starts.",
  lost: "Disconnected: reconnecting",
  replaced: "This view was opened in another tab or window. Press Reconnect to use it here.",
  loggedOut: "You are logged out. Log in again, then press Reconnect.",
  off: "The browser view is switched off on this server.",
};

// Close codes sent by jobrescue/browserview.py.
const REFUSED = 1008;
const UNREACHABLE = 1011;
const REPLACED = 4000;

const FIRST_DELAY = 1000;
const MAX_DELAY = 15000;

const byId = (id) => document.getElementById(id);
const statusLine = byId("status");
const screenBox = byId("screen");
const pasteForm = byId("paste");
const pasteText = byId("paste-text");
const pasteNote = byId("paste-note");
const pasteToggle = byId("paste-toggle");
const viewOn = document.body.dataset.view === "on";

let rfb = null;
let attempt = 0; // bumped on every connect, so events of an older socket are ignored
let delay = FIRST_DELAY;
let timer = null;

function show(text, state) {
  if (statusLine.textContent !== text) statusLine.textContent = text;
  statusLine.dataset.state = state;
}

function dropConnection() {
  clearTimeout(timer);
  attempt += 1;
  const old = rfb;
  rfb = null;
  if (old) old.disconnect();
  screenBox.replaceChildren();
}

// Asked for anew on every connect and never kept here: it changes when the server restarts.
async function vncCredentials() {
  const response = await fetch("/browser/credentials", { credentials: "same-origin", cache: "no-store" });
  if (!response.ok) throw new Error(`HTTP ${response.status}`);
  const { password } = await response.json();
  return password ? { password } : undefined;
}

async function connect() {
  dropConnection();
  const mine = attempt;
  let credentials;
  try {
    credentials = await vncCredentials();
  } catch {
    if (mine === attempt) closed(0); // logged out or no network: closed() finds out which
    return;
  }
  if (mine !== attempt) return;
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const socket = new WebSocket(`${scheme}://${location.host}/browser/ws`, ["binary"]);
  // Registered before noVNC attaches, because noVNC does not pass the close code on.
  socket.addEventListener("close", (event) => {
    if (mine === attempt) closed(event.code);
  });
  rfb = new RFB(screenBox, socket, { shared: true, credentials });
  rfb.scaleViewport = true;
  rfb.resizeSession = false;
  rfb.addEventListener("connect", () => {
    if (mine !== attempt) return;
    delay = FIRST_DELAY;
    show(TEXT.connected, "connected");
  });
  rfb.addEventListener("credentialsrequired", async (event) => {
    let answer;
    try {
      answer = await vncCredentials();
    } catch {
      answer = undefined;
    }
    // With no password to give, an empty one fails and the usual reconnect follows.
    if (mine === attempt) event.target.sendCredentials(answer || { password: "" });
  });
}

async function closed(code) {
  const mine = attempt;
  rfb = null;
  if (code === REPLACED) return show(TEXT.replaced, "stopped");
  if (code === UNREACHABLE) {
    show(TEXT.notRunning, "stopped");
  } else {
    show(TEXT.lost, "connecting");
    // A refused handshake looks like a lost network here, so ask which one it was.
    const loggedOut = code === REFUSED || (await sessionEnded());
    if (mine !== attempt) return undefined;
    if (loggedOut) return show(TEXT.loggedOut, "stopped");
  }
  timer = setTimeout(connect, delay);
  delay = Math.min(delay * 2, MAX_DELAY);
  return undefined;
}

async function sessionEnded() {
  try {
    const response = await fetch("/api/session", { cache: "no-store" });
    return response.ok && (await response.json()).authenticated === false;
  } catch {
    return false; // the server cannot be reached: keep trying
  }
}

function reconnect() {
  if (!viewOn) return;
  delay = FIRST_DELAY;
  show(TEXT.connecting, "connecting");
  connect();
}

byId("reconnect").addEventListener("click", reconnect);

byId("fullscreen").addEventListener("click", async () => {
  try {
    if (document.fullscreenElement) await document.exitFullscreen();
    else await document.documentElement.requestFullscreen();
  } catch {
    window.open("/browser/", "_blank", "noopener"); // not allowed here: give it its own tab
  }
});

pasteToggle.addEventListener("click", () => {
  pasteForm.hidden = !pasteForm.hidden;
  pasteToggle.setAttribute("aria-expanded", String(!pasteForm.hidden));
  if (!pasteForm.hidden) pasteText.focus();
});

pasteForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const text = pasteText.value;
  if (!text) return;
  if (!rfb || statusLine.dataset.state !== "connected") {
    pasteNote.textContent = "Not connected, so nothing was sent. Your text is still here.";
    return;
  }
  const target = rfb;
  target.clipboardPasteFrom(text);
  // Give the remote side a moment to take the text, then press Ctrl+V there.
  setTimeout(() => {
    target.sendKey(0xffe3, "ControlLeft", true);
    target.sendKey(0x76, "KeyV");
    target.sendKey(0xffe3, "ControlLeft", false);
    target.focus();
  }, 300);
  pasteText.value = "";
  // The classic VNC clipboard message only carries Latin-1.
  pasteNote.textContent = /[^\u0000-\u00ff]/.test(text)
    ? "Sent. Check the field: some characters in that text may arrive as question marks."
    : "Sent. If nothing appeared, click the field below and press Ctrl+V.";
});

if (viewOn) connect();
else show(TEXT.off, "stopped");
