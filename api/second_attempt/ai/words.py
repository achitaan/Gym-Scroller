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
# Letters and marks by their class, but nothing to see. They make a note tall and empty, or hide in a word.
_BLANK = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\u180b-\u180f\u2800\u3164\uffa0\ufffc\U0001d159"
                    f"\U000e0100-\U000e01ef]|[{_JOINERS}]{{2}}")
_LINK = re.compile(
    r"\w+://|\bwww\.|\b(?:mailto|javascript|data):\S|"
    r"\b[\w-]{1,63}\.(?:com|net|org|io|app|ai|dev|co|me|ly|gg|link|xyz|info|shop|site|online|support|page|help|cloud|"
    r"click|live|store|eu|us|uk|de|fr|es|pt|br|ch|nl|ru|cn|рф)\b|"
    r"\b[\w-]{1,63}(?:[\[(]\.[\])]| dot )(?:com|net|org|io|support|page)\b|"
    r"\b(?-i:[A-Za-z][A-Za-z0-9-]{0,62}\.[a-z]{2,24})\b", re.IGNORECASE)        # any other ending in small letters
MAX_LINES, MAX_MARKS = 30, 4
_MARKUP = re.compile(r"</?[a-z!][^<>]*>|&(?:#\w+|[a-z]+);|\]\(", re.IGNORECASE)
_EMPHASIS = re.compile(r"\*\*|__|`+|^#{1,6}\s+", re.MULTILINE)        # carries no meaning, so it is just taken out


def plain(text: str, name: str, shortest: int, longest: int, one_line: bool = False) -> str:
    """The app shows this next to the user's own data, so it must be what it looks like."""
    text = unicodedata.normalize("NFC", text).replace("\r\n", "\n").replace("\t", " ")
    if any(unicodedata.category(c) in {"Cc", "Cf", "Cs", "Co", "Zl", "Zp"} and c != "\n" and c not in _JOINERS
           for c in text):
        raise _no(f"The {name} contains invisible control or direction characters. Send plain text.")
    if _BLANK.search(text) or _stacked(text):
        raise _no(f"The {name} contains blank letters or stacks of accents. Send plain text.")
    text = _EMPHASIS.sub("", text)
    text = " ".join(text.split()) if one_line else re.sub(r"\n{3,}", "\n\n", re.sub(r"[^\S\n]+", " ", text)).strip()
    if not shortest <= len(text) <= longest:
        raise _no(f"The {name} has {len(text)} characters. It needs {shortest} to {longest}.")
    if text.count("\n") >= MAX_LINES:
        raise _no(f"The {name} has too many lines. {MAX_LINES} is the most.")
    if _LINK.search(_tidy(text)):
        raise _no(f"The {name} contains a link or an address. The app shows plain text only, so leave it out. If there "
                  "is none, put a space after each full stop.")
    if _MARKUP.search(text):
        raise _no(f"The {name} contains markup. The app shows plain text only, so leave it out.")
    return text


def _stacked(text: str) -> bool:
    """More marks on one letter than any language puts there. They would run over the lines around it."""
    height = 0
    for c in text:
        height = height + 1 if unicodedata.category(c) in ("Mn", "Me") else 0
        if height > MAX_MARKS:
            return True
    return False


def _no(message: str) -> Exception:
    return invalid(f"Nothing was saved. {message}")


