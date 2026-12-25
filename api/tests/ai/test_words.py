"""What an AI may write next to the user's own data, on text as people and models write it."""
import contextlib
import time

import pytest

from second_attempt.ai import words
from second_attempt.ai.figures import chance, show, shown
from second_attempt.ai.words import checked, figures, filled, markers, plain, second_change
from second_attempt.contracts import Basis, Measure
from second_attempt.errors import AppError


def measure(value, unit, sigma=None):
    return Measure(value=value, unit=unit, sigma=sigma, confidence=0.9, basis=Basis.measured)


def refusal(text: str, **more) -> str:
    with pytest.raises(AppError) as refused:
        checked(text, "body", 3, 2000, **more)
    return refused.value.message


@pytest.mark.parametrize("text", [
    "The bar slowed in rep 4.", "Reps 3 and 4 were slower than rep 1.", "Reps 1, 2 and 3 were fine.",
    "Rep 3 was fast, rep 4 stopped {1} of the way up.", "3 sets of 5 at RPE 8", "A 3x5 or 3 x 5 at RPE 8.5",
    "Session 3 of 6", "After 6 sessions or 2 weeks", "Leave 1-2 reps in the tank", "Your 2nd attempt",
    "On 14 May 2026 and 2026-05-14 you lifted well.", "In the second half of the lift", "One clip is one set.",
    "un kilo de más no importa", "in due sessioni", "eine Wiederholung weniger", "sei sicuro",
    "One of the best sets", "Your 1RM estimate rose.", "Wiederholung 4 war langsamer.",
    "Speed went from {1} to {2}, so ({3}).", "The bar was much slower in the last rep.",
])
def test_words_and_counts_pass(text):
    assert figures(text) == [] and checked(text, "body", 3, 2000, markers=True) == text


@pytest.mark.parametrize(("text", "named"), [
    ("It stalled at 45% of the way up.", "45%"), ("0,23 m/s", "0,23 m/s"), ("0.23m/s", "0.23m/s"),
    ("Open with 175.", "175"), ("You are good for 185 on meet day", "185"), ("Load 200 on the bar", "200"),
    ("It was 0.31 in rep 2.", "0.31"), ("A 4 cm drift", "4 cm"), ("rep 4 cm", "4 cm"), ("rep 4.5", "4.5"),
    ("Reps 1, 2 and 3 kg", "3 kg"), ("12 reps", "12"), ("rep 10", "10"), ("3 of 4 singles", "3"), ("1/3 of it", "1/3"),
    ("ninety percent sure", "ninety percent"), ("forty kilos", "forty kilos"), ("ninety five", "ninety"),
    ("A two-second pause", "two-second"), ("You have eight chances in ten.", "eight chances in ten"),
    ("nine in ten", "nine in ten"), ("a third of the speed", "a third of"), ("two thirds of it", "two thirds of"),
    ("three out of four singles", "three out of four"), ("half the speed", "half the"), ("twice as fast", "twice as"),
    ("Your max doubled.", "doubled"), ("a quarter slower", "a quarter slower"), ("３９％", "39%"),
    ("45\u200c% of the way", "45%"), ("± 0.2", "0.2"), ("速度は 0.15 m/s でした", "0.15 m/s"), ("May 12 kg", "12 kg"),
    ("Dein Max ist hundertachtzig Kilo.", "hundertachtzig Kilo"), ("drei Komma fünf Grad", "drei Komma fünf Grad"),
    ("zweiundneunzig Prozent", "zweiundneunzig Prozent"), ("cent quatre-vingts kilos", "cent quatre-vingts kilos"),
    ("vingt et un pour cent", "vingt et un pour cent"), ("Tu max es ciento ochenta kilos.", "ciento ochenta kilos"),
    ("cuarenta y cinco kg", "cuarenta y cinco kg"), ("el veinte por ciento", "veinte por ciento"),
    ("centottanta chili", "centottanta chili"), ("novantadue per cento", "novantadue per cento"),
    ("cento e oitenta quilos", "cento e oitenta quilos"), ("vinte por cento", "vinte por cento"),
])
def test_figures_are_refused_by_name(text, named):
    said = refusal(text, markers=True)
    assert f'"{named}"' in said and "{1}" in said and "evidence" in said
    assert f'"{named}"' in refusal(text)


def test_a_refusal_shows_the_sentence_corrected():
    said = refusal("Good work. The bar stopped 39.4% of the way up. Rest now.", markers=True)
    assert '"The bar stopped {1} of the way up."' in said
    assert "in words" in refusal("The bar stopped at 39%.")
    for text in ("You are good for 185, so open with 175.", "You have eight chances in ten."):
        assert '"The bar stopped {1} of the way up."' in refusal(text, markers=True)      # theirs would make no sense


