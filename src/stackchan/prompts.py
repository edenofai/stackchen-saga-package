"""The prompts editable from /admin, one Markdown file each in the prompts folder."""

import logging
from dataclasses import asdict, dataclass
from pathlib import Path

from .settings import Conflict, Invalid, etag, write_atomic


@dataclass(frozen=True)
class Prompt:
    name: str  # also its path in the prompts folder, without .md
    title: str
    description: str
    placeholders: tuple[str, ...] = ()  # filled in with str.format, so other braces must be doubled
    takes_effect: str = "from the next conversation"  # when the bridge next reads it, as /admin says after a save


REGISTRY = {prompt.name: prompt for prompt in [
    Prompt("personality", "Personality",
           "Who StackChan is and how it behaves. This text opens the system prompt."),
    Prompt("memory-summary", "Memory summary",
           "Rewrites older turns as a summary once a conversation grows long. {messages} is replaced by the "
           "turns to summarize.", ("messages",)),
    Prompt("low-battery", "Low battery",
           "The spoken complaint when StackChan needs charging. Receives the previous line; <battery_level> is "
           "filled in with the measured percentage before speaking.",
           takes_effect="for the next reminder"),
]}
LEGACY_PATHS = {"memory-summary": "local/memory-summary", "low-battery": "system/low-battery"}


class PromptError(Exception):
    pass


def local_time(when):
    period = "AM" if when.hour < 12 else "PM"
    return f"{when.date()} {when.hour % 12 or 12}:{when.minute:02d}{period}"


def stamped(text, when):
    """A user message that says when it was said. The history keeps it, so each turn's prompt only extends the last
    one and the model server reuses its cache; a time in the system prompt would change it every minute."""
    return f"[Local time: {local_time(when)}]\n{text}"


def heard(text, name=None, sure=False):
    """What was said, and who said it when their voice matched someone in Memory."""
    if name and sure:
        return f"Heard from {name}: {text}"
    if name:
        return f"Heard from someone who sounds like {name}: {text}"
    return f"Heard: {text}"


# What heard() means, for the model: with people to choose from and no voice matched, it otherwise guesses.
HEARD = ('You know these people\'s voices. "Heard from <name>:" before what someone said means you recognized '
         'their voice, and "Heard from someone who sounds like <name>:" means it may be them. "Heard:" alone means '
         "you can't tell who is speaking, so don't call them by name or assume it is anyone above unless they say "
         "who they are. Don't talk about recognizing voices unless asked.")


def with_people(instructions, people):
    """The system prompt with the people in Memory, as People.all() lists them, and what heard() tells about them."""
    if not people:
        return instructions
    lines = [f"- {person['name']}: {person['notes']}" if person["notes"] else f"- {person['name']}"
             for person in people]
    return f"{instructions}\n\nPeople you know:\n" + "\n".join(lines) + f"\n\n{HEARD}"


def check(prompt, text):
    """Return the reasons text cannot replace prompt, if any."""
    if not text.strip():
        return ["Write something. An empty prompt would quietly change how StackChan behaves."]
    missing = [name for name in prompt.placeholders if "{" + name + "}" not in text]
    if missing:
        return [f"Keep {{{name}}}: StackChan fills it in." for name in missing]
    if prompt.placeholders:
        try:
            text.format(**dict.fromkeys(prompt.placeholders, ""))
        except (KeyError, IndexError, ValueError):
            return ["Braces mark placeholders here. Write {{ and }} for a literal brace."]
    return []


class Prompts:
    """The prompts as StackChan uses them. reload() picks up files edited by hand; save() is the page's edit."""

    def __init__(self, folder):
        self.folder = Path(folder)
        self.texts = {name: self.read(name) for name in REGISTRY}

    def file(self, name):
        return self.folder / f"{name}.md"

    def _source(self, name):
        """Prefer the flat prompt file, falling back to its older nested path when reading an older folder."""
        path = self.file(name)
        if not path.exists() and (legacy := LEGACY_PATHS.get(name)):
            fallback = self.folder / f"{legacy}.md"
            if fallback.exists():
                return fallback
        return path

    def read(self, name):
        """The file's text, held to the same checks as the page's edits."""
        path = self._source(name)
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise PromptError(f"Cannot read prompt {path}: {exc.strerror}.") from None
        if errors := check(REGISTRY[name], text):
            raise PromptError(f"Cannot use prompt {path}. {' '.join(errors)}")
        return text

    def reload(self):
        """Read every file again; a file that is missing or fails the checks keeps its last text."""
        for name in REGISTRY:
            try:
                self.texts[name] = self.read(name)
            except PromptError as exc:
                logging.warning("%s Keeping the previous text.", exc)

    def __getitem__(self, name):
        return self.texts[name]

    def catalog(self):
        self.reload()
        return [{**asdict(prompt), "file": f"{name}.md", "text": self.texts[name], "etag": etag(self.texts[name])}
                for name, prompt in REGISTRY.items()]

    def save(self, name, text, if_match):
        """Replace a prompt if it still matches if_match, the ETag the editor read; return the new ETag."""
        prompt = REGISTRY[name]
        text = text.replace("\r\n", "\n").strip()
        if errors := check(prompt, text):
            raise Invalid([{"path": name, "message": error} for error in errors])
        try:
            current = self.read(name)
        except PromptError:  # the page shows the text in use, so that is what it may replace
            current = self.texts[name]
        if if_match != etag(current):
            raise Conflict()
        write_atomic(self.file(name), text + "\n")
        self.texts[name] = text
        return etag(text)
