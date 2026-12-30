"""[fork] M8: email drafts from templates (SPEC §5.4). Pure functions only."""

import re
from dataclasses import replace
from pathlib import Path

import pytest

from call_desk import drafts
from call_desk.drafts import Situation, Template, TemplateError
from call_desk.merge import merge_values
from call_desk.sources import load_zone
from tests.test_sources import fixture_zone


@pytest.fixture
def by_id():
    return {p.place_id: p for p in load_zone(fixture_zone())}


# --- situation ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("place_id", "expected"),
    [
        ("PID_AUDITED", Situation.FINDINGS),
        ("PID_SHARED", Situation.FINDINGS),  # shared_site with a complete, scored audit
        ("PID_NOSITE", Situation.NO_WEBSITE),
        ("PID_FAILED", Situation.GENERAL),
        ("PID_BLOCKED", Situation.GENERAL),
        ("PID_SKIPPED", Situation.GENERAL),
        ("PID_NOAUDIT", Situation.GENERAL),
        ("PID_CHANGED", Situation.GENERAL),  # the audit was of a different site
    ],
)
def test_situation(by_id, place_id, expected):
    assert drafts.situation(by_id[place_id]) == expected


def test_situation_clean_site_when_audit_found_nothing(by_id):
    prospect = by_id["PID_AUDITED"]
    clean = replace(prospect, audit=replace(prospect.audit, top_findings=()))
    assert drafts.situation(clean) == Situation.CLEAN_SITE


def test_situation_shared_site_that_copied_a_failed_audit_is_general(by_id):
    prospect = by_id["PID_SHARED"]
    failed = replace(prospect, audit=replace(prospect.audit, sa_status="blocked", sa_score=None))
    assert drafts.situation(failed) == Situation.GENERAL


def test_every_situation_has_a_label():
    assert set(drafts.SITUATION_LABELS) == set(Situation)


# --- which template -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("next_action", "key"),
    [
        ("email_1", "email_1"),
        ("email_2", "email_2"),
        ("email_3", "email_3"),
        ("call_1", "after_call"),
        ("call_2", "after_call"),
        ("", "after_call"),
        ("sequence done", "after_call"),
    ],
)
def test_default_template(by_id, next_action, key):
    assert drafts.default_template(replace(by_id["PID_AUDITED"], next_action=next_action)) == key


def test_template_path_resolves_email_1_by_situation(by_id):
    files = {
        "email_1.findings": Path("f.txt"),
        "email_1.no_website": Path("n.txt"),
        "email_1.general": Path("g.txt"),
        "email_2": Path("e2.txt"),
    }
    assert drafts.template_path(files, "email_1", by_id["PID_AUDITED"]) == Path("f.txt")
    assert drafts.template_path(files, "email_1", by_id["PID_NOSITE"]) == Path("n.txt")
    assert drafts.template_path(files, "email_1", by_id["PID_FAILED"]) == Path("g.txt")
    assert drafts.template_path(files, "email_2", by_id["PID_NOSITE"]) == Path("e2.txt")
    assert drafts.template_path(files, "email_3", by_id["PID_NOSITE"]) is None
    assert drafts.template_path({}, "email_1", by_id["PID_AUDITED"]) is None


# --- template format ----------------------------------------------------------------


def test_parse_template_with_signature():
    template = drafts.parse_template(
        "Subject:  hello {{business_name}} \n\nHi there,\n\nBody line.\n\n--\nTester\nStudio\n"
    )
    assert template == Template(
        "hello {{business_name}}", "Hi there,\n\nBody line.", "Tester\nStudio"
    )


def test_parse_template_without_signature():
    assert drafts.parse_template("Subject: s\n\nJust a body.\n") == Template(
        "s", "Just a body.", ""
    )


def test_parse_template_crlf_bom_and_dash_space_separator():
    text = "﻿Subject: s\r\n\r\nBody\r\n-- \r\nSig\r\n"
    assert drafts.parse_template(text) == Template("s", "Body", "Sig")


