from pathlib import Path

import pytest

from call_desk import config as config_module
from call_desk.config import ROOT, ConfigError, check_paths, load_config
from tests.conftest import EMAIL_YAML, YAML_TEXT, write_email_templates, write_env


def load(desk: Path):
    return load_config(desk / ".env", desk / "call-desk.yaml")


def test_root_is_repo_root():
    assert (ROOT / "pyproject.toml").is_file()
    assert (ROOT / "src" / "call_desk" / "config.py").is_file()


def test_relative_paths_resolve_against_env_folder(desk: Path):
    config = load(desk)
    assert config.prospector_dir == desk / "tools" / "prospector"
    assert config.site_audit_dir == desk / "tools" / "site-audit"
    assert config.docs_dir == desk / "my-docs"
    assert config.notes_dir == desk / "notes"


def test_absolute_paths_used_as_is(desk: Path, tmp_path_factory):
    elsewhere = tmp_path_factory.mktemp("elsewhere")
    write_env(desk / ".env", DOCS_DIR=str(elsewhere))
    assert load(desk).docs_dir == elsewhere


def test_parent_relative_path(desk: Path):
    write_env(desk / ".env", NOTES_DIR="../shared-notes")
    assert load(desk).notes_dir == desk.parent / "shared-notes"


def test_csv_paths_resolve_against_their_tool_dirs(desk: Path):
    zone = load(desk).zones[0]
    assert zone.slug == "test-zone"
    assert zone.prospects_csv == desk / "tools/prospector/output/test-zone/prospects.csv"
    assert zone.audits_csv == desk / "tools/site-audit/output/run/audits.csv"


def test_docs_resolve_inside_docs_dir(desk: Path):
    config = load(desk)
    assert config.script_path == desk / "my-docs" / "call-script.md"
    assert config.reference == {
        "pricing": desk / "my-docs" / "pricing.md",
        "promo": desk / "my-docs" / "promo.md",
    }


def test_defaults_for_optional_keys(desk: Path):
    config = load(desk)
    assert config.port == 8000
    assert config.prospector_cmd == [str(desk / "tools/prospector/.venv/bin/prospector")]
    assert config.my_name == "Tester"
    assert config.stop_events == ["replied", "skip"]


def test_prospector_cmd_is_split_and_bare_names_stay_on_path(desk: Path):
    write_env(desk / ".env", PROSPECTOR_CMD="uv run prospector")
    assert load(desk).prospector_cmd == ["uv", "run", "prospector"]


def test_port_override(desk: Path):
    write_env(desk / ".env", DESK_PORT="8123")
    assert load(desk).port == 8123


@pytest.mark.parametrize("bad", ["abc", "0", "70000"])
def test_bad_port(desk: Path, bad: str):
    write_env(desk / ".env", DESK_PORT=bad)
    with pytest.raises(ConfigError, match="DESK_PORT"):
        load(desk)


def test_env_override_variable(desk: Path, monkeypatch):
    monkeypatch.setenv("CALL_DESK_ENV", str(desk / ".env"))
    config = load_config(yaml_path=desk / "call-desk.yaml")
    assert config.env_path == desk / ".env"


def test_missing_env_file_names_the_file(desk: Path):
    (desk / ".env").unlink()
    with pytest.raises(ConfigError, match=r"\.env file not found"):
        load(desk)


def test_missing_env_keys_are_all_listed(desk: Path):
    write_env(desk / ".env", DOCS_DIR=None, NOTES_DIR="")
    with pytest.raises(ConfigError) as exc:
        load(desk)
    message = str(exc.value)
    assert str(desk / ".env") in message
    assert "DOCS_DIR" in message and "NOTES_DIR" in message
    assert "PROSPECTOR_DIR" not in message


def test_missing_yaml_file(desk: Path):
    with pytest.raises(ConfigError, match="config file not found"):
        load_config(desk / ".env", desk / "nope.yaml")


def test_invalid_yaml_syntax(desk: Path):
    (desk / "call-desk.yaml").write_text("zones: [unclosed\n")
    with pytest.raises(ConfigError, match="not valid YAML"):
        load(desk)


def test_yaml_must_be_a_mapping(desk: Path):
    (desk / "call-desk.yaml").write_text("- just a list\n")
    with pytest.raises(ConfigError, match="mapping"):
        load(desk)


def test_missing_yaml_keys_are_all_listed(desk: Path):
    text = YAML_TEXT.replace("my_name: Tester\n", "").replace("script: call-script.md\n", "")
    (desk / "call-desk.yaml").write_text(text)
    with pytest.raises(ConfigError) as exc:
        load(desk)
    message = str(exc.value)
    assert "my_name: missing" in message
    assert "script: missing" in message


def test_unknown_yaml_key_is_rejected(desk: Path):
    (desk / "call-desk.yaml").write_text(YAML_TEXT + "colour: blue\n")
    with pytest.raises(ConfigError, match="colour: unknown key"):
        load(desk)


@pytest.mark.parametrize("filename", ["../secrets.md", "/etc/passwd", "sub/../../x.md"])
def test_doc_filenames_cannot_leave_docs_dir(desk: Path, filename: str):
    (desk / "call-desk.yaml").write_text(
        YAML_TEXT.replace("pricing: pricing.md", f"pricing: {filename}")
    )
    with pytest.raises(ConfigError, match="reference"):
        load(desk)


