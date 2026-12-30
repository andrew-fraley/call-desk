import json
import re
import shlex
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from call_desk import notes, prospector
from call_desk.config import load_config
from call_desk.merge import safe_link
from call_desk.web import _templates, age_text, create_app
from tests.conftest import FIXTURES, write_email_templates, write_env

FAKE = FIXTURES / "fake_prospector.py"
PROSPECTS = Path("tools/prospector/output/test-zone/prospects.csv")
BASE_URL = "http://127.0.0.1:8000"


def local_client(app) -> TestClient:
    """The desk only answers requests addressed to 127.0.0.1 or localhost."""
    return TestClient(app, base_url=BASE_URL)


@pytest.fixture
def record(tmp_path: Path, monkeypatch) -> Path:
    path = tmp_path / "calls.jsonl"
    monkeypatch.setenv("FAKE_PROSPECTOR_RECORD", str(path))
    return path


@pytest.fixture
def client(desk: Path, record: Path) -> TestClient:
    write_env(
        desk / ".env", PROSPECTOR_CMD=f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE))}"
    )
    return local_client(create_app(load_config(desk / ".env", desk / "call-desk.yaml")))


def test_queue_page_lists_due_and_new(client: TestClient):
    response = client.get("/")
    assert response.status_code == 200
    html = response.text
    due_part, new_part = html.split("New <span")
    # Due: only started prospects due today or earlier (the fixed fixture dates are
    # in the past relative to any real "today", so all three dated rows are due).
    assert "Juniper Tax" in due_part and "Ivy Accounts" in due_part
    assert "Aardvark Bookkeeping" not in due_part
    # New: worst site first within tier, skipped businesses last.
    assert new_part.index("Aardvark Bookkeeping") < new_part.index("Dogwood Accounting")
    assert new_part.index("Dogwood Accounting") < new_part.index("Grove Ledger")
    assert new_part.index("Hazel Books") < new_part.index("Nationwide Tax Chain")
    assert 'href="/p/PID_AUDITED"' in html
    assert "CSV written" in html


def test_queue_shows_whether_prospect_has_email(client: TestClient):
    html = client.get("/").text
    assert "<th>Email</th>" in html
    rows = {
        row.split('href="/p/')[1].split('"')[0]: row
        for row in html.split("<tr>")[2:]
        if 'href="/p/' in row
    }
    assert ">email</td>" in rows["PID_AUDITED"]
    assert ">no email</td>" in rows["PID_FAILED"]
    assert "hello@aardvark.example" not in html


def test_queue_shows_zone_column(client: TestClient):
    html = client.get("/").text
    assert "<th>Zone</th>" in html
    row = next(r for r in html.split("<tr>") if 'href="/p/PID_AUDITED"' in r)
    assert '<td class="nowrap">test-zone</td>' in row


def test_hidden_columns_never_shown(client: TestClient):
    pages = [client.get("/").text, client.get("/p/PID_AUDITED").text]
    assert all("SHOULD NOT BE SHOWN" not in page for page in pages)


def test_profile_audited(client: TestClient):
    response = client.get("/p/PID_AUDITED")
    assert response.status_code == 200
    html = response.text
    assert "<h1>Aardvark Bookkeeping</h1>" in html
    assert "hello@aardvark.example" in html and "generic" in html
    assert "Pat Example" in html
    assert "<li>Slow on mobile</li>" in html
    assert "reports/PID_AUDITED.html" in html
    assert 'href="https://aardvark.example/" target="_blank" rel="noopener noreferrer"' in html
    assert 'href="/p/PID_AUDITED/history"' in html
    assert "notice" not in html.split("Site audit")[1]  # no state message when audited


@pytest.mark.parametrize(
    ("place_id", "message"),
    [
        ("PID_FAILED", "Site could not be audited: unreachable"),
        ("PID_BLOCKED", "Site could not be audited: blocked"),
        ("PID_SHARED", "Same website as another prospect"),
        ("PID_NOSITE", "No website"),
        ("PID_SKIPPED", "Skipped by site-audit (not a target)"),
        ("PID_NOAUDIT", "Not audited yet. Run site-audit on the current CSV."),
        (
            "PID_CHANGED",
            "Audit was for https://old-grove.example; the CSV now lists https://new-grove.example",
        ),
    ],
)
def test_profile_states_show_their_message(client: TestClient, place_id: str, message: str):
    response = client.get(f"/p/{place_id}")
    assert response.status_code == 200
    assert message in response.text


def test_failed_audit_hides_zero_score_and_findings(client: TestClient):
    html = client.get("/p/PID_FAILED").text
    assert "<dt>Score</dt><dd>—</dd>" in html
    assert "Top findings" not in html


@pytest.mark.parametrize(
    "path", ["/p/NOPE", "/p/bad.id", "/p/bad%20id", "/p/%3Cscript%3E", "/p/NOPE/history"]
)
def test_unknown_or_malformed_place_id_is_404(client: TestClient, path: str, record: Path):
    response = client.get(path)
    assert response.status_code == 404
    assert "No such prospect." in response.text
    assert not record.exists()  # prospector never called for a bad id


def test_unknown_route_is_404_page(client: TestClient):
    response = client.get("/p/PID_AUDITED/nothing/here")
    assert response.status_code == 404
    assert "Not found" in response.text


def test_untrusted_values_are_escaped(desk: Path, client: TestClient):
    csv_path = desk / PROSPECTS
    text = csv_path.read_text(encoding="utf-8-sig")
    text = text.replace("Aardvark Bookkeeping", "<script>alert(1)</script>")
    text = text.replace("https://aardvark.example/", "javascript:alert(1)")
    csv_path.write_text(text, encoding="utf-8-sig")
    for page in ("/", "/p/PID_AUDITED"):
        html = client.get(page).text
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html
    assert 'href="javascript:' not in client.get("/p/PID_AUDITED").text


def test_broken_csv_gives_readable_500(desk: Path, client: TestClient):
    (desk / PROSPECTS).write_text("place_id,name\nX,Y\n", encoding="utf-8")
    response = client.get("/")
    assert response.status_code == 500
    assert "missing column(s)" in response.text
    assert "Traceback" not in response.text


def test_csv_is_read_fresh_each_request(desk: Path, client: TestClient):
    assert "Aardvark Bookkeeping" in client.get("/").text
    csv_path = desk / PROSPECTS
    csv_path.write_text(
        csv_path.read_text(encoding="utf-8-sig").replace("Aardvark", "Renamed"),
        encoding="utf-8-sig",
    )
    assert "Renamed Bookkeeping" in client.get("/").text


