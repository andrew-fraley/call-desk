import os
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from call_desk import cli
from call_desk import config as config_module
from call_desk.config import check_paths, load_config
from tests.conftest import AUDITS_CSV, PROSPECTS_CSV, write_email_templates, write_env

runner = CliRunner()


@pytest.fixture
def use_desk(desk: Path, monkeypatch) -> Path:
    """Point the CLI at the synthetic desk (its .env and its yaml)."""
    monkeypatch.setenv("CALL_DESK_ENV", str(desk / ".env"))
    monkeypatch.setattr(config_module, "DEFAULT_YAML_PATH", desk / "call-desk.yaml")
    return desk


def test_check_ok_exits_0_and_prints_absolute_paths(use_desk: Path):
    result = runner.invoke(cli.app, ["check"])
    assert result.exit_code == 0, result.output
    assert str(use_desk / "tools" / "prospector") in result.output
    assert str(use_desk / "my-docs" / "pricing.md") in result.output
    assert "All checks OK." in result.output
    assert "test-zone data  14 prospects: audited 3" in result.output


def test_check_lists_every_problem_and_exits_1(use_desk: Path):
    write_env(use_desk / ".env", PROSPECTOR_DIR="gone", DOCS_DIR="gone-docs")
    result = runner.invoke(cli.app, ["check"])
    assert result.exit_code == 1
    missing = [line for line in result.output.splitlines() if line.startswith("MISSING")]
    # prospector dir, its command, its CSV, docs dir, script, two reference docs
    assert len(missing) == 7
    assert "7 problem(s) found." in result.output


def test_check_config_error_exits_1(use_desk: Path):
    write_env(use_desk / ".env", DOCS_DIR=None)
    result = runner.invoke(cli.app, ["check"])
    assert result.exit_code == 1
    assert "DOCS_DIR" in result.output


def test_serve_binds_localhost_only(use_desk: Path, monkeypatch):
    calls = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: calls.update(kw))
    result = runner.invoke(cli.app, ["serve", "--port", "8765"])
    assert result.exit_code == 0, result.output
    assert calls == {"host": "127.0.0.1", "port": 8765}


def test_serve_uses_desk_port_by_default(use_desk: Path, monkeypatch):
    write_env(use_desk / ".env", DESK_PORT="8124")
    calls = {}
    monkeypatch.setattr(cli.uvicorn, "run", lambda app, **kw: calls.update(kw))
    runner.invoke(cli.app, ["serve"])
    assert calls == {"host": "127.0.0.1", "port": 8124}


def test_check_gives_same_result_from_any_folder(desk: Path, tmp_path_factory):
    """Run the installed entry point for real, using the repo's own config/call-desk.yaml."""
    # Create every path the repo yaml asks for, inside the synthetic desk.
    config = load_config(desk / ".env", config_module.DEFAULT_YAML_PATH)
    for item in check_paths(config):
        if not item.ok and isinstance(item.path, Path):
            item.path.parent.mkdir(parents=True, exist_ok=True)
            source = {"prospects_csv": PROSPECTS_CSV, "audits_csv": AUDITS_CSV}.get(
                item.label.split()[-1]
            )
            if source:
                shutil.copy(source, item.path)
            elif item.label.startswith("email template"):
                item.path.write_text("Subject: hi\n\nBody.\n")  # check validates the format
            else:
                item.path.write_text("x\n")

    exe = Path(sys.executable).parent / "call-desk"
    env = {**os.environ, "CALL_DESK_ENV": str(desk / ".env")}
    elsewhere = tmp_path_factory.mktemp("some-other-folder")
    results = [
        subprocess.run([str(exe), "check"], cwd=cwd, env=env, capture_output=True, text=True)
        for cwd in (config_module.ROOT, elsewhere, Path("/"))
    ]
    assert {r.returncode for r in results} == {0}, results[0].stdout + results[0].stderr
    assert results[0].stdout == results[1].stdout == results[2].stdout


def test_check_counts_audit_states(use_desk: Path):
    result = runner.invoke(cli.app, ["check"])
    assert (
        "14 prospects: audited 3 · audit_failed 2 · shared_site 1 · no_website 1 · skipped 1"
        " · not_in_audit 5 · site_changed 1"
    ) in result.output


def test_check_reports_bad_csv_columns(use_desk: Path):
    (use_desk / "tools/site-audit/output/run/audits.csv").write_text("row_key\nx\n")
    result = runner.invoke(cli.app, ["check"])
    assert result.exit_code == 1
    assert "PROBLEM  test-zone data" in result.output
    assert "missing column(s): input_status" in result.output


class FixedDate(date):
    @classmethod
    def today(cls):
        return cls(2026, 11, 19)


def test_queue_prints_both_lists(use_desk: Path, monkeypatch):
    monkeypatch.setattr(cli, "date", FixedDate)
    result = runner.invoke(cli.app, ["queue"])
    assert result.exit_code == 0, result.output
    due_part, new_part = result.output.split("NEW (9)")
    assert "Juniper Tax" in due_part and "Kale Finance" not in result.output
    assert new_part.index("Aardvark Bookkeeping") < new_part.index("Nationwide Tax Chain")
    assert "SHOULD NOT BE SHOWN" not in result.output


def test_queue_prints_zone_column(use_desk: Path, monkeypatch):
    monkeypatch.setattr(cli, "date", FixedDate)
    result = runner.invoke(cli.app, ["queue"])
    assert result.exit_code == 0, result.output
    assert " zone " in result.output
    row = next(line for line in result.output.splitlines() if "Juniper Tax" in line)
    assert " test-zone " in row


def test_queue_unknown_zone(use_desk: Path):
    result = runner.invoke(cli.app, ["queue", "--zone", "nowhere"])
    assert result.exit_code == 1
    assert "unknown zone" in result.output


# --- [fork] M8: email templates in `check` -------------------------------------------


def test_check_validates_email_template_format(use_desk: Path):
    write_email_templates(use_desk)
    ok = runner.invoke(cli.app, ["check"])
    assert ok.exit_code == 0, ok.output
    assert "ok       email template email_1.findings  format" in ok.output

    (use_desk / "my-docs" / "e2.txt").write_text("Hello without a subject\n")
    bad = runner.invoke(cli.app, ["check"])
    assert bad.exit_code == 1
    assert "PROBLEM  email template email_2  The first line must start with 'Subject:'." in (
        bad.output
    )


def test_check_missing_email_template_reported_once(use_desk: Path):
    write_email_templates(use_desk)
    (use_desk / "my-docs" / "e3.txt").unlink()
    result = runner.invoke(cli.app, ["check"])
    assert result.exit_code == 1
    assert sum("email_3" in line for line in result.output.splitlines()) == 1
