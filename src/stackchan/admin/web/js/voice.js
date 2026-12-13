// Recording someone's voice through the robot, as Eva's record_void.py does at a computer: one sentence at a time,
// each recorded from when Record is pressed until the reader pauses, then the seconds of speech it gave, or why not
// and the choice to try again or skip it.
import { SignedOut, api } from "./api.js";
import { h, plural, put, showing } from "./ui.js";

const API = "/admin/api/memory";
// Long, with varied sounds, rhythm and a question, so the voiceprint covers more of how someone speaks.
const SENTENCES = [
  "Bright yellow kites zigzag above the quiet harbour while the fishing boats come home with their catch.",
  "Could you check whether the last train to the city leaves at half past nine or a quarter to ten?",
  "I think machines should help people learn, explore and create, not just keep them busy all day.",
  "Last Thursday we cooked spicy noodles, played chess until midnight and laughed at the silliest jokes.",
  "Please remind me to water the plants, call my grandmother and buy fresh bread on the way home tomorrow.",
];

// The open modal: { id, name, had, step, phase, message, results, refresh }. phase is ready, recording, retry,
// failed or done; results[i] is the seconds of speech sentence i gave, or null if skipped; refresh reloads the
// people list. Each run is a new object, so a reply that arrives after its run ended can tell and drop itself.
let run = null;
let layer = null;

// main.js says when a page shows but not when it hides, so stop a recording here when another tab opens.
document.querySelector(".tabs").addEventListener("click", () => { if (!showing("memory")) end(); });

const button = (label, onclick, props = {}) => h("button", { type: "button", class: "btn", onclick, ...props }, label);

export const openFor = (id) => run?.id === id;

