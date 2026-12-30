"""call-desk command line: serve, check, queue."""

from datetime import date

import typer
import uvicorn

from call_desk import drafts
from call_desk.config import Config, ConfigError, check_paths, load_config
from call_desk.queue import due_label, due_list, new_list, site_label
from call_desk.sources import AuditState, Prospect, SourceError, load_prospects, load_zone
from call_desk.web import create_app

# Never configurable: the desk has no auth, so it must only be reachable from this machine.
HOST = "127.0.0.1"

app = typer.Typer(help="Local desk for outbound call and email sessions.", no_args_is_help=True)


def _load_or_exit() -> Config:
    try:
        return load_config()
    except ConfigError as exc:
        typer.echo(f"Config error: {exc}", err=True)
        raise typer.Exit(1) from exc


@app.command()
def serve(port: int | None = typer.Option(None, help="Port (default: DESK_PORT or 8000).")):
    """Run the desk on 127.0.0.1."""
    config = _load_or_exit()
    port = port or config.port
    uvicorn.run(create_app(config, port), host=HOST, port=port)


def _counts_text(prospects: list[Prospect]) -> str:
    counts = {state: 0 for state in AuditState}
    for prospect in prospects:
        counts[prospect.audit_state] += 1
    states = " · ".join(f"{state.value} {n}" for state, n in counts.items() if n)
    return f"{len(prospects)} prospects: {states}" if prospects else "0 prospects"


@app.command()
def check():
    """Validate config, paths and CSVs. Prints every resolved path. Exits 1 on any problem."""
    config = _load_or_exit()
    typer.echo(f".env:    {config.env_path}")
    typer.echo(f"config:  {config.yaml_path}")
    typer.echo("")

    items = check_paths(config)
    width = max(len(item.label) for item in items)
    for item in items:
        status = "ok     " if item.ok else "MISSING"
        note = f"  ({item.note})" if item.note else ""
        typer.echo(f"{status}  {item.label:<{width}}  {item.path}{note}")
    problems = sum(not item.ok for item in items)

    if config.email_templates:
        typer.echo("")
    for key, path in config.email_templates.items():
        if not path.is_file():
            continue  # already reported as MISSING above
        try:
            drafts.parse_template(path.read_text(encoding="utf-8", errors="replace"))
        except drafts.TemplateError as exc:
            problems += 1
            typer.echo(f"PROBLEM  email template {key}  {exc}")
            continue
        typer.echo(f"ok       email template {key}  format")

    typer.echo("")
    for zone in config.zones:
        if not (zone.prospects_csv.is_file() and zone.audits_csv.is_file()):
            typer.echo(f"skip     {zone.slug} data  (CSV file missing, see above)")
            continue
        try:
            prospects = load_zone(zone)
        except SourceError as exc:
            problems += 1
            typer.echo(f"PROBLEM  {zone.slug} data  {exc}")
            continue
        typer.echo(f"ok       {zone.slug} data  {_counts_text(prospects)}")

    typer.echo("")
    if problems:
        typer.echo(f"{problems} problem(s) found.")
        raise typer.Exit(1)
    typer.echo("All checks OK.")


def _print_rows(prospects: list[Prospect], today: date) -> None:
    if not prospects:
        typer.echo("  (none)")
        return
    typer.echo(
        f"  {'T':<1} {'score':>5}  {'site':<12} {'name':<32} {'zone':<16}"
        f" {'next':<10} {'due':<12} phone"
    )
    for p in prospects:
        score = "" if p.score is None else f"{p.score:.0f}"
        typer.echo(
            f"  {p.tier or '-':<1} {score:>5}  {site_label(p):<12} {p.name[:32]:<32}"
            f" {p.zone[:16]:<16} {p.next_action or '-':<10}"
            f" {due_label(p.due_date, today) or '-':<12}"
            f" {p.phone or '-'}"
        )


@app.command()
def queue(zone: str | None = typer.Option(None, help="Zone slug (default: all zones).")):
    """Print the due list and the new list."""
    config = _load_or_exit()
    try:
        prospects = load_prospects(config, zone)
    except SourceError as exc:
        typer.echo(f"Data error: {exc}", err=True)
        raise typer.Exit(1) from exc

    today = date.today()
    due = due_list(prospects, today)
    new = new_list(prospects)
    typer.echo(f"DUE ({len(due)})")
    _print_rows(due, today)
    typer.echo("")
    typer.echo(f"NEW ({len(new)})")
    _print_rows(new, today)