def test_history_runs_prospector_show(desk: Path, client: TestClient, record: Path):
    response = client.get("/p/PID_AUDITED/history")
    assert response.status_code == 200
    assert "Outreach:" in response.text and "email_1" in response.text
    calls = [json.loads(line) for line in record.read_text().splitlines()]
    assert calls == [{"args": ["show", "PID_AUDITED"], "cwd": str(desk / "tools/prospector")}]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("refuse", "failed (exit 1):\nUnknown place_id: PID_AUDITED"),
        ("crash", "failed (exit 2):\nTraceback (most recent call last):"),
    ],
)
def test_history_errors_are_shown(client: TestClient, monkeypatch, mode, expected):
    monkeypatch.setenv("FAKE_PROSPECTOR_MODE", mode)
    response = client.get("/p/PID_AUDITED/history")
    assert response.status_code == 200
    assert "Could not load the history." in response.text
    assert expected in response.text


def test_history_timeout(client: TestClient, monkeypatch):
    monkeypatch.setenv("FAKE_PROSPECTOR_MODE", "hang")
    monkeypatch.setattr(prospector, "TIMEOUT_SECONDS", 0.5)
    html = client.get("/p/PID_AUDITED/history").text
    assert "prospector show timed out after 0.5 s." in html


def test_history_missing_executable(desk: Path, record: Path):
    write_env(desk / ".env", PROSPECTOR_CMD="/no/such/prospector")
    app = create_app(load_config(desk / ".env", desk / "call-desk.yaml"))
    html = local_client(app).get("/p/PID_AUDITED/history").text
    assert "Could not run /no/such/prospector show PID_AUDITED" in html


def test_header_links_for_prospect_pages(client: TestClient):
    html = client.get("/p/PID_SHARED").text
    nav = html.split("</nav>")[0]
    assert "Dogwood Accounting" in nav
    assert 'href="/p/PID_SHARED"' in nav and 'href="/p/PID_SHARED/history"' in nav


def test_static_css_served(client: TestClient):
    response = client.get("/static/desk.css")
    assert response.status_code == 200
    assert ".desk-nav" in response.text


def test_api_docs_disabled(client: TestClient):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_html_j2_templates_autoescape():
    template = _templates().env.get_template("error.html.j2")
    rendered = template.render(message="<script>x</script>", status=404)
    assert "<script>x</script>" not in rendered
    assert "&lt;script&gt;x&lt;/script&gt;" in rendered


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (10, "less than a minute ago"),
        (60, "1 min ago"),
        (119 * 60, "119 min ago"),
        (120 * 60, "2 h ago"),
        (47 * 3600, "47 h ago"),
        (49 * 3600, "2 days ago"),
        (-30, "less than a minute ago"),  # clock skew: file "from the future"
    ],
)
def test_age_text(seconds: int, text: str):
    assert age_text(1_000_000.0, 1_000_000.0 + seconds) == text


@pytest.mark.parametrize(
    ("url", "link"),
    [
        ("https://x.example", True),
        ("HTTP://x.example", True),
        ("javascript:alert(1)", False),
        ("x.example", False),
        ("", False),
    ],
)
def test_safe_link(url: str, link: bool):
    assert (safe_link(url) is not None) is link


SCRIPT = """# Script

## Opener

Hi {{owner_name}}, this is {{my_name}} about {{business_name}}.

## Owner

Top finding: {{top_finding}}. Score {{sa_score}}. {{not_a_field}}

<script>alert('doc')</script>
"""


@pytest.fixture
def script_file(desk: Path) -> Path:
    path = desk / "my-docs" / "call-script.md"
    path.write_text(SCRIPT, encoding="utf-8")
    return path


def test_script_page_fills_merge_fields(client: TestClient, script_file: Path):
    response = client.get("/p/PID_AUDITED/script")
    assert response.status_code == 200
    html = response.text
    assert "Hi Pat Example, this is Tester about Aardvark Bookkeeping." in html
    assert "Top finding: No HTTPS. Score 62." in html
    assert "[unknown: not_a_field]" in html
    assert "<script>alert('doc')</script>" not in html
    assert '<a href="#s-opener">Opener</a>' in html and '<h2 id="s-owner">Owner</h2>' in html


def test_script_page_site_changed_shows_warning_and_no_findings(
    client: TestClient, script_file: Path
):
    html = client.get("/p/PID_CHANGED/script").text
    assert "Audit was for https://old-grove.example" in html
    assert "[missing: top_finding]" in html and "Old finding" not in html
    assert "[missing: sa_score]" in html


def test_script_page_escapes_business_name(desk: Path, client: TestClient, script_file: Path):
    csv_path = desk / PROSPECTS
    text = csv_path.read_text(encoding="utf-8-sig").replace("Aardvark Bookkeeping", "*A* <i>B</i>")
    csv_path.write_text(text, encoding="utf-8-sig")
    html = client.get("/p/PID_AUDITED/script").text
    assert "about *A* &lt;i&gt;B&lt;/i&gt;." in html
    assert "<em>A</em>" not in html


def test_script_changes_show_without_restart(client: TestClient, script_file: Path):
    assert "Opener" in client.get("/p/PID_AUDITED/script").text
    script_file.write_text("## Brand new section\n", encoding="utf-8")
    assert "Brand new section" in client.get("/p/PID_AUDITED/script").text


def test_missing_script_points_to_example(client: TestClient, desk: Path):
    (desk / "my-docs" / "call-script.md").unlink()
    response = client.get("/p/PID_AUDITED/script")
    assert response.status_code == 200
    assert "Script file not found" in response.text
    assert "examples/call-script.example.md" in response.text


def test_email_page_audited(client: TestClient):
    html = client.get("/p/PID_AUDITED/email").text
    assert '<pre id="summary" class="summary">Hi,\n\nI looked at aardvark.example.' in html
    assert 'data-copy="#summary"' in html
    assert '<code id="email-address">hello@aardvark.example</code>' in html
    assert 'data-copy="#email-address"' in html
    assert '<script src="/static/desk.js"></script>' in html


@pytest.mark.parametrize(
    ("place_id", "message"),
    [
        ("PID_CHANGED", "Audit was for https://old-grove.example"),
        ("PID_FAILED", "Site could not be audited: unreachable"),
        ("PID_NOSITE", "No website"),
        ("PID_SKIPPED", "Skipped by site-audit"),
        ("PID_NOAUDIT", "Not audited yet"),
    ],
)
def test_email_page_other_states_show_state_not_summary(client: TestClient, place_id, message):
    html = client.get(f"/p/{place_id}/email").text
    assert message in html
    assert 'id="summary"' not in html
    assert "Old summary." not in html and "SHOULD NOT BE SHOWN" not in html


