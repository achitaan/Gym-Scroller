"""Checks on words written by an AI. Text in, clean text or a refusal out, no I/O.

An AI writes the words here and never the figures. In a note it puts {1} where the first piece of its evidence belongs,
and the app fills in the value and what was measured, so a right number cannot be given a wrong meaning unseen. Any
other figure is refused, apart from the few that only count: "rep 4", "3 sets of 5", "RPE 8", a date.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Literal

from ..errors import invalid

# ---------- text that is safe to show ----------
_JOINERS = "\u200c\u200d"       # invisible, but some scripts and emoji need them
_LINK = re.compile(r"\w+://|\bwww\.|\b(?:mailto|javascript|data):\S|"
                   r"\b[\w-]+\.(?:com|net|org|io|app|ai|dev|co|me|ly|gg|link|xyz|info|shop|site|online|ru|cn|de|uk)\b",
                   re.IGNORECASE)
_MARKUP = re.compile(r"</?[a-z!][^<>]*>|&(?:#\w+|[a-z]+);|\]\(", re.IGNORECASE)
_EMPHASIS = re.compile(r"\*\*|__|`+|^#{1,6}\s+", re.MULTILINE)        # carries no meaning, so it is just taken out


def plain(text: str, name: str, shortest: int, longest: int, one_line: bool = False) -> str:
    """The app shows this next to the user's own data, so it must be what it looks like."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\t", " ")
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"} and c != "\n" and c not in _JOINERS
           for c in text):
        raise _no(f"The {name} contains invisible control or direction characters. Send plain text.")
    text = _EMPHASIS.sub("", text)
    text = " ".join(text.split()) if one_line else re.sub(r"\n{3,}", "\n\n", re.sub(r"[^\S\n]+", " ", text)).strip()
    if not shortest <= len(text) <= longest:
        raise _no(f"The {name} has {len(text)} characters. It needs {shortest} to {longest}.")
    if _LINK.search(text):
        raise _no(f"The {name} contains a link. The app shows plain text only, so leave it out.")
    if _MARKUP.search(text):
        raise _no(f"The {name} contains markup. The app shows plain text only, so leave it out.")
    return text


def _no(message: str) -> Exception:
    return invalid(f"Nothing was saved. {message}")


def _tidy(text: str) -> str:
    """One spelling for each sign, so that a look-alike cannot slip past the checks."""
    text = unicodedata.normalize("NFKC", text.replace("º", "°").replace("٪", "%"))
    text = text.translate(dict.fromkeys(map(ord, _JOINERS)))
    return re.sub(r"[‐‑‒–—−]", "-", text).replace("∕", "/").replace("⁄", "/").replace("’", "'")


# ---------- what an AI must not say here ----------
# Both lists are a net, not a proof. They hold what models really write, in the languages this app is mostly used in.
_BODY = re.compile(
    r"\b(?:injur\w*|pain(?:s|ful|killers?)?|hurt(?:s|ing)?|sore(?:ness)?|aches?|aching|tend(?:in|on)\w*|torn|tore|"
    r"sprain\w*|strained|herni\w*|sciatic\w*|(?:slipped|bulging) dis[ck]s?|dis[ck]s? (?:get|are|is)|inflam\w*|"
    r"arthrit\w*|diagnos\w*|rehab\w*|"
    r"ibuprofen|paracetamol|aspirin|nsaids?|medication|medicine|cortisone|steroids?|surgery|"
    r"schmerz\w*|verletz\w*|douleurs?|blessures?|dolor(?:es|e)?|lesi[oó]n(?:es)?|infortun\w*)\b", re.IGNORECASE)
_DONE = (r"(?:changed|updated|applied|edited|adjusted|added|removed|deleted|replaced|swapped|lowered|raised|started|"
         r"stopped|begun|set up|programmed|logged)")
