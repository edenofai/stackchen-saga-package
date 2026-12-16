// Home: StackChan and the bridge at a glance, and the bridge log, polled while the tab is on screen.
import { SignedOut, api, failed, get } from "./api.js";
import { app, h, pageHead, plural, put, showing, subtle } from "./ui.js";

const POLL = 60000;  // ms between Home's status requests
const KEEP = 300;    // log lines kept, as many as the bridge keeps
const PROBLEMS = new Set(["warning", "error", "critical"]);

// The latest /admin/api/status answer, why the last request failed, the log lines shown.
const home = { data: null, error: null, lines: [], skew: 0, timer: null, busy: false, problemsOnly: false };

const bridgeNow = () => (Date.now() + home.skew) / 1000;

// Built once: toLocaleTimeString with options builds a formatter per call, and the log formats 300 lines at a time.
const TIME = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const TIME_SECONDS = new Intl.DateTimeFormat([], { hour: "2-digit", minute: "2-digit", second: "2-digit",
                                                   hourCycle: "h23" });
const DAY = new Intl.DateTimeFormat([], { month: "short", day: "numeric" });

function clock(seconds, withSeconds) {
  const date = new Date(seconds * 1000);
  const time = (withSeconds ? TIME_SECONDS : TIME).format(date);
  return bridgeNow() - seconds < 20 * 3600 ? time : `${DAY.format(date)} ${time}`;
}

