"""Shared fixtures: a complete, synthetic call-desk setup inside tmp_path."""

import shutil
import stat
from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
PROSPECTS_CSV = FIXTURES / "prospects.csv"
AUDITS_CSV = FIXTURES / "audits.csv"

YAML_TEXT = """\
zones:
  - slug: test-zone
    prospects_csv: output/test-zone/prospects.csv
    audits_csv: output/run/audits.csv
script: call-script.md
reference:
  pricing: pricing.md
  promo: promo.md
call_results: [connected, voicemail]
stop_events: [replied, skip]
my_name: Tester
"""


def write_env(path: Path, **overrides: str | None) -> Path:
    values: dict[str, str | None] = {
        "PROSPECTOR_DIR": "tools/prospector",
        "SITE_AUDIT_DIR": "tools/site-audit",
        "DOCS_DIR": "my-docs",
        "NOTES_DIR": "notes",
    }
    values.update(overrides)
    lines = [f"{key}={value}" for key, value in values.items() if value is not None]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


@pytest.fixture
def desk(tmp_path: Path) -> Path:
    """A folder with .env, config yaml, sibling tool dirs, fixture CSVs, docs and a fake prospector.

    Every path in check_paths() exists, so `check` should pass.
    """
    prospector = tmp_path / "tools" / "prospector"
    site_audit = tmp_path / "tools" / "site-audit"
    docs = tmp_path / "my-docs"

    (prospector / "output" / "test-zone").mkdir(parents=True)
    shutil.copy(PROSPECTS_CSV, prospector / "output" / "test-zone" / "prospects.csv")
    exe = prospector / ".venv" / "bin" / "prospector"
    exe.parent.mkdir(parents=True)
    exe.write_text("#!/bin/sh\nexit 0\n")
    exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    (site_audit / "output" / "run").mkdir(parents=True)
    shutil.copy(AUDITS_CSV, site_audit / "output" / "run" / "audits.csv")

    docs.mkdir()
    for name in ("call-script.md", "pricing.md", "promo.md"):
        (docs / name).write_text(f"# {name}\n")

    write_env(tmp_path / ".env")
    (tmp_path / "call-desk.yaml").write_text(YAML_TEXT, encoding="utf-8")
    return tmp_path


# --- [fork] M8: email templates -----------------------------------------------------

EMAIL_YAML = """\
email_templates:
  email_1:
    findings: e1-findings.txt
    clean_site: e1-clean.txt
    no_website: e1-nosite.txt
    general: e1-general.txt
  email_2: e2.txt
  email_3: e3.txt
  after_call: after-call.txt
"""

SIGNATURE = "--\n{{my_name}}\nExample Studio\n"

EMAIL_TEMPLATES = {
    "e1-findings.txt": (
        "Subject: a note about {{website_domain}}\n\n"
        "Hi there,\n\nOne thing stood out:\n\n{{top_finding}}\n\nThanks.\n" + SIGNATURE
    ),
    "e1-clean.txt": "Subject: {{website_domain}}\n\nNothing serious came up.\n" + SIGNATURE,
    "e1-nosite.txt": "Subject: {{business_name}} on Google\n\nNo website link.\n" + SIGNATURE,
    "e1-general.txt": "Subject: a question for {{business_name}}\n\nHello.\n" + SIGNATURE,
    "e2.txt": "Subject: following up\n\nA short follow-up.\n" + SIGNATURE,
    "e3.txt": "Subject: closing the loop\n\nLast note.\n" + SIGNATURE,
    "after-call.txt": (
        "Subject: details from our call\n\nHi [edit: name],\n\nThanks for the call.\n" + SIGNATURE
    ),
}


def write_email_templates(desk: Path) -> None:
    """Add the email templates to the synthetic desk's docs and its yaml."""
    for name, text in EMAIL_TEMPLATES.items():
        (desk / "my-docs" / name).write_text(text, encoding="utf-8")
    (desk / "call-desk.yaml").write_text(YAML_TEXT + EMAIL_YAML, encoding="utf-8")
