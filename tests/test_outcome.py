from dataclasses import replace
from datetime import date, datetime

import pytest

from call_desk import outcome
from call_desk.outcome import OutcomeError, OutcomeForm
from call_desk.sources import load_zone
from tests.test_sources import fixture_zone

STOPS = ["replied", "booked", "no_interest", "bounced", "do_not_contact", "skip"]
RESULTS = ["connected", "voicemail", "gatekeeper", "no_answer"]


@pytest.fixture
def due():
    # next_action call_1, due 2026-11-10
    return next(p for p in load_zone(fixture_zone()) if p.place_id == "PID_DUE_PAST")


def test_event_options_next_step_first(due):
    assert outcome.event_options(due, STOPS) == ["call_1", *STOPS]


@pytest.mark.parametrize("next_action", ["", "sequence done"])
def test_event_options_without_next_step(due, next_action):
    assert outcome.event_options(replace(due, next_action=next_action), STOPS) == STOPS


def test_event_options_no_duplicates(due):
    options = outcome.event_options(replace(due, next_action="skip"), STOPS)
    assert options == ["skip", "replied", "booked", "no_interest", "bounced", "do_not_contact"]


def test_validate_cleans_and_accepts(due):
    form = outcome.validate(
        OutcomeForm(
            event="call_1",
            call_result="voicemail",
            spoke_to="  Linda\n Smith ",
            email="x@y.example",
            summary="line one\r\n- 2026-01-01 fake outcome line",
        ),
        due,
        STOPS,
        RESULTS,
    )
    assert form.spoke_to == "Linda Smith"
    assert form.summary == "line one - 2026-01-01 fake outcome line"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"event": "email_3"}, "not one of the offered events"),
        ({"event": ""}, "not one of the offered events"),
        ({"call_result": "angry"}, "Call result 'angry'"),
        ({"email": "not an email"}, "doesn't look like an email"),
        ({"email": "a@b"}, "doesn't look like an email"),
        ({"summary": "x" * 201}, "Summary is longer than 200"),
        ({"spoke_to": "x" * 201}, "Spoke to is longer than 200"),
    ],
)
def test_validate_rejects(due, change, message):
    with pytest.raises(OutcomeError, match=message):
        outcome.validate(replace(OutcomeForm(event="call_1"), **change), due, STOPS, RESULTS)


def test_validate_lists_every_problem(due):
    with pytest.raises(OutcomeError) as exc:
        outcome.validate(OutcomeForm(event="nope", email="bad"), due, STOPS, RESULTS)
    assert "offered events" in str(exc.value) and "email" in str(exc.value)


def test_build_note():
    assert outcome.build_note(OutcomeForm(event="call_1")) == ""
    assert (
        outcome.build_note(
            OutcomeForm("call_1", "voicemail", "Linda", "x@y.example", "call back Tuesday")
        )
        == "voicemail · spoke to Linda · email x@y.example · call back Tuesday"
    )
    assert outcome.build_note(OutcomeForm("call_1", spoke_to="Linda")) == "spoke to Linda"


def test_next_text(due):
    assert outcome.next_text(due, exported=False) == "unknown (CSV not refreshed)"
    assert outcome.next_text(None, exported=True) == "none (no longer in the CSV)"
    assert outcome.next_text(due, exported=True) == "call_1 due 2026-11-10"
    assert outcome.next_text(replace(due, due_date=None), exported=True) == "call_1"
    assert outcome.next_text(replace(due, next_action=""), exported=True) == "none"
    stopped = replace(due, next_action="sequence done", due_date=None)
    assert outcome.next_text(stopped, exported=True) == "sequence done"


def test_outcome_line():
    line = outcome.outcome_line(
        OutcomeForm("call_1", "voicemail", "Linda", "x@y.example", "call back"),
        datetime(2026, 11, 19, 14, 5),
        "email_2 due 2026-11-26",
    )
    assert line == (
        "- 2026-11-19 14:05 · call_1 · voicemail · spoke to Linda · email: x@y.example"
        " · next: email_2 due 2026-11-26 · call back"
    )
    minimal = outcome.outcome_line(OutcomeForm("skip"), datetime(2026, 11, 19, 9, 0), "none")
    assert minimal == "- 2026-11-19 09:00 · skip · next: none"


def test_banner_text(due):
    assert outcome.banner_text("call_1", due, True) == "Logged call_1. Next: call_1 due 2026-11-10."
    assert date(2026, 11, 10) == due.due_date
