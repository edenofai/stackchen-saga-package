// Memory: the people StackChan knows. In Local mode the bridge tells the model whose voice it heard and gives it their
// notes; this page adds and edits people, and voice.js records their voices through the robot.
import { api, failed, get } from "./api.js";
import { app, h, notice, pageHead, plural, put, showing, subtle, toast } from "./ui.js";
import * as voice from "./voice.js";

const API = "/admin/api/memory";

let people = [];
let recording = false;               // false on a Realtime bridge, which can't record or recognise voices
let editing = null;                  // the open form: "new", the id of the person being edited, or null
let draft = { name: "", notes: "" }; // the form as typed, so it survives a redraw
let formError = null;                // why the bridge turned the form down

export async function load() {
  ({ people, recording } = await get(`${API}/people`));
}

export function discard() {
  voice.end();
  editing = null;
}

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
  focusPanel ||= voice.hasFocus();
  put(box, people.length || editing === "new"
    ? h("ul", { class: "people" }, editing === "new" ? h("li", { class: "person" }, personForm()) : null,
        people.map(personItem))
    : h("p", { class: "block-empty" }, "StackChan doesn't know anyone yet. Press Add person to introduce yourself."));
  if (focusId) document.getElementById(focusId)?.focus();
  voice.draw(focusPanel);
}

function personItem(person) {
  const open = voice.openFor(person.id);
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
        action("record", person.samples ? "Record again" : "Record voice", () => (open ? voice.close() : voice.open(person, drawPeople, refresh)),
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
  if (voice.openFor(person.id)) voice.end();
  try {
    const { ok, status, data } = await api(`${API}/people/${person.id}`, { method: "DELETE" });
    if (!ok && status !== 404) toast(data.error || `Not deleted (HTTP ${status}).`);  // 404: already gone
  } catch (error) { failed(error); return; }
  refresh();
}

async function refresh() {
  try {
    await load();
  } catch (error) { failed(error); return; }
  drawPeople();
}