def test_reference_names_must_be_url_safe(desk: Path):
    (desk / "call-desk.yaml").write_text(
        YAML_TEXT.replace("pricing: pricing.md", "'Pricing Sheet': pricing.md")
    )
    with pytest.raises(ConfigError, match="reference"):
        load(desk)


def test_zone_slug_validated(desk: Path):
    (desk / "call-desk.yaml").write_text(YAML_TEXT.replace("slug: test-zone", "slug: ../x"))
    with pytest.raises(ConfigError, match="zones.0.slug"):
        load(desk)


def test_check_paths_all_ok(desk: Path):
    items = check_paths(load(desk))
    assert all(item.ok for item in items), [i for i in items if not i.ok]
    notes = next(item for item in items if item.label == "NOTES_DIR")
    assert notes.note == "will be created on first note"


def test_check_paths_reports_every_problem(desk: Path):
    write_env(desk / ".env", SITE_AUDIT_DIR="missing-audit", DOCS_DIR="missing-docs")
    failed = {item.label for item in check_paths(load(desk)) if not item.ok}
    assert failed == {
        "SITE_AUDIT_DIR",
        "DOCS_DIR",
        "test-zone audits_csv",
        "script",
        "reference pricing",
        "reference promo",
    }


def test_check_paths_non_executable_prospector(desk: Path):
    (desk / "tools/prospector/.venv/bin/prospector").chmod(0o644)
    failed = {item.label for item in check_paths(load(desk)) if not item.ok}
    assert failed == {"PROSPECTOR_CMD"}


def test_check_paths_command_not_on_path(desk: Path):
    write_env(desk / ".env", PROSPECTOR_CMD="definitely-not-a-real-program-xyz")
    item = next(i for i in check_paths(load(desk)) if i.label == "PROSPECTOR_CMD")
    assert not item.ok and "not found on PATH" in item.note


def test_notes_dir_with_missing_parent_is_a_problem(desk: Path):
    write_env(desk / ".env", NOTES_DIR="no/such/parent/notes")
    item = next(i for i in check_paths(load(desk)) if i.label == "NOTES_DIR")
    assert not item.ok


def test_default_yaml_in_repo_is_valid(desk: Path):
    config = load_config(desk / ".env", config_module.DEFAULT_YAML_PATH)
    assert config.zones and config.my_name


# --- [fork] M7: dial_country_code ---------------------------------------------------


def test_dial_country_code_defaults_to_1(desk: Path):
    assert load(desk).dial_country_code == "1"


@pytest.mark.parametrize(("value", "expected"), [('"1"', "1"), ("1", "1"), ('"44"', "44")])
def test_dial_country_code_quoted_or_not(desk: Path, value: str, expected: str):
    (desk / "call-desk.yaml").write_text(YAML_TEXT + f"dial_country_code: {value}\n")
    assert load(desk).dial_country_code == expected


@pytest.mark.parametrize("value", ['"+1"', '"0"', '"1234"', '"a"', '""', "true", "1.5"])
def test_dial_country_code_rejected(desk: Path, value: str):
    (desk / "call-desk.yaml").write_text(YAML_TEXT + f"dial_country_code: {value}\n")
    with pytest.raises(ConfigError, match="dial_country_code"):
        load(desk)


# --- [fork] M8: email templates ------------------------------------------------------


def test_email_templates_are_optional(desk: Path):
    assert load(desk).email_templates == {}


def test_email_templates_flattened_and_resolved(desk: Path):
    write_email_templates(desk)
    templates = load(desk).email_templates
    docs = desk / "my-docs"
    assert templates == {
        "email_1.findings": docs / "e1-findings.txt",
        "email_1.clean_site": docs / "e1-clean.txt",
        "email_1.no_website": docs / "e1-nosite.txt",
        "email_1.general": docs / "e1-general.txt",
        "email_2": docs / "e2.txt",
        "email_3": docs / "e3.txt",
        "after_call": docs / "after-call.txt",
    }


def test_email_templates_need_every_key(desk: Path):
    text = YAML_TEXT + EMAIL_YAML.replace("    general: e1-general.txt\n", "").replace(
        "  email_3: e3.txt\n", ""
    )
    (desk / "call-desk.yaml").write_text(text)
    with pytest.raises(ConfigError) as error:
        load(desk)
    assert "email_templates.email_1.general: missing" in str(error.value)
    assert "email_templates.email_3: missing" in str(error.value)


def test_email_templates_unknown_key_rejected(desk: Path):
    (desk / "call-desk.yaml").write_text(YAML_TEXT + EMAIL_YAML + "  email_4: e4.txt\n")
    with pytest.raises(ConfigError, match="email_templates.email_4: unknown key"):
        load(desk)


@pytest.mark.parametrize("filename", ["../secrets.txt", "/etc/passwd", "sub/../../x.txt"])
def test_email_template_files_cannot_leave_docs_dir(desk: Path, filename: str):
    (desk / "call-desk.yaml").write_text(
        YAML_TEXT + EMAIL_YAML.replace("email_2: e2.txt", f"email_2: {filename}")
    )
    with pytest.raises(ConfigError, match="email_templates.email_2"):
        load(desk)


def test_check_paths_includes_email_templates(desk: Path):
    write_email_templates(desk)
    (desk / "my-docs" / "e3.txt").unlink()
    items = {item.label: item for item in check_paths(load(desk))}
    assert items["email template email_1.findings"].ok
    assert not items["email template email_3"].ok