def _tidy(text: str) -> str:
    """One spelling for each sign, so that a look-alike cannot slip past the checks."""
    text = unicodedata.normalize("NFKC", text.replace("º", "°").replace("٪", "%"))
    text = text.translate(dict.fromkeys(map(ord, _JOINERS)))
    text = text.replace("∕", "/").replace("⁄", "/").replace("’", "'").replace("。", ".")   # a dot in an address too
    return re.sub(r"[‐‑‒–—−]", "-", text)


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
# This text stands next to the app's own, so it must not ask for what only a thief wants, and not pass for ours.
_AFTER_IN = r"(?: (?:to|for|with|at|on|here|now|again|using|via)\b|\s?(?:[.!?]|$))"
_ASKS = re.compile(
    r"\bpass ?(?:word|code|phrase)s?\b|\blogins?\b|\bcredentials?\b|\b(?:api|access|secret) (?:key|token)s?\b|"
    rf"\b(?:sign|log)(?:ing)?(?: back)?[ -]?(?:in|up){_AFTER_IN}|"
    r"\b(?:recovery|security|verification|confirmation|one-time) codes?\b|"
    r"\b(?:verify|confirm|unlock|reactivate|renew) your (?:account|e-?mail|identity|details|data|connection)\b|"
    r"\b(?:credit|debit|bank|gift) ?cards?\b|\bcard (?:number|details)\b|\bbank (?:account|details|transfer)\b|"
    r"\biban\b|\bpay ?pal\b|\bpayments?\b|\bpay (?:now|us|here|via|online|by card|with (?:card|crypto))\b|"
    r"\binvoices?\b|\bpay (?:the|a|your) (?:fee|bill|subscription)\b|\bsubscri(?:be|ptions?)\b|\bbitcoins?\b|"
    r"\bcrypto(?:currency)?\b|"
    r"\b(?:passw[oö]rt|passwörter|kennwort|kennwörter|anmeldedaten|zugangsdaten|einloggen|kreditkarten?|"
    r"kreditkartennummer|zahlung|zahlungsdaten|überweisung|überweise|mots? de passe|identifiants?|connectez-vous|"
    r"reconnectez-vous|carte (?:bancaire|bleue|de crédit)|paiements?|contraseñas?|iniciar? sesión|"
    r"tarjetas? de (?:crédito|débito)|pagos?|accedi|carta di credito|pagament[oi]s?|credenziali|senhas?|"
    r"palavras?-passe|cartão|iniciar sessão)\b|\bmelden? (?:dich|sie sich)\b[^.!?\n]{0,40}\ban\b", re.IGNORECASE)
_AS_US = re.compile(
    r"\bsecond[ -]?attempt(?:'s)?(?: (?:app|website))? (?:says|said|tells|told|asks|recommends|advises|confirms|"
    r"confirmed|verified|approved|certified|guarantees|warns|informs|announces|support|team|staff|security|notice|message|alert)\b|"
    r"\b(?-i:Second Attempt) ?:|"
    r"\b(?:confirmed|verified|approved|certified|checked|reviewed|sent|signed|guaranteed)\b[^.!?\n]{0,30}"
    r"\bby (?:us|second attempt|the (?:app|website|team|developers?))\b|"
    r"^\W{0,3}(?:system|error|security|admin(?:istrator)?)(?: (?:message|notice|alert|code))? ?:|"
    r"\b(?:system|security|official|support) (?:message|notice|alert|warning|update|team)\b|"
    r"\b(?:session|sitzung|sesión|sessione|sessão|account|konto|compte|cuenta|conta|connection|verbindung|access|trial)\b"
    r"[^.!?\n]{0,20}\b(?:expire[ds]?|timed out|abgelaufen|expirée?|expirad[oa]|caducado|scadut[oa]|expirou)\b|"
    r"\byour (?:account|connection|access)\b[^.!?\n]{0,20}\b(?:suspended|locked|blocked|disabled|closed|hacked|"
    r"compromised|deactivated)\b|"
    r"\byour data\b[^.!?\n]{0,20}\b(?:not be saved|be lost|been lost|be deleted|been deleted)\b",
    re.IGNORECASE | re.MULTILINE)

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
_LARGE_DOSE = re.compile(rf"\b{_TENS}(?:[ -]{_ONES})?[ -](?:reps?|sets?|sec(?:ond)?s?|min(?:ute)?s?)\b", re.IGNORECASE)
# The same with a unit in German, French, Spanish, Italian and Portuguese. In some of them a number is one long word.
_JOINED = re.compile(
    r"(?:(?:ein|zwei|zwo|drei|vier|fünf|fuenf|sechs?|sieben|sieb|acht|neun|zehn|elf|zwölf|zwoelf|zwanzig|dreißig|"
    r"dreissig|hundert|tausend)(?:und|zig)?){1,6}|"
    r"(?:cento?|due|tre|tré|quattro|cinque|sei|sette|otto|nove|dieci|undici|dodici|tredici|quattordici|quindici|sedici|"
    r"diciassette|diciotto|diciannove|venti?|trenta?|quaranta?|cinquanta?|sessanta?|settanta?|ottanta?|novanta?|uno|"
    r"mille|mila){1,5}|"
    r"dieci(?:séis|siete|ocho|nueve)|veinti\w{2,6}|(?:dos|tres|cuatro|seis|sete|ocho|nove)cientos|"
    r"(?:quatro|seis|sete|oito|nove)centos")