def test_parse_template_last_separator_wins():
    template = drafts.parse_template("Subject: s\n\nA\n--\nB\n--\nSig\n")
    assert template.body == "A\n--\nB"
    assert template.signature == "Sig"


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("", "must start with 'Subject:'"),
        ("Hello\n\nBody", "must start with 'Subject:'"),
        ("subject: lower\n\nBody", "must start with 'Subject:'"),
        ("Subject:   \n\nBody", "subject line is empty"),
        ("Subject: s\nBody right away", "must be blank"),
        ("Subject: s", "must be blank"),
        ("Subject: s\n\n\n  \n", "body is empty"),
        ("Subject: s\n\n--\nOnly a signature", "body is empty"),
    ],
)
def test_parse_template_errors(text, message):
    with pytest.raises(TemplateError, match=message):
        drafts.parse_template(text)


# --- filling ------------------------------------------------------------------------


def test_fill_text_present_missing_unknown():
    values = {"business_name": "Aardvark", "owner_name": ""}
    text = "Hi {{business_name}} / {{ owner_name }} / {{nope}}"
    assert drafts.fill_text(text, values) == "Hi Aardvark / [missing: owner_name] / [unknown: nope]"


def test_fill_text_collapses_line_breaks_in_values():
    assert drafts.fill_text("{{x}}", {"x": "line one\n\nline   two\r\n"}) == "line one line two"


def test_fill_text_value_is_not_filled_again():
    assert drafts.fill_text("{{a}}", {"a": "{{b}}", "b": "B"}) == "{{b}}"


def test_fill_template_uses_real_merge_values(by_id):
    template = drafts.parse_template(
        "Subject: about {{website_domain}}\n\n{{top_finding}}\n--\n{{my_name}}\n"
    )
    filled = drafts.fill_template(template, merge_values(by_id["PID_AUDITED"], "Tester"))
    assert filled == Template("about aardvark.example", "No HTTPS", "Tester")
    gap = drafts.fill_template(template, merge_values(by_id["PID_NOSITE"], "Tester"))
    assert gap.subject == "about [missing: website_domain]"
    assert gap.body == "[missing: top_finding]"


# --- the send guard -----------------------------------------------------------------


def test_blocking_markers_in_order_and_distinct():
    found = drafts.blocking_markers(
        "[missing: top_finding] and [edit: your phone]",
        "[missing: top_finding] then {{ and }} and [unknown: nope]",
    )
    assert found == [
        "[missing: top_finding]",
        "[edit: your phone]",
        "{{",
        "}}",
        "[unknown: nope]",
    ]


@pytest.mark.parametrize(
    "text",
    ["", "All filled in.", "[note: fine]", "[Edit: capitalised is not a marker]", "{ single }"],
)
def test_no_blocking_markers(text):
    assert drafts.blocking_markers(text) == []


def test_marker_pattern_is_plain_enough_for_javascript():
    # The page builds `new RegExp(pattern, "g")` from it: no Python-only syntax.
    pattern = drafts.BLOCKING_MARKER.pattern
    for python_only in ("(?P<", "(?P=", "\\A", "\\Z", "(?#", "(?i", "(?x"):
        assert python_only not in pattern


@pytest.mark.parametrize(
    "address",
    ["hello@aardvark.example", "first.last+tag@sub.example.co", "a_b-c%d@x-y.example", " a@b.co "],
)
def test_mailto_address_accepts(address):
    assert drafts.mailto_address(address) == address.strip()


@pytest.mark.parametrize(
    "address",
    [
        "",
        "not an address",
        "a@b",
        "a@b.c",
        "a@b.com?bcc=c@d.com",
        "a@b.com&subject=x",
        "a@b.com, c@d.com",
        "a@b.com;c@d.com",
        "a b@c.com",
        "a@b.com\nbcc: c@d.com",
        "<a@b.com>",
        "mailto:a@b.com",
        "ä@b.com",
        "a@b.com#x",
    ],
)
def test_mailto_address_refuses(address):
    assert drafts.mailto_address(address) is None


def test_mailto_address_never_contains_url_syntax():
    for address in ("a@b.com", "x.y+z@q.example"):
        assert not re.search(r"[?&#=/:;,\s]", drafts.mailto_address(address))
