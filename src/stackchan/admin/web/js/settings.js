// Settings: a form over settings.json, drawn from its JSON schema.
import { api, failed, get, postBlob } from "./api.js";
import { renderSection } from "./settings-fields.js";
import { SAVE_TITLE, app, h, navItem, notice, pageHead, plural, put, showing, subtle, toast } from "./ui.js";

const INTRO = "Most changes apply from the next conversation. Restart the bridge after changing server settings or speech models.";

let settings = null;        // { data, schema, etag, restart_needed }
let settingsError = null;   // why settings.json didn't load, shown on the Settings tab
let draft = null;           // unsaved settings
let modelRequest = 0;       // ignore late responses after a provider or URL change
const fields = new Map();   // settings path -> field and validation message
let stopSpy = null;         // detaches the sidebar scroll-spy when settings re-renders or closes
let preview = null;
let testingVoice = false;

const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);

function syncVoiceButtons() {
  for (const { test } of fields.values()) {
    if (test) test.disabled = testingVoice;
  }
}

function stopPreview() {
  if (!preview) return;
  const { audio, url, button } = preview;
  preview = null;
  audio?.pause();
  if (url) URL.revokeObjectURL(url);
  button.textContent = "Test";
  button.classList.remove("playing");
  button.removeAttribute("aria-busy");
}

async function testVoice(key, button) {
  if (testingVoice) return;
  const stopping = preview?.button === button;
  stopPreview();
  if (stopping) return;
  const isFish = key === "speech.fish_voice";
  const language = isFish ? "english" : key.slice("speech.voices.".length);
  const { tts, fish_voice, voices } = draft.speech;
  const voice = isFish ? (fish_voice ?? "") : voices[language];
  const sample = { button };
  preview = sample;
  testingVoice = true;
  button.textContent = "Testing…";
  button.setAttribute("aria-busy", "true");
  syncVoiceButtons();
  try {
    const clip = await postBlob("/admin/api/speech/test", { tts, voice, language });
    if (preview !== sample) return;
    sample.url = URL.createObjectURL(clip);
    const player = sample.audio = new Audio(sample.url);
    const playbackFailed = () => {
      if (preview === sample) {
        stopPreview();
        toast("Could not play the voice sample.");
      }
    };
    player.addEventListener("ended", () => { if (preview === sample) stopPreview(); });
    player.addEventListener("error", playbackFailed);
    button.removeAttribute("aria-busy");
    button.textContent = "Stop";
    button.classList.add("playing");
    player.play().catch(playbackFailed);
  } catch (error) {
    if (preview === sample) {
      stopPreview();
      failed(error);
    }
  } finally {
    testingVoice = false;
    syncVoiceButtons();
  }
}

function syncSpeech() {
  const fish = /^fish[-_]/i.test(String(draft.speech?.tts).split("/").pop());
  fields.get("speech.voices").box.hidden = fish;
  fields.get("speech.fish_voice").box.hidden = !fish;
}

function countChanges(a, b) {
  if (same(a, b)) return 0;
  if (!a || !b || typeof a !== "object" || typeof b !== "object" || Array.isArray(a) || Array.isArray(b)) return 1;
  let total = 0;
  for (const key of new Set([...Object.keys(a), ...Object.keys(b)])) total += countChanges(a[key], b[key]);
  return total;
}

export async function load() {
  loadSettings(await api("/admin/api/settings"));
}

function syncReasoning() {
  const { provider = "local" } = draft.llm || {};
  if (provider === "local") return;
  const model = draft.llm[`${provider}_model`];
  const levels = fields.get(`llm.${provider}_model`).reasoning?.get(model) ?? [];
  const name = `${provider}_reasoning`;
  const field = fields.get(`llm.${name}`);
  field.box.hidden = !levels.length;
  if (!levels.length) return;
  field.options ??= [...field.control.options];
  const options = field.options.filter(({ value }) => value === "default" || levels.includes(value));
  const value = draft.llm[name] ?? "default";
  if (value !== "default" && !levels.includes(value)) {
    const label = field.options.find((option) => option.value === value)?.label ?? value;
    options.push(h("option", { value, disabled: true }, `${label} (using model default)`));
  }
  put(field.control, options);
  field.control.value = value;
}

