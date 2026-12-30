import shutil
from datetime import date
from pathlib import Path

import pytest

from call_desk.config import Zone
from call_desk.sources import (
    Audit,
    AuditState,
    SourceError,
    audit_state,
    load_audits,
    load_prospects,
    load_zone,
    normalize_url,
    report_file,
)
from tests.conftest import AUDITS_CSV, PROSPECTS_CSV
from tests.test_config import load


def fixture_zone(prospects: Path = PROSPECTS_CSV, audits: Path = AUDITS_CSV) -> Zone:
    return Zone(slug="test-zone", prospects_csv=prospects, audits_csv=audits)


@pytest.fixture
def by_id():
    return {p.place_id: p for p in load_zone(fixture_zone())}


def test_fixture_prospects_file_starts_with_bom():
    assert PROSPECTS_CSV.read_bytes().startswith(b"\xef\xbb\xbf")


def test_bom_is_stripped_from_first_column(by_id):
    # Without utf-8-sig the first header would be "﻿tier" and tier would be missing.
    assert by_id["PID_AUDITED"].tier == "A"
    assert len(by_id) == 14


def test_fields_are_read(by_id):
    p = by_id["PID_AUDITED"]
    assert p.zone == "test-zone"
    assert p.name == "Aardvark Bookkeeping"
    assert p.email_best == "hello@aardvark.example"
    assert p.score == 70.0
    assert p.organic_rank == "not in top 10"
    assert p.due_date is None
    assert by_id["PID_DUE_PAST"].due_date == date(2026, 11, 10)
    assert by_id["PID_DUE_NOTIER"].score is None


def test_quoted_name_with_comma(by_id):
    assert by_id["PID_NOAUDIT"].name == "Fir & Sons, CPAs"


def test_audit_fields(by_id):
    p = by_id["PID_AUDITED"]
    assert p.sa_score == 62
    assert p.top_findings == ("No HTTPS", "Slow on mobile", "No contact form")
    assert p.audit.summary_text == "Hi,\n\nI looked at aardvark.example.\nThree things stood out."
    assert p.audit.report_path == "reports/PID_AUDITED.html"


@pytest.mark.parametrize(
    ("place_id", "state"),
    [
        ("PID_AUDITED", AuditState.AUDITED),
        ("PID_FAILED", AuditState.AUDIT_FAILED),
        ("PID_BLOCKED", AuditState.AUDIT_FAILED),
        ("PID_SHARED", AuditState.SHARED_SITE),
        ("PID_NOSITE", AuditState.NO_WEBSITE),
        ("PID_SKIPPED", AuditState.SKIPPED),
        ("PID_NOAUDIT", AuditState.NOT_IN_AUDIT),
        ("PID_CHANGED", AuditState.SITE_CHANGED),
    ],
)
def test_every_audit_state(by_id, place_id, state):
    assert by_id[place_id].audit_state is state


def test_unreachable_with_zero_score_is_failed_not_audited(by_id):
    p = by_id["PID_FAILED"]
    assert p.audit.sa_score == 0
    assert p.audit.sa_status == "unreachable"
    assert p.sa_score is None  # never shown as a real score
    assert p.top_findings == ()


def test_shared_site_keeps_copied_values(by_id):
    p = by_id["PID_SHARED"]
    assert p.sa_score == 49
    assert p.top_findings == ("Missing title tag",)


def test_site_changed_keeps_score_for_warning(by_id):
    p = by_id["PID_CHANGED"]
    assert p.sa_score == 70
    assert p.audit.url_raw == "https://old-grove.example"


def test_latest_audit_row_wins_regardless_of_file_order(by_id):
    # The older row comes later in the file; the newer sa_audited_at still wins.
    assert by_id["PID_REPEAT"].sa_score == 75
    assert by_id["PID_REPEAT"].top_findings == ("Newer finding",)


def test_equal_timestamps_later_row_wins(tmp_path: Path):
    text = AUDITS_CSV.read_text(encoding="utf-8").replace("2026-11-01T09:00", "2026-11-10T09:00")
    path = tmp_path / "audits.csv"
    path.write_text(text, encoding="utf-8")
    assert load_audits(path)["PID_REPEAT"].sa_score == 40


@pytest.mark.parametrize(
    ("a", "b"),
    [
        ("https://www.Example.com/", "http://example.com"),
        ("example.com", "https://example.com/"),
        ("HTTP://WWW.EXAMPLE.COM/about/", "https://example.com/about"),
    ],
)
def test_normalize_url_equal(a, b):
    assert normalize_url(a) == normalize_url(b)


def test_normalize_url_keeps_path_differences():
    assert normalize_url("https://example.com/a") != normalize_url("https://example.com/b")


