// Schema-driven section, subsection, and field builders for the Settings page.
import { h } from "./ui.js";

const PROVIDER_LABELS = { openai: "ChatGPT", anthropic: "Claude", gemini: "Gemini", local: "Local" };
const SEARCH_LABELS = { duckduckgo: "DuckDuckGo", tavily: "Tavily" };
const REASONING_LABELS = { "not supported": "Server default", default: "Model default", none: "None",
                           minimal: "Minimal", low: "Low", medium: "Medium", high: "High", xhigh: "Extra high", max: "Max" };

// Keep saved values selectable even when a server no longer lists them.
function choices(key, node, value, ctx) {
  let options;
  if (key === "llm.provider") {
    options = node.enum.map((value) => ({ value, label: PROVIDER_LABELS[value] }));
  } else if (key === "llm.reasoning" || key.endsWith("_reasoning")) {
    options = node.enum.map((value) => ({ value, label: REASONING_LABELS[value] }));
  } else if (key === "tools.search_provider") {
    options = node.enum.map((option) => {
      const disabled = option === "tavily" && !ctx.tavilyAvailable;
      const name = SEARCH_LABELS[option] || option;
      return { value: option, label: disabled ? `${name} (requires TAVILY_API_KEY in .env)` : name, disabled };
    });
  } else if (key === "speech.fish_voice") {
    options = [{ value: "", label: "Default (no reference clip)" },
               ...ctx.fishVoices.map((name) => ({ value: name, label: name }))];
  } else if (node.enum || node.examples) {
    options = (node.enum || node.examples).map((option) => ({ value: option, label: option }));
  } else {
    return null;
  }
  if (!options.some((option) => option.value === value)) options.unshift({ value, label: `${value} (not listed)` });
  return options;
}

function children(path, node, ctx, layout = "rows") {
  const value = ctx.draftAt(path) || {};
  const className = layout === "rows" ? "fields" : `fields fields--${layout}`;
  return h("div", { class: className }, Object.entries(node.properties).map(([key, child]) => {
    if (layout === "toggles" && key === "search_provider") return null;
    if (layout === "toggles" && key === "search_web") {
      const toggle = renderField([...path, key], child, value[key], ctx, layout);
      const provider = renderField([...path, "search_provider"], node.properties.search_provider,
                                   value.search_provider, ctx);
      provider.hidden = !value.search_web;
      toggle.append(provider);
      return toggle;
    }
    const resolved = ctx.resolve(child);
    return resolved.type === "object" && resolved.properties
      ? renderSubsection([...path, key], resolved, ctx)
      : renderField([...path, key], resolved, value[key], ctx, layout);
  }));
}

export function renderSection(path, node, ctx) {
  const key = path.at(-1);
  const message = h("p", { class: "error", hidden: true });
  const meta = key === "server" ? h("span", { class: "meta-pill" }, "Restart required") : null;
  const box = h("details", { class: "card section", open: true, "data-section": key },
    h("summary", {},
      h("span", { class: "section-title" },
        h("h2", {}, node.title || key),
        node.description ? h("p", {}, node.description) : null),
      h("span", { class: "section-end" }, meta, h("span", { class: "chev", "aria-hidden": "true" }))),
    h("div", { class: "section-body" },
      message,
      children(path, node, ctx, key === "tools" ? "toggles" : "rows")));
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

  ctx.register(key, { box, message });
  return box;
}

function renderField(path, node, value, ctx, layout = "rows") {
  if (node.type === "boolean") return renderBooleanField(path, node, value, ctx, layout);
  const id = `f-${path.join("-")}`;
  const key = path.join(".");
  const title = node.title || path.at(-1);
  if (key === "speech.fish_voice") value ??= "";
  const options = choices(key, node, value, ctx);
  let control, note;

  if (path[0] === "llm" && key.endsWith("_model")) {
    control = h("select", { id, onchange: (event) => ctx.setValue(path, event.target.value) });
    note = h("p", { class: "help warn", hidden: true });
  } else if (options) {
    if (key === "tools.search_provider" && value === "tavily" && !ctx.tavilyAvailable) {
      note = h("p", { class: "help warn" }, "TAVILY_API_KEY is missing. Using DuckDuckGo until you add it.");
    } else if (key === "speech.fish_voice" && value && !ctx.fishVoices.includes(value)) {
      note = h("p", { class: "help warn" }, `Missing reference for “${value}”. Using the default voice until both files are available.`);
    }
    control = h("select", { id, onchange: (event) => {
      ctx.setValue(path, event.target.value);
      if (note) note.hidden = event.target.value !== value;
    } }, options.map((option) => h("option", { value: option.value, selected: option.value === value,
                                               disabled: option.disabled }, option.label)));
  } else if (node.type === "integer") {
    control = h("input", { id, type: "number", step: "1", inputmode: "numeric", min: node.minimum, max: node.maximum,
                           value: value ?? "",
                           oninput: (event) => ctx.setValue(path, event.target.value === "" ? null : Number(event.target.value)) });
  } else {
    control = h("input", { id, type: "text", value: value ?? "", spellcheck: "false", autocomplete: "off",
                           oninput: (event) => ctx.setValue(path, event.target.value),
                           onchange: key === "llm.base_url" ? ctx.relist : null });
  }

  let test = null;
  if (key === "speech.fish_voice" || key.startsWith("speech.voices.")) {
    const label = key === "speech.fish_voice" ? "Test voice" : `Test ${title} voice`;
    test = h("button", { type: "button", class: "btn voice-test", title: label,
                         onclick: () => ctx.testVoice(key, test) }, "Test");
  }
  const input = test ? h("div", { class: "control-row" }, control, test) : control;
  const message = h("p", { class: "error", hidden: true });
  const box = h("div", { class: `field${layout === "compact" ? " field--compact" : ""}` },
    h("div", { class: "field-text" },
      h("label", { for: id }, title),
      node.description ? h("p", { class: "help" }, node.description) : null),
    h("div", { class: "field-control" }, input, note, message));
  ctx.register(key, { box, message, control, note, test });
  return box;
}