// Keep the field and its validation message mounted during discovery.
async function relist() {
  const { provider = "local", base_url = "" } = draft.llm || {};
  const local = provider === "local";
  fields.get("llm.base_url").box.hidden = !local;
  fields.get("llm.reasoning").box.hidden = !local;
  for (const option of fields.get("llm.provider").control.options) {
    const field = fields.get(`llm.${option.value}_model`);
    if (field) field.box.hidden = option.value !== provider;
    const reasoning = fields.get(`llm.${option.value}_reasoning`);
    if (reasoning) reasoning.box.hidden = true;
  }

  const request = ++modelRequest;
  const name = `${provider}_model`;
  const active = fields.get(`llm.${name}`);
  if (!active) return;
  const { control, note } = active;
  control.disabled = true;
  control.setAttribute("aria-busy", "true");
  put(control, h("option", { value: "" }, "Loading available models…"));
  note.hidden = true;

  const params = local ? { provider, url: base_url } : { provider, model: draft.llm?.[name] ?? "" };
  const query = new URLSearchParams(params);
  let result;
  try {
    result = await get(`/admin/api/models?${query}`);
  } catch (error) {
    result = { error: error.message };
  }
  if (request !== modelRequest || !control.isConnected) return;

  const { models = [], error } = result;
  const saved = draft.llm?.[name] || "";
  control.removeAttribute("aria-busy");
  control.disabled = !models.length;
  put(control, models.map((id) => h("option", { value: id }, id)));
  if (!saved) {
    control.prepend(h("option", { value: "", disabled: true }, "Choose a model"));
  } else if (!models.includes(saved)) {
    control.prepend(h("option", { value: saved }, error ? saved : `${saved} (not listed)`));
  }
  control.value = saved;
  if (!local) {
    active.reasoning = new Map(Object.entries(result.reasoning ?? {}));
    syncReasoning();
  }
  if (error) {
    put(note, error, " ", subtle("Retry", relist));
    note.hidden = false;
  }
}

// A settings.json that doesn't load closes only the Settings tab, so Home can still show what went wrong.
function loadSettings(response) {
  settingsError = response.ok ? null : response.data.error || `settings.json didn't load (HTTP ${response.status}).`;
  settings = response.ok ? { ...response.data, etag: response.etag } : null;
  draft = response.ok ? structuredClone(response.data.data) : null;
}

export const dirty = () => Boolean(settings && !same(draft, settings.data));

export function discard() {
  if (settings) draft = structuredClone(settings.data);
}

export function leave() {
  stopPreview();
  stopSpy?.();
}

function resolve(node) {
  if (!node || !node.$ref) return node;
  const { $ref, ...rest } = node;
  return { ...settings.schema.$defs[$ref.split("/").pop()], ...rest };
}

const draftAt = (path) => path.reduce((object, key) => object[key], draft);

function setValue(path, value) {
  const previous = draftAt(path);
  draftAt(path.slice(0, -1))[path.at(-1)] = value;
  clearError(path);
  const key = path.join(".");
  if (key === "llm.provider") {
    clearError(["llm", `${previous}_model`]);
    if (value !== "local") clearError(["llm", "base_url"]);
    relist();
  }
  if (path[0] === "llm" && (key.endsWith("_model") || key.endsWith("_reasoning"))) syncReasoning();
  if (key === "speech.tts") {
    stopPreview();
    syncSpeech();
  }
  if (key === "speech.fish_voice" || key.startsWith("speech.voices.")) stopPreview();
  if (key === "tools.search_web") fields.get("tools.search_provider").box.hidden = !value;
  updateSaveBar();
}