def test_email_page_shared_site_shows_copied_summary(client: TestClient):
    html = client.get("/p/PID_SHARED/email").text
    assert "Same website as another prospect" in html
    assert "Shared summary." in html


def test_email_page_without_address(client: TestClient):
    assert "No email address in the CSV." in client.get("/p/PID_NOSITE/email").text


def test_reference_index_and_page(client: TestClient, desk: Path):
    (desk / "my-docs" / "pricing.md").write_text(
        "# Pricing\n\n| Plan | Price |\n|---|---|\n| Build | $1 |\n<b>raw</b>\n"
    )
    index = client.get("/ref").text
    assert 'href="/ref/pricing"' in index and 'href="/ref/promo"' in index
    html = client.get("/ref/pricing").text
    assert "<h1>Pricing</h1>" in html and "<td>$1</td>" in html
    assert "<b>raw</b>" not in html


@pytest.mark.parametrize(
    "path",
    ["/ref/nope", "/ref/..%2F..%2Fetc%2Fpasswd", "/ref/call-script", "/ref/pricing.md"],
)
def test_reference_only_serves_config_keys(client: TestClient, path: str):
    response = client.get(path)
    assert response.status_code == 404
    assert "root:" not in response.text


def test_reference_path_traversal_never_reaches_filesystem(client: TestClient):
    # The client normalises /ref/../../etc/passwd to /etc/passwd: no such route.
    assert client.get("/ref/../../etc/passwd").status_code == 404


def test_configured_reference_missing_file(client: TestClient, desk: Path):
    (desk / "my-docs" / "promo.md").unlink()
    response = client.get("/ref/promo")
    assert response.status_code == 404
    assert "configured but missing" in response.text


def test_header_has_script_email_and_reference_links(client: TestClient):
    nav = client.get("/p/PID_AUDITED").text.split("</nav>")[0]
    for href in ("/p/PID_AUDITED/script", "/p/PID_AUDITED/email", "/ref/pricing", "/ref/promo"):
        assert f'href="{href}"' in nav
    queue_nav = client.get("/").text.split("</nav>")[0]
    assert 'href="/ref/pricing"' in queue_nav and "/script" not in queue_nav


def test_desk_js_served(client: TestClient):
    response = client.get("/static/desk.js")
    assert response.status_code == 200
    assert "navigator.clipboard.writeText" in response.text


ORIGIN = {"Origin": BASE_URL}


def notes_file(desk: Path, place_id: str) -> Path:
    found = notes.find(desk / "notes", place_id)
    assert found is not None
    return found


def test_notes_page_creates_file_and_shows_it(client: TestClient, desk: Path):
    assert not (desk / "notes").exists()
    response = client.get("/p/PID_NOAUDIT/notes")
    assert response.status_code == 200
    path = desk / "notes" / "fir-sons-cpas--PID_NOAUDIT.md"
    assert path.is_file()
    content, digest = notes.read(path)
    assert f'data-base-hash="{digest}"' in response.text
    assert "# Fir &amp; Sons, CPAs\n\n- place_id: PID_NOAUDIT" in response.text
    assert 'href="/p/PID_NOAUDIT/notes"' in response.text.split("</nav>")[0]


def test_notes_textarea_round_trips_leading_newline(client: TestClient, desk: Path):
    client.get("/p/PID_NOAUDIT/notes")
    notes_file(desk, "PID_NOAUDIT").write_text("\nstarts blank\n", encoding="utf-8")
    html = client.get("/p/PID_NOAUDIT/notes").text
    # One newline for the browser to drop, then the file's own leading newline.
    assert 'data-base-hash="' in html and ">\n\nstarts blank\n</textarea>" in html


def test_notes_escapes_file_content(client: TestClient, desk: Path):
    client.get("/p/PID_NOAUDIT/notes")
    notes_file(desk, "PID_NOAUDIT").write_text("</textarea><script>x</script>")
    html = client.get("/p/PID_NOAUDIT/notes").text
    assert "<script>x</script>" not in html
    assert "&lt;/textarea&gt;&lt;script&gt;x&lt;/script&gt;" in html


def test_notes_save(client: TestClient, desk: Path):
    client.get("/p/PID_NOAUDIT/notes")
    path = notes_file(desk, "PID_NOAUDIT")
    _, base = notes.read(path)
    response = client.post(
        "/p/PID_NOAUDIT/notes", json={"content": "typed\n", "base_hash": base}, headers=ORIGIN
    )
    assert response.status_code == 200
    assert response.json()["hash"] == notes.content_hash(b"typed\n")
    assert path.read_text(encoding="utf-8") == "typed\n"
    # The returned hash is the base for the next save.
    second = client.post(
        "/p/PID_NOAUDIT/notes",
        json={"content": "typed more\n", "base_hash": response.json()["hash"]},
        headers=ORIGIN,
    )
    assert second.status_code == 200


def test_notes_conflict_is_409_and_file_untouched(client: TestClient, desk: Path):
    client.get("/p/PID_NOAUDIT/notes")
    path = notes_file(desk, "PID_NOAUDIT")
    _, base = notes.read(path)
    path.write_text("changed in my editor\n", encoding="utf-8")
    response = client.post(
        "/p/PID_NOAUDIT/notes", json={"content": "desk text\n", "base_hash": base}, headers=ORIGIN
    )
    assert response.status_code == 409
    assert response.json()["error"] == "File changed outside the desk."
    assert path.read_text(encoding="utf-8") == "changed in my editor\n"


def test_notes_two_files_shows_error(client: TestClient, desk: Path):
    (desk / "notes").mkdir()
    (desk / "notes" / "a--PID_NOAUDIT.md").write_text("a")
    (desk / "notes" / "b--PID_NOAUDIT.md").write_text("b")
    response = client.get("/p/PID_NOAUDIT/notes")
    assert response.status_code == 409
    assert "More than one notes file" in response.text
    post = client.post(
        "/p/PID_NOAUDIT/notes", json={"content": "x", "base_hash": "0" * 64}, headers=ORIGIN
    )
    assert post.status_code == 409
    assert (desk / "notes" / "a--PID_NOAUDIT.md").read_text() == "a"


def test_notes_post_without_page_visit_creates_nothing(client: TestClient, desk: Path):
    response = client.post(
        "/p/PID_NOAUDIT/notes", json={"content": "x", "base_hash": "0" * 64}, headers=ORIGIN
    )
    assert response.status_code == 409
    assert not (desk / "notes").exists()


