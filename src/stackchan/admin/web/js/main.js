// StackChan console: shows how StackChan and the bridge are doing, and edits prompts/, the people StackChan knows and
// settings.json through the bridge's /admin/api. Each page module exports render() and, as it needs them, load() to
// fetch what it shows before the console opens, dirty() and save() for unsaved edits, discard() to drop edits on
// log out, and leave() to stop work tied to the visible page.
import { SignedOut, onRefused, setToken } from "./api.js";
import { hashToken, readToken, showGate } from "./gate.js";
import * as home from "./home.js";
import * as memory from "./memory.js";
import * as prompts from "./prompts.js";
import * as settings from "./settings.js";
import { app, h, put } from "./ui.js";

const PAGES = { home, prompts, memory, settings };
const pages = Object.values(PAGES);
const tabs = document.querySelector(".tabs");
const current = () => PAGES[document.body.dataset.tab];
const anyUnsaved = () => pages.some((page) => page.dirty?.());

function signIn(token) {
  setToken(token);
  start();
}

function signOut(message) {
  current().leave?.();
  setToken(null);
  showGate(message, signIn);
}

async function start() {
  current().leave?.();
  document.body.dataset.view = "loading";
  put(app, h("div", { class: "loading" }, "Loading…"));
  try {
    await Promise.all(pages.map((page) => page.load?.()));
  } catch (error) {
    if (!(error instanceof SignedOut)) put(app, h("div", { class: "loading" }, error.message));
    return;
  }
  document.body.dataset.view = "app";
  render();
}

function render() {
  if (document.body.dataset.view !== "app") return;
  for (const button of tabs.querySelectorAll("button")) {
    button.setAttribute("aria-selected", String(button.dataset.tab === document.body.dataset.tab));
  }
  current().render();
}

for (const button of tabs.querySelectorAll("button")) {
  button.addEventListener("click", () => {
    if (document.body.dataset.tab !== button.dataset.tab) current().leave?.();
    document.body.dataset.tab = button.dataset.tab;
    render();
  });
}

onRefused(() => signOut("That token didn't work. Copy STACKCHAN_TOKEN from .env."));

document.getElementById("forget").addEventListener("click", () => {
  if (anyUnsaved() && !confirm("Discard unsaved changes?")) return;
  for (const page of pages) page.discard?.();
  signOut();
});

window.addEventListener("beforeunload", (event) => {
  if (anyUnsaved()) event.preventDefault();
});

document.addEventListener("keydown", (event) => {
  if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "s" || document.body.dataset.view !== "app") return;
  event.preventDefault();
  current().save?.();
});

window.addEventListener("hashchange", () => {  // a #token= link opened in a tab that already shows the page
  if (hashToken()) signIn(readToken());
});

const token = readToken();
if (token) signIn(token); else signOut();