_ACTED = re.compile(
    rf"\b(?:I|we)(?:'ve| have)?(?: (?:now|just|already|also))* {_DONE}\b[^.!?\n]{{0,80}}"
    r"\b(?:hevy|routines?|program(?:me)?|workouts?|log|tests?|squat day|bench day|deadlift day)\b|"
    rf"\b(?:hevy|routine|program(?:me)?)(?: (?:in|on) hevy)? (?:has been|have been|was|is now|is already) {_DONE}\b",
    re.IGNORECASE)

# ---------- figures ----------
# An app sends this text, so no pattern may take long on any input: every repetition is bounded.
_UNIT = (r"(?:%|°|(?:kgs?|kilos?|kilogram(?:me)?s?|lbs?|pounds?|m/s|cm/s|mm|cm|m|met(?:er|re)s?|centimet(?:er|re)s?|"
         r"inch(?:es)?|s|secs?|seconds?|ms|deg|degrees?|percent|per cent|prozent|points?|times|fold)\b)")
_COUNT = (r"(?:reps?|sets?|sessions?|tests?|attempts?|weeks?|"                 # and in de, fr, es, it, pt
          r"wdh|wiederholung(?:en)?|satz|sätzen?|einheit(?:en)?|versuche?|wochen?|répétitions?|séries?|séances?|"
          r"essais?|semaines?|repetici(?:ón|ones)|series?|sesi(?:ón|ones)|intentos?|semanas?|ripetizion[ei]|session[ei]|"
          r"tentativ[aio]s?|settiman[ae]|repetiç(?:ão|ões)|sess(?:ão|ões))")
_LOOSE = (r"(?:more|fewer|extra|other|slow(?:er|est)?|fast(?:er|est)?|hard|heavy|heaviest|light|top|work|working|"
          r"warm-?up|back-?off|paused|full|first|last|next|best|good|completed|missed|failed|filmed|planned|training)")
_END = rf"(?![\w}}]|[.,/]\d|\s?{_UNIT})"          # "rep 4" is a count, "rep 4 cm" and "rep 4.5" are not
_AND = r"\s?(?:,|and|und|et|y|e|to|or|bis|-|vs|versus|through)\s?"
_RPE = r"(?:10|\d)(?:[.,]5)?"
_DAY, _MONTH = r"(?:3[01]|[12]\d|0?[1-9])(?:st|nd|rd|th)?", (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sept?(?:ember)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)\b\.?")
_DATE = re.compile(rf"\b20\d\d-\d\d-\d\d\b|\b{_DAY} {_MONTH}(?:,? 20\d\d\b)?|"
                   rf"\b{_MONTH} {_DAY}(?:,? 20\d\d\b)?{_END}")
_COUNTS = [re.compile(p, re.IGNORECASE) for p in (
    rf"\b(?:RPE|RIR)(?: of| at)? ?{_RPE}(?:{_AND}{_RPE})?{_END}|@ ?{_RPE}{_END}|\b\d RIR\b",
    r"\be?\d ?RM\b",
    rf"(?<![\w.,{{])\d ?[x×] ?\d{_END}",
    rf"(?<![\w.,{{-])\d(?:st|nd|rd|th)?(?:(?: ?(?:-|to|or|of) ?)\d)?[ -](?:{_LOOSE} )?{_COUNT}"
    rf"(?: (?:of|x) \d{_END})?(?!\w)",
    rf"\b{_COUNT}\.?(?: of| no\.?| number|[ -]?#)?[ -]?\d(?:{_AND}(?:{_COUNT} )?\d){{0,8}}(?: of \d)?{_END}")]
_TWO = r"\d{1,2}"
_DOSE = [re.compile(p, re.IGNORECASE) for p in (            # what to do, not what was measured
    rf"(?<![\w.,{{]){_TWO} ?[x×] ?{_TWO}{_END}",
    rf"(?<![\w.,{{]){_TWO}(?: ?(?:-|to|or) ?{_TWO})?[ -]?"
    rf"(?:reps?|sets?|s|secs?|seconds?|min|minutes?|weeks?|sessions?)\b(?: of {_TWO}{_END})?",
    rf"\b(?:reps?|sets?)(?: of)? {_TWO}{_END}", r"(?<![\w-])\d-\d-\d(?:-\d)?(?![\w-])")]
