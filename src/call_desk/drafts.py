"""Email drafts from templates (SPEC §5.4). Pure functions: no HTTP, no subprocess, no writes.

A template is plain text: a `Subject:` line, a blank line, the body, and optionally a line
that is exactly `--` followed by the signature. Merge fields use the script's `{{field}}`
syntax. The desk picks the template by the prospect's situation, so a template only uses
fields that situation always has; anything still missing shows as a marker that blocks
sending (`[missing: …]`, `[unknown: …]`, `[edit: …]`, or a stray `{{`).
"""

import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from call_desk.merge import MERGE_PATTERN
from call_desk.sources import QUOTABLE_STATES, AuditState, Prospect

TEMPLATE_KEYS = ("email_1", "email_2", "email_3", "after_call")
EMAIL_STEPS = ("email_1", "email_2", "email_3")
SIGNATURE_SEPARATOR = "--"

# Shared with the page's JS (sent as a data attribute), so both sides block the same text.
# Written to mean the same in Python and JavaScript regex syntax.
BLOCKING_MARKER = re.compile(r"\[(?:missing|unknown|edit):[^\]\n]*\]|\{\{|\}\}")

# Strict on purpose: the address goes into a mailto: URL, and scraped data could hold
# "a@b.com?bcc=…" or "a@b.com, c@d.com", which would add recipients.
MAILTO_ADDRESS = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


class Situation(StrEnum):
    FINDINGS = "findings"
    CLEAN_SITE = "clean_site"
    NO_WEBSITE = "no_website"
    GENERAL = "general"


SITUATION_LABELS = {
    Situation.FINDINGS: "site-audit found something to mention",
    Situation.CLEAN_SITE: "audited, nothing stood out",
    Situation.NO_WEBSITE: "no website",
    Situation.GENERAL: "no usable audit (failed, skipped, not audited or site changed)",
}


class TemplateError(ValueError):
    """A template file doesn't follow the format. The message is shown to the user."""


@dataclass(frozen=True)
class Template:
    subject: str
    body: str
    signature: str  # "" when the template has no `--` line


def situation(prospect: Prospect) -> Situation:
    """Which first-email template fits. Only a complete, scored audit of this prospect's
    current site counts; a shared_site that copied a failed audit is GENERAL."""
    if prospect.audit_state == AuditState.NO_WEBSITE:
        return Situation.NO_WEBSITE
    audit = prospect.audit
    if (
        audit is not None
        and prospect.audit_state in QUOTABLE_STATES
        and audit.sa_status == "complete"
        and audit.sa_score is not None
    ):
        return Situation.FINDINGS if audit.top_findings else Situation.CLEAN_SITE
    return Situation.GENERAL


def default_template(prospect: Prospect) -> str:
    """The CSV's next step when it's an email step, otherwise the after-call email."""
    return prospect.next_action if prospect.next_action in EMAIL_STEPS else "after_call"


def template_path(templates: dict[str, Path], key: str, prospect: Prospect) -> Path | None:
    """The file for a template key; email_1 resolves to the prospect's own situation."""
    if key == "email_1":
        return templates.get(f"email_1.{situation(prospect)}")
    return templates.get(key)


def parse_template(text: str) -> Template:
    """Split a template file into subject, body and signature (all still unfilled)."""
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first = lines[0].removeprefix("﻿")
    if not first.startswith("Subject:"):
        raise TemplateError("The first line must start with 'Subject:'.")
    subject = first.removeprefix("Subject:").strip()
    if not subject:
        raise TemplateError("The subject line is empty.")
    if len(lines) < 2 or lines[1].strip():
        raise TemplateError("The line after 'Subject:' must be blank.")
    rest = lines[2:]
    separators = [i for i, line in enumerate(rest) if line.rstrip() == SIGNATURE_SEPARATOR]
    if separators:
        cut = separators[-1]
        body_lines, signature_lines = rest[:cut], rest[cut + 1 :]
    else:
        body_lines, signature_lines = rest, []
    body = "\n".join(body_lines).strip("\n")
    if not body.strip():
        raise TemplateError("The body is empty.")
    return Template(subject, body, "\n".join(signature_lines).strip("\n"))


def fill_text(text: str, values: dict[str, str]) -> str:
    """Plain-text merge: missing → [missing: x], unknown → [unknown: x]. A value's own line
    breaks become spaces, so scraped text can't reshape the email."""

    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in values:
            return f"[unknown: {name}]"
        value = " ".join(values[name].split())
        return value or f"[missing: {name}]"

    return MERGE_PATTERN.sub(replace, text)


def fill_template(template: Template, values: dict[str, str]) -> Template:
    return Template(
        fill_text(template.subject, values),
        fill_text(template.body, values),
        fill_text(template.signature, values),
    )


def blocking_markers(*texts: str) -> list[str]:
    """Every distinct marker that must be fixed before the draft can be opened, in order."""
    found: list[str] = []
    for text in texts:
        for marker in BLOCKING_MARKER.findall(text):
            if marker not in found:
                found.append(marker)
    return found


def mailto_address(address: str) -> str | None:
    """The address if it is safe to put in a mailto: link, else None."""
    address = address.strip()
    return address if MAILTO_ADDRESS.fullmatch(address) else None