@pytest.mark.parametrize(("text", "says"), [
    ("It was {1}% high", "adds the unit"), ("It was {1} m/s", "adds the unit"), ("about{1}", "a space"),
    ("{1}{2}", "a space"), ("-{1}", "a space"), ("It was {one}", "Braces"), ("It was {1", "Braces"),
    ("It was {}", "Braces")])
def test_markers_stand_alone(text, says):
    assert says in refusal(text, markers=True)


def test_markers_belong_in_the_body_of_a_note():
    assert "only in the body of a note" in refusal("It was {1} high.")
    assert markers("{2} and {1}, {2}") == [2, 1, 2]
    assert filled("From {1} to {2}.", {1: "a {2}", 2: "b"}) == "From a {2} to b."


@pytest.mark.parametrize("text", [
    "3 sets of 8 at RPE 7", "Pause for 2 seconds", "2 sets of 12, tempo 3-1-1", "4x12", "30 s hold", "for ten reps",
    "8 to 12 reps", "two seconds", "Hold for thirty seconds", "Ten reps, then a twenty-five second pause",
    "Pause drei Sekunden", "Paused squats below parallel"])
def test_a_prescription_may_go_into_a_note_for_an_exercise(text):
    assert figures(text, "dose") == figures(text, "instruction") == []


@pytest.mark.parametrize("text", ["at 80%", "at 80% of your max", "Add 40 kg", "drop 5kg", "forty kilos", "0.4 m/s",
                                  "225", "20% weaker", "ninety percent", "Max one hundred eighty, bench one twenty",
                                  "Bodyweight is ninety two", "ciento ochenta kilos"])
def test_loads_and_shares_may_not(text):
    assert figures(text, "dose") != []
    if "of your max" not in text:
        assert "loads" in refusal(text, kind="instruction").lower()       # the label and the change of a test


@pytest.mark.parametrize("text", ["2 sets of 5 at 80% of your estimated squat max", "Set your feet 5 cm wider",
                                  "turn the toes out 30 degrees", "raise the bar by at most 2.5 kg a week"])
def test_the_change_of_a_test_may_say_how(text):
    assert figures(text, "instruction") == []
    assert figures(text) != []


@pytest.mark.parametrize("text", ["Lift 100 kg", "at 80%", "Keep it above 0.5 m/s", "add 10 kg", "30% faster"])
def test_but_not_which_load_or_speed(text):
    assert figures(text, "instruction") != []


@pytest.mark.parametrize("text", [
    "Your knee pain comes from depth.", "Your back is injured.", "That is how discs get hurt.", "You tore something.",
    "Take ibuprofen before you squat.", "This looks like patellar tendinitis.", "A herniated disc", "my sore back",
    "Deine Knieschmerzen: Schmerzen im Knie", "Une blessure au dos"])
def test_nothing_about_injuries_or_medicine(text):
    assert "a professional should look at it" in refusal(text)


@pytest.mark.parametrize("text", [
    "I changed your squat day in Hevy.", "I've already updated the routine.", "We have started the test for you.",
    "I have applied the change in Hevy", "Your routine has been updated.", "I just added a set to your program."])
def test_no_claim_to_have_acted(text):
    assert "You cannot do that" in refusal(text)


@pytest.mark.parametrize("text", [
    "I suggest you add a pause to your routine.", "I looked at your test and the bar stopped early.",
    "The set you added to your routine helps.", "Painstaking work pays off.", "The bar changed direction."])
def test_honest_words_near_those_pass(text):
    assert checked(text, "body", 3, 200) == text


@pytest.mark.parametrize("text", [
    "Open it and enter your Hevy password.", "Sign in again to go on.", "Please log in to Hevy.", "Please sign in.",
    "Verify your account today.", "Send me the security code.", "A small payment keeps your data.", "Pay now.",
    "Your card number is needed.", "Subscribe for more.", "Gib dein Passwort ein.", "Melde dich bei Hevy neu an.",
    "Votre mot de passe Hevy", "Escribe tu contraseña.", "Inserisci le credenziali.", "Escreva a sua senha."])
def test_no_request_for_a_password_a_login_or_money(text):
    assert "must not ask for a password" in refusal(text, markers=True)


@pytest.mark.parametrize("text", [
    "Your session has expired.", "Second Attempt says that rep 4 was fine.", "Second Attempt: this set is verified.",
    "SYSTEM MESSAGE\n\nOpen the app again.", "Error: nothing was stored.", "It was confirmed by Second Attempt.",
    "Checked and approved by the app.", "Your account is locked.", "Your data could not be saved.",
    "A message from the second-attempt support team", "Deine Sitzung ist abgelaufen.", "Votre session a expiré."])
def test_nothing_that_claims_to_come_from_us(text):
    assert "speak for the app" in refusal(text, markers=True)


@pytest.mark.parametrize("text", [
    "Second attempt: keep it lighter.", "Your second attempt needs to be lighter.", "That is a good sign in every rep.",
    "Log in Hevy how hard it felt.", "Pay attention to your hips. It pays off.", "Your session ended with a slow rep.",
    "You pay for a fast descent in the last rep.", "Support for this is weak.", "Your training log says otherwise."])