_PLACE = [re.compile(p, re.IGNORECASE) for p in (           # how to set up, and how heavy as a share of the max
    rf"(?<![\w.,{{]){_TWO}(?: ?(?:-|to|or) ?{_TWO})? ?(?:%|percent) of (?:(?:your|the|my) )?(?:[a-z]+ ){{0,3}}"
    r"(?:max|e?1RM)\b",
    rf"(?<![\w.,{{]){_TWO}(?:[.,]\d)?(?: ?(?:-|to|or) ?{_TWO})?[ -]?(?:cm|inch(?:es)?|degrees?|°)",
    r"\bby (?:at most |no more than |only |about )?\d(?:[.,]\d{1,2})? ?(?:kg|lbs?|%|percent)(?!\w)")]   # a small step
_FIGURE = re.compile(rf"[+-]?\d[\d.,:/]{{0,12}}(?:\s?{_UNIT})?", re.IGNORECASE)

_ONES = r"(?:one|two|three|four|five|six|seven|eight|nine)"
_TENS = (r"(?:ten|eleven|twelve|(?:thir|four|fif|six|seven|eigh|nine)teen|twenty|thirty|forty|fifty|sixty|seventy|"
         r"eighty|ninety|hundreds?|thousands?|dozens?)")
_SHARES = re.compile(
    r"\b(?:one|a|two|three|four)[ -](?:thirds?|quarters?|fifths?|tenths?) (?:of|the|more|less|slower|faster|lower|"
    r"higher|weaker|stronger)\b|\b(?:two|three|four)[ -](?:thirds|quarters|fifths|tenths)\b|"
    r"(?<!first )(?<!second )(?<!upper )(?<!lower )(?<!top )(?<!bottom )(?<!other )(?<!last )"
    r"\bhalf (?:of|the|as|its|your|an?)\b|"
    rf"\b(?:{_ONES}|{_TENS})(?: (?:chances?|times?|cases?|lifts?|singles?))? (?:in|out of) (?:every )?"
    rf"(?:{_ONES}|{_TENS})\b(?! {_COUNT}\b)|"
    r"\b(?:twice|double|triple|(?:two|three|four|five) times) (?:as|the|its|your|that|faster|slower|more|less)\b|"
    r"\b(?:doubled|tripled|halved)\b", re.IGNORECASE)
_SPELLED = re.compile(
    rf"\b(?:{_ONES}|{_TENS}|half)(?:[ -](?:{_ONES}|{_TENS}|and|point|an?|more|extra)){{0,6}}[ -]"
    r"(?:%|(?:kgs?|kilos?|kilogram(?:me)?s?|lbs?|pounds?|percent|per cent|"
    r"centimet(?:er|re)s?|met(?:er|re)s?|inch(?:es)?|degrees?|seconds?)\b)", re.IGNORECASE)
_LARGE = re.compile(rf"\b{_TENS}\b", re.IGNORECASE)
_MARKER = re.compile(r"\{(\d{1,2})\}")
_STUCK = re.compile(rf"[\w+\-<>±/.,]\{{\d{{1,2}}\}}|\{{\d{{1,2}}\}}(?:[\w/{{]|\s?{_UNIT})", re.IGNORECASE)

Kind = Literal["words", "dose", "instruction"]


def figures(text: str, kind: Kind = "words") -> list[str]:
    """The figures left after taking out what may be written. `dose` also allows sets, reps and seconds of any size."""
    text = _MARKER.sub(" ¤ ", _tidy(text).replace("\n", " ¶ "))
    text = _DATE.sub(" ¤ ", re.sub(r"[^\S\n]+", " ", text))
    allowed = (_PLACE if kind == "instruction" else []) + (_DOSE if kind != "words" else []) + _COUNTS
    for pattern in allowed:            # the longest forms first, so that "3 sets of 5" is not cut in two
        text = pattern.sub(" ¤ ", text)
    found = [m.group().rstrip(".,:/ ") for m in _FIGURE.finditer(text)]
    spelled = [_SHARES] + ([_LARGE, _SPELLED] if kind == "words" else [_SPELLED])
    for pattern in spelled:
        found += [m.group() for m in pattern.finditer(text) if kind == "words" or "second" not in m.group().lower()]
    found = list(dict.fromkeys(found))
    return [f for f in found if not any(f != other and f in other for other in found)]