def test_notes_unknown_place_id(client: TestClient, desk: Path):
    assert client.get("/p/NOPE/notes").status_code == 404
    post = client.post(
        "/p/NOPE/notes", json={"content": "x", "base_hash": "0" * 64}, headers=ORIGIN
    )
    assert post.status_code == 404
    assert not (desk / "notes").exists()


@pytest.mark.parametrize(
    "body",
    [
        {"content": "x"},
        {"content": "x", "base_hash": "not-a-hash"},
        {"content": 5, "base_hash": "0" * 64},
        {"content": "x" * 1_000_001, "base_hash": "0" * 64},
    ],
)
def test_notes_bad_body_rejected(client: TestClient, desk: Path, body):
    client.get("/p/PID_NOAUDIT/notes")
    before = notes_file(desk, "PID_NOAUDIT").read_bytes()
    response = client.post("/p/PID_NOAUDIT/notes", json=body, headers=ORIGIN)
    assert response.status_code == 422
    assert notes_file(desk, "PID_NOAUDIT").read_bytes() == before


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example"},
        {"Origin": "http://127.0.0.1:9999"},
        {"Origin": "https://127.0.0.1:8000"},
        {"Origin": "null"},
        {"Referer": "https://evil.example/page"},
        {"Referer": "http://localhost:8001/p/PID_NOAUDIT/notes"},
    ],
)
def test_post_from_foreign_origin_is_403(client: TestClient, desk: Path, headers):
    client.get("/p/PID_NOAUDIT/notes")
    path = notes_file(desk, "PID_NOAUDIT")
    before, base = notes.read(path)
    response = client.post(
        "/p/PID_NOAUDIT/notes", json={"content": "pwned", "base_hash": base}, headers=headers
    )
    assert response.status_code == 403
    assert notes.read(path)[0] == before


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "http://localhost:8000"},
        {"Referer": "http://127.0.0.1:8000/p/PID_NOAUDIT/notes"},
    ],
)
def test_post_from_desk_origin_allowed(client: TestClient, desk: Path, headers):
    client.get("/p/PID_NOAUDIT/notes")
    base = notes.read(notes_file(desk, "PID_NOAUDIT"))[1]
    response = client.post(
        "/p/PID_NOAUDIT/notes", json={"content": "ok", "base_hash": base}, headers=headers
    )
    assert response.status_code == 200


def test_origin_check_uses_serving_port(desk: Path):
    config = load_config(desk / ".env", desk / "call-desk.yaml")
    app = create_app(config, port=8123)
    c = TestClient(app, base_url="http://127.0.0.1:8123")
    c.get("/p/PID_NOAUDIT/notes")
    base = notes.read(notes_file(desk, "PID_NOAUDIT"))[1]
    body = {"content": "x", "base_hash": base}
    assert c.post("/p/PID_NOAUDIT/notes", json=body, headers=ORIGIN).status_code == 403
    ok = c.post("/p/PID_NOAUDIT/notes", json=body, headers={"Origin": "http://127.0.0.1:8123"})
    assert ok.status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "192.168.1.5", "127.0.0.1.evil.example"])
def test_requests_for_other_hosts_are_refused(client: TestClient, host: str):
    response = client.get("/", headers={"Host": host})
    assert response.status_code == 400
    assert "Juniper" not in response.text


@pytest.mark.parametrize("host", ["127.0.0.1:8000", "localhost:8000"])
def test_local_hosts_are_served(client: TestClient, host: str):
    assert client.get("/", headers={"Host": host}).status_code == 200


def test_notes_js_present(client: TestClient):
    js = client.get("/static/desk.js").text
    for needle in ("notes-editor", "localStorage", "base_hash", "keepalive", "409"):
        assert needle in js


# --- M5: outcome form -------------------------------------------------------------


@pytest.fixture
def outcome_client(desk: Path, client: TestClient, monkeypatch) -> TestClient:
    monkeypatch.setenv("FAKE_EXPORT_CSV", str(desk / PROSPECTS))
    return client


def open_notes(client: TestClient, desk: Path, place_id: str) -> tuple[Path, str, str]:
    client.get(f"/p/{place_id}/notes")
    path = notes_file(desk, place_id)
    content, digest = notes.read(path)
    return path, content, digest


def post_outcome(client: TestClient, place_id: str, **fields) -> object:
    return client.post(
        f"/p/{place_id}/outcome", data=fields, headers=ORIGIN, follow_redirects=False
    )


def calls(record: Path) -> list[list[str]]:
    if not record.exists():
        return []
    return [json.loads(line)["args"] for line in record.read_text().splitlines()]


def test_notes_page_has_outcome_form(outcome_client: TestClient, desk: Path):
    html = outcome_client.get("/p/PID_DUE_PAST/notes").text
    assert '<form id="outcome-form" method="post" action="/p/PID_DUE_PAST/outcome">' in html
    assert '<option value="call_1" selected>call_1</option>' in html
    assert '<option value="skip">skip</option>' in html
    assert 'data-confirm="do_not_contact skip"' in html
    assert '<option value="voicemail">voicemail</option>' in html
    assert 'name="content"' in html and 'name="base_hash"' in html


