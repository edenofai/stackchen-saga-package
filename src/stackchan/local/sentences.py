"""Turn a reply into speakable sentences."""

import re


# Split after sentence punctuation followed by space, CJK sentence punctuation, or a line break.
SENTENCE = re.compile(r"[.!?;…]+[\"'”’)\]]*\s+|[。！？；…]+[”’」』）]*|\n+")
MARKUP = re.compile(r"</?think>|^\s*[-+•]\s+|[*_#`~|>]+|\[(.*?)\]\(.*?\)|[\[\]]"
                    r"|[\U0001F000-\U0001FAFF☀-➿️]")
DEGREES = re.compile(r"\s*°\s*([CF]?)(?![A-Za-z])")
HAN = re.compile(r"[㐀-鿿豈-﫿]")  # CJK ideographs, including compatibility forms


def split(text):
    """Split text into speakable sentences, so each can be voiced while the next is synthesized."""
    pieces, start = [], 0
    for match in SENTENCE.finditer(text):
        pieces.append(text[start:match.end()])
        start = match.end()
    pieces.append(text[start:])
    return [line for line in map(speakable, pieces) if line]


def speakable(text):
    """Drop Markdown and emoji a voice would read aloud, and spell out degree units."""
    text = DEGREES.sub(lambda match: degrees(match.group(1), bool(HAN.search(text))), text)
    return " ".join(MARKUP.sub(r"\1", text).split())


def degrees(unit, chinese):
    """Kokoro reads 18.8°C as "18, eight degrees C"; spell the unit out."""
    if chinese:
        return {"C": "摄氏度", "F": "华氏度"}.get(unit, "度")
    return {"C": " degrees Celsius", "F": " degrees Fahrenheit"}.get(unit, " degrees")
