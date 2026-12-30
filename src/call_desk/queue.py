"""Due and new call lists (SPEC §5.1). Pure functions: `today` is always passed in."""

from datetime import date

from call_desk.sources import AuditState, Prospect

# Short labels for the queue's site column.
BADGES = {
    AuditState.AUDITED: "",
    AuditState.AUDIT_FAILED: "failed",
    AuditState.SHARED_SITE: "shared",
    AuditState.NO_WEBSITE: "no site",
    AuditState.SKIPPED: "skipped",
    AuditState.NOT_IN_AUDIT: "not audited",
    AuditState.SITE_CHANGED: "changed",
}


def _tier_rank(tier: str) -> str:
    # "A" < "B" < "C"; "~" sorts after every letter, so blank tiers go last.
    return tier or "~"


def is_due(prospect: Prospect, today: date) -> bool:
    return (
        bool(prospect.next_action)
        and prospect.due_date is not None
        and (prospect.due_date <= today)
    )


def due_list(prospects: list[Prospect], today: date) -> list[Prospect]:
    """Started prospects whose next step is due today or earlier.

    Same order as `prospector due`: tier, then score (best first), then due date.
    """
    due = [p for p in prospects if is_due(p, today)]
    return sorted(due, key=lambda p: (_tier_rank(p.tier), -(p.score or 0), p.due_date))


def _site_rank(prospect: Prospect) -> tuple[int, int]:
    """Worst site first. No website counts as the worst site; no score goes last."""
    if prospect.audit_state is AuditState.NO_WEBSITE:
        return (0, -1)
    if prospect.sa_score is None:
        return (1, 0)
    return (0, prospect.sa_score)


def new_list(prospects: list[Prospect]) -> list[Prospect]:
    """Never-contacted prospects: tier, then worst site first, then score (best first).

    Skipped businesses (chains, national brands) go after everything else.
    """
    new = [p for p in prospects if not p.last_event]
    return sorted(
        new,
        key=lambda p: (
            p.audit_state is AuditState.SKIPPED,
            _tier_rank(p.tier),
            _site_rank(p),
            -(p.score or 0),
        ),
    )


def due_label(due_date: date | None, today: date) -> str:
    if due_date is None:
        return ""
    days = (today - due_date).days
    if days == 0:
        return "today"
    if days > 0:
        return f"{days}d overdue"
    return f"in {-days}d"


def site_label(prospect: Prospect) -> str:
    """sa_score plus a short state badge, e.g. '62', '70 changed', 'no site'."""
    parts = [
        str(prospect.sa_score) if prospect.sa_score is not None else "",
        BADGES[prospect.audit_state],
    ]
    return " ".join(part for part in parts if part) or "-"
