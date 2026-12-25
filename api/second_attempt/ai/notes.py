"""Notes an AI leaves. It writes the words and points at measurements. The figures come from the user's own data."""
from __future__ import annotations

import uuid
from datetime import UTC, datetime
from difflib import get_close_matches

from .. import demo
from ..contracts import CoachNote, Evidence, Lift, SetAnalysis
from ..errors import AppError, invalid
from ..security import Quota
from .call import Call
from .facts import Fact, experiment_facts, lift_facts, set_facts
from .figures import show
from .views import NoteStored, StoredEvidence
from .words import checked, filled, markers

MAX_NOTES, MAX_NOTES_ALL = 50, 150          # per connection and per user; the page lists them all
MAX_REFS = 12


async def _facts_of(call: Call, base: str) -> dict[str, Fact]:
    """All that can be cited from one set, lift or test of this user, as far as this connection may see it."""
    kind, _, name = base.partition(":")
    if kind == "set" and name:
        return set_facts(await call.filmed_set(name))
    if kind == "lift":
        call.need_training("Progress on a lift is")
        if name not in set(Lift):
            raise invalid(f'"{base}" is not a lift. Use lift:squat, lift:bench or lift:deadlift.')
        return lift_facts(await call.progress(Lift(name)), call.pounds)
    if kind == "test" and name:
        call.need_training("Tests are")
        return experiment_facts(await call.experiment(name), call.pounds)
    raise invalid(f'"{base[:80]}" is not a ref. Copy refs exactly as the reading tools return them, for example '
                  "set:<id>/rep:4/sticking_height.")


async def resolve(call: Call, refs: list[str]) -> dict[str, Fact]:
    """In the order given, because {1} means the first one."""
    known: dict[str, dict[str, Fact]] = {}
    found: dict[str, Fact] = {}
    for ref in (r.strip() for r in refs):
        base, _, path = ref.partition("/")
        if ref in found:
            raise invalid(f"Nothing was saved. {ref} is in evidence twice. Name it once: a marker can be used again.")
        if base not in known:
            known[base] = await _facts_of(call, base)
        fact = known[base].get(ref)
        if fact is None:
            close = get_close_matches(ref, known[base], 3, 0.5) or list(known[base])[:3]
            raise invalid(f'Nothing was saved. There is no "{path[:80]}" in {base}. Closest: {", ".join(close)}. '
                          "Copy refs exactly as the reading tools return them.")
        if fact.missing:
            raise invalid(f"Nothing was saved. {ref} has no value: {fact.missing} Leave this ref out. You may say in "
                          "words that it was not measured.")
        found[ref] = fact
    return found


def _as_read(call: Call, body: str, facts: dict[str, Fact]) -> str:
    """The body as the user reads it, with the meaning of every figure, so that a wrong use shows."""
    cited, texts = list(facts.items()), {}
    for n in dict.fromkeys(markers(body)):
        if not 1 <= n <= len(cited):
            raise invalid(f"Nothing was saved. There is no {{{n}}}: evidence holds {len(cited)}, and {{1}} is the "
                          "first.")
        ref, fact = cited[n - 1]
        if fact.value is None:
            with_value = next((i for i, f in enumerate(facts.values(), 1) if f.value), None)
            raise invalid(f'Nothing was saved. {{{n}}} points to {ref}, which has no figure: "{fact.text}" Say it in '
                          "words, or put a ref with a value in its place" + (
                              f', as in "it was {{{with_value}}}".' if with_value else "."))
        texts[n] = f"{fact.display or show(fact.value, call.pounds)} ({fact.text[0].lower()}{fact.text[1:]})"
    return filled(body, texts)


