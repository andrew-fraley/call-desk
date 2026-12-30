import re
from dataclasses import replace

import pytest

from call_desk.config import ROOT
from call_desk.merge import FIELDS, merge_values, render, safe_link, tel_uri, website_domain
from call_desk.sources import load_zone
from tests.test_sources import fixture_zone


@pytest.fixture
def by_id():
    return {p.place_id: p for p in load_zone(fixture_zone())}


def test_every_field_has_a_value_slot(by_id):
    assert set(merge_values(by_id["PID_AUDITED"], "Tester")) == set(FIELDS)


def test_values_for_audited_prospect(by_id):
    values = merge_values(by_id["PID_AUDITED"], "Tester")
    assert values["business_name"] == "Aardvark Bookkeeping"
    assert values["owner_name"] == "Pat Example"
    assert values["sa_score"] == "62"
    assert values["top_finding"] == "No HTTPS"
    assert values["finding_2"] == "Slow on mobile"
    assert values["finding_3"] == "No contact form"
    assert values["my_name"] == "Tester"


def test_shared_site_findings_are_quotable(by_id):
    values = merge_values(by_id["PID_SHARED"], "Tester")
    assert values["sa_score"] == "49"
    assert values["top_finding"] == "Missing title tag"
    assert values["finding_2"] == ""


@pytest.mark.parametrize(
    "place_id", ["PID_CHANGED", "PID_FAILED", "PID_NOSITE", "PID_SKIPPED", "PID_NOAUDIT"]
)
def test_findings_empty_outside_quotable_states(by_id, place_id):
    values = merge_values(by_id[place_id], "Tester")
    assert values["sa_score"] == values["top_finding"] == values["finding_2"] == ""


def test_present_missing_and_unknown_fields():
    html = render(
        "Hi {{ owner_name }}, about {{business_name}}: {{top_finding}} {{nope}}",
        {"owner_name": "Pat", "business_name": "Acme", "top_finding": ""},
    ).html
    assert "Hi Pat, about Acme:" in html
    assert '<mark class="merge-missing">[missing: top_finding]</mark>' in html
    assert '<mark class="merge-unknown">[unknown: nope]</mark>' in html


def test_html_in_values_is_escaped():
    html = render("Name: {{business_name}}", {"business_name": "<script>alert(1)</script>"}).html
    assert "<script>" not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_markdown_in_values_is_not_interpreted():
    value = "*Best* Tax [click](javascript:alert(1)) `code` # Heading"
    html = render("Name: {{business_name}}", {"business_name": value}).html
    assert "<em>" not in html and "<a " not in html and "<code>" not in html
    assert "*Best* Tax [click](javascript:alert(1)) `code` # Heading" in html


def test_value_that_looks_like_a_merge_field_is_not_expanded_again():
    html = render("{{business_name}}", {"business_name": "{{my_name}}", "my_name": "X"}).html
    assert "{{my_name}}" in html


def test_website_becomes_link_only_for_http():
    ok = render("{{website}}", {"website": "https://acme.example/"}).html
    assert (
        '<a href="https://acme.example/" target="_blank" rel="noopener noreferrer">'
        "https://acme.example/</a>"
    ) in ok
    bad = render("{{website}}", {"website": "javascript:alert(1)"}).html
    assert "<a " not in bad and "javascript:alert(1)" in bad


def test_raw_html_in_document_is_not_rendered():
    html = render('<script>alert(1)</script>\n\n<b onclick="x">bold</b>\n').html
    assert "<script>" not in html and "<b " not in html
    assert "&lt;script&gt;" in html


def test_javascript_links_in_document_are_not_links():
    html = render("[click](javascript:alert(1))").html
    assert 'href="javascript:' not in html


def test_without_values_braces_are_left_alone():
    assert "{{business_name}}" in render("Literal {{business_name}}").html


def test_tables_render():
    html = render("| a | b |\n|---|---|\n| 1 | 2 |\n").html
    assert "<table>" in html and "<td>1</td>" in html


def test_h2_headings_get_ids_and_jump_links():
    doc = render("# Title\n\n## Opener\n\ntext\n\n## Not interested\n\n## Opener\n\n### Sub\n")
    assert doc.headings == [
        ("s-opener", "Opener"),
        ("s-not-interested", "Not interested"),
        ("s-opener-2", "Opener"),
    ]
    assert '<h2 id="s-opener">Opener</h2>' in doc.html
    assert '<h2 id="s-opener-2">Opener</h2>' in doc.html
    assert "<h1>Title</h1>" in doc.html and "<h3>Sub</h3>" in doc.html