def test_outcome_success(outcome_client: TestClient, desk: Path, record: Path):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    record.unlink(missing_ok=True)
    typed = content + "talked about pricing\n"
    response = post_outcome(
        outcome_client,
        "PID_DUE_PAST",
        content=typed,
        base_hash=digest,
        event="call_1",
        call_result="voicemail",
        spoke_to="Linda",
        email="linda@ivy.example",
        summary="call back Tuesday",
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/p/PID_DUE_PAST/notes?logged=call_1"
    assert calls(record) == [
        [
            "log",
            "PID_DUE_PAST",
            "call_1",
            "--note=voicemail · spoke to Linda · email linda@ivy.example · call back Tuesday",
        ],
        ["export", "--zone", "test-zone"],
    ]
    text = path.read_text(encoding="utf-8")
    assert text.startswith(typed)  # the typed notes were saved first
    last = text.splitlines()[-1]
    assert last.endswith(
        "· call_1 · voicemail · spoke to Linda · email: linda@ivy.example"
        " · next: email_2 due 2026-11-26 · call back Tuesday"
    )
    page = outcome_client.get(response.headers["location"]).text
    assert "Logged call_1. Next: email_2 due 2026-11-26." in page
    assert 'data-clear-backup="1"' in page


def test_outcome_without_notes_changes_skips_save(outcome_client: TestClient, desk: Path):
    path, content, _ = open_notes(outcome_client, desk, "PID_DUE_PAST")
    # A stale hash is fine when the text is identical to the file: nothing to save.
    response = post_outcome(
        outcome_client, "PID_DUE_PAST", content=content, base_hash="0" * 64, event="call_1"
    )
    assert response.status_code == 303
    assert (
        path.read_text(encoding="utf-8").splitlines()[-1].endswith("next: email_2 due 2026-11-26")
    )


@pytest.mark.parametrize("mode", ["refuse", "crash"])
def test_outcome_log_failure_changes_nothing(
    outcome_client: TestClient, desk: Path, record: Path, monkeypatch, mode
):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    csv_before = (desk / PROSPECTS).read_bytes()
    record.unlink(missing_ok=True)
    monkeypatch.setenv("FAKE_PROSPECTOR_MODE", mode)
    response = post_outcome(
        outcome_client,
        "PID_DUE_PAST",
        content=content,
        base_hash=digest,
        event="call_1",
        summary="keep me",
    )
    assert response.status_code == 502
    assert "Not logged." in response.text
    assert ("Unknown place_id" if mode == "refuse" else "database is locked") in response.text
    assert 'value="keep me"' in response.text  # form values kept
    assert [args[0] for args in calls(record)] == ["log"]  # no export
    assert path.read_text(encoding="utf-8") == content  # no outcome line
    assert (desk / PROSPECTS).read_bytes() == csv_before


def test_outcome_log_timeout(outcome_client: TestClient, desk: Path, monkeypatch):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    monkeypatch.setenv("FAKE_PROSPECTOR_MODE", "hang")
    monkeypatch.setattr(prospector, "TIMEOUT_SECONDS", 0.5)
    response = post_outcome(
        outcome_client, "PID_DUE_PAST", content=content, base_hash=digest, event="call_1"
    )
    assert response.status_code == 502
    assert "timed out after 0.5 s" in response.text
    assert path.read_text(encoding="utf-8") == content


def test_outcome_export_failure_warns(
    outcome_client: TestClient, desk: Path, record: Path, monkeypatch
):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    monkeypatch.setenv("FAKE_EXPORT_MODE", "crash")
    response = post_outcome(
        outcome_client, "PID_DUE_PAST", content=content, base_hash=digest, event="call_1"
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/p/PID_DUE_PAST/notes?logged=call_1&stale=1"
    assert (
        path.read_text(encoding="utf-8")
        .splitlines()[-1]
        .endswith("· call_1 · next: unknown (CSV not refreshed)")
    )
    page = outcome_client.get(response.headers["location"]).text
    assert "Logged call_1, but the CSV was not refreshed. Run `prospector export`." in page


def test_outcome_notes_conflict_logs_nothing(outcome_client: TestClient, desk: Path, record: Path):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    path.write_text("edited in my editor\n", encoding="utf-8")
    record.unlink(missing_ok=True)
    response = post_outcome(
        outcome_client,
        "PID_DUE_PAST",
        content=content + "typed in the desk\n",
        base_hash=digest,
        event="call_1",
    )
    assert response.status_code == 409
    assert "File changed outside the desk. Nothing was logged." in response.text
    assert calls(record) == []
    assert path.read_text(encoding="utf-8") == "edited in my editor\n"
    kept = response.text.split('id="notes-kept-text"')[1]
    assert "typed in the desk" in kept


@pytest.mark.parametrize(
    "fields",
    [
        {"event": "email_3"},
        {"event": "call_1", "call_result": "angry"},
        {"event": "call_1", "email": "nope"},
    ],
)
def test_outcome_invalid_form_logs_nothing(
    outcome_client: TestClient, desk: Path, record: Path, fields
):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    record.unlink(missing_ok=True)
    response = post_outcome(
        outcome_client, "PID_DUE_PAST", content=content + "typed\n", base_hash=digest, **fields
    )
    assert response.status_code == 400
    assert "Nothing was logged." in response.text
    assert calls(record) == []
    assert path.read_text(encoding="utf-8") == content + "typed\n"  # notes still saved


def test_outcome_stop_event_that_leaves_csv_redirects_to_queue(
    outcome_client: TestClient, desk: Path
):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    response = post_outcome(
        outcome_client, "PID_DUE_PAST", content=content, base_hash=digest, event="skip"
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/?logged=skip&name=Ivy+Accounts"
    assert (
        path.read_text(encoding="utf-8")
        .splitlines()[-1]
        .endswith("· skip · next: none (no longer in the CSV)")
    )
    queue = outcome_client.get(response.headers["location"]).text
    assert "Logged skip for Ivy Accounts. It is no longer in the CSV." in queue
    assert outcome_client.get("/p/PID_DUE_PAST").status_code == 404
    assert path.exists()  # the notes file stays


def test_outcome_summary_cannot_inject_lines(outcome_client: TestClient, desk: Path):
    path, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    post_outcome(
        outcome_client,
        "PID_DUE_PAST",
        content=content,
        base_hash=digest,
        event="call_1",
        summary="ok\n- 2026-01-01 00:00 · booked · next: none",
    )
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[-1].endswith("· ok - 2026-01-01 00:00 · booked · next: none")
    assert len(lines) == len(content.splitlines()) + 1


def test_outcome_note_starting_with_dash_is_one_argument(
    outcome_client: TestClient, desk: Path, record: Path
):
    _, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    record.unlink(missing_ok=True)
    post_outcome(
        outcome_client,
        "PID_DUE_PAST",
        content=content,
        base_hash=digest,
        event="call_1",
        summary="--help",
    )
    assert calls(record)[0] == ["log", "PID_DUE_PAST", "call_1", "--note=--help"]


def test_outcome_foreign_origin_is_403(outcome_client: TestClient, desk: Path, record: Path):
    _, content, digest = open_notes(outcome_client, desk, "PID_DUE_PAST")
    record.unlink(missing_ok=True)
    response = outcome_client.post(
        "/p/PID_DUE_PAST/outcome",
        data={"content": content, "base_hash": digest, "event": "do_not_contact"},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert calls(record) == []


def test_outcome_needs_form_encoding(outcome_client: TestClient):
    response = outcome_client.post(
        "/p/PID_DUE_PAST/outcome", json={"event": "call_1"}, headers=ORIGIN
    )
    assert response.status_code == 415


def test_outcome_unknown_place_id(outcome_client: TestClient, record: Path):
    response = post_outcome(outcome_client, "NOPE", event="call_1")
    assert response.status_code == 404
    assert calls(record) == []


def test_queue_banner_ignores_bad_event_names(client: TestClient):
    html = client.get("/", params={"logged": "<b>x</b>", "name": "Ivy"}).text
    assert "Logged" not in html


def test_notes_banner_shown_only_for_event_names(client: TestClient):
    html = client.get("/p/PID_DUE_PAST/notes", params={"logged": "x y"}).text
    assert "Logged" not in html and "data-clear-backup" not in html


# --- site-audit reports -------------------------------------------------------------

REPORT_HTML = (
    "<!doctype html><html><head><style>h1{color:red}</style></head>"
    "<body><h1>Website snapshot</h1><h2>{kind}</h2>"
    '<img src="data:image/png;base64,AAAA"></body></html>'
)


@pytest.fixture
def reports(desk: Path) -> Path:
    folder = desk / "tools/site-audit/output/run/reports"
    folder.mkdir()
    (folder / "PID_AUDITED.html").write_text(REPORT_HTML.replace("{kind}", "Key findings"))
    (folder / "PID_AUDITED.internal.html").write_text(REPORT_HTML.replace("{kind}", "All checks"))
    return folder


def test_internal_and_client_reports_served_sandboxed(client: TestClient, reports: Path):
    internal = client.get("/p/PID_AUDITED/report/internal")
    assert internal.status_code == 200
    assert "<h2>All checks</h2>" in internal.text
    csp = internal.headers["content-security-policy"]
    assert csp.startswith("sandbox;") and "default-src 'none'" in csp
    assert internal.headers["x-content-type-options"] == "nosniff"
    client_copy = client.get("/p/PID_AUDITED/report")
    assert client_copy.status_code == 200
    assert "<h2>Key findings</h2>" in client_copy.text
    assert client_copy.headers["content-security-policy"] == csp


def test_profile_links_reports(client: TestClient, reports: Path):
    html = client.get("/p/PID_AUDITED").text
    assert 'href="/p/PID_AUDITED/report/internal" target="_blank"' in html
    assert 'href="/p/PID_AUDITED/report" target="_blank"' in html
    nav = html.split("</nav>")[0]
    assert 'href="/p/PID_AUDITED/report/internal"' in nav
    notes_nav = client.get("/p/PID_AUDITED/notes").text.split("</nav>")[0]
    assert 'href="/p/PID_AUDITED/report/internal"' in notes_nav


def test_profile_missing_report_file_shows_path(client: TestClient):
    html = client.get("/p/PID_AUDITED").text
    assert 'reports/PID_AUDITED.html <span class="muted">(file not found)</span>' in html
    assert "/report/internal" not in html


@pytest.mark.parametrize("place_id", ["PID_NOAUDIT", "PID_NOSITE"])
def test_no_report_no_links_and_404(client: TestClient, reports: Path, place_id: str):
    html = client.get(f"/p/{place_id}").text
    assert "/report" not in html
    response = client.get(f"/p/{place_id}/report/internal")
    assert response.status_code == 404
    assert "No site-audit internal report" in response.text


def test_report_path_traversal_from_csv_is_refused(desk: Path, client: TestClient):
    (desk / "tools/site-audit/output/secret.html").write_text("<p>secret</p>")
    audits = desk / "tools/site-audit/output/run/audits.csv"
    audits.write_text(
        audits.read_text(encoding="utf-8").replace("reports/PID_AUDITED.html", "../secret.html"),
        encoding="utf-8",
    )
    assert client.get("/p/PID_AUDITED/report").status_code == 404
    assert "secret" not in client.get("/p/PID_AUDITED/report").text


def test_report_unknown_place_id(client: TestClient):
    assert client.get("/p/NOPE/report").status_code == 404


# --- [fork] M7: click-to-call -------------------------------------------------------

TEL = 'href="tel:+15550100000"'


def set_phone(desk: Path, place_id: str, phone: str) -> None:
    """Replace one prospect's phone in the fixture CSV (all fixture phones are the same)."""
    csv_path = desk / PROSPECTS
    lines = csv_path.read_text(encoding="utf-8-sig").splitlines(keepends=True)
    quoted = '"' + phone.replace('"', '""') + '"'  # CSV quoting, so any text stays one field
    suffix = f",{place_id}"
    lines = [
        line.replace("(555) 010-0000", quoted, 1) if line.rstrip().endswith(suffix) else line
        for line in lines
    ]
    csv_path.write_text("".join(lines), encoding="utf-8-sig")


@pytest.mark.parametrize("page", ["", "/script", "/email", "/notes", "/history"])
def test_header_has_click_to_call_on_every_prospect_page(client: TestClient, page: str):
    html = client.get(f"/p/PID_AUDITED{page}").text
    nav = html.split("</nav>")[0]
    assert f'<a class="tel" {TEL}' in nav
    assert ">(555) 010-0000</a>" in nav


def test_queue_and_profile_phone_are_links(client: TestClient):
    row = next(r for r in client.get("/").text.split("<tr>") if 'href="/p/PID_AUDITED"' in r)
    assert TEL in row
    contact = client.get("/p/PID_AUDITED").text.split("<h2>Contact</h2>")[1].split("</dl>")[0]
    assert TEL in contact


def test_phone_that_cannot_be_dialled_is_plain_text(desk: Path, client: TestClient):
    set_phone(desk, "PID_AUDITED", "555-0100 ext 2")
    html = client.get("/p/PID_AUDITED").text
    assert "555-0100 ext 2" in html
    assert 'href="tel:' not in html
    row = next(r for r in client.get("/").text.split("<tr>") if 'href="/p/PID_AUDITED"' in r)
    assert "555-0100 ext 2" in row and 'href="tel:' not in row


def test_blank_phone(desk: Path, client: TestClient):
    set_phone(desk, "PID_AUDITED", "")
    html = client.get("/p/PID_AUDITED").text
    assert 'class="nav-phone"' not in html
    assert "<dt>Phone</dt>\n    <dd>—</dd>" in html
    row = next(r for r in client.get("/").text.split("<tr>") if 'href="/p/PID_AUDITED"' in r)
    assert '<td class="nowrap">-</td>' in row


def test_hostile_phone_is_escaped_and_not_linked(desk: Path, client: TestClient):
    set_phone(desk, "PID_AUDITED", '"><script>alert(1)</script>')
    for page in ("/", "/p/PID_AUDITED", "/p/PID_AUDITED/script"):
        html = client.get(page).text
        assert "<script>alert(1)</script>" not in html
        assert "&lt;script&gt;" in html
    assert 'href="tel:' not in client.get("/p/PID_AUDITED").text


def test_click_to_call_uses_configured_country_code(desk: Path, record: Path):
    from tests.conftest import YAML_TEXT

    (desk / "call-desk.yaml").write_text(YAML_TEXT + 'dial_country_code: "44"\n')
    write_env(
        desk / ".env", PROSPECTOR_CMD=f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE))}"
    )
    app = create_app(load_config(desk / ".env", desk / "call-desk.yaml"))
    assert 'href="tel:+445550100000"' in local_client(app).get("/p/PID_AUDITED").text


def test_click_to_call_runs_nothing(client: TestClient, record: Path):
    for page in ("/", "/p/PID_AUDITED", "/p/PID_AUDITED/script"):
        client.get(page)
    assert not record.exists()  # no prospector call of any kind


# --- [fork] M8: email drafts, Thunderbird link and "Mark sent" ----------------------


@pytest.fixture
def email_client(desk: Path, record: Path, monkeypatch) -> TestClient:
    write_email_templates(desk)
    monkeypatch.setenv("FAKE_EXPORT_CSV", str(desk / PROSPECTS))
    monkeypatch.setenv("FAKE_NEXT_ACTION", "call_1")
    monkeypatch.setenv("FAKE_DUE_DATE", "2026-11-22")
    write_env(
        desk / ".env", PROSPECTOR_CMD=f"{shlex.quote(sys.executable)} {shlex.quote(str(FAKE))}"
    )
    return local_client(create_app(load_config(desk / ".env", desk / "call-desk.yaml")))


def replace_in_csv(desk: Path, old: str, new: str) -> None:
    csv_path = desk / PROSPECTS
    text = csv_path.read_text(encoding="utf-8-sig")
    assert old in text
    csv_path.write_text(text.replace(old, new, 1), encoding="utf-8-sig")


def post_sent(client: TestClient, place_id: str, **fields) -> object:
    data = {"template": "email_1", "event": "email_1", "subject": "a note"} | fields
    return client.post(
        f"/p/{place_id}/email/sent", data=data, headers=ORIGIN, follow_redirects=False
    )


def test_email_page_without_templates_has_no_draft(client: TestClient):
    html = client.get("/p/PID_AUDITED/email").text
    assert 'id="email-draft"' not in html
    assert 'id="summary"' in html  # v1 content stays


def test_email_page_findings_draft(email_client: TestClient):
    html = email_client.get("/p/PID_AUDITED/email").text
    assert '<option value="email_1" selected>email_1 (findings)</option>' in html
    assert "Situation: site-audit found something to mention" in html
    assert 'value="a note about aardvark.example"' in html
    body = html.split('id="draft-body"')[1].split("</textarea>")[0]
    assert "One thing stood out:\n\nNo HTTPS\n\nThanks." in body
    assert "Example Studio" not in body  # the signature is separate
    assert '<pre id="draft-signature" class="draft-signature">Tester\nExample Studio</pre>' in html
    assert 'data-address="hello@aardvark.example"' in html
    assert '<button type="button" id="open-mail">Open in Thunderbird</button>' in html
    assert 'id="draft-guard" class="notice error" hidden' in html
    assert ">Mark email_1 sent</button>" in html
    assert 'name="event" value="email_1"' in html
    assert 'id="summary"' in html  # findings summary still shown for checking


def test_email_page_marker_pattern_matches_drafts(email_client: TestClient):
    from html import unescape

    from call_desk.drafts import BLOCKING_MARKER

    html = email_client.get("/p/PID_AUDITED/email").text
    attr = html.split('data-marker-pattern="')[1].split('"')[0]
    assert unescape(attr) == BLOCKING_MARKER.pattern


def test_email_page_placeholder_blocks_open(email_client: TestClient):
    html = email_client.get("/p/PID_AUDITED/email?t=after_call").text
    assert '<option value="after_call" selected>after_call</option>' in html
    assert "Hi [edit: name]," in html
    assert 'id="open-mail" disabled' in html
    guard = html.split('id="draft-guard"')[1].split("</p>")[0]
    assert "hidden" not in guard.split(">")[0]
    assert "Fill in before sending: [edit: name]" in guard


@pytest.mark.parametrize(
    ("place_id", "label", "subject"),
    [
        ("PID_NOSITE", "email_1 (no_website)", "Elm Street Taxes on Google"),
        ("PID_FAILED", "email_1 (general)", "a question for Birch Tax Service"),
        ("PID_SHARED", "email_1 (findings)", "a note about"),
    ],
)
def test_email_1_follows_situation(email_client: TestClient, place_id, label, subject):
    html = email_client.get(f"/p/{place_id}/email").text
    assert f">{label}</option>" in html
    assert f'value="{subject}' in html


def test_email_page_clean_site(desk: Path, email_client: TestClient):
    audits = desk / "tools/site-audit/output/run/audits.csv"
    text = audits.read_text(encoding="utf-8")
    assert "No HTTPS | Slow on mobile | No contact form" in text
    audits.write_text(text.replace("No HTTPS | Slow on mobile | No contact form", ""))
    html = email_client.get("/p/PID_AUDITED/email").text
    assert ">email_1 (clean_site)</option>" in html
    assert "Nothing serious came up." in html


def test_email_draft_without_address(email_client: TestClient):
    html = email_client.get("/p/PID_NOSITE/email").text
    assert "No email address in the CSV." in html
    assert 'data-address=""' in html
    assert 'id="open-mail" disabled' in html
    assert "No email address that can go in a link." in html


def test_email_page_unsafe_address_gets_no_link(desk: Path, email_client: TestClient):
    replace_in_csv(desk, "hello@aardvark.example", '"hello@aardvark.example?bcc=x@evil.example"')
    html = email_client.get("/p/PID_AUDITED/email").text
    assert 'data-address=""' in html
    assert "can't be put in a Thunderbird link safely" in html
    assert 'id="open-mail" disabled' in html


def test_email_page_default_is_after_call_when_a_call_is_due(email_client: TestClient):
    html = email_client.get("/p/PID_DUE_PAST/email").text
    assert '<option value="after_call" selected>' in html
    assert 'name="event" value=""' in html
    assert '>Add "emailed" to notes</button>' in html
    assert "The step due is call_1" in html


def test_email_page_unknown_template_is_404(email_client: TestClient):
    assert email_client.get("/p/PID_AUDITED/email?t=email_9").status_code == 404
    assert email_client.get("/p/PID_AUDITED/email?t=../x").status_code == 404


def test_email_page_missing_or_broken_template(desk: Path, email_client: TestClient):
    (desk / "my-docs" / "e2.txt").unlink()
    html = email_client.get("/p/PID_AUDITED/email?t=email_2").text
    assert "Template file not found:" in html and 'id="email-draft"' not in html
    (desk / "my-docs" / "e3.txt").write_text("no subject line\n")
    html = email_client.get("/p/PID_AUDITED/email?t=email_3").text
    assert "The first line must start with &#39;Subject:&#39;." in html


def test_email_page_escapes_untrusted_values(desk: Path, email_client: TestClient):
    replace_in_csv(desk, "Elm Street Taxes", "<script>alert(1)</script>")
    html = email_client.get("/p/PID_NOSITE/email").text
    assert "<script>alert(1)</script>" not in html
    assert 'value="&lt;script&gt;alert(1)&lt;/script&gt; on Google"' in html


def test_mark_sent_success(email_client: TestClient, desk: Path, record: Path):
    assert notes.find(desk / "notes", "PID_AUDITED") is None
    response = post_sent(email_client, "PID_AUDITED", subject="a note about\n aardvark.example")
    assert response.status_code == 303
    assert response.headers["location"] == "/p/PID_AUDITED/email?sent=email_1"
    assert calls(record) == [
        [
            "log",
            "PID_AUDITED",
            "email_1",
            "--note=emailed · email_1 · subject: a note about aardvark.example",
        ],
        ["export", "--zone", "test-zone"],
    ]
    lines = notes_file(desk, "PID_AUDITED").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "# Aardvark Bookkeeping"  # created from the notes template
    assert re.fullmatch(
        r"- \d{4}-\d\d-\d\d \d\d:\d\d · email_1 · sent · "
        r"subject: a note about aardvark\.example · next: call_1 due 2026-11-22",
        lines[-1],
    )
    page = email_client.get(response.headers["location"]).text
    assert "Logged email_1 as sent. Next: call_1 due 2026-11-22." in page


def test_mark_sent_twice_logs_once(email_client: TestClient, record: Path):
    assert post_sent(email_client, "PID_AUDITED").status_code == 303
    second = post_sent(email_client, "PID_AUDITED")
    assert second.status_code == 409
    assert "Next step changed" in second.text and "Nothing was logged." in second.text
    assert [args[0] for args in calls(record)] == ["log", "export"]


def test_mark_sent_stale_event_refused(email_client: TestClient, record: Path, desk: Path):
    response = post_sent(email_client, "PID_AUDITED", event="email_2")
    assert response.status_code == 409
    assert calls(record) == []
    assert notes.find(desk / "notes", "PID_AUDITED") is None  # refused before creating it


@pytest.mark.parametrize("mode", ["refuse", "crash"])
def test_mark_sent_log_failure(email_client: TestClient, desk: Path, monkeypatch, mode):
    monkeypatch.setenv("FAKE_PROSPECTOR_MODE", mode)
    response = post_sent(email_client, "PID_AUDITED", subject="kept subject")
    assert response.status_code == 502
    assert "Not logged." in response.text
    assert 'value="kept subject"' in response.text  # what I typed survives the error
    assert " · sent · " not in notes_file(desk, "PID_AUDITED").read_text(encoding="utf-8")


def test_mark_sent_export_failure(email_client: TestClient, desk: Path, monkeypatch):
    monkeypatch.setenv("FAKE_EXPORT_MODE", "crash")
    response = post_sent(email_client, "PID_AUDITED")
    assert response.headers["location"] == "/p/PID_AUDITED/email?sent=email_1&stale=1"
    last = notes_file(desk, "PID_AUDITED").read_text(encoding="utf-8").splitlines()[-1]
    assert last.endswith("· next: unknown (CSV not refreshed)")
    page = email_client.get(response.headers["location"]).text
    assert "the CSV was not refreshed" in page


def test_mark_sent_when_call_is_due_only_notes(email_client: TestClient, desk: Path, record):
    response = post_sent(
        email_client, "PID_DUE_PAST", template="after_call", event="", subject="hi"
    )
    assert response.status_code == 303
    assert response.headers["location"] == "/p/PID_DUE_PAST/email?noted=1"
    assert calls(record) == []
    last = notes_file(desk, "PID_DUE_PAST").read_text(encoding="utf-8").splitlines()[-1]
    assert re.fullmatch(r"- \S+ \S+ · emailed \(not logged\) · subject: hi", last)
    page = email_client.get(response.headers["location"]).text
    assert "Added &#34;emailed&#34; to the notes file (not logged)." in page


def test_mark_sent_notes_only_refused_when_email_is_due(email_client: TestClient, record):
    response = post_sent(email_client, "PID_AUDITED", event="")
    assert response.status_code == 409
    assert calls(record) == []


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"subject": "   "}, "The subject is empty."),
        ({"subject": "x" * 201}, "longer than 200 characters"),
    ],
)
def test_mark_sent_invalid_subject(email_client: TestClient, record, fields, message):
    response = post_sent(email_client, "PID_AUDITED", **fields)
    assert response.status_code == 400
    assert message in response.text
    assert calls(record) == []


