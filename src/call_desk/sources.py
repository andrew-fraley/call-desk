"""Read zone-prospector's prospects.csv and site-audit's audits.csv and join them.

Both files are read fresh on every call (about 100 rows, no caching). The join key is
audits.row_key == prospects.place_id (site-audit copies place_id into row_key).
"""

import csv
import re
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum
from pathlib import Path

from call_desk.config import Config, Zone

PROSPECT_COLUMNS = (
    "place_id",
    "name",
    "phone",
    "website",
    "email_best",
    "email_is_generic",
    "owner_name",
    "category",
    "rating",
    "review_count",
    "tier",
    "score",
    "best_position",
    "organic_rank",
    "website_on_maps",
    "no_website",
    "last_event",
    "next_action",
    "due_date",
)

AUDIT_COLUMNS = (
    "row_key",
    "input_status",
    "url_raw",
    "sa_status",
    "sa_score",
    "sa_coverage",
    "sa_provisional",
    "sa_needs_manual_review",
    "sa_top_findings",
    "sa_summary_text",
    "sa_report_path",
    "sa_psi_mobile",
    "sa_audited_at",
)


class SourceError(Exception):
    """A CSV is missing, has missing columns or holds a value we can't read."""


class AuditState(StrEnum):
    AUDITED = "audited"
    AUDIT_FAILED = "audit_failed"
    SHARED_SITE = "shared_site"
    NO_WEBSITE = "no_website"
    SKIPPED = "skipped"
    NOT_IN_AUDIT = "not_in_audit"
    SITE_CHANGED = "site_changed"


# States whose score and findings belong to this prospect's (current) site and are shown.
SCORED_STATES = {AuditState.AUDITED, AuditState.SHARED_SITE, AuditState.SITE_CHANGED}
# States whose score, findings and summary may be quoted to the prospect (script, email).
# site_changed is left out: its audit describes a different site.
QUOTABLE_STATES = {AuditState.AUDITED, AuditState.SHARED_SITE}


@dataclass(frozen=True)
class Audit:
    input_status: str
    url_raw: str
    sa_status: str
    sa_score: int | None
    sa_coverage: str
    sa_provisional: str
    sa_needs_manual_review: str
    top_findings: tuple[str, ...]
    summary_text: str
    report_path: str
    psi_mobile: str
    audited_at: str


@dataclass(frozen=True)
class Prospect:
    zone: str
    place_id: str
    name: str
    phone: str
    website: str
    email_best: str
    email_is_generic: str
    owner_name: str
    category: str
    rating: str
    review_count: str
    tier: str
    score: float | None
    best_position: str
    organic_rank: str
    website_on_maps: str
    no_website: str
    last_event: str
    next_action: str
    due_date: date | None
    audit: Audit | None
    audit_state: AuditState

    @property
    def sa_score(self) -> int | None:
        """The site-audit score, only when it is a real score for this prospect's site."""
        if self.audit is None or self.audit_state not in SCORED_STATES:
            return None
        return self.audit.sa_score

    @property
    def top_findings(self) -> tuple[str, ...]:
        if self.audit is None or self.audit_state not in SCORED_STATES:
            return ()
        return self.audit.top_findings


def audit_note(prospect: Prospect) -> str:
    """The SPEC §4.2 message for a prospect's audit state ("" when fully audited)."""
    audit = prospect.audit
    match prospect.audit_state:
        case AuditState.AUDITED:
            return ""
        case AuditState.AUDIT_FAILED:
            return f"Site could not be audited: {audit.sa_status or 'no score'}"
        case AuditState.SHARED_SITE:
            if prospect.sa_score is None:
                status = audit.sa_status or "not audited"
                return f"Same website as another prospect. That site has no score ({status})."
            return "Same website as another prospect"
        case AuditState.NO_WEBSITE:
            return "No website"
        case AuditState.SKIPPED:
            return "Skipped by site-audit (not a target)"
        case AuditState.NOT_IN_AUDIT:
            return "Not audited yet. Run site-audit on the current CSV."
        case AuditState.SITE_CHANGED:
            now = prospect.website or "no website"
            return f"Audit was for {audit.url_raw}; the CSV now lists {now}"


def report_file(audits_dir: Path, report_path: str, internal: bool = False) -> Path | None:
    """A site-audit report for an audit row, or None if it isn't a safe, existing file.

    sa_report_path is relative to the audits.csv folder (e.g. 'reports/acme-com.html').
    site-audit writes the owner's full copy next to it as '<slug>.internal.html'. The path
    must stay inside the audits.csv folder, so a bad CSV value can't expose other files.
    """
    if not report_path.endswith(".html"):
        return None
    relative = report_path.removesuffix(".html") + ".internal.html" if internal else report_path
    base = audits_dir.resolve()
    path = (base / relative).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return None
    return path


def normalize_url(url: str) -> str:
    """Compare-only form of a URL: no scheme, no leading www., no trailing slash."""
    value = url.strip().lower()
    value = re.sub(r"^[a-z][a-z0-9+.-]*://", "", value)
    value = value.removeprefix("www.")
    return value.rstrip("/")