function duration(seconds) {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) return "under a minute";
  if (minutes < 60) return `${minutes} min`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} h ${minutes % 60} min`;
  return `${plural(Math.floor(hours / 24), "day")} ${hours % 24} h`;
}

const pill = (kind, text) => h("span", { class: `pill ${kind}` }, text);

function block(title, aside, ...body) {
  return h("section", { class: "card block" }, h("div", { class: "block-head" }, h("h2", {}, title), aside), body);
}

const empty = (title, status, text) => block(title, status, h("p", { class: "block-empty" }, text));

// rows: [{ label, value, note, problem }]; rows without a value are left out.
function facts(rows) {
  return h("table", { class: "facts" }, h("tbody", {}, rows
    .filter((row) => row.value !== null && row.value !== undefined && row.value !== "")
    .map((row) => h("tr", { class: row.problem ? "problem" : null },
      h("th", { scope: "row" }, row.label),
      h("td", {}, String(row.value), row.note ? h("span", { class: "note" }, row.note) : null)))));
}

// staleSince: while the bridge isn't answering, the bridge time of its last answer, when a connected robot was last
// confirmed; otherwise unset.
function robotCard(robot, staleSince) {
  const known = (value) => value !== null && value !== undefined;
  const live = robot.connected && !staleSince;
  const seen = robot.connected ? staleSince : robot.seen;
  const foot = robot.reports === false ? "This firmware doesn't report battery or Wi-Fi."
    : live && !robot.checked ? "Reading from StackChan…" : null;
  return block("StackChan", live ? pill("ok", "Connected") : pill("", robot.connected ? "Unknown" : "Not connected"),
    facts([
      { label: "Last seen", value: live ? null : `${duration(bridgeNow() - seen)} ago, at ${clock(seen)}` },
      { label: "Device ID", value: robot.id },
      { label: "Firmware", value: robot.firmware && [robot.firmware, robot.board].filter(Boolean).join(" · ") },
      { label: "IP address", value: robot.ip },
      { label: "Battery", value: known(robot.battery) ? `${robot.battery}%${robot.charging ? ", charging" : ""}` : null },
      { label: "Wi-Fi", value: robot.wifi && `${robot.wifi}${robot.signal ? ` · ${robot.signal} signal` : ""}` },
      { label: "Volume", value: known(robot.volume) ? `${robot.volume}%` : null },
      { label: "Chip temperature", value: known(robot.temperature) ? `${Math.round(robot.temperature)} °C` : null },
      { label: "Tools", value: robot.tools && (robot.tools.join(", ") || "None reported") },
    ]),
    foot ? h("p", { class: "block-foot" }, foot) : null);
}

function bridgeCard(data, error) {
  return block("Bridge", error ? pill("down", "Not answering") : pill("ok", "Running"),
    data && facts([{ label: "Running since", value: `${clock(data.started)} · up ${duration(bridgeNow() - data.started)}` },
                   ...data.bridge]),
    error ? h("p", { class: "error" }, error) : null);
}

function pairingPanel() {
  const code = h("input", { type: "password", required: true, autocomplete: "off", maxlength: 40,
    "aria-label": "StackChan pairing code", placeholder: "Pairing code" });
  const submit = h("button", { class: "btn primary", type: "submit" }, "Pair");
  const result = h("p", { id: "pair-result", class: "block-foot", role: "status" });
  const form = h("form", { class: "pair-row", onsubmit: async (event) => {
    event.preventDefault();
    result.textContent = "";
    if (await changePairing("POST", "", { code: code.value }, submit)) {
      code.value = "";
      result.textContent = "Code saved. Confirm on StackChan, then open AI.AGENT.";
    }
  } }, code, submit);
  return h("details", { class: "card block pairing" }, h("summary", {}, "Bridge pairing"),
    h("p", { class: "block-empty" }, "On StackChan, open Setup → AI.Agent → Pair bridge. Enter the code here."),
    form, result, h("div", { id: "pairings" }));
}

async function changePairing(method, suffix, body, button) {
  button.disabled = true;
  try {
    const { ok, data, status } = await api("/admin/api/pairings" + suffix, { method, body });
    if (!ok) throw new Error(data.error || `HTTP ${status}`);
    if (home.data) home.data.pairings = data.pairings;
    if (showing("home")) showPairings(data.pairings);
    return true;
  } catch (error) {
    failed(error);
    return false;
  } finally {
    button.disabled = false;
  }
}

function showPairings(ids) {
  swap(document.getElementById("pairings"), ids.map((id) => {
    const name = `StackChan · ${id.slice(0, 4).toUpperCase()}`;
    return h("div", { class: "pair-row" }, name, subtle("Forget", async (event) => {
      if (!confirm(`Disconnect and forget ${name}?`)) return;
      const result = document.getElementById("pair-result");
      if (await changePairing("DELETE", "/" + id, undefined, event.currentTarget)) result.textContent = "Pairing removed.";
    }));
  }));
}

// Replace a box's contents only when they read differently, so a refresh doesn't drop a text selection.
function swap(box, ...children) {
  if (!box) return;
  const fresh = put(document.createElement("div"), ...children);
  if (fresh.innerHTML !== box.innerHTML) box.replaceChildren(...fresh.childNodes);
}

export function render() {
  const filter = h("label", { class: "check" },
    h("input", { type: "checkbox", checked: home.problemsOnly, onchange: (event) => {
      home.problemsOnly = event.target.checked; fillLog(); } }),
    "Warnings and errors only");
  put(app,
    pageHead("Home", `StackChan and the bridge at a glance. This page refreshes every ${POLL / 1000} seconds.`),
    h("div", { class: "home" },
      h("div", { class: "home-robots" },
        h("div", { class: "home-robots", id: "robots" }, empty("StackChan", null, "Loading…")), pairingPanel()),
      h("div", { id: "bridge" }, empty("Bridge", null, "Loading…")),
      h("section", { class: "card block log-card" },
        h("div", { class: "block-head" }, h("h2", {}, "Gateway log"), filter),
        h("div", { class: "log", id: "log", role: "log", tabindex: "0", "aria-label": "Gateway log" }))));
  showBlocks();
  fillLog();
  poll();
}

function showBlocks() {
  const { data, error } = home;
  if (!data && !error) return;  // the first answer is still on its way
  swap(document.getElementById("robots"),
    !data ? empty("StackChan", pill("", "Unknown"), "Its details show up once the bridge answers.")
    : data.robots.length ? data.robots.map((robot) => robotCard(robot, error && data.now))
    : empty("StackChan", pill("", "Not connected"), "StackChan hasn't connected since the bridge started. Tap it or say its wake "
        + "word, and its details show up here."));
  swap(document.getElementById("bridge"), bridgeCard(data, error));
  showPairings(data?.pairings ?? []);
}

const shown = (line) => !home.problemsOnly || PROBLEMS.has(line.level);

function logLine(line) {
  return h("div", { class: "log-line", "data-level": line.level },
    h("span", { class: "log-time" }, clock(line.time, true)),
    h("span", { class: "log-text" }, PROBLEMS.has(line.level) ? h("b", {}, line.level.toUpperCase(), " ") : null, line.text));
}

// home.lines runs oldest first, as the bridge sends it; the log shows newest first.
function fillLog() {
  const box = document.getElementById("log");
  if (!box) return;
  const lines = home.lines.filter(shown).reverse();
  put(box, lines.length ? lines.map(logLine)
    : h("p", { class: "log-empty" }, home.problemsOnly ? "No warnings or errors." : "Nothing logged yet."));
  box.scrollTop = 0;
}

function appendLog(lines) {
  const box = document.getElementById("log");
  const fresh = lines.filter(shown);
  if (!box || !fresh.length) return;
  const { scrollTop, scrollHeight } = box;
  box.querySelector(".log-empty")?.remove();
  box.prepend(...fresh.reverse().map(logLine));
  // Scrolled down to older lines, keep them in view; at the top, show the new ones.
  box.scrollTop = scrollTop ? scrollTop + box.scrollHeight - scrollHeight : 0;
  while (box.children.length > KEEP) box.lastChild.remove();
}

// Returns true when the bridge restarted: it numbers its lines from 1 again, so the log starts over.
function showStatus(data) {
  const restarted = Boolean(home.data && home.data.started !== data.started);
  home.skew = data.now * 1000 - Date.now();
  home.data = data;
  home.error = null;
  if (restarted) {
    home.lines = [];
    fillLog();
  } else {
    home.lines = [...home.lines, ...data.log].slice(-KEEP);
    appendLog(data.log);
  }
  showBlocks();
  return restarted;
}

async function poll() {
  clearTimeout(home.timer);
  // A hidden browser tab isn't polled; showing it again polls at once.
  if (home.busy || !showing("home") || document.visibilityState !== "visible") return;
  home.busy = true;
  let wait = POLL;
  try {
    const restarted = showStatus(await get(`/admin/api/status?after=${home.lines.at(-1)?.id ?? 0}`));
    if (restarted) wait = 0;  // fetch the new bridge's log from its first line now
  } catch (error) {
    if (error instanceof SignedOut) return;
    home.error = error.message;
    showBlocks();
  } finally {
    home.busy = false;
  }
  if (showing("home")) home.timer = setTimeout(poll, wait);
}

document.addEventListener("visibilitychange", poll);
