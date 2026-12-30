"""Markdown rendering and {{field}} merge fields for the script and reference pages.

Merge fields are filled by a plain regex replace (never Jinja), so a script can't run
template logic. Each field is swapped for an inert placeholder token *before* the Markdown
is rendered and for its escaped value *after*. That way a scraped business name such as
"*Best* Tax <script>" is shown exactly as written: it is never parsed as Markdown or HTML.
"""

import html
import re
import secrets
from dataclasses import dataclass
from urllib.parse import urlsplit

from markdown_it import MarkdownIt

from call_desk.sources import QUOTABLE_STATES, Prospect

FIELDS = (
    "business_name",
    "owner_name",
    "phone",
    "website",
    "website_domain",
    "category",
    "rating",
    "review_count",
    "best_position",
    "organic_rank",
    "sa_score",
    "top_finding",
    "finding_2",
    "finding_3",
    "my_name",
)
MERGE_PATTERN = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*\}\}")

# CommonMark with raw HTML off; tables on for the pricing sheets. markdown-it's own link
# check already refuses javascript:, vbscript: and file: links.
_markdown = MarkdownIt("commonmark", {"html": False}).enable("table")


@dataclass(frozen=True)
class Rendered:
    html: str
    headings: list[tuple[str, str]]  # (id, html text) for each ## heading, in order


def safe_link(url: str) -> str | None:
    """Only http(s) URLs become links; scraped data could hold a javascript: URL."""
    return url if re.match(r"^https?://", url, re.IGNORECASE) else None


def tel_uri(phone: str, country_code: str) -> str | None:
    """A `tel:` link built from the number's digits only, or None if it isn't a full number.

    The phone is scraped text, so the link never contains anything but `tel:+` and digits.
    Letters (an extension, "call us") mean no link rather than a guess.
    """
    if not phone or re.search(r"[A-Za-z]", phone):
        return None
    digits = re.sub(r"\D", "", phone)
    if len(digits) == 10:
        return f"tel:+{country_code}{digits}"
    if len(digits) == len(country_code) + 10 and digits.startswith(country_code):
        return f"tel:+{digits}"
    return None


_HOST_PATTERN = re.compile(r"^[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$")


def website_domain(url: str) -> str:
    """'https://www.Example.com/a?b' -> 'example.com'. '' when there is no usable host."""
    url = url.strip()
    if not url:
        return ""
    try:
        host = urlsplit(url if "://" in url else f"//{url}").hostname or ""
    except ValueError:
        return ""
    host = host.removeprefix("www.")
    return host if _HOST_PATTERN.fullmatch(host) else ""


def merge_values(prospect: Prospect, my_name: str) -> dict[str, str]:
    """Plain-text values for every merge field ("" when the prospect has no value).

    Score and findings are only filled for audited and shared_site prospects (SPEC §4.2):
    for site_changed they describe a different site, so a script must not quote them.
    """
    findings: tuple[str, ...] = ()
    sa_score = ""
    if prospect.audit is not None and prospect.audit_state in QUOTABLE_STATES:
        findings = prospect.audit.top_findings
        if prospect.audit.sa_score is not None:
            sa_score = str(prospect.audit.sa_score)
    return {
        "business_name": prospect.name,
        "owner_name": prospect.owner_name,
        "phone": prospect.phone,
        "website": prospect.website,
        "website_domain": website_domain(prospect.website),
        "category": prospect.category,
        "rating": prospect.rating,
        "review_count": prospect.review_count,
        "best_position": prospect.best_position,
        "organic_rank": prospect.organic_rank,
        "sa_score": sa_score,
        "top_finding": findings[0] if len(findings) > 0 else "",
        "finding_2": findings[1] if len(findings) > 1 else "",
        "finding_3": findings[2] if len(findings) > 2 else "",
        "my_name": my_name,
    }


def _field_html(name: str, values: dict[str, str]) -> str:
    if name not in values:
        return f'<mark class="merge-unknown">[unknown: {html.escape(name)}]</mark>'
    value = values[name]
    if not value:
        return f'<mark class="merge-missing">[missing: {html.escape(name)}]</mark>'
    if name == "website" and safe_link(value):
        escaped = html.escape(value)
        return f'<a href="{escaped}" target="_blank" rel="noopener noreferrer">{escaped}</a>'
    return html.escape(value)


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def render(text: str, values: dict[str, str] | None = None) -> Rendered:
    """Render Markdown. With `values`, fill {{field}} merge fields first (safely).

    Every `##` heading gets an id, and is listed in `headings` for jump links.
    """
    fragments: list[str] = []
    # A random prefix, so text in the document can never look like one of our tokens.
    prefix = f"MERGE{secrets.token_hex(6)}N"

    def to_token(match: re.Match[str]) -> str:
        fragments.append(_field_html(match.group(1), values or {}))
        return f"{prefix}{len(fragments) - 1}X"

    if values is not None:
        text = MERGE_PATTERN.sub(to_token, text)

    tokens = _markdown.parse(text)
    headings: list[tuple[str, str]] = []
    used: set[str] = set()
    for index, token in enumerate(tokens):
        if token.type != "heading_open" or token.tag != "h2":
            continue
        inline = tokens[index + 1]
        title = "".join(child.content for child in inline.children or [])
        base = anchor = f"s-{_slug(re.sub(rf'{prefix}\d+X', '', title))}"
        counter = 2
        while anchor in used:
            anchor, counter = f"{base}-{counter}", counter + 1
        used.add(anchor)
        token.attrSet("id", anchor)
        headings.append((anchor, html.escape(title)))

    rendered = _markdown.renderer.render(tokens, _markdown.options, {})
    token_pattern = re.compile(rf"{prefix}(\d+)X")

    def fill(value: str) -> str:
        return token_pattern.sub(lambda m: fragments[int(m.group(1))], value)

    return Rendered(fill(rendered), [(anchor, fill(title)) for anchor, title in headings])
