// Memory: the people StackChan knows. In Local mode the bridge tells the model whose voice it heard and gives it their
// notes; this page adds and edits people, and records a voice through the robot one sentence at a time.
import { SignedOut, api, failed, get } from "./api.js";
import { app, h, notice, pageHead, plural, put, showing, subtle, toast } from "./ui.js";

const API = "/admin/api/memory";
const SENTENCES = [
  "Hello StackChan, this is my voice, and I would like you to remember it.",
  "Every morning I make a hot drink and check what the weather will be like today.",
  "Please turn your head to the left, then look up, and tell me what you can see.",
  "My favourite thing about weekends is having enough time to read a good book.",
  "Could you look that up for me and give me a short answer in one or two sentences?",
];

let people = [];
let recording = false;               // false on a Realtime bridge, which can't record or recognise voices
let editing = null;                  // the open form: "new", the id of the person being edited, or null
let draft = { name: "", notes: "" }; // the form as typed, so it survives a redraw
let formError = null;                // why the bridge turned the form down
// The open Record voice panel: { id, name, replaces, step, phase, message }, phase being ready, listening, retry,
// failed or done. Each run is a new object, so a reply that arrives after its run ended can tell and drop itself.
let run = null;

export async function load() {
  ({ people, recording } = await get(`${API}/people`));
}

export function discard() {
  endRun();
  editing = null;
}

// main.js says when a page shows but not when it hides, so stop a recording here when another tab opens.
document.querySelector(".tabs").addEventListener("click", () => { if (!showing("memory")) endRun(); });
// Closing or reloading the browser tab ends it too, or the bridge would keep the robot's next turn as a sample.
window.addEventListener("pagehide", () => {
  if (run?.phase === "listening") api(`${API}/listening`, { method: "DELETE", keepalive: true }).catch(() => {});
});

const button = (label, onclick, props = {}) => h("button", { type: "button", class: "btn", onclick, ...props }, label);

export function render() {
  put(app,
    pageHead("Memory", "The people StackChan knows, whose voices it recognises and whose notes it reads in Local mode."),
    h("div", { class: "memory" },
      recording ? null : notice("info", "Voices are recorded and recognised in Local mode. This bridge is running "
        + "Realtime, so you can edit people here but not record their voices.", { alert: false }),
      h("section", { class: "card block" },
        h("div", { class: "block-head" }, h("h2", {}, "People"), subtle("Add person", () => openForm())),
        h("div", { id: "people" }))));
  drawPeople();
}

// Redraws the list, keeping focus on the control that had it. focusPanel moves focus into the recording panel.
function drawPeople(focusPanel = false) {
  const box = document.getElementById("people");
  if (!box || !showing("memory")) return;
  const active = document.activeElement;
  const focusId = box.contains(active) ? active.id : "";
  focusPanel ||= Boolean(document.getElementById("voice")?.contains(active));
  put(box, people.length || editing === "new"
    ? h("ul", { class: "people" }, editing === "new" ? h("li", { class: "person" }, personForm()) : null,
        people.map(personItem))
    : h("p", { class: "block-empty" }, "StackChan doesn't know anyone yet. Press Add person to introduce yourself."));
  if (focusId) document.getElementById(focusId)?.focus();
  drawPanel(focusPanel);
}