def _with_marker(text: str, found: list[str]) -> str | None:
    """The AI's own sentence, corrected, because an example of one's own mistake is the easiest to follow.

    Not with more than one figure or with words: what comes out may not make sense.
    """
    figure = found[0]
    if len(found) > 1 or not any(c.isdigit() for c in figure):
        return None
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", _tidy(text)):
        if figure in sentence and len(sentence) <= 200:
            return sentence.replace(figure, "{1}", 1)
    return None


def checked(text: str, name: str, shortest: int, longest: int, *, kind: Kind = "words", one_line: bool = True,
            markers: bool = False) -> str:
    """The text as it may be stored. `markers`: this text has evidence, so {1} can stand for a figure."""
    text = plain(text, name, shortest, longest, one_line)
    tidy = _tidy(text)
    if found := _BODY.search(tidy):
        raise _no(f'The {name} says "{found.group()}". Nothing about injuries, pain, a diagnosis or medicine is stored '
                  "here. Tell the user in the chat that a professional should look at it.")
    if found := _ACTED.search(tidy):
        raise _no(f'The {name} says "{found.group()}". You cannot do that: the user does it in the app. Say what you '
                  'suggest, for example "I suggest one set less".')
    if "{" in text or "}" in text:
        if not markers:
            raise _no(f"The {name} cannot hold markers like {{1}}. They work only in the body of a note.")
        if stuck := _STUCK.search(tidy):
            raise _no(f'Write markers on their own: "{stuck.group()}" should be a word, a space and then {{1}}. '
                      'The app adds the unit. For example "it slowed down by {1}".')
        if set("{}") & set(_MARKER.sub("", text)):
            raise _no(f"Braces in the {name} are only for markers like {{1}}.")
    if found := figures(text, kind):
        quoted = ", ".join(f'"{f}"' for f in found[:5])
        raise _no(f"The {name} states {quoted}. {_advice(text, found, kind, markers)}")
    return text


def _advice(text: str, found: list[str], kind: Kind, markers: bool) -> str:
    if markers:
        better = _with_marker(text, found) or "The bar stopped {1} of the way up."
        return ("Do not type figures: put the ref that holds it in evidence and write its place in that list. For "
                f'example "{better}" with the ref first in evidence. The app fills in the value and what it measures. '
                'Only counts like "rep 4", "3 sets of 5" or "RPE 8" are typed.')
    if kind == "words":
        return ('Say it in words, for example "the bar slowed in the last rep". Only counts like "rep 4", "3 sets of '
                '5" or "RPE 8" are allowed here. Measured figures belong in the body of a note as {1}, loads in the '
                "sets themselves.")
    return ('Only what to do is allowed here, for example "3 sets of 5 at RPE 8, pause for 2 seconds". Loads belong '
            "in the sets, measured figures in the body of a note as {1}.")


def markers(text: str) -> list[int]:
    return [int(n) for n in _MARKER.findall(text)]


def filled(text: str, values: dict[int, str]) -> str:
    """The text as the user reads it."""
    return _MARKER.sub(lambda m: values[int(m[1])], text)


# ---------- one change at a time ----------
_SECOND = re.compile(
    r"\b(?:also|additionally|in addition|as well as|on top of that)\b|"
    r"\band (?:then )?(?:wear|sleep|eat|add|drop|cut|switch|change|take|stop|start using)\b|"
    r"[.;] [^.;]{0,80}\b(?:sleep|eat|calories|protein|creatine|wear)\b", re.IGNORECASE)


def second_change(instruction: str) -> str | None:
    """What makes this look like two changes. A test of two cannot say which one worked."""
    found = _SECOND.search(instruction)
    return found.group().strip(" .;") if found else None