def test_merge_field_in_heading():
    doc = render("## Call {{business_name}}\n", {"business_name": "A <b> Co"})
    anchor, title = doc.headings[0]
    assert anchor == "s-call"
    assert title == "Call A &lt;b&gt; Co"
    assert f'<h2 id="{anchor}">Call A &lt;b&gt; Co</h2>' in doc.html


def test_document_text_cannot_forge_a_token():
    # Even text shaped like our placeholder tokens is left alone.
    doc = render("MERGE000000000000N0X {{business_name}}", {"business_name": "Acme"})
    assert "MERGE000000000000N0X Acme" in doc.html


def test_safe_link():
    assert safe_link("HTTPS://x.example") and not safe_link("ftp://x") and not safe_link("")


def test_example_script_uses_only_known_fields():
    text = (ROOT / "examples" / "call-script.example.md").read_text(encoding="utf-8")
    used = set(re.findall(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}", text))
    assert used and used <= set(FIELDS)
    for section in ("Opener", "Gatekeeper", "Voicemail", "Owner", "Not interested"):
        assert f"## {section}" in text
    assert "## Just send info" in text


def test_example_script_renders_for_every_state(by_id):
    text = (ROOT / "examples" / "call-script.example.md").read_text(encoding="utf-8")
    for prospect in by_id.values():
        doc = render(text, merge_values(prospect, "Tester"))
        assert "[unknown:" not in doc.html
        assert len(doc.headings) == 6
    no_owner = replace(by_id["PID_AUDITED"], owner_name="")
    assert "[missing: owner_name]" in render(text, merge_values(no_owner, "T")).html


# --- [fork] M7: click-to-call and website_domain -------------------------------------


@pytest.mark.parametrize(
    "phone",
    [
        "(555) 010-0000",
        "555.010.0000",
        "555-010-0000",
        "5550100000",
        "+1 555 010 0000",
        "1-555-010-0000",
        "15550100000",
        " (555) 010-0000 ",
    ],
)
def test_tel_uri_formats(phone):
    assert tel_uri(phone, "1") == "tel:+15550100000"


@pytest.mark.parametrize(
    "phone",
    [
        "",
        "010-0000",  # 7 digits: no area code
        "(555) 010-0000 ext 2",  # letters: an extension is not guessed
        "555-010-0000 x2",
        "call us",
        "javascript:alert(1)",
        "25550100000",  # 11 digits that don't start with the country code
        "+44 20 7946 0000 1",
        '"><script>alert(1)</script>',
    ],
)
def test_tel_uri_refuses(phone):
    assert tel_uri(phone, "1") is None


def test_tel_uri_other_country_code():
    assert tel_uri("207 946 0000", "44") == "tel:+442079460000"
    assert tel_uri("44 207 946 0000", "44") == "tel:+442079460000"
    assert tel_uri("020 7946 0000", "44") is None  # 11 digits, not code + 10
    assert tel_uri("44 207 946 0000 0", "44") is None


def test_tel_uri_only_digits_after_prefix():
    uri = tel_uri("(555) 010-0000;#*", "1")
    assert uri == "tel:+15550100000"
    assert re.fullmatch(r"tel:\+\d+", uri)


@pytest.mark.parametrize(
    ("url", "domain"),
    [
        ("https://www.example.com/", "example.com"),
        ("http://example.com", "example.com"),
        ("https://Sub.Example.COM/path?q=1#x", "sub.example.com"),
        ("https://example.com:8443/a", "example.com"),
        ("www.example.com", "example.com"),
        ("example.com/contact", "example.com"),
        ("https://user:pw@example.com/", "example.com"),
        ("", ""),
        ("   ", ""),
        ("javascript:alert(1)", ""),
        ("not a url", ""),
        ("http://localhost:8000/", ""),
        ("http://[::1", ""),
        ("https://exa mple.com", ""),
    ],
)
def test_website_domain(url, domain):
    assert website_domain(url) == domain


def test_website_domain_is_a_merge_field(by_id):
    assert by_id["PID_AUDITED"].website == "https://aardvark.example/"
    assert merge_values(by_id["PID_AUDITED"], "Tester")["website_domain"] == "aardvark.example"
    assert merge_values(by_id["PID_NOSITE"], "Tester")["website_domain"] == ""
    assert "[missing: website_domain]" in render("{{website_domain}}", {"website_domain": ""}).html
