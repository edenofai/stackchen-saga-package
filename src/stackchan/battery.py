"""Insert the measured battery level in low-battery notifications before synthesizing speech."""

import re


LEVEL_PLACEHOLDER = "<battery_level>"
LEVEL_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
               "sixteen seventeen eighteen nineteen twenty").split()  # the firmware only asks at 20% or less
NUMBER_WORDS = "|".join([*LEVEL_WORDS, "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
                         "hundred", "thousand", "point", "minus", "negative"])
PERCENTAGE = re.compile(
    rf"(?<!\w)(-?\d+(?:[.,]\d+)*|(?:{NUMBER_WORDS})(?:[ -]+(?:and[ -]+)?(?:{NUMBER_WORDS}))*)"
    r"\s*(?:per ?cent\b|%)", re.IGNORECASE,
)
SENTENCE_END = re.compile(r"[!?\n]|\.(?!\d)")


def fill_battery_level(level, line):
    opening = SENTENCE_END.split(line, maxsplit=1)[0]
    if line.count(LEVEL_PLACEHOLDER) != 1 or LEVEL_PLACEHOLDER not in opening or PERCENTAGE.search(opening):
        raise ValueError("The reminder must use the battery placeholder once in the opening sentence")
    return line.replace(LEVEL_PLACEHOLDER, f"{LEVEL_WORDS[level]} percent")
