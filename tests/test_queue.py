from dataclasses import replace
from datetime import date

import pytest

from call_desk.queue import due_label, due_list, is_due, new_list, site_label
from call_desk.sources import AuditState, load_zone
from tests.test_sources import fixture_zone, make_audit

TODAY = date(2026, 11, 19)


@pytest.fixture
def prospects():
    return load_zone(fixture_zone())


def ids(items):
    return [p.place_id for p in items]


def test_due_list_from_fixture(prospects):
    # Future (Kale) and not-started/stopped prospects are left out.
    assert ids(due_list(prospects, TODAY)) == ["PID_DUE_TODAY", "PID_DUE_PAST", "PID_DUE_NOTIER"]


def test_due_boundaries(prospects):
    base = next(p for p in prospects if p.place_id == "PID_DUE_TODAY")
    assert is_due(replace(base, due_date=date(2026, 11, 18)), TODAY)  # overdue
    assert is_due(replace(base, due_date=TODAY), TODAY)  # due today
    assert not is_due(replace(base, due_date=date(2026, 11, 20)), TODAY)  # tomorrow
    assert not is_due(replace(base, due_date=None), TODAY)  # not started
    assert not is_due(replace(base, next_action=""), TODAY)  # stopped


def test_due_sort_tier_then_score_then_date(prospects):
    base = next(p for p in prospects if p.place_id == "PID_DUE_TODAY")
    rows = [
        replace(base, place_id="c_low", tier="C", score=99.0),
        replace(base, place_id="blank", tier="", score=99.0),
        replace(base, place_id="b_late", tier="B", score=50.0, due_date=date(2026, 11, 18)),
        replace(base, place_id="b_early", tier="B", score=50.0, due_date=date(2026, 11, 1)),
        replace(base, place_id="b_best", tier="B", score=70.0),
        replace(base, place_id="a", tier="A", score=1.0),
    ]
    assert ids(due_list(rows, TODAY)) == ["a", "b_best", "b_early", "b_late", "c_low", "blank"]


def test_new_list_from_fixture(prospects):
    assert ids(new_list(prospects)) == [
        "PID_AUDITED",  # A, sa 62
        "PID_SHARED",  # B, sa 49 (worst site first)
        "PID_CHANGED",  # B, sa 70
        "PID_FAILED",  # B, no score, score 55
        "PID_BLOCKED",  # B, no score, score 54
        "PID_NOSITE",  # C, no website = worst site
        "PID_REPEAT",  # C, sa 75
        "PID_NOAUDIT",  # C, no score
        "PID_SKIPPED",  # tier A, but skipped sorts last
    ]


def test_new_list_blank_tier_and_missing_sa_score(prospects):
    base = next(p for p in prospects if p.place_id == "PID_AUDITED")
    rows = [
        replace(base, place_id="blank_tier", tier=""),
        replace(base, place_id="missing_sa", audit=None, audit_state=AuditState.NOT_IN_AUDIT),
        replace(base, place_id="sa_90", audit=make_audit(sa_score=90, url_raw=base.website)),
        replace(base, place_id="sa_10", audit=make_audit(sa_score=10, url_raw=base.website)),
    ]
    assert ids(new_list(rows)) == ["sa_10", "sa_90", "missing_sa", "blank_tier"]


def test_due_label():
    assert due_label(TODAY, TODAY) == "today"
    assert due_label(date(2026, 11, 16), TODAY) == "3d overdue"
    assert due_label(date(2026, 11, 21), TODAY) == "in 2d"
    assert due_label(None, TODAY) == ""


def test_site_label(prospects):
    labels = {p.place_id: site_label(p) for p in prospects}
    assert labels["PID_AUDITED"] == "62"
    assert labels["PID_CHANGED"] == "70 changed"
    assert labels["PID_SHARED"] == "49 shared"
    assert labels["PID_FAILED"] == "failed"
    assert labels["PID_NOSITE"] == "no site"
    assert labels["PID_SKIPPED"] == "skipped"
    assert labels["PID_NOAUDIT"] == "not audited"