function bindScrollSpy(sections) {
  if (!sections.length) return;
  let activeKey = null, lockedUntil = 0, frame = 0;

  const setActive = (key) => {
    if (key === activeKey) return;
    activeKey = key;
    for (const { key: id, button } of sections) {
      const current = id === key;
      button.classList.toggle("active", current);
      if (current) button.setAttribute("aria-current", "location"); else button.removeAttribute("aria-current");
    }
  };
  const sync = () => {
    frame = 0;
    if (performance.now() < lockedUntil) return;
    if (window.scrollY + window.innerHeight >= document.documentElement.scrollHeight - 24) {
      setActive(sections.at(-1).key);
      return;
    }
    let chosen = sections[0].key;
    for (const { key, card } of sections) if (card.getBoundingClientRect().top <= 132) chosen = key;
    setActive(chosen);
  };
  const onScroll = () => { if (!frame) frame = requestAnimationFrame(sync); };
  const unlock = () => { lockedUntil = 0; };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("wheel", unlock, { passive: true });
  window.addEventListener("touchstart", unlock, { passive: true });
  stopSpy = () => {
    if (frame) cancelAnimationFrame(frame);
    window.removeEventListener("scroll", onScroll);
    window.removeEventListener("wheel", unlock);
    window.removeEventListener("touchstart", unlock);
    stopSpy = null;
  };
  setActive(sections[0].key);
  return (key) => { lockedUntil = performance.now() + 500; setActive(key); };
}

export function render() {
  if (!showing("settings")) return;
  leave();
  fields.clear();
  if (!settings) {
    put(app, pageHead("Settings", INTRO),
      notice("error", settingsError, { actions: [subtle("Try again", reload)] }));
    return;
  }
  const ctx = {
    resolve, draftAt, setValue, relist, testVoice,
    register: (key, entry) => fields.set(key, entry),
    tavilyAvailable: settings.tavily_available,
    fishVoices: settings.fish_voices || [],
  };
  let jumpTo = () => {};
  const sections = Object.entries(settings.schema.properties)
    .filter(([key]) => !key.startsWith("$"))
    .map(([key, raw]) => {
      const node = resolve(raw);
      const card = renderSection([key], node, ctx);
      const item = navItem(key, node.title || key, () => {
        card.open = true;
        jumpTo(key);
        card.scrollIntoView({ block: "start" });
      });
      return { key, card, item, button: item.querySelector("button") };
    });
  const index = h("nav", { class: "card side settings-side", "aria-label": "Settings sections" },
    h("h3", {}, "Sections"),
    h("ul", {}, sections.map(({ item }) => item)),
    h("p", { class: "side-foot" }, h("code", {}, "settings.json")));
  put(app,
    pageHead("Settings", INTRO),
    h("div", { class: "split settings" }, index, h("div", { class: "settings-main" },
      h("div", { id: "settings-banner" }),
      sections.map(({ card }) => card))),
    h("div", { class: "savebar" },
      h("div", { class: "savebar-shell" },
        h("div", { class: "savebar-dock", id: "savebar-dock" },
          h("span", { class: "state", id: "save-state" }),
          h("div", { class: "savebar-actions" },
            h("button", { type: "button", class: "btn", id: "settings-revert", onclick: revert }, "Revert"),
            h("button", { type: "button", class: "btn primary", id: "settings-save", onclick: () => save(),
                          title: SAVE_TITLE }, "Save settings"))))));
  jumpTo = bindScrollSpy(sections) || jumpTo;
  renderBanner();
  updateSaveBar();
  syncSpeech();
  syncVoiceButtons();
  relist();
}

// justSaved: say when the saved settings apply, until the next edit redraws the bar.
function updateSaveBar(justSaved = false) {
  const status = document.getElementById("save-state");
  if (!status) return;
  const changes = countChanges(draft, settings.data);
  const changed = changes > 0;
  for (const button of app.querySelectorAll(".settings-side .item")) {
    const key = button.dataset.key;
    button.classList.toggle("dirty", !same(draft[key], settings.data[key]));
  }
  status.textContent = changed ? plural(changes, "unsaved change")
    : settings.restart_needed ? "Saved · restart the bridge to apply"
    : justSaved ? "Saved · StackChan uses it from the next conversation" : "No unsaved changes";
  status.className = `state${changed ? " dirty" : settings.restart_needed ? " warn" : justSaved ? " ok" : ""}`;
  document.getElementById("savebar-dock")?.classList.toggle("dirty", changed);
  document.getElementById("settings-save").disabled = !changed;
  document.getElementById("settings-revert").disabled = !changed;
}

