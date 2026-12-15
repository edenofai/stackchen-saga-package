// Schema-driven section, subsection, and field builders for the Settings page.
import { h } from "./ui.js";

const SEARCH_LABELS = { duckduckgo: "DuckDuckGo", tavily: "Tavily" };

// A dropdown's options: the server's models for the local model, else the schema's enum or examples. The saved value
// stays selectable when the list lacks it, so opening the page never changes a setting.
function choices(key, node, value, ctx) {
  let options;
  if (key === "local.model") {
    options = ctx.llm.models.map((id) => ({ value: id, label: id }));
  } else if (key === "local.web_search" && node.enum) {
    options = node.enum.map((option) => {
      const disabled = option === "tavily" && !ctx.tavilyAvailable;
      const name = SEARCH_LABELS[option] || option;
      return { value: option, label: disabled ? `${name} (requires TAVILY_API_KEY in .env)` : name, disabled };
    });
  } else if (node.enum || node.examples) {
    options = (node.enum || node.examples).map((option) => ({ value: option, label: option }));
  } else {
    return null;
  }
  if (!options.some((option) => option.value === value)) options.unshift({ value, label: `${value} (not listed)` });
  return options;
}

function noteFor(key, value, ctx) {
  const text = key === "local.model" ? ctx.llm.error
    : key === "local.web_search" && value === "tavily" && !ctx.tavilyAvailable
      ? "TAVILY_API_KEY is not set in .env. Using DuckDuckGo until you add it or switch to DuckDuckGo."
    : null;
  return text ? h("p", { class: "help warn" }, text) : null;
}

function children(path, node, ctx, layout = "rows") {
  const value = ctx.draftAt(path) || {};
  const className = layout === "rows" ? "fields" : `fields fields--${layout}`;
  return h("div", { class: className }, Object.entries(node.properties).map(([key, child]) => {
    const resolved = ctx.resolve(child);
    return resolved.type === "object" && resolved.properties
      ? renderSubsection([...path, key], resolved, ctx)
      : renderField([...path, key], resolved, value[key], ctx, layout);
  }));
}

export function renderSection(path, node, ctx) {
  const key = path.at(-1);
  const message = h("p", { class: "error", hidden: true });
  const props = Object.values(node.properties).map(ctx.resolve);
  const toggleGrid = props.length > 0 && props.every((child) => child.type === "boolean");
  const meta = key === "server" ? h("span", { class: "meta-pill" }, "Restart required") : null;
  const box = h("details", { class: "card section", open: true, "data-section": key },
    h("summary", {},
      h("span", { class: "section-title" },
        h("h2", {}, node.title || key),
        node.description ? h("p", {}, node.description) : null),
      h("span", { class: "section-end" }, meta, h("span", { class: "chev", "aria-hidden": "true" }))),
    h("div", { class: "section-body" },
      message,
      children(path, node, ctx, toggleGrid ? "toggles" : "rows")));
  ctx.register(path.join("."), { box, message });
  return box;
}

function renderSubsection(path, node, ctx) {
  const id = `s-${path.join("-")}`;
  const message = h("p", { class: "error", hidden: true });
  const props = Object.values(node.properties).map(ctx.resolve);
  // Flat groups of uniform scalar controls (e.g. per-language voices) scan cleanly as a 2-column grid.
  const compact = props.length > 1 && props.every((child) => child.type !== "object" && child.type !== "boolean");
  const box = h("div", { class: `subsection${compact ? " subsection--compact" : ""}`, role: "group", "aria-labelledby": id },
    h("div", { class: "subsection-head" },
      h("h3", { id }, node.title || path.at(-1)),
      node.description ? h("p", {}, node.description) : null),
    message,
    children(path, node, ctx, compact ? "compact" : "rows"));
  ctx.register(path.join("."), { box, message });
  return box;
}

function renderBooleanField(path, node, value, ctx, layout) {
  const id = `f-${path.join("-")}`;
  const key = path.join(".");
  const title = node.title || path.at(-1);
  const on = Boolean(value);
  const message = h("p", { class: "error", hidden: true });
  let box;

  if (layout === "toggles") {
    const toggle = h("input", {
      id, type: "checkbox", role: "switch", class: "switch", checked: on,
      onchange: (event) => ctx.setValue(path, event.target.checked),
    });
    box = h("div", { class: "field field--toggle toggle-card" },
      h("label", { class: "toggle-tile", for: id },
        h("span", { class: "field-text" },
          h("span", { class: "field-title" }, title),
          node.description ? h("span", { class: "help" }, node.description) : null),
        toggle),
      message);
  } else {
    const stateText = h("span", { class: `switch-state${on ? " is-on" : ""}`, "aria-hidden": "true" }, on ? "On" : "Off");
    const toggle = h("input", {
      id, type: "checkbox", role: "switch", class: "switch", checked: on,
      onchange: (event) => {
        const checked = event.target.checked;
        stateText.textContent = checked ? "On" : "Off";
        stateText.classList.toggle("is-on", checked);
        ctx.setValue(path, checked);
      },
    });
    box = h("div", { class: "field field--toggle" },
      h("div", { class: "field-text" },
        h("label", { for: id }, title),
        node.description ? h("p", { class: "help" }, node.description) : null),
      h("div", { class: "field-control" },
        h("div", { class: "switch-control" }, stateText, toggle), message));
  }

  ctx.register(key, { box, message, node, layout });
  return box;
}

export function renderField(path, node, value, ctx, layout = "rows") {
  if (node.type === "boolean") return renderBooleanField(path, node, value, ctx, layout);
  const id = `f-${path.join("-")}`;
  const key = path.join(".");
  const title = node.title || path.at(-1);
  const options = choices(key, node, value, ctx);
  const note = noteFor(key, value, ctx);
  let control;

  if (options) {
    control = h("select", { id, onchange: (event) => {
      ctx.setValue(path, event.target.value);
      if (key === "local.web_search" && note) note.hidden = event.target.value !== "tavily";
    } }, options.map((option) => h("option", { value: option.value, selected: option.value === value,
                                               disabled: option.disabled }, option.label)));
  } else if (node.type === "integer") {
    control = h("input", { id, type: "number", step: "1", inputmode: "numeric", min: node.minimum, max: node.maximum,
                           value: value ?? "",
                           oninput: (event) => ctx.setValue(path, event.target.value === "" ? null : Number(event.target.value)) });
  } else {
    control = h("input", { id, type: "text", value: value ?? "", spellcheck: "false", autocomplete: "off",
                           oninput: (event) => ctx.setValue(path, event.target.value),
                           onchange: key === "local.base_url" ? ctx.onBaseUrlChange : null });
  }

  const message = h("p", { class: "error", hidden: true });
  const box = h("div", { class: `field${layout === "compact" ? " field--compact" : ""}` },
    h("div", { class: "field-text" },
      h("label", { for: id }, title),
      node.description ? h("p", { class: "help" }, node.description) : null),
    h("div", { class: "field-control" }, control, note, message));
  ctx.register(key, { box, message, node, layout });
  return box;
}