def audit_state(website: str, audit: Audit | None) -> AuditState:
    """Which of the SPEC §4.2 states a prospect is in. Pure."""
    if audit is None:
        return AuditState.NOT_IN_AUDIT
    match audit.input_status:
        case "no_website":
            return AuditState.NO_WEBSITE
        case "skipped_not_target":
            return AuditState.SKIPPED
        case "duplicate":
            base = AuditState.SHARED_SITE
        case "audit":
            # Only a completed audit counts: an unreachable site can still carry sa_score=0.
            if audit.sa_status != "complete" or audit.sa_score is None:
                return AuditState.AUDIT_FAILED
            base = AuditState.AUDITED
        case other:
            raise SourceError(f"unknown site-audit input_status {other!r}")
    if audit.url_raw and normalize_url(audit.url_raw) != normalize_url(website):
        return AuditState.SITE_CHANGED
    return base


def _read_csv(path: Path, required: tuple[str, ...]) -> list[dict[str, str]]:
    if not path.is_file():
        raise SourceError(f"{path}: file not found")
    # utf-8-sig strips the BOM that zone-prospector writes at the start of the file.
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        columns = reader.fieldnames or []
        missing = [name for name in required if name not in columns]
        if missing:
            raise SourceError(f"{path}: missing column(s): {', '.join(missing)}")
        return [{key: (value or "").strip() for key, value in row.items()} for row in reader]


def _parse(path: Path, line: int, column: str, value: str, parser):
    if not value:
        return None
    try:
        return parser(value)
    except ValueError as exc:
        raise SourceError(f"{path}: line {line}: {column} {value!r} is not valid") from exc


def _audited_at_key(value: str) -> datetime:
    """Sortable timestamp. Blank or unreadable sorts oldest; no offset is taken as UTC."""
    try:
        when = datetime.fromisoformat(value)
    except ValueError:
        return datetime.min.replace(tzinfo=UTC)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def load_audits(path: Path) -> dict[str, Audit]:
    """audits.csv keyed by row_key. If a key repeats, the latest sa_audited_at wins."""
    best: dict[str, tuple[datetime, Audit]] = {}
    for line, row in enumerate(_read_csv(path, AUDIT_COLUMNS), start=2):
        key = row["row_key"]
        if not key:
            continue
        audit = Audit(
            input_status=row["input_status"],
            url_raw=row["url_raw"],
            sa_status=row["sa_status"],
            sa_score=_parse(path, line, "sa_score", row["sa_score"], lambda v: int(float(v))),
            sa_coverage=row["sa_coverage"],
            sa_provisional=row["sa_provisional"],
            sa_needs_manual_review=row["sa_needs_manual_review"],
            top_findings=tuple(
                part.strip() for part in row["sa_top_findings"].split(" | ") if part.strip()
            ),
            # site-audit stores line breaks as a literal backslash-n.
            summary_text=row["sa_summary_text"].replace("\\n", "\n"),
            report_path=row["sa_report_path"],
            psi_mobile=row["sa_psi_mobile"],
            audited_at=row["sa_audited_at"],
        )
        when = _audited_at_key(audit.audited_at)
        # >= so that, on a tie, the later row in the file wins.
        if key not in best or when >= best[key][0]:
            best[key] = (when, audit)
    return {key: audit for key, (_, audit) in best.items()}


def load_zone(zone: Zone) -> list[Prospect]:
    """Every prospect in one zone, joined with its audit row."""
    rows = _read_csv(zone.prospects_csv, PROSPECT_COLUMNS)
    audits = load_audits(zone.audits_csv)
    path = zone.prospects_csv
    prospects: list[Prospect] = []
    seen: set[str] = set()
    for line, row in enumerate(rows, start=2):
        place_id = row["place_id"]
        if not place_id:
            raise SourceError(f"{path}: line {line}: place_id is empty")
        if place_id in seen:
            raise SourceError(f"{path}: line {line}: place_id {place_id!r} appears twice")
        seen.add(place_id)
        audit = audits.get(place_id)
        prospects.append(
            Prospect(
                zone=zone.slug,
                place_id=place_id,
                name=row["name"],
                phone=row["phone"],
                website=row["website"],
                email_best=row["email_best"],
                email_is_generic=row["email_is_generic"],
                owner_name=row["owner_name"],
                category=row["category"],
                rating=row["rating"],
                review_count=row["review_count"],
                tier=row["tier"],
                score=_parse(path, line, "score", row["score"], float),
                best_position=row["best_position"],
                organic_rank=row["organic_rank"],
                website_on_maps=row["website_on_maps"],
                no_website=row["no_website"],
                last_event=row["last_event"],
                next_action=row["next_action"],
                due_date=_parse(path, line, "due_date", row["due_date"], date.fromisoformat),
                audit=audit,
                audit_state=audit_state(row["website"], audit),
            )
        )
    return prospects


def load_prospects(config: Config, zone_slug: str | None = None) -> list[Prospect]:
    """Prospects from every configured zone, or just one."""
    zones = [zone for zone in config.zones if zone_slug in (None, zone.slug)]
    if not zones:
        raise SourceError(f"unknown zone {zone_slug!r}")
    return [prospect for zone in zones for prospect in load_zone(zone)]


def state_counts(prospects: list[Prospect]) -> Counter[AuditState]:
    return Counter(prospect.audit_state for prospect in prospects)
