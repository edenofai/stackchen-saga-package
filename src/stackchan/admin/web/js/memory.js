// Memory: the people StackChan knows. In Local mode the bridge tells the model whose voice it heard and gives it their
// notes; this page adds and edits people, and voice.js records their voices through the robot.
import { api, failed, get } from "./api.js";
import { app, h, notice, pageHead, plural, put, showing, toast } from "./ui.js";
import * as voice from "./voice.js";

const API = "/admin/api/memory";

let people = [];
let recording = false;               // false on a Realtime bridge, which can't record or recognise voices
let editing = null;                  // the open form: "new", the id of the person being edited, or null
let draft = { name: "", notes: "" }; // the form as typed, so it survives a redraw
let formError = null;                // why the bridge turned the form down
let confirmLayer = null;             // open delete confirmation modal, if any
let confirmBusy = false;

document.querySelector(".tabs").addEventListener("click", () => { if (!showing("memory")) closeConfirm(); });

export async function load() {
  ({ people, recording } = await get(`${API}/people`));
}

export function discard() {
  voice.end();
  closeConfirm();
  editing = null;
}

const button = (label, onclick, props = {}) => h("button", { type: "button", class: "btn", onclick, ...props }, label);
const peopleCount = (count) => (count === 1 ? "1 person" : `${count} people`);

export function render() {
  put(app,
    pageHead("Memory", "The people StackChan knows, whose voices it recognises and whose notes it reads in Local mode."),
    h("div", { class: "memory" },
      recording ? null : notice("info", "Voices are recorded and recognised in Local mode. This bridge is running "
        + "Realtime, so you can edit people here but not record their voices.", { alert: false }),
      h("section", { class: "card people-card" },
        h("div", { class: "people-head" },
          h("div", { class: "people-title" },
            h("h2", {}, "People"),
            h("span", { class: "meta-pill", id: "people-count", hidden: !people.length }, peopleCount(people.length))),
          button("Add person", () => openForm(), { class: "btn primary subtle" })),
        h("div", { class: "people-body", id: "people" }))));
  drawPeople();
}

// Redraws the list, keeping focus on the control that had it.
function drawPeople() {
  const box = document.getElementById("people");
  if (!box || !showing("memory")) return;
  const count = document.getElementById("people-count");
  if (count) {
    count.textContent = peopleCount(people.length);
    count.hidden = !people.length;
  }
  const active = document.activeElement;
  const focusId = box.contains(active) ? active.id : "";
  put(box, people.length || editing === "new"
    ? h("ul", { class: "people" },
        editing === "new" ? h("li", { class: "person person--editing" }, personForm()) : null,
        people.map(personItem))
    : h("p", { class: "block-empty" }, "StackChan doesn't know anyone yet. Press Add person to introduce yourself."));
  if (focusId) document.getElementById(focusId)?.focus();
}

function personItem(person) {
  const nameId = `person-${person.id}`;
  const action = (key, label, onclick, props) => button(label, onclick,
    { class: "btn subtle", id: `${key}-${person.id}`, "aria-describedby": nameId, ...props });
  return h("li", { class: editing === person.id ? "person person--editing" : "person" },
    editing === person.id ? personForm() : h("div", { class: "person-row" },
      h("div", { class: "person-text" },
        h("h3", { id: nameId }, person.name),
        h("p", { class: person.notes ? "person-notes" : "person-notes empty" }, person.notes || "No notes"),
        person.samples ? h("span", { class: "pill ok" }, `Voice recorded · ${plural(person.samples, "sample")}`)
          : h("span", { class: "pill" }, "No voice yet")),
      h("div", { class: "person-actions" },
        action("record", person.samples ? "Record again" : "Record voice", () => voice.open(person, refresh),
               { disabled: !recording, "aria-haspopup": "dialog" }),
        action("edit", "Edit", () => openForm(person)),
        action("delete", "Delete", () => remove(person), { class: "btn subtle danger" }))));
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

function onConfirmKeyDown(event) {
  if (!confirmLayer) return;
  if (event.key === "Escape") {
    if (!confirmBusy) { event.preventDefault(); closeConfirm(true); }
    return;
  }
  if (event.key !== "Tab") return;
  const focusable = [...confirmLayer.querySelectorAll("button:not(:disabled)")];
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

function closeConfirm(restoreFocus = false) {
  if (!confirmLayer) return;
  const returnId = confirmLayer.dataset.returnFocus;
  confirmLayer.remove();
  confirmLayer = null;
  confirmBusy = false;
  document.body.classList.remove("modal-open");
  document.removeEventListener("keydown", onConfirmKeyDown);
  if (restoreFocus && returnId) document.getElementById(returnId)?.focus();
}

function remove(person) {
  closeConfirm();
  const cancelBtn = button("Cancel", () => { if (!confirmBusy) closeConfirm(true); });
  const closeBtn = h("button", { type: "button", class: "modal-close", "aria-label": "Close",
                                 onclick: () => { if (!confirmBusy) closeConfirm(true); } }, "×");
  const deleteBtn = button("Delete", async () => {
    if (confirmBusy) return;
    confirmBusy = true;
    cancelBtn.disabled = closeBtn.disabled = deleteBtn.disabled = true;
    deleteBtn.textContent = "Deleting…";
    if (voice.openFor(person.id)) voice.end();
    try {
      const { ok, status, data } = await api(`${API}/people/${person.id}`, { method: "DELETE" });
      closeConfirm();
      if (!ok && status !== 404) toast(data.error || `Not deleted (HTTP ${status}).`);  // 404: already gone
      refresh();
    } catch (error) {
      closeConfirm();
      failed(error);
    }
  }, { class: "btn danger-primary" });

  const modal = h("div", { class: "modal modal--narrow", role: "alertdialog", "aria-modal": "true",
                           "aria-labelledby": "confirm-title", "aria-describedby": "confirm-desc" },
    h("div", { class: "modal-head" },
      h("div", { class: "modal-head-text" }, h("h2", { id: "confirm-title" }, "Delete person")),
      closeBtn),
    h("div", { class: "modal-body" },
      h("p", { class: "confirm-text", id: "confirm-desc" },
        "Delete ", h("strong", {}, person.name), "? StackChan forgets their notes and voice.")),
    h("div", { class: "modal-foot actions" },
      h("div", { class: "modal-actions" }, cancelBtn, deleteBtn)));

  confirmLayer = h("div", { class: "modal-backdrop", role: "presentation", "data-return-focus": `delete-${person.id}`,
                            onclick: (event) => { if (event.target === confirmLayer && !confirmBusy) closeConfirm(true); } },
                   modal);
  document.body.append(confirmLayer);
  document.body.classList.add("modal-open");
  document.addEventListener("keydown", onConfirmKeyDown);
  cancelBtn.focus();
}

async function refresh() {
  try {
    await load();
  } catch (error) { failed(error); return; }
  drawPeople();
}
