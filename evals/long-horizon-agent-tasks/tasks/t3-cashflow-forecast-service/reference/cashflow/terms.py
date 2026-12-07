"""Reading payment terms that a contract states only as Hungarian free text.

Every such text describes the same three things as the structured `billing` object:

- frequency: monthly ("havonta", "havi", "hónap") or quarterly ("negyedév", "negyedéves");
- timing: in advance (payable within the period itself) or in arrears (payable in the month after
  the period: "utólag", "a tárgyhónapot követő hónap", "a negyedév lezárását követő hónap");
- the day of that month: digits ("10. napjáig", "hó 15-ig") or an ordinal word ("tizedik napján";
  "a negyedév első napján" is day 1).

The parser reads meaning, not fixed sentences: it looks for these signals anywhere in the text.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

MONTHLY = "monthly"
QUARTERLY = "quarterly"
ADVANCE = "advance"
ARREARS = "arrears"


@dataclass(frozen=True)
class Terms:
    frequency: str  # MONTHLY | QUARTERLY
    timing: str     # ADVANCE | ARREARS
    due_day: int    # 1..28


class TermsError(ValueError):
    """The text does not state frequency, timing and day unambiguously."""


ORDINAL_DAYS = {
    "első": 1, "második": 2, "harmadik": 3, "negyedik": 4, "ötödik": 5, "hatodik": 6,
    "hetedik": 7, "nyolcadik": 8, "kilencedik": 9, "tizedik": 10, "tizenegyedik": 11,
    "tizenkettedik": 12, "tizenharmadik": 13, "tizennegyedik": 14, "tizenötödik": 15,
    "tizenhatodik": 16, "tizenhetedik": 17, "tizennyolcadik": 18, "tizenkilencedik": 19,
    "huszadik": 20, "huszonegyedik": 21, "huszonkettedik": 22, "huszonharmadik": 23,
    "huszonnegyedik": 24, "huszonötödik": 25, "huszonhatodik": 26, "huszonhetedik": 27,
    "huszonnyolcadik": 28,
}

# "követő" = following (the period); "következő" (next) is not the same word and is not a signal
# on its own, because an advance text could say "a következő negyedévre" (for the next quarter).
_ARREARS = re.compile(r"utólag|követő|lezárását követően|lejártát követően")
_QUARTERLY = re.compile(r"negyedév")
_MONTHLY = re.compile(r"\bhav|\bhónap|\bhó\b")
_DIGIT_DAY = re.compile(r"(?<![0-9])([0-9]{1,2})(?![0-9])")
_WORD = re.compile(r"\w+")


def parse_terms(text: str) -> Terms:
    if not isinstance(text, str) or not text.strip():
        raise TermsError("empty payment terms")
    t = text.lower()

    if _QUARTERLY.search(t):
        frequency = QUARTERLY
    elif _MONTHLY.search(t):
        frequency = MONTHLY
    else:
        raise TermsError(f"no billing frequency in: {text!r}")

    timing = ARREARS if _ARREARS.search(t) else ADVANCE

    day = _day_of_month(t)
    if day is None:
        raise TermsError(f"no due day in: {text!r}")
    if not 1 <= day <= 28:
        raise TermsError(f"due day {day} out of range 1-28 in: {text!r}")
    return Terms(frequency, timing, day)


def _day_of_month(t: str) -> int | None:
    digits = {int(m) for m in _DIGIT_DAY.findall(t)}
    if len(digits) == 1:
        return digits.pop()
    if len(digits) > 1:
        raise TermsError(f"more than one day number in: {t!r}")
    # An ordinal word directly before "nap..." (napján, napjáig, napja) is the day of the month;
    # "a negyedév első hónapjának ..." names a month, not a day.
    words = _WORD.findall(t)
    for word, following in zip(words, words[1:]):
        if word in ORDINAL_DAYS and following.startswith("nap"):
            return ORDINAL_DAYS[word]
    return None