function renderBanner(extra) {
  const banner = document.getElementById("settings-banner");
  if (!banner) return;
  put(banner,
    extra || null,
    settings.restart_needed
      ? notice("warn", "settings.json differs from what the running bridge loaded. Restart the bridge to apply it.",
               { alert: false })
      : null);
}

function syncSectionErrors() {
  for (const button of app.querySelectorAll(".settings-side .item")) {
    const entry = fields.get(button.dataset.key);
    button.classList.toggle("invalid", Boolean(entry?.box.classList.contains("invalid")));
  }
}

function clearOne({ box, message }) {
  box.classList.remove("invalid");
  message.hidden = true;
  message.textContent = "";
}

function clearError(path) {
  const leaf = fields.get(path.join("."));
  if (leaf && leaf.box.classList.contains("invalid")) clearOne(leaf);
  for (let length = path.length - 1; length > 0; length--) {
    const entry = fields.get(path.slice(0, length).join("."));
    if (entry && entry.box.classList.contains("invalid") && !entry.box.querySelector(".field.invalid")) clearOne(entry);
  }
  syncSectionErrors();
}

function clearErrors() {
  fields.forEach(clearOne);  // sections are in fields too, so this clears their marks
  syncSectionErrors();
}

function showErrors(errors) {
  clearErrors();
  const unplaced = [];
  let first = null;
  for (const error of errors) {
    const parts = error.path ? error.path.split(".") : [];
    let entry = null;
    for (let length = parts.length; length > 0 && !entry; length--) entry = fields.get(parts.slice(0, length).join("."));
    if (!entry) { unplaced.push(error.message); continue; }
    entry.box.classList.add("invalid");
    entry.message.hidden = false;
    entry.message.textContent = entry.message.textContent ? `${entry.message.textContent} ${error.message}` : error.message;
    const card = entry.box.closest("details");
    if (card) { card.open = true; card.classList.add("invalid"); }
    first = first || entry.box;
  }
  syncSectionErrors();
  renderBanner(notice("error", `Not saved: ${plural(errors.length, "problem")} to fix.`, { items: unplaced }));
  if (first) first.scrollIntoView({ block: "center" });
}

function revert() {
  discard();
  render();
}

export async function save({ overwrite = false } = {}) {
  if (!settings) return;
  if (!dirty() && !overwrite) return;
  try {
    const etag = overwrite ? (await api("/admin/api/settings")).etag : settings.etag;
    const sent = structuredClone(draft);
    const result = await api("/admin/api/settings", { method: "PUT", body: { data: sent }, etag });
    if (result.ok) {
      const edited = draft;
      loadSettings(await api("/admin/api/settings"));
      if (!same(edited, sent)) draft = edited;  // keep edits made while saving
      clearErrors();
      renderBanner();
      updateSaveBar(true);
    } else if (result.status === 400) {
      showErrors(result.data.errors || [{ path: "", message: result.data.error }]);
    } else if (result.status === 412) {
      renderBanner(notice("warn", "settings.json changed on disk after you opened it.", { actions: [
        subtle("Load the file", reload),
        subtle("Overwrite it with mine", () => save({ overwrite: true })),
      ] }));
      document.getElementById("settings-banner")?.scrollIntoView({ block: "center" });
    } else {
      toast(result.data.error || `Not saved (HTTP ${result.status}).`);
    }
  } catch (error) { failed(error); }
}

async function reload() {
  try {
    loadSettings(await api("/admin/api/settings"));
    render();
  } catch (error) { failed(error); }
}