function personItem(person) {
  const open = run?.id === person.id;
  const nameId = `person-${person.id}`;
  const action = (key, label, onclick, props) => button(label, onclick,
    { class: "btn subtle", id: `${key}-${person.id}`, "aria-describedby": nameId, ...props });
  return h("li", { class: "person" },
    editing === person.id ? personForm() : h("div", { class: "person-row" },
      h("div", { class: "person-text" },
        h("h3", { id: nameId }, person.name),
        h("p", { class: person.notes ? null : "muted" }, person.notes || "No notes"),
        person.samples ? h("span", { class: "pill ok" }, `Voice recorded · ${plural(person.samples, "sample")}`)
          : h("span", { class: "pill" }, "No voice yet")),
      h("div", { class: "person-actions" },
        action("record", person.samples ? "Record again" : "Record voice", () => (open ? closePanel() : openPanel(person)),
               { disabled: !recording, "aria-expanded": String(open), "aria-controls": open ? "voice" : null }),
        action("edit", "Edit", () => openForm(person)),
        action("delete", "Delete", () => remove(person)))),
    open ? h("div", { class: "voice", id: "voice", role: "group", "aria-label": `Record ${person.name}'s voice`,
                      "aria-live": "polite" }) : null);
}

function personForm() {
  const field = (key, label, help, props) => h("div", { class: "field field--compact" },
    h("div", { class: "field-text" },
      h("label", { for: `form-${key}` }, label),
      h("p", { class: "help", id: `form-${key}-help` }, help)),
    h("input", { id: `form-${key}`, type: "text", value: draft[key], autocomplete: "off",
                 "aria-describedby": `form-${key}-help`, oninput: (event) => { draft[key] = event.target.value; }, ...props }));
  return h("form", { class: "person-form", "aria-label": editing === "new" ? "Add a person" : `Edit ${draft.name}`,
                     onsubmit: savePerson, onkeydown: (event) => { if (event.key === "Escape") closeForm(); } },
    h("div", { class: "fields fields--compact" },
      field("name", "Name", "1 to 40 characters, without a colon.", { required: true, maxlength: 40, spellcheck: "false" }),
      field("notes", "Notes", "One line, up to 500 characters. StackChan reads them when a conversation starts.",
            { maxlength: 500 })),
    formError ? h("p", { class: "error", role: "alert" }, formError) : null,
    h("div", { class: "actions" }, button("Cancel", closeForm), button("Save", null, { type: "submit", class: "btn primary" })));
}

function openForm(person) {  // a person to edit, or none to add one
  editing = person ? person.id : "new";
  draft = { name: person?.name ?? "", notes: person?.notes ?? "" };
  formError = null;
  drawPeople();
  document.getElementById("form-name")?.focus();
}

function closeForm() {
  editing = null;
  drawPeople();
}

async function savePerson(event) {
  event.preventDefault();
  let reply;
  try {
    reply = await api(editing === "new" ? `${API}/people` : `${API}/people/${editing}`,
                      { method: editing === "new" ? "POST" : "PUT", body: draft });
  } catch (error) { failed(error); return; }
  if (reply.ok) {
    editing = null;
    return refresh();
  }
  formError = reply.data.error || `Not saved (HTTP ${reply.status}).`;
  drawPeople();
  document.getElementById("form-name")?.focus();
}

async function remove(person) {
  if (!confirm(`Delete ${person.name}? StackChan forgets their notes and voice.`)) return;
  if (run?.id === person.id) endRun();
  try {
    const { ok, status, data } = await api(`${API}/people/${person.id}`, { method: "DELETE" });
    if (!ok && status !== 404) toast(data.error || `Not deleted (HTTP ${status}).`);  // 404: already gone
  } catch (error) { failed(error); return; }
  refresh();
}

async function refresh() {
  try {
    ({ people, recording } = await get(`${API}/people`));
  } catch (error) { failed(error); return; }
  drawPeople();
}

// ---------- recording a voice ----------

function openPanel(person) {
  endRun();
  run = { id: person.id, name: person.name, replaces: person.samples > 0, step: 0, phase: "ready", message: null };
  drawPeople(true);
}

function closePanel() {
  const id = run?.id;
  endRun();
  drawPeople();
  document.getElementById(`record-${id}`)?.focus();
}

// A request left waiting would take the robot's next turn as a sample, so the bridge is told to stop listening.
// The samples recorded so far stay, so the list is fetched again to show them.
function endRun() {
  if (!run) return;
  if (run.phase === "listening") api(`${API}/listening`, { method: "DELETE" }).catch(() => {});
  run = null;
  refresh();
}