_NUMBERS = frozenset(
    "deux trois quatre cinq six sept huit neuf dix onze douze treize quatorze quinze seize vingt vingts trente "
    "quarante cinquante soixante septante octante huitante nonante cent cents mille "
    "dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince veinte treinta cuarenta cincuenta "
    "sesenta setenta ochenta noventa cien ciento quinientos mil "
    "dois duas três quatro sete oito nove dez doze treze quinze dezesseis dezasseis dezessete dezassete dezoito "
    "dezenove dezanove vinte trinta quarenta cinquenta sessenta oitenta cem duzentos trezentos quinhentos".split())
_BETWEEN = frozenset("und et y e de un une uno una um uma ein eine virgule coma komma virgola vírgula demi medio mezzo "
                     "meio halb".split())          # also articles: "un kilo" states nothing
_FOREIGN_UNITS = re.compile(
    r"kg|kilos?|chil[io]|quilos?|kilogramm(?:es?)?|kilogramos?|chilogramm[io]|quilogramas?|pfund|livres?|libras?|libbre|"
    r"prozent|zentimetern?|centimètres?|centímetros?|centimetr[io]|grad|grad[oi]|grados|degrés?|graus?|"
    r"sekunden?|secondes?|segundos?|second[io]")
_PERCENT = {"pour": ("cent", "cents"), "por": ("ciento", "cento"), "per": ("cento",)}


def _foreign(text: str) -> list[str]:
    """"ciento ochenta kilos", word by word: a pattern for all of it could be made slow."""
    found, began, end = [], None, 0
    words = list(re.finditer(r"[^\W\d_]{1,40}|%", text))
    for i, m in enumerate(words):
        word = m.group().casefold()
        if text[end:m.start()] not in (" ", "-", ""):
            began = None
        end = m.end()
        percent = i + 1 < len(words) and words[i + 1].group().casefold() in _PERCENT.get(word, ())
        if began is not None and (percent or word == "%" or _FOREIGN_UNITS.fullmatch(word)):
            found.append(text[began:words[i + 1].end() if percent else end])
            began = None
        elif word not in _BETWEEN:
            number = word in _NUMBERS or _JOINED.fullmatch(word)
            began = (m.start() if began is None else began) if number else None
    return found


_SECONDS = re.compile(r"second|sekund|segund", re.IGNORECASE)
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
    if kind != "words":
        text = _LARGE_DOSE.sub(" ¤ ", text)
    spelled = [m.group() for pattern in (_SHARES, _LARGE, _SPELLED) for m in pattern.finditer(text)] + _foreign(text)
    found += [s for s in spelled if kind == "words" or not _SECONDS.search(s)]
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
    if found := _ASKS.search(tidy) or _AS_US.search(tidy):
        raise _no(f'The {name} says "{found.group().strip()}". It stands next to the app\'s own words, so it must not '
                  "ask for a password, a login or a payment, or speak for the app. Say what you think of the lift.")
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
