"""FastAPI app and routes. Server-rendered Jinja2 pages, plain JS only.

CSVs are read fresh on every request: there is no cache and no database.
"""

import re
import threading
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from call_desk import drafts, notes, outcome, prospector
from call_desk.config import Config, Zone
from call_desk.merge import merge_values, render, safe_link, tel_uri
from call_desk.queue import due_label, due_list, new_list, site_label
from call_desk.sources import (
    QUOTABLE_STATES,
    Prospect,
    SourceError,
    audit_note,
    load_prospects,
    load_zone,
    report_file,
)

PACKAGE_DIR = Path(__file__).resolve().parent
PLACE_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]+$")
LOCAL_HOSTS = ("127.0.0.1", "localhost")
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
MAX_NOTES_CHARS = 1_000_000
MAX_FORM_BYTES = 4 * MAX_NOTES_CHARS  # notes text + outcome fields, URL-encoded
MAX_EMAIL_FORM_BYTES = 10_000  # event, template key and subject only (the body isn't sent)
EVENT_NAME = re.compile(r"^[a-z0-9_]+$")
# site-audit reports hold scraped content. Served as a sandboxed document: its own opaque
# origin, no scripts, no requests; only its inline styles and embedded images.
REPORT_HEADERS = {
    "Content-Security-Policy": (
        "sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


class NotesSave(BaseModel):
    content: str = Field(max_length=MAX_NOTES_CHARS)
    base_hash: str = Field(pattern=r"^[0-9a-f]{64}$")


def allowed_origins(port: int) -> set[str]:
    origins = {f"http://{host}:{port}" for host in LOCAL_HOSTS}
    if port == 80:  # browsers leave the default port out of Origin
        origins |= {f"http://{host}" for host in LOCAL_HOSTS}
    return origins


def request_origin(origin: str | None, referer: str | None) -> str | None:
    """The Origin header, or scheme://host[:port] of the Referer if Origin is missing."""
    if origin:
        return origin
    if referer:
        parts = urlsplit(referer)
        if parts.scheme and parts.netloc:
            return f"{parts.scheme}://{parts.netloc}"
    return None


def age_text(mtime: float, now: float) -> str:
    """'3 min ago', '2 h ago', '4 days ago'. Pure: the current time is passed in."""
    minutes = max(0, int((now - mtime) // 60))
    if minutes < 1:
        return "less than a minute ago"
    if minutes < 120:
        return f"{minutes} min ago"
    hours = minutes // 60
    if hours < 48:
        return f"{hours} h ago"
    return f"{hours // 24} days ago"


def _csv_age(zone: Zone) -> str:
    try:
        return age_text(zone.prospects_csv.stat().st_mtime, time.time())
    except OSError:
        return "unknown"


def _read_doc(path: Path) -> str | None:
    """A doc's text, read fresh on every request (None if the file isn't there)."""
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return None


async def _read_form(request: Request, max_bytes: int) -> dict[str, list[str]]:
    """A urlencoded form body, size-limited. Raises 415 / 413 for anything else."""
    content_type = request.headers.get("content-type", "").split(";")[0].strip()
    if content_type != "application/x-www-form-urlencoded":
        raise HTTPException(415, "Expected a form submission.")
    body = await request.body()
    if len(body) > max_bytes:
        raise HTTPException(413, "Form too large.")
    return parse_qs(body.decode("utf-8", errors="replace"), keep_blank_values=True)


def _templates() -> Jinja2Templates:
    # Own Environment so autoescape is on for our *.html.j2 names (the default
    # extension-based autoescape would not recognise ".j2").
    env = Environment(loader=FileSystemLoader(PACKAGE_DIR / "templates"), autoescape=True)
    env.globals.update(site_label=site_label, due_label=due_label, safe_link=safe_link)
    return Jinja2Templates(env=env)


def create_app(config: Config, port: int | None = None) -> FastAPI:
    """The desk app. `port` is the port it is served on (default: DESK_PORT)."""
    app = FastAPI(title="call-desk", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    origins = allowed_origins(port or config.port)

    @app.middleware("http")
    async def same_origin_writes(request: Request, call_next):
        # Stops another website open in my browser from making the desk write anything.
        if request.method not in SAFE_METHODS:
            origin = request_origin(request.headers.get("origin"), request.headers.get("referer"))
            if origin not in origins:
                return PlainTextResponse("Forbidden: cross-origin request.", status_code=403)
        return await call_next(request)

    # Added last so it runs first: only answer requests addressed to this machine by
    # name, which blocks DNS-rebinding pages from reading the desk.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(LOCAL_HOSTS))
    app.mount("/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static")
    templates = _templates()
    templates.env.globals["reference_names"] = list(config.reference)
    templates.env.globals["tel_link"] = lambda phone: tel_uri(phone, config.dial_country_code)
    zones_by_slug = {zone.slug: zone for zone in config.zones}

    def render_page(request: Request, name: str, status_code: int = 200, **context) -> HTMLResponse:
        return templates.TemplateResponse(request, name, context, status_code=status_code)

    def prospects() -> list[Prospect]:
        try:
            return load_prospects(config)
        except SourceError as exc:
            raise HTTPException(500, f"Could not read the data: {exc}") from exc

    def find(place_id: str) -> Prospect:
        if not PLACE_ID_PATTERN.fullmatch(place_id):
            raise HTTPException(404, "No such prospect.")
        for prospect in prospects():
            if prospect.place_id == place_id:
                return prospect
        raise HTTPException(404, "No such prospect.")

    def report_for(prospect: Prospect, internal: bool) -> Path | None:
        if prospect.audit is None or not prospect.audit.report_path:
            return None
        audits_dir = zones_by_slug[prospect.zone].audits_csv.parent
        return report_file(audits_dir, prospect.audit.report_path, internal)

    def prospect_context(prospect: Prospect) -> dict:
        """What every prospect page's header needs."""
        return {
            "p": prospect,
            "csv_age": _csv_age(zones_by_slug[prospect.zone]),
            "has_internal_report": report_for(prospect, internal=True) is not None,
            "has_client_report": report_for(prospect, internal=False) is not None,
        }

    def prospect_page(request: Request, name: str, prospect: Prospect, **context):
        return render_page(request, name, **prospect_context(prospect), **context)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        return render_page(
            request, "error.html.j2", exc.status_code, message=exc.detail, status=exc.status_code
        )

    @app.get("/", response_class=HTMLResponse)
    def queue(request: Request, logged: str = "", name: str = ""):
        # A zone with no CSV yet (a fresh install) is shown as waiting, not as an error.
        waiting = [zone for zone in config.zones if not zone.prospects_csv.is_file()]
        try:
            rows = [
                prospect
                for zone in config.zones
                if zone not in waiting
                for prospect in load_prospects(config, zone.slug)
            ]
        except SourceError as exc:
            raise HTTPException(500, f"Could not read the data: {exc}") from exc
        ages = ", ".join(f"{zone.slug} {_csv_age(zone)}" for zone in config.zones)
        banner = ""
        if waiting:
            names = ", ".join(zone.slug for zone in waiting)
            banner = (
                f"No data yet for: {names}. Run zone-prospector and site-audit for it, then reload."
            )
        if EVENT_NAME.fullmatch(logged) and name:
            banner = f"Logged {logged} for {name}. It is no longer in the CSV."
        return render_page(
            request,
            "queue.html.j2",
            due=due_list(rows, date.today()),
            new=new_list(rows),
            today=date.today(),
            csv_age=ages,
            banner=banner,
        )

    @app.get("/p/{place_id}", response_class=HTMLResponse)
    def profile(request: Request, place_id: str):
        prospect = find(place_id)
        return prospect_page(
            request,
            "profile.html.j2",
            prospect,
            note=audit_note(prospect),
            today=date.today(),
        )

    @app.get("/p/{place_id}/history", response_class=HTMLResponse)
    def history(request: Request, place_id: str):
        prospect = find(place_id)
        return prospect_page(
            request, "history.html.j2", prospect, result=prospector.show(config, place_id)
        )

    def serve_report(place_id: str, internal: bool) -> HTMLResponse:
        prospect = find(place_id)
        path = report_for(prospect, internal)
        if path is None:
            kind = "internal" if internal else "client"
            raise HTTPException(404, f"No site-audit {kind} report for this prospect.")
        return HTMLResponse(
            path.read_text(encoding="utf-8", errors="replace"), headers=REPORT_HEADERS
        )

    @app.get("/p/{place_id}/report", response_class=HTMLResponse)
    def client_report(place_id: str):
        return serve_report(place_id, internal=False)

    @app.get("/p/{place_id}/report/internal", response_class=HTMLResponse)
    def internal_report(place_id: str):
        return serve_report(place_id, internal=True)

    @app.get("/p/{place_id}/script", response_class=HTMLResponse)
    def script(request: Request, place_id: str):
        prospect = find(place_id)
        text = _read_doc(config.script_path)
        doc = render(text, merge_values(prospect, config.my_name)) if text is not None else None
        return prospect_page(
            request,
            "script.html.j2",
            prospect,
            doc=doc,
            script_path=config.script_path,
            note=audit_note(prospect),
        )

    @app.get("/ref", response_class=HTMLResponse)
    def reference_index(request: Request):
        return render_page(request, "ref_index.html.j2", docs=config.reference)

    @app.get("/ref/{name}", response_class=HTMLResponse)
    def reference(request: Request, name: str):
        # Only config keys are served: the URL never becomes part of a file path.
        path = config.reference.get(name)
        if path is None:
            raise HTTPException(404, "No such reference doc.")
        text = _read_doc(path)
        if text is None:
            raise HTTPException(404, f"Reference doc '{name}' is configured but missing: {path}")
        return render_page(request, "ref.html.j2", doc_name=name, doc=render(text))

    @app.get("/p/{place_id}/notes", response_class=HTMLResponse)
    def notes_page(request: Request, place_id: str, logged: str = "", stale: str = ""):
        prospect = find(place_id)
        banner, warning = "", ""
        was_logged = bool(EVENT_NAME.fullmatch(logged))
        if was_logged:
            if stale:
                warning = (
                    f"Logged {logged}, but the CSV was not refreshed. Run `prospector export`."
                )
            else:
                banner = outcome.banner_text(logged, prospect, exported=True)
        return render_notes(request, prospect, banner=banner, warning=warning, logged=was_logged)

    def render_notes(
        request: Request,
        prospect: Prospect,
        status_code: int = 200,
        *,
        banner: str = "",
        warning: str = "",
        error: str = "",
        form: outcome.OutcomeForm | None = None,
        kept_text: str = "",
        logged: bool = False,
    ) -> HTMLResponse:
        """The notes page: the file exactly as on disk, plus the outcome form."""
        try:
            path = notes.find_or_create(config.notes_dir, prospect, date.today())
            content, digest = notes.read(path)
        except notes.NotesError as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(500, f"Could not open the notes file: {exc}") from exc
        return render_page(
            request,
            "notes.html.j2",
            status_code,
            **prospect_context(prospect),
            content=content,
            base_hash=digest,
            path=path,
            events=outcome.event_options(prospect, config.stop_events),
            confirm_events=sorted(outcome.CONFIRM_EVENTS),
            call_results=config.call_results,
            form=form or outcome.OutcomeForm(event=""),
            banner=banner,
            warning=warning,
            error=error,
            kept_text=kept_text,
            logged=logged,
        )

    def submit_outcome(request: Request, place_id: str, fields: dict[str, list[str]]):
        def get(key: str) -> str:
            return fields.get(key, [""])[0]

        prospect = find(place_id)
        raw = outcome.OutcomeForm(
            event=get("event"),
            call_result=get("call_result"),
            spoke_to=get("spoke_to"),
            email=get("email"),
            summary=get("summary"),
        )

        def again(status_code: int, error: str, kept_text: str = "") -> HTMLResponse:
            return render_notes(
                request, prospect, status_code, error=error, form=raw, kept_text=kept_text
            )

        # 1. Save the notes text first (same hash check as autosave), so it is never lost.
        try:
            path = notes.find(config.notes_dir, prospect.place_id)
            if path is None:
                return again(409, "Notes file not found. Nothing was logged.")
            content = get("content")
            disk_content, _ = notes.read(path)
            if content != disk_content:
                notes.save(path, content, get("base_hash"))
        except notes.NotesConflict:
            return again(
                409,
                "File changed outside the desk. Nothing was logged. Your text is below.",
                kept_text=get("content"),
            )
        except notes.NotesError as exc:
            return again(409, f"{exc} Nothing was logged.")
        except OSError as exc:
            return again(500, f"Could not save the notes: {exc}. Nothing was logged.")

        try:
            form = outcome.validate(raw, prospect, config.stop_events, config.call_results)
        except outcome.OutcomeError as exc:
            return again(400, f"{exc} Nothing was logged.")

        # 2-4. Log through zone-prospector. On failure, show why and change nothing else.
        result = prospector.log(config, prospect.place_id, form.event, outcome.build_note(form))
        if not result.ok:
            return again(502, f"Not logged. {result.output}")

        # 5. Refresh the CSV and read what zone-prospector computed as the next step.
        exported, refreshed = refresh_after_log(prospect)
        line = outcome.outcome_line(form, datetime.now(), outcome.next_text(refreshed, exported))
        try:
            notes.append_line(path, line)
        except OSError as exc:
            return again(
                500,
                f"Logged, but the outcome line could not be written ({exc}). "
                f"Add it by hand: {line}",
            )

        if exported and refreshed is None:  # e.g. skip / do_not_contact leave the CSV
            query = urlencode({"logged": form.event, "name": prospect.name})
            return RedirectResponse(f"/?{query}", status_code=303)
        query = {"logged": form.event} | ({} if exported else {"stale": "1"})
        return RedirectResponse(f"/p/{place_id}/notes?{urlencode(query)}", status_code=303)

    def refresh_after_log(prospect: Prospect) -> tuple[bool, Prospect | None]:
        """After a successful `log`: export, then re-read what zone-prospector computed.
        Returns (exported, refreshed row or None if the prospect left the CSV)."""
        if not prospector.export(config, prospect.zone).ok:
            return False, None
        try:
            zone_rows = load_zone(zones_by_slug[prospect.zone])
        except SourceError:
            return False, None
        return True, next((p for p in zone_rows if p.place_id == prospect.place_id), None)

    @app.post("/p/{place_id}/outcome", response_class=HTMLResponse)
    async def outcome_post(request: Request, place_id: str):
        fields = await _read_form(request, MAX_FORM_BYTES)
        # The work below blocks (files, a 30 s subprocess): run it off the event loop.
        return await run_in_threadpool(submit_outcome, request, place_id, fields)

    # --- [fork] Email: template drafts and "Mark sent" (SPEC §5.4) ----------------------

    # One "Mark sent" at a time: the next-step check and the log must not interleave, or a
    # double click could log the same email step twice.
    email_log_lock = threading.Lock()

    def email_draft(prospect: Prospect, key: str) -> tuple[drafts.Template | None, str]:
        """(the filled draft, or None and the reason it can't be shown)."""
        path = drafts.template_path(config.email_templates, key, prospect)
        if path is None:
            return None, f"No template configured for {key}."
        text = _read_doc(path)
        if text is None:
            return None, f"Template file not found: {path}"
        try:
            template = drafts.parse_template(text)
        except drafts.TemplateError as exc:
            return None, f"{path}: {exc}"
        return drafts.fill_template(template, merge_values(prospect, config.my_name)), ""

    def template_options(prospect: Prospect) -> list[tuple[str, str]]:
        own = drafts.situation(prospect)
        return [
            (key, f"email_1 ({own})" if key == "email_1" else key) for key in drafts.TEMPLATE_KEYS
        ]

    def render_email(
        request: Request,
        prospect: Prospect,
        key: str,
        status_code: int = 200,
        *,
        banner: str = "",
        warning: str = "",
        error: str = "",
        subject: str | None = None,
    ) -> HTMLResponse:
        summary = ""
        if prospect.audit is not None and prospect.audit_state in QUOTABLE_STATES:
            summary = prospect.audit.summary_text
        context: dict = {
            "summary": summary,
            "note": audit_note(prospect),
            "banner": banner,
            "warning": warning,
            "error": error,
            "templates_on": bool(config.email_templates),
        }
        if config.email_templates:
            draft, problem = email_draft(prospect, key)
            if draft is not None and subject is not None:
                draft = replace(draft, subject=subject)  # keep what I typed after an error
            own = drafts.situation(prospect)
            next_step = prospect.next_action
            context |= {
                "template_key": key,
                "template_options": template_options(prospect),
                "situation_label": drafts.SITUATION_LABELS[own],
                "draft": draft,
                "draft_problem": problem,
                "markers": (
                    drafts.blocking_markers(draft.subject, draft.body, draft.signature)
                    if draft
                    else []
                ),
                "marker_pattern": drafts.BLOCKING_MARKER.pattern,
                "address": drafts.mailto_address(prospect.email_best) or "",
                "mark_event": next_step if next_step in drafts.EMAIL_STEPS else "",
            }
        return prospect_page(request, "email.html.j2", prospect, status_code=status_code, **context)

    @app.get("/p/{place_id}/email", response_class=HTMLResponse)
    def email(
        request: Request,
        place_id: str,
        t: str = "",
        sent: str = "",
        stale: str = "",
        noted: str = "",
    ):
        prospect = find(place_id)
        if t and t not in drafts.TEMPLATE_KEYS:
            raise HTTPException(404, "No such email template.")
        banner, warning = "", ""
        if EVENT_NAME.fullmatch(sent):
            if stale:
                warning = (
                    f"Logged {sent} as sent, but the CSV was not refreshed. "
                    "Run `prospector export`."
                )
            else:
                banner = f"Logged {sent} as sent. Next: {outcome.next_text(prospect, True)}."
        elif noted:
            banner = 'Added "emailed" to the notes file (not logged).'
        key = t or drafts.default_template(prospect)
        return render_email(request, prospect, key, banner=banner, warning=warning)

    def submit_email_sent(request: Request, place_id: str, fields: dict[str, list[str]]):
        def get(name: str) -> str:
            return fields.get(name, [""])[0]

        key = get("template")
        if key not in drafts.TEMPLATE_KEYS:
            raise HTTPException(400, "Unknown email template.")
        event = get("event")
        subject = outcome.one_line(get("subject"))

        with email_log_lock:
            prospect = find(place_id)  # fresh CSV read, inside the lock

            def again(status_code: int, error: str) -> HTMLResponse:
                return render_email(
                    request, prospect, key, status_code, error=error, subject=subject
                )

            if not subject:
                return again(400, "The subject is empty. Nothing was logged.")
            if len(subject) > outcome.MAX_TEXT:
                return again(
                    400,
                    f"The subject is longer than {outcome.MAX_TEXT} characters. "
                    "Nothing was logged.",
                )
            next_step = prospect.next_action
            expected = next_step if next_step in drafts.EMAIL_STEPS else ""
            if event != expected:
                return again(
                    409,
                    "Next step changed (already logged, or the CSV changed). "
                    "Reload the page. Nothing was logged.",
                )
            try:
                path = notes.find_or_create(config.notes_dir, prospect, date.today())
            except notes.NotesError as exc:
                return again(409, f"{exc} Nothing was logged.")
            except OSError as exc:
                return again(500, f"Could not open the notes file: {exc}. Nothing was logged.")

            if not event:  # the step due is a call: note the email, don't log it
                line = outcome.email_noted_line(subject, datetime.now())
                try:
                    notes.append_line(path, line)
                except OSError as exc:
                    return again(500, f"Could not write the notes line ({exc}): {line}")
                return RedirectResponse(f"/p/{place_id}/email?noted=1", status_code=303)

            result = prospector.log(config, place_id, event, outcome.email_note(key, subject))
            if not result.ok:
                return again(502, f"Not logged. {result.output}")
            exported, refreshed = refresh_after_log(prospect)

        line = outcome.email_sent_line(
            event, subject, datetime.now(), outcome.next_text(refreshed, exported)
        )
        try:
            notes.append_line(path, line)
        except OSError as exc:
            return render_email(
                request,
                prospect,
                key,
                500,
                error=f"Logged, but the notes line could not be written ({exc}). "
                f"Add it by hand: {line}",
            )
        if exported and refreshed is None:
            query = urlencode({"logged": event, "name": prospect.name})
            return RedirectResponse(f"/?{query}", status_code=303)
        query = {"sent": event} | ({} if exported else {"stale": "1"})
        return RedirectResponse(f"/p/{place_id}/email?{urlencode(query)}", status_code=303)

    @app.post("/p/{place_id}/email/sent", response_class=HTMLResponse)
    async def email_sent_post(request: Request, place_id: str):
        fields = await _read_form(request, MAX_EMAIL_FORM_BYTES)
        return await run_in_threadpool(submit_email_sent, request, place_id, fields)

    @app.post("/p/{place_id}/notes")
    def notes_save(place_id: str, body: NotesSave):
        prospect = find(place_id)
        try:
            path = notes.find(config.notes_dir, prospect.place_id)
            if path is None:
                return JSONResponse({"error": "Notes file not found. Reload the page."}, 409)
            digest = notes.save(path, body.content, body.base_hash)
        except notes.NotesConflict as exc:
            return JSONResponse(
                {"error": "File changed outside the desk.", "current_hash": exc.current_hash},
                409,
            )
        except notes.NotesError as exc:
            return JSONResponse({"error": str(exc)}, 409)
        except OSError as exc:
            return JSONResponse({"error": f"Could not save: {exc}"}, 500)
        return {"hash": digest, "saved_at": datetime.now().strftime("%H:%M:%S")}

    return app