def make_audit(**overrides) -> Audit:
    values = dict(
        input_status="audit",
        url_raw="https://site.example",
        sa_status="complete",
        sa_score=80,
        sa_coverage="1.00",
        sa_provisional="no",
        sa_needs_manual_review="no",
        top_findings=(),
        summary_text="",
        report_path="",
        psi_mobile="",
        audited_at="",
    )
    values.update(overrides)
    return Audit(**values)


def test_audit_state_complete_without_score_is_failed():
    assert audit_state("https://site.example", make_audit(sa_score=None)) is (
        AuditState.AUDIT_FAILED
    )


def test_audit_state_duplicate_with_changed_url():
    audit = make_audit(input_status="duplicate")
    assert audit_state("https://other.example", audit) is AuditState.SITE_CHANGED


def test_audit_state_blank_url_raw_is_not_a_change():
    assert audit_state("https://x.example", make_audit(url_raw="")) is AuditState.AUDITED


def test_unknown_input_status_is_an_error():
    with pytest.raises(SourceError, match="input_status 'mystery'"):
        audit_state("", make_audit(input_status="mystery"))


def test_missing_prospect_columns_named(tmp_path: Path):
    path = tmp_path / "prospects.csv"
    path.write_text("place_id,name\nP1,Test\n", encoding="utf-8")
    with pytest.raises(SourceError) as exc:
        load_zone(fixture_zone(prospects=path))
    message = str(exc.value)
    assert str(path) in message
    assert "tier" in message and "due_date" in message
    assert "place_id," not in message.split("missing column(s):")[1]


def test_missing_audit_columns_named(tmp_path: Path):
    path = tmp_path / "audits.csv"
    path.write_text("row_key,url_raw\nP1,x\n", encoding="utf-8")
    with pytest.raises(SourceError, match=r"audits\.csv: missing column\(s\): input_status"):
        load_zone(fixture_zone(audits=path))


def test_missing_audits_file_is_an_error(tmp_path: Path):
    with pytest.raises(SourceError, match="file not found"):
        load_zone(fixture_zone(audits=tmp_path / "nope.csv"))


def test_bad_due_date_names_line_and_value(tmp_path: Path):
    path = tmp_path / "prospects.csv"
    text = PROSPECTS_CSV.read_text(encoding="utf-8-sig").replace("2026-11-10", "10/11/2026")
    path.write_text(text, encoding="utf-8")
    with pytest.raises(SourceError, match=r"line 11: due_date '10/11/2026'"):
        load_zone(fixture_zone(prospects=path))


def test_duplicate_place_id_is_an_error(tmp_path: Path):
    path = tmp_path / "prospects.csv"
    lines = PROSPECTS_CSV.read_text(encoding="utf-8-sig").splitlines()
    path.write_text("\n".join([*lines, lines[1]]) + "\n", encoding="utf-8")
    with pytest.raises(SourceError, match="appears twice"):
        load_zone(fixture_zone(prospects=path))


def test_file_without_bom_also_reads(tmp_path: Path):
    path = tmp_path / "prospects.csv"
    shutil.copy(PROSPECTS_CSV, path)
    path.write_bytes(path.read_bytes().removeprefix(b"\xef\xbb\xbf"))
    assert len(load_zone(fixture_zone(prospects=path))) == 14


def test_load_prospects_by_zone(desk: Path):
    config = load(desk)
    assert len(load_prospects(config)) == 14
    assert len(load_prospects(config, "test-zone")) == 14
    with pytest.raises(SourceError, match="unknown zone"):
        load_prospects(config, "nowhere")


def test_report_file_client_and_internal(tmp_path: Path):
    (tmp_path / "reports").mkdir()
    (tmp_path / "reports" / "acme.html").write_text("client")
    (tmp_path / "reports" / "acme.internal.html").write_text("internal")
    assert report_file(tmp_path, "reports/acme.html") == tmp_path / "reports" / "acme.html"
    internal = report_file(tmp_path, "reports/acme.html", internal=True)
    assert internal == tmp_path / "reports" / "acme.internal.html"


@pytest.mark.parametrize(
    "report_path",
    ["", "reports/missing.html", "reports/acme.txt", "../outside.html", "/etc/outside.html"],
)
def test_report_file_rejects_unsafe_or_missing(tmp_path: Path, report_path: str):
    audits_dir = tmp_path / "run"
    (audits_dir / "reports").mkdir(parents=True)
    (audits_dir / "reports" / "acme.txt").write_text("x")
    (tmp_path / "outside.html").write_text("secret")
    assert report_file(audits_dir, report_path) is None
    assert report_file(audits_dir, report_path, internal=True) is None


def test_report_file_rejects_symlink_out_of_folder(tmp_path: Path):
    audits_dir = tmp_path / "run"
    (audits_dir / "reports").mkdir(parents=True)
    (tmp_path / "secret.html").write_text("secret")
    (audits_dir / "reports" / "link.html").symlink_to(tmp_path / "secret.html")
    assert report_file(audits_dir, "reports/link.html") is None