// focus: move focus to the panel's main button, as when the button that had it is replaced.
function drawPanel(focus = Boolean(document.getElementById("voice")?.contains(document.activeElement))) {
  const box = document.getElementById("voice");
  if (!box || !run) return;
  const { name, replaces, step, phase, message } = run;
  const status = phase === "listening" ? "StackChan is listening…"
    : phase === "done" ? `Done. StackChan now knows ${name}'s voice.` : message;
  // Stop takes the place of Start and Try again, so the second click of a double-click on them would land on it, and
  // stopping straight after Start leaves no voice at all.
  const stop = button("Stop", (event) => { if (event.detail < 2) closePanel(); });
  const actions = {
    ready: [button("Cancel", closePanel), button("Start", start, { class: "btn primary" })],
    listening: [stop],
    retry: [stop, button("Try again", () => listen(run), { class: "btn primary" })],
    done: [button("Close", closePanel)],
  }[phase === "failed" ? "ready" : phase];
  put(box,
    phase === "ready" || phase === "failed" ? [
      h("ol", { class: "voice-how" },
        h("li", {}, "Wake StackChan: tap it or say its wake word, and wait for its greeting."),
        h("li", {}, "Press Start, then read each sentence aloud to it. Any language works.")),
      replaces ? h("p", { class: "voice-note" }, `Starting replaces the voice StackChan has for ${name}.`) : null,
    ] : null,
    phase === "listening" || phase === "retry" ? [
      h("p", { class: "voice-step" }, `Sentence ${step + 1} of ${SENTENCES.length}`),
      h("p", { class: "voice-sentence" }, SENTENCES[step]),
    ] : null,
    h("div", { class: "actions" }, h("span", { class: `state voice-status ${phase}` }, status), actions));
  if (focus) (box.querySelector(".primary") ?? box.querySelector("button"))?.focus();
}

async function start() {
  const mine = run;
  Object.assign(mine, { phase: "listening", step: 0, message: null });
  drawPanel();
  try {  // a new recording replaces the old voice rather than adding to it
    const { ok, status, data } = await api(`${API}/people/${mine.id}/voice`, { method: "DELETE" });
    if (!ok) throw new Error(data.error || `Not recorded (HTTP ${status}).`);
  } catch (error) { stopOn(mine, error); return; }
  listen(mine);
}

// Waits for StackChan to hear the current sentence, and moves on to the next one once it has.
async function listen(mine) {
  if (run !== mine) return;  // stopped while the old voice was cleared
  Object.assign(mine, { phase: "listening", message: null });
  drawPanel();
  let reply;
  try {
    reply = await api(`${API}/people/${mine.id}/voice`, { method: "POST" });
  } catch (error) { stopOn(mine, error); return; }
  if (run !== mine) return;  // the user stopped, left, or started another run while StackChan listened
  const { ok, status, data } = reply;
  const reason = data.error || `Not recorded (HTTP ${status}).`;
  if (ok) {
    mine.step += 1;
    if (mine.step < SENTENCES.length) return listen(mine);
    mine.phase = "done";
    drawPanel();
    refresh();
  } else if (status === 504 || status === 422) {  // nothing heard in time, or too little speech: same sentence again
    Object.assign(mine, { phase: "retry", message: reason });
    drawPanel();
  } else if (status === 409 && data.stopped) {  // ended from elsewhere, such as a newer recording request
    run = null;
    drawPeople();
    refresh();
  } else {
    stopOn(mine, new Error(reason));
  }
}

// Ends a run on an error that trying the same sentence again won't fix. The samples recorded so far stay.
function stopOn(mine, error) {
  if (run !== mine) return;
  if (error instanceof SignedOut) { run = null; return; }
  Object.assign(mine, { phase: "failed", message: error.message });
  drawPanel();
  refresh();
}
