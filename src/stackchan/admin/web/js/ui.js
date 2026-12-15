// DOM building and the pieces every page shares.

export const app = document.getElementById("app");

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "value" || key === "checked" || key === "selected" || key === "open") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  return put(el, children);
}

export function put(el, ...children) {
  el.replaceChildren(...children.flat(Infinity).filter((child) => child !== null && child !== undefined && child !== false));
  return el;
}

// Work that finishes after the user moved on draws only into the tab that is still on screen.
export const showing = (tab) => document.body.dataset.tab === tab && document.body.dataset.view === "app";

export const plural = (count, word) => `${count} ${word}${count === 1 ? "" : "s"}`;
export const SAVE_TITLE = `Save (${/Mac|iPhone|iPad/.test(navigator.platform) ? "⌘" : "Ctrl+"}S)`;

let toastTimer;
export function toast(message) {  // errors only: confirmations show in the save bars
  const el = document.getElementById("toast");
  el.textContent = message;
  el.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove("show"), 3400);
}

export function pageHead(title, text, className = "") {
  return h("div", { class: `page-head ${className}`.trim() }, h("h1", {}, title), h("p", {}, text));
}

// alert: announced to screen readers when it appears; leave it off for notices that redraw with their page.
export function notice(kind, message, { items, actions, alert = true } = {}) {
  return h("div", { class: `notice ${kind}`, role: alert ? "alert" : null },
    h("p", {}, message),
    items && items.length ? h("ul", {}, items.map((text) => h("li", {}, text))) : null,
    actions ? h("div", { class: "row" }, actions) : null);
}

export const subtle = (label, onclick) => h("button", { type: "button", class: "btn subtle", onclick }, label);

// A sidebar entry; its dot shows while what it points to has unsaved changes.
export function navItem(key, label, onclick) {
  return h("li", {}, h("button", { type: "button", class: "item", "data-key": key, onclick },
    h("span", { class: "name" }, label), h("span", { class: "dot", title: "Unsaved" })));
}
