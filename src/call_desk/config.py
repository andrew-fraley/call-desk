"""Load .env (machine paths) and config/call-desk.yaml (structure) into one Config.

Nothing here depends on the current directory: call-desk's own files are found from the
package location, and relative paths in .env are resolved against the folder holding .env.
"""

import os
import re
import shlex
import shutil
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath
from typing import Annotated

import yaml
from dotenv import dotenv_values
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
)

# src/call_desk/config.py -> parents[2] is the repo root (uv installs the project editable).
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_ENV_PATH = ROOT / ".env"
DEFAULT_YAML_PATH = ROOT / "config" / "call-desk.yaml"
ENV_OVERRIDE_VAR = "CALL_DESK_ENV"

REQUIRED_ENV_KEYS = ("PROSPECTOR_DIR", "SITE_AUDIT_DIR", "DOCS_DIR", "NOTES_DIR")
DEFAULT_PROSPECTOR_CMD = ".venv/bin/prospector"
DEFAULT_PORT = 8000

NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]*$"


class ConfigError(Exception):
    """A config file is missing or invalid. The message is meant for the user, as-is."""


def _check_doc_filename(value: str) -> str:
    path = PurePosixPath(value)
    if not value or path.is_absolute() or ".." in path.parts or "\\" in value:
        raise ValueError(f"must be a file name inside DOCS_DIR, got {value!r}")
    return value


class ZoneEntry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str = Field(pattern=NAME_PATTERN)
    prospects_csv: str = Field(min_length=1)
    audits_csv: str = Field(min_length=1)


DocName = Annotated[str, AfterValidator(_check_doc_filename)]


class Email1Templates(BaseModel):
    """The first email has one template per situation (SPEC §5.4)."""

    model_config = ConfigDict(extra="forbid")

    findings: DocName
    clean_site: DocName
    no_website: DocName
    general: DocName


class EmailTemplates(BaseModel):
    model_config = ConfigDict(extra="forbid")

    email_1: Email1Templates
    email_2: DocName
    email_3: DocName
    after_call: DocName

    def flat(self) -> dict[str, str]:
        """{'email_1.findings': file, ..., 'email_2': file, 'email_3': file, 'after_call': file}"""
        email_1 = {f"email_1.{key}": name for key, name in self.email_1.model_dump().items()}
        return email_1 | {
            "email_2": self.email_2,
            "email_3": self.email_3,
            "after_call": self.after_call,
        }


class DeskYaml(BaseModel):
    """The shape of config/call-desk.yaml."""

    model_config = ConfigDict(extra="forbid")

    zones: list[ZoneEntry] = Field(min_length=1)
    script: str
    reference: dict[str, str] = Field(default_factory=dict)
    call_results: list[str] = Field(min_length=1)
    stop_events: list[str] = Field(min_length=1)
    my_name: str = Field(min_length=1)
    # Added to 10-digit numbers for tel: links. `1` and `"1"` are both accepted.
    dial_country_code: str = Field(default="1", pattern=r"^[1-9][0-9]{0,2}$")
    # Optional: without it the email page shows the v1 content (address + summary) only.
    email_templates: EmailTemplates | None = None

    @field_validator("dial_country_code", mode="before")
    @classmethod
    def _country_code_text(cls, value: object) -> object:
        return str(value) if isinstance(value, int) and not isinstance(value, bool) else value

    @field_validator("script")
    @classmethod
    def _script_name(cls, value: str) -> str:
        return _check_doc_filename(value)

    @field_validator("reference")
    @classmethod
    def _reference_names(cls, value: dict[str, str]) -> dict[str, str]:
        for key, filename in value.items():
            if not re.fullmatch(NAME_PATTERN, key):
                raise ValueError(f"reference name {key!r} must match {NAME_PATTERN}")
            _check_doc_filename(filename)
        return value


@dataclass(frozen=True)
class Zone:
    slug: str
    prospects_csv: Path
    audits_csv: Path


@dataclass(frozen=True)
class Config:
    """Fully resolved configuration. Every Path is absolute."""

    env_path: Path
    yaml_path: Path
    prospector_dir: Path
    site_audit_dir: Path
    docs_dir: Path
    notes_dir: Path
    prospector_cmd: list[str]
    port: int
    zones: list[Zone]
    script_path: Path
    reference: dict[str, Path]
    call_results: list[str]
    stop_events: list[str]
    my_name: str
    dial_country_code: str = "1"
    # Flat keys from EmailTemplates.flat() -> file in DOCS_DIR. Empty = not configured.
    email_templates: dict[str, Path] = field(default_factory=dict)


def env_path_in_use() -> Path:
    override = os.environ.get(ENV_OVERRIDE_VAR)
    return Path(override).expanduser().resolve() if override else DEFAULT_ENV_PATH


def _resolve(base: Path, value: str) -> Path:
    path = Path(value).expanduser()
    return (path if path.is_absolute() else base / path).resolve()


def _resolve_command(raw: str, prospector_dir: Path) -> list[str]:
    try:
        parts = shlex.split(raw)
    except ValueError as exc:
        raise ConfigError(f"PROSPECTOR_CMD: cannot be parsed ({exc})") from exc
    if not parts:
        raise ConfigError("PROSPECTOR_CMD: is empty")
    # A bare name like `uv` is looked up on PATH; anything with a slash is a path.
    if "/" in parts[0]:
        parts[0] = str(_resolve(prospector_dir, parts[0]))
    return parts


