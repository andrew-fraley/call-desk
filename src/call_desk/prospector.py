"""Run zone-prospector's existing commands as a subprocess.

Always an argument list (never shell=True), always in PROSPECTOR_DIR (zone-prospector
reads its .env from the current folder), always with a timeout. Output is not parsed:
success means exit code 0.
"""

import subprocess
from dataclasses import dataclass

from call_desk.config import Config

TIMEOUT_SECONDS = 30.0


@dataclass(frozen=True)
class CommandResult:
    ok: bool
    output: str


def run(config: Config, args: list[str], timeout: float | None = None) -> CommandResult:
    command = [*config.prospector_cmd, *args]
    timeout = TIMEOUT_SECONDS if timeout is None else timeout
    try:
        completed = subprocess.run(
            command,
            cwd=config.prospector_dir,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return CommandResult(False, f"prospector {args[0]} timed out after {timeout:g} s.")
    except OSError as exc:
        # Missing executable, missing PROSPECTOR_DIR, permission denied...
        return CommandResult(False, f"Could not run {' '.join(command)}: {exc}")

    if completed.returncode == 0:
        return CommandResult(True, completed.stdout)
    # Exit 1 = refused, reason on stdout. Anything else = crash, details on stderr.
    first, second = (
        (completed.stdout, completed.stderr)
        if completed.returncode == 1
        else (completed.stderr, completed.stdout)
    )
    detail = (first.strip() or second.strip()) or "(no output)"
    return CommandResult(
        False, f"prospector {args[0]} failed (exit {completed.returncode}):\n{detail}"
    )


def show(config: Config, place_id: str) -> CommandResult:
    return run(config, ["show", place_id])


def log(config: Config, place_id: str, event: str, note: str) -> CommandResult:
    # "--note=TEXT" as one argument, so a note starting with "-" can't be read as an option.
    args = ["log", place_id, event]
    if note:
        args.append(f"--note={note}")
    return run(config, args)


def export(config: Config, zone_slug: str) -> CommandResult:
    return run(config, ["export", "--zone", zone_slug])
