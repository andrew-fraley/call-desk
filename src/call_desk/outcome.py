"""The outcome form's rules (SPEC §5.6). Pure functions: no HTTP, no files, no subprocess."""

import re
from dataclasses import dataclass
from datetime import datetime

from call_desk.sources import Prospect

MAX_TEXT = 200
CONFIRM_EVENTS = {"do_not_contact", "skip"}  # the page asks "Are you sure?" first
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
NO_NEXT_STEP = {"", "sequence done"}


class OutcomeError(ValueError):
    """The submitted form is invalid. The message is shown to the user."""


@dataclass(frozen=True)
class OutcomeForm:
    event: str
    call_result: str = ""
    spoke_to: str = ""
    email: str = ""
    summary: str = ""


def event_options(prospect: Prospect, stop_events: list[str]) -> list[str]:
    """The CSV's next step first (preselected), then the configured stop events."""
    options = [] if prospect.next_action in NO_NEXT_STEP else [prospect.next_action]
    return options + [event for event in stop_events if event not in options]


def one_line(value: str) -> str:
    """Collapse whitespace (incl. line breaks), so a field can't add lines to the notes."""
    return " ".join(value.split())


def validate(
    raw: OutcomeForm, prospect: Prospect, stop_events: list[str], call_results: list[str]
) -> OutcomeForm:
    """Clean the form and check it. Raises OutcomeError listing every problem."""
    form = OutcomeForm(
        **{field: one_line(getattr(raw, field)) for field in raw.__dataclass_fields__}
    )
    problems = []
    if form.event not in event_options(prospect, stop_events):
        problems.append(f"Event {form.event!r} is not one of the offered events.")
    if form.call_result and form.call_result not in call_results:
        problems.append(
            f"Call result {form.call_result!r} is not one of {', '.join(call_results)}."
        )
    if form.email and not EMAIL_PATTERN.fullmatch(form.email):
        problems.append(f"{form.email!r} doesn't look like an email address.")
    for label, value in (
        ("Spoke to", form.spoke_to),
        ("Email", form.email),
        ("Summary", form.summary),
    ):
        if len(value) > MAX_TEXT:
            problems.append(f"{label} is longer than {MAX_TEXT} characters.")
    if problems:
        raise OutcomeError(" ".join(problems))
    return form


def build_note(form: OutcomeForm) -> str:
    """'voicemail · spoke to Linda · email x@y.com · summary', empty parts left out."""
    parts = [
        form.call_result,
        f"spoke to {form.spoke_to}" if form.spoke_to else "",
        f"email {form.email}" if form.email else "",
        form.summary,
    ]
    return " · ".join(part for part in parts if part)


def next_text(prospect: Prospect | None, exported: bool) -> str:
    """What comes next, as zone-prospector computed it (read from the refreshed CSV)."""
    if not exported:
        return "unknown (CSV not refreshed)"
    if prospect is None:
        return "none (no longer in the CSV)"
    if prospect.next_action == "sequence done":
        return "sequence done"
    if not prospect.next_action:
        return "none"
    if prospect.due_date:
        return f"{prospect.next_action} due {prospect.due_date.isoformat()}"
    return prospect.next_action


def outcome_line(form: OutcomeForm, now: datetime, next_step: str) -> str:
    """'- 2026-11-19 14:05 · call_1 · voicemail · spoke to Linda · email: x@y.com ·
    next: email_2 due 2026-11-26 · summary'."""
    parts = [
        now.strftime("%Y-%m-%d %H:%M"),
        form.event,
        form.call_result,
        f"spoke to {form.spoke_to}" if form.spoke_to else "",
        f"email: {form.email}" if form.email else "",
        f"next: {next_step}",
        form.summary,
    ]
    return "- " + " · ".join(part for part in parts if part)


def email_note(template_key: str, subject: str) -> str:
    """The --note for 'Mark sent': 'emailed · email_1 · subject: …'."""
    return f"emailed · {template_key} · subject: {subject}"


def email_sent_line(event: str, subject: str, now: datetime, next_step: str) -> str:
    """'- 2026-12-16 14:05 · email_1 · sent · subject: … · next: call_1 due 2026-12-19'."""
    stamp = now.strftime("%Y-%m-%d %H:%M")
    return f"- {stamp} · {event} · sent · subject: {subject} · next: {next_step}"


def email_noted_line(subject: str, now: datetime) -> str:
    """An email sent outside the cadence (the step due is a call): notes only, no log."""
    return f"- {now.strftime('%Y-%m-%d %H:%M')} · emailed (not logged) · subject: {subject}"


def banner_text(event: str, prospect: Prospect | None, exported: bool) -> str:
    return f"Logged {event}. Next: {next_text(prospect, exported)}."