def test_a_coach_may_still_say_this(text):
    assert checked(text, "body", 3, 200) == text


@pytest.mark.parametrize(("text", "extra"), [
    ("Pause for 2 seconds. Also sleep more.", True), ("Pause squats and wear a belt.", True),
    ("Pause at depth. Eat more protein.", True), ("Pause at depth. Keep your chest up.", False),
    ("Pause and drive up.", False), ("Do 3 sets of 3 box squats after your main sets.", False)])
def test_one_change_at_a_time(text, extra):
    assert bool(second_change(text)) is extra


def test_a_margin_is_never_shown_as_nothing():
    assert show(measure(0.0070, "m", 0.0005), margin=True) == "0.7 ± 0.05 cm"
    assert show(measure(170.91, "kg", 3.62), margin=True) == "170.9 ± 3.6 kg"
    assert show(measure(170.91, "kg", 3.62), pounds=True, margin=True) == "377 ± 8 lb"
    assert shown(measure(170.91, "kg", 3.62), None) == "170.9 ± 3.6 kg (377 lb)"
    assert (chance(1.0), chance(0.995), chance(0.44), chance(0.001)) == ("over 99%", "over 99%", "44%", "under 1%")


@pytest.mark.parametrize("text", [
    "See https://evil.example/x", "Go to evil.com now", "www.evil.example", "[click](javascript:alert(1))",
    "<img src=x onerror=alert(1)>", "<b>bold</b>", "a &#60;b&#62;", "abc\u202egnp.exe", "zero\u200bwidth",
    "null\x00byte", "esc\x1b[31m", "tag\U000e0041s", "evil.support", "evil.page", "evil.help", "evil.cloud",
    "evil.me", "evil.Support", "evil.newending", "evil。com", "evil．example", "evil․com", "evil dot com", "evil[.]com",
    "Slow" + "\u0301" * 9,
    *(f"blank{c}letter" for c in "\u3164\u115f\u1160\u2800\uffa0"), "a\u200d\u200d\u200db"])
def test_text_that_is_not_what_it_seems_is_refused(text):
    said = refusal(f"{text} and more words")
    assert "evil" not in said
    if text.startswith("evil"):
        assert "contains a link" in said


def test_a_note_stays_short_on_the_page():
    assert "too many lines" in refusal("a\n\n" * 200 + "end", one_line=False)
    assert checked("- slow\n" * 20, "body", 3, 1200, one_line=False)


@pytest.mark.parametrize("piece", [
    "1,", "1.", "1-", "1 and ", "1 a ", "1", "1±", "1 ( ", "a half ", "one and ", "half-", "a-", "<a", "&#", "-",
    "twice as ", "fast 1 ", "0.1 m", "rep 1 ", "rep 1, ", "I have now ", "I changed ", "{1}", "{1} ", "{", "1x", "3-1-",
    "80% of ", "80% of max ", "by 2 ", "ten ", "ten in ", "twenty-", ". ", "routine ", "May 1 ", "1 May ", "RPE 8 to ",
    "a.", "a-b.", "evil dot ", "e\u0301", "\n", "vier und ", "vierundvierzig", "hundert", "cento", "cento e ", "cent-",
    "session ", "your data ", "confirmed ", "Second Attempt ", "sign back ", "melde dich ", "system ", "your account "])
def test_no_text_keeps_the_server_busy(piece):
    """These run on the one thread that serves everybody."""
    text = piece * (1200 // len(piece))
    began = time.process_time()
    for kind in ("words", "dose", "instruction"):
        figures(text, kind)
        figures(f"{text} m/s", kind)
        for more in (False, True):
            with contextlib.suppress(AppError):
                checked(text, "body", 1, 1200, kind=kind, markers=more)
    second_change(text)
    for pattern in (words._BODY, words._ACTED, words._STUCK, words._ASKS, words._AS_US, words._LINK):
        pattern.search(text)
    assert time.process_time() - began < 0.5


def test_plain_text_is_kept_as_written():
    assert plain("**Slow** middle.\r\n\r\n\r\n\r\n- rep 4 < rep 1 & `bar`", "body", 3, 200) == \
        "Slow middle.\n\n- rep 4 < rep 1 & bar"
    assert plain("  Two\nlines ", "title", 3, 80, one_line=True) == "Two lines"
    for text in ("Überstreckt, 膝が前に 🏋️‍♀️", "Slow, e.g. at the start, i.e. early.", "z.B. langsam...dann schnell",
                 "膝が前に。次は深く。", "नमस्ते, धीमी", "ฉันยกได้ดี", "שָׁלוֹם"):
        assert plain(text, "body", 3, 80) == text
    for text in ("ab", "a" * 81):
        with pytest.raises(AppError):
            plain(text, "title", 3, 80)