function onKeyDown(event) {
  if (!run || !layer) return;
  if (event.key === "Escape") {
    event.preventDefault();
    close();
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = [...layer.querySelectorAll("button:not(:disabled)")];
  if (!focusable.length) return;
  const first = focusable[0], last = focusable.at(-1);
  if (event.shiftKey && document.activeElement === first) {
    event.preventDefault();
    last.focus();
  } else if (!event.shiftKey && document.activeElement === last) {
    event.preventDefault();
    first.focus();
  }
}

function mount() {
  if (layer) return layer;
  const modal = h("div", { class: "modal voice-modal", id: "voice", role: "dialog", "aria-modal": "true",
                           "aria-labelledby": "voice-title" });
  layer = h("div", { class: "modal-backdrop", id: "voice-layer", role: "presentation", onclick: (event) => {
    // Ignore stray clicks outside while actively recording so a sentence isn't aborted by accident.
    if (event.target === layer && run && run.phase !== "recording") close();
  } }, modal);
  document.body.append(layer);
  document.body.classList.add("modal-open");
  document.addEventListener("keydown", onKeyDown);
  return layer;
}

function unmount() {
  if (!layer) return;
  layer.remove();
  layer = null;
  document.body.classList.remove("modal-open");
  document.removeEventListener("keydown", onKeyDown);
}

export function open(person, refresh) {
  end();
  run = { id: person.id, name: person.name, had: person.samples > 0, step: 0, phase: "ready", message: null,
          results: [], refresh };
  mount();
  draw(true);
}

// A recording left running would take what the robot hears next, so the bridge is told to stop it. The samples
// recorded so far stay, so the list is fetched again to show them.
export function end() {
  if (!run) return;
  if (run.phase === "recording") api(`${API}/listening`, { method: "DELETE" }).catch(() => {});
  const { refresh } = run;
  run = null;
  unmount();
  refresh();
}

export function close() {
  if (!run) return;
  const { id } = run;
  end();
  document.getElementById(`record-${id}`)?.focus();
}

// focus: move focus to the modal's main button, as when the button that had it is replaced.
function draw(focus = Boolean(layer?.contains(document.activeElement))) {
  const box = layer?.querySelector("#voice");
  if (!box || !run) return;
  const { name, had, step, phase, message, results } = run;
  const saved = results.filter((seconds) => seconds !== null).length;
  const last = results[step - 1];
  const status = {
    ready: step === 0 ? "" : last === null ? `Skipped sentence ${step}.` : `Got ${last} seconds of speech.`,
    recording: "Recording… read the sentence now.",
    done: saved ? `Done. StackChan knows ${name}'s voice from ${plural(saved, "sample")}.`
      : `Nothing was recorded, so StackChan ${had ? "keeps the voice it had" : "doesn't know the voice"} of ${name}.`,
  }[phase] ?? message;
  // Stop takes the place of Record, so the second click of a double-click on Record would land on it.
  const stop = button("Stop", (event) => { if (event.detail < 2) close(); });
  const actions = {
    ready: [button(saved ? "Close" : "Cancel", close), button("Record", record, { class: "btn primary" })],
    recording: [stop],
    retry: [button("Skip", skip), button("Try again", record, { class: "btn primary" })],
    failed: [button("Close", close), button("Try again", record, { class: "btn primary" })],
    done: [button("Finish", close, { class: "btn primary" })],
  }[phase];
  put(box,
    h("div", { class: "modal-head" },
      h("div", { class: "modal-head-text" },
        h("h2", { id: "voice-title" }, had ? "Record voice again" : "Record voice"),
        h("p", { class: "voice-who" }, name)),
      h("button", { type: "button", class: "modal-close", "aria-label": "Close", onclick: close }, "×")),
    h("div", { class: "modal-body" },
      h("ol", { class: "voice-steps", "aria-hidden": "true" }, SENTENCES.map((_, index) => h("li", {
        class: index < results.length ? (results[index] === null ? "skipped" : "saved")
          : phase !== "done" && index === step ? "current" : null,
      }))),
      phase === "done" ? h("p", { class: `voice-done${saved ? " saved" : ""}`, role: "status" }, status) : [
        step === 0 && phase === "ready" ? [
          h("ol", { class: "voice-how" },
            h("li", {}, "Wake StackChan: tap it or say its wake word, and wait for its greeting."),
            h("li", {}, "Press Record and read the sentence in your usual voice, about an arm's length from StackChan. "
              + "Recording stops when you pause.")),
          had ? h("p", { class: "voice-note" }, `The first new sample replaces the voice StackChan has for ${name}.`) : null,
        ] : null,
        h("div", { class: `voice-card${phase === "recording" ? " is-recording" : ""}` },
          h("p", { class: "voice-step" }, `Sentence ${step + 1} of ${SENTENCES.length}`),
          h("p", { class: "voice-sentence" }, SENTENCES[step])),
      ]),
    h("div", { class: "modal-foot actions" },
      h("span", { class: `state voice-status ${phase}${phase === "ready" && typeof last === "number" ? " saved" : ""}`,
                  "aria-live": "polite" }, phase === "done" ? "" : status),
      h("div", { class: "modal-actions" }, actions)));
  if (focus) (box.querySelector(".modal-actions .primary") ?? box.querySelector(".modal-actions button"))?.focus();
}

// Records the current sentence. Until this run has a sample, the bridge keeps the person's old voice.
async function record() {
  const mine = run;
  Object.assign(mine, { phase: "recording", message: null });
  draw();
  const replace = mine.results.every((seconds) => seconds === null) ? "?replace=1" : "";
  let reply;
  try {
    reply = await api(`${API}/people/${mine.id}/voice${replace}`, { method: "POST" });
  } catch (error) { fail(mine, error); return; }
  if (run !== mine) return;  // stopped, left, or another run started while StackChan listened
  const { ok, status, data } = reply;
  const reason = data.error || `Not recorded (HTTP ${status}).`;
  if (ok) {
    advance(mine, data.speech);
  } else if (status === 504 || status === 422) {  // nobody listening or speaking, or too little speech
    Object.assign(mine, { phase: "retry", message: reason });
    draw();
  } else if (status === 409 && data.stopped) {  // ended from elsewhere, such as another tab recording
    end();
  } else {
    fail(mine, new Error(reason));
  }
}

function skip() {
  advance(run, null);
}

function advance(mine, seconds) {
  mine.results.push(seconds);
  mine.step += 1;
  mine.phase = mine.step < SENTENCES.length ? "ready" : "done";
  draw();
  if (mine.phase === "done") mine.refresh();
}

// Ends a sentence on an error that trying again at once won't fix. The samples recorded so far stay.
function fail(mine, error) {
  if (run !== mine) return;
  if (error instanceof SignedOut) { run = null; unmount(); return; }
  Object.assign(mine, { phase: "failed", message: error.message });
  draw();
}