def _read_env(env_path: Path) -> dict[str, str]:
    if not env_path.is_file():
        raise ConfigError(
            f"{env_path}: .env file not found. Copy .env.example to .env and edit it "
            f"(or set {ENV_OVERRIDE_VAR} to another file)."
        )
    raw = dotenv_values(env_path)
    values = {key: (value or "").strip() for key, value in raw.items()}
    missing = [key for key in REQUIRED_ENV_KEYS if not values.get(key)]
    if missing:
        raise ConfigError(f"{env_path}: missing or empty: {', '.join(missing)}")
    return values


def _parse_port(env_path: Path, raw: str) -> int:
    if not raw:
        return DEFAULT_PORT
    if not raw.isdigit() or not 1 <= int(raw) <= 65535:
        raise ConfigError(f"{env_path}: DESK_PORT must be a number from 1 to 65535, got {raw!r}")
    return int(raw)


def _read_yaml(yaml_path: Path) -> DeskYaml:
    if not yaml_path.is_file():
        raise ConfigError(f"{yaml_path}: config file not found")
    try:
        data = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"{yaml_path}: not valid YAML ({exc})") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{yaml_path}: expected a mapping of settings at the top level")
    try:
        return DeskYaml.model_validate(data)
    except ValidationError as exc:
        lines = []
        for error in exc.errors():
            where = ".".join(str(part) for part in error["loc"]) or "(top level)"
            message = "missing" if error["type"] == "missing" else error["msg"]
            if error["type"] == "extra_forbidden":
                message = "unknown key"
            lines.append(f"  {where}: {message}")
        raise ConfigError(f"{yaml_path}: invalid config\n" + "\n".join(lines)) from exc


def load_config(env_path: Path | None = None, yaml_path: Path | None = None) -> Config:
    """Read both files and resolve every path. Raises ConfigError with a readable message."""
    env_path = (env_path or env_path_in_use()).resolve()
    yaml_path = (yaml_path or DEFAULT_YAML_PATH).resolve()

    env = _read_env(env_path)
    desk = _read_yaml(yaml_path)

    base = env_path.parent
    prospector_dir = _resolve(base, env["PROSPECTOR_DIR"])
    site_audit_dir = _resolve(base, env["SITE_AUDIT_DIR"])
    docs_dir = _resolve(base, env["DOCS_DIR"])
    email_files = desk.email_templates.flat() if desk.email_templates else {}

    return Config(
        env_path=env_path,
        yaml_path=yaml_path,
        prospector_dir=prospector_dir,
        site_audit_dir=site_audit_dir,
        docs_dir=docs_dir,
        notes_dir=_resolve(base, env["NOTES_DIR"]),
        prospector_cmd=_resolve_command(
            env.get("PROSPECTOR_CMD") or DEFAULT_PROSPECTOR_CMD, prospector_dir
        ),
        port=_parse_port(env_path, env.get("DESK_PORT", "")),
        zones=[
            Zone(
                slug=zone.slug,
                prospects_csv=_resolve(prospector_dir, zone.prospects_csv),
                audits_csv=_resolve(site_audit_dir, zone.audits_csv),
            )
            for zone in desk.zones
        ],
        script_path=docs_dir / desk.script,
        reference={name: docs_dir / filename for name, filename in desk.reference.items()},
        call_results=desk.call_results,
        stop_events=desk.stop_events,
        my_name=desk.my_name,
        dial_country_code=desk.dial_country_code,
        email_templates={key: docs_dir / name for key, name in email_files.items()},
    )


@dataclass(frozen=True)
class CheckItem:
    label: str
    path: Path | str
    ok: bool
    note: str = ""


def _executable_item(command: list[str]) -> CheckItem:
    program = command[0]
    if "/" in program:
        path = Path(program)
        ok = path.is_file() and os.access(path, os.X_OK)
        return CheckItem("PROSPECTOR_CMD", " ".join(command), ok, "" if ok else "not executable")
    found = shutil.which(program)
    note = f"found at {found}" if found else f"{program!r} not found on PATH"
    return CheckItem("PROSPECTOR_CMD", " ".join(command), found is not None, note)


def _notes_item(notes_dir: Path) -> CheckItem:
    if notes_dir.is_dir():
        return CheckItem("NOTES_DIR", notes_dir, True)
    if notes_dir.exists():
        return CheckItem("NOTES_DIR", notes_dir, False, "exists but is not a folder")
    if notes_dir.parent.is_dir():
        return CheckItem("NOTES_DIR", notes_dir, True, "will be created on first note")
    return CheckItem("NOTES_DIR", notes_dir, False, "parent folder does not exist")


def check_paths(config: Config) -> list[CheckItem]:
    """Check every path the desk needs. Returns all results, so problems come in one pass."""

    def folder(label: str, path: Path) -> CheckItem:
        ok = path.is_dir()
        return CheckItem(label, path, ok, "" if ok else "folder not found")

    def file(label: str, path: Path) -> CheckItem:
        ok = path.is_file()
        return CheckItem(label, path, ok, "" if ok else "file not found")

    items = [
        folder("PROSPECTOR_DIR", config.prospector_dir),
        folder("SITE_AUDIT_DIR", config.site_audit_dir),
        folder("DOCS_DIR", config.docs_dir),
        _notes_item(config.notes_dir),
        _executable_item(config.prospector_cmd),
    ]
    for zone in config.zones:
        items.append(file(f"{zone.slug} prospects_csv", zone.prospects_csv))
        items.append(file(f"{zone.slug} audits_csv", zone.audits_csv))
    items.append(file("script", config.script_path))
    items.extend(file(f"reference {name}", path) for name, path in config.reference.items())
    items.extend(
        file(f"email template {key}", path) for key, path in config.email_templates.items()
    )
    return items