async def leave_note(call: Call, daily: Quota, title: str, body: str, refs: list[str], set_id: str | None,
                     test_id: str | None, lift: Lift | None, replaces: str | None = None) -> NoteStored:
    title = checked(title, "title", 3, 80)
    body = checked(body, "body", 10, 1200, one_line=False, markers=True)
    facts = await resolve(call, refs)
    if not facts:
        raise invalid("Nothing was saved. A note needs at least one ref from the reading tools as evidence.")
    reads_as = _as_read(call, body, facts)

    named = [ref.partition("/")[0].partition(":")[::2] for ref in facts]
    sets, tests = (list(dict.fromkeys(name for kind, name in named if kind == k)) for k in ("set", "test"))
    set_id = set_id or (sets[0] if len(sets) == 1 else None)
    test_id = test_id or (tests[0] if len(tests) == 1 else None)
    filmed = {name: await call.filmed_set(name) for name in dict.fromkeys([*sets, *([set_id] if set_id else [])])}
    # By the set that was found: "set:example" and " example " open it too.
    about_example = [a.id == demo.EXAMPLE_ID for a in filmed.values()]
    if any(about_example) and (not all(about_example) or test_id or any(kind == "lift" for kind, _ in named)):
        raise invalid("Nothing was saved. The example shows a synthetic lifter. Keep it apart from what belongs to the "
                      "user.")
    test = None
    if test_id:
        call.need_training("Tests are")
        test = await call.experiment(test_id)
    about = filmed[set_id] if set_id else None
    lifts = {x.lift for x in (about, test) if x} or {Lift(name) for kind, name in named if kind == "lift"}
    if len(lifts) > 1 and (about or test):
        raise invalid("Nothing was saved. The set and the test are about different lifts. Name only one of them.")
    if lift and lifts and lift not in lifts:
        raise invalid(f"Nothing was saved. The evidence is about the {', '.join(sorted(lifts))}, not the {lift}.")

    evidence = [_stored(ref, fact, about.id if about else None, filmed) for ref, fact in facts.items()]
    note = CoachNote(
        id=str(uuid.uuid4()), created_at=datetime.now(UTC), author=call.app_name, author_kind=call.kind,
        connection_id=call.connection_id, title=title, body=body, evidence=evidence,
        lift=lift or (next(iter(lifts)) if len(lifts) == 1 else None), analysis_id=about.id if about else None,
        experiment_id=test.id if test else None, is_demo=call.ctx.user.is_demo or bool(about and about.is_demo))
    async with call.ctx.services.write_locks(call.ctx.user.id):
        notes = await call.repo.notes()
        if replaces:
            old = next((n for n in notes if n.id == replaces.strip()), None)
            if old is None or not call.own(old):
                raise AppError(404, "not_found", "Nothing was saved. You have no note with this id. Leave out replaces "
                                                 "to write a new one.")
            notes.remove(old)
            note.id = old.id
        same = next((n for n in notes if call.own(n) and (n.title, n.body, n.evidence) == (title, body, evidence)),
                    None)
        if same is None:
            call.need_room(notes, MAX_NOTES, MAX_NOTES_ALL, "notes", "delete some")
            if not daily.allow(call.connection_id):
                raise AppError(429, "too_many", f"Nothing was saved. This app can leave {daily.limit} notes a day. "
                                                "Tell the user in the chat instead.")
            await call.repo.save_note(note)
            await call.ctx.db.commit()
    return NoteStored(
        note_id=(same or note).id, stored="This note was already there. Nothing was added." if same else
        f"Saved in Second Attempt for the user to read, on the Coach page: {call.coach_page}", reads_as=reads_as,
        check="Read it as the user will. If a figure does not mean what your sentence says, correct the note now: call "
              "leave_note again with this note_id in replaces." if markers(body) else None,
        evidence=[StoredEvidence(what=e.text, value=fact.shown(call.unit))
                  for e, fact in zip(evidence, facts.values(), strict=True)])


def _stored(ref: str, fact: Fact, about: str | None, filmed: dict[str, SetAnalysis]) -> Evidence:
    """In the form the app links from: "rep:4" jumps within the set of the note, "analysis:<id>" opens another one."""
    kind, _, name = ref.partition("/")[0].partition(":")
    text, link = fact.text, None
    if kind == "set" and name != about:
        text, link = f"{text} (set added {filmed[name].created_at:%d %b %Y})", f"analysis:{name}"
    elif kind == "set" and fact.rep is not None:
        link = f"rep:{fact.rep}"
    elif kind == "test":
        link = f"test:{name}"
    return Evidence(text=text, source=fact.source, ref=link, value=fact.value)