def test_mark_sent_unknown_template_or_prospect(email_client: TestClient, record):
    assert post_sent(email_client, "PID_AUDITED", template="email_9").status_code == 400
    assert post_sent(email_client, "PID_NOPE").status_code == 404
    assert calls(record) == []


def test_mark_sent_rejects_foreign_origin_and_non_form(email_client: TestClient, record):
    foreign = email_client.post(
        "/p/PID_AUDITED/email/sent",
        data={"template": "email_1", "event": "email_1", "subject": "s"},
        headers={"Origin": "https://evil.example"},
    )
    assert foreign.status_code == 403
    as_json = email_client.post(
        "/p/PID_AUDITED/email/sent",
        json={"template": "email_1", "event": "email_1", "subject": "s"},
        headers=ORIGIN,
    )
    assert as_json.status_code == 415
    huge = post_sent(email_client, "PID_AUDITED", subject="x" * 20_000)
    assert huge.status_code == 413
    assert calls(record) == []


def test_email_js_has_guard_and_mailto(client: TestClient):
    js = client.get("/static/desk.js").text
    for needle in ("markerPattern", "mailto:", "encodeURIComponent", "\\r\\n", "8000", "confirm"):
        assert needle in js


def test_home_page_works_before_any_zone_data(desk: Path, client: TestClient):
    # A fresh install has no zone CSVs yet: the page must still open, and say why it is empty.
    (desk / PROSPECTS).unlink()
    response = client.get("/")
    assert response.status_code == 200
    assert "No data yet for: test-zone" in response.text
