# call-desk: Spec

A small local web app for outbound call and email sessions. It puts a prospect's facts, my call script, the findings email, my reference docs and my notes on separate plain pages that I can open side by side.

This file is the source of truth. Edit it when a decision changes.


## 1. Goals and non-goals

**Goals**
- One place to run a call session: queue, then profile, script, email, reference and notes for a prospect.
- Read-only over other tools' data. Writes go only through zone-prospector's **existing** `log` command. No changes to the other tools are required.
- Notes are plain Markdown files I can open and edit outside the app.
- Small, readable codebase (private repo, kept portfolio-safe: no real business data committed).
- Fewer manual steps per prospect: dial with one click (Linphone), get a correct email draft for the prospect's situation, open it in Thunderbird with one click.

**Non-goals (v1)**
- Not a CRM: no pipeline stages, calendar, reminders or analytics.
- The desk never sends email, places calls or records calls. It hands a `tel:` link to Linphone and a `mailto:` link to Thunderbird through the browser; I dial, send and log by hand.
- No cloud LLM. The only LLM is an optional local model (Ollama) at a loopback address, used only to reword a draft I then review. Without it the desk works fully.
- No outbound network calls. The one exception is the optional Ollama call above, which the config refuses unless the host is `127.0.0.1`, `localhost` or `::1`.
- No auth or accounts.
- No reading my mailbox (IMAP), no sending from the desk (SMTP), no mail credentials anywhere.
- No in-app editing of the call script or reference docs (edit them in your editor; the desk shows changes on reload).
- No multi-user or remote access.

## 2. How it fits with the other tools

```
zone-prospector                         site-audit
output/<zone>/prospects.csv ─read─┐   ┌─read─ output/<run>/audits.csv
                                  ▼   ▼      (joined on place_id = row_key)
                                call-desk ─read─ DOCS_DIR (script, pricing, promo, ...)
                                  │   │
              NOTES_DIR/*.md ◄────┘   └──► subprocess, cwd = PROSPECTOR_DIR:
              (read + write)               prospector log PLACE_ID EVENT --note ...
                                           prospector export --zone <slug>
                                           prospector show PLACE_ID   (read-only, history)

[fork] browser hand-offs (the desk only renders links):      [fork] optional:
   tel:+1…    ──► Linphone (dials)                            call-desk ──HTTP──► Ollama
   mailto:…   ──► Thunderbird (compose window, I send)        (127.0.0.1 only, refine a draft)
```

- Separate repo. Tools exchange files and CLI calls, never imports.
- `prospects.csv` is an **export** of zone-prospector's SQLite DB. After every successful `log`, the desk runs `export` so the CSV is current.
- zone-prospector stores cadence as an event log and *computes* the next step and due date. The desk never sets dates. It shows what zone-prospector computed.
- The commands and files the desk relies on are listed in the README.

## 3. Configuration

Two files, following zone-prospector's pattern (machine paths in `.env`, structure in YAML).

### 3.0 Paths never depend on the current directory

- **call-desk's own files** (`.env`, `config/`, templates, static) are found from the repo root, which `config.py` works out from its own location (`Path(__file__).resolve().parents[2]`, valid because uv installs the project in editable mode). `call-desk serve` works the same from any folder.
- `CALL_DESK_ENV=/path/to/.env` overrides which `.env` is used (handy for tests).
- **Paths to the other tools and folders** are in `.env`. Relative values are resolved against the folder holding `.env` (the call-desk root). Absolute values are used as-is.
- With the three repos side by side, the defaults are relative (`PROSPECTOR_DIR=../zone-prospector`, `SITE_AUDIT_DIR=../site-audit`, `DOCS_DIR=desk-docs`, `NOTES_DIR=notes`):
  - Move the three folders together anywhere: nothing to change.
  - Move **only** `call-desk/` elsewhere: the relative links to sibling tools no longer point at the right place. Edit those `.env` lines (to new relative paths or absolute ones). No code change is needed.
  - Fully location-free links to other apps aren't possible, because the desk has to know where they live. One `.env` file is the single place that knowledge sits.
- `call-desk check` prints every resolved absolute path, so you can see where each one points after a move.

**`.env`** (gitignored; `.env.example` committed with placeholder values)

| Key | Meaning |
|---|---|
| `PROSPECTOR_DIR` | zone-prospector repo root. The subprocess runs here, because zone-prospector reads `.env` from the current folder. |
| `SITE_AUDIT_DIR` | site-audit repo root |
| `DOCS_DIR` | my Markdown docs folder (script, pricing, promo, agreement, objections). Default `desk-docs/` inside call-desk, gitignored. pricing/promo/agreement are Markdown copies of the Word originals in `Business_Documents_and_Processes/pricing-and-agreements/` (converted once with pandoc); I update the `.md` by hand when the originals change. |
| `NOTES_DIR` | folder for per-prospect notes files. It may live outside the repo. If inside, gitignore it. |
| `PROSPECTOR_CMD` | default `.venv/bin/prospector` (relative to `PROSPECTOR_DIR`). Split with `shlex`, so `uv run prospector` also works. |
| `DESK_PORT` | default `8000` |
| `OLLAMA_URL` | **[fork] deferred.** optional, e.g. `http://127.0.0.1:11434`. Unset = no Refine button. Any host other than `127.0.0.1`, `localhost` or `::1`, or a scheme other than `http`, is a config error. |
| `OLLAMA_MODEL` | optional, default `qwen3.5:4b` |

See 3.0 for how relative paths are resolved.

**`config/call-desk.yaml`** (committed; contains no personal paths)

```yaml
zones:                      # v1 normally has one entry
  - slug: demo-town
    prospects_csv: output/demo-town/prospects.csv     # relative to PROSPECTOR_DIR
    audits_csv: output/prospects/audits.csv         # relative to SITE_AUDIT_DIR

script: call-script.md      # in DOCS_DIR
reference:                  # URL name -> file in DOCS_DIR (only these are served)
  pricing: pricing.md
  promo: promo.md
  agreement: engagement-agreement.md
  objections: objections.md

call_results: [connected, voicemail, gatekeeper, no_answer]   # goes into the note only
stop_events: [replied, booked, no_interest, bounced, do_not_contact, skip]
my_name: Your Name          # merge field {{my_name}}

# [fork]
dial_country_code: "1"      # added to 10-digit numbers for tel: links
email_templates:            # in DOCS_DIR, plain text (see §5.4)
  email_1:
    findings: email-1-findings.txt
    clean_site: email-1-clean-site.txt
    no_website: email-1-no-website.txt
    general: email-1-general.txt
  email_2: email-2.txt
  email_3: email-3.txt
  after_call: email-after-call.txt
```

Filenames above are the real ones in `desk-docs/`.

`call-desk check` validates both files. It reports every missing path, missing CSV column and missing doc in one pass, and exits 1 if any are missing. It also checks that every email template exists and has a `Subject:` first line, and, when `OLLAMA_URL` is set, that Ollama answers on it and has `OLLAMA_MODEL` (a warning, not an error: the desk works without it).

## 4. Data inputs

### 4.1 prospects.csv (owned by zone-prospector)

- Read with `encoding="utf-8-sig"` because the file starts with a BOM.
- Read fresh on every request. The file is about 100 rows, so no caching.
- Already excludes `do_not_contact` and `skip` businesses.

| Column | Used for |
|---|---|
| `place_id` | key (required) |
| `name`, `phone`, `website`, `email_best`, `email_is_generic`, `owner_name`, `category`, `rating`, `review_count` | profile, merge fields |
| `tier`, `score` | queue order, profile |
| `best_position`, `organic_rank`, `website_on_maps`, `no_website` | profile ("SERP/rank facts") |
| `last_event`, `next_action`, `due_date` | queue, profile, outcome form default |

**Not displayed:** `https`, `has_viewport`, `psi_mobile`, `copyright_year`, `issues`, `opener`. site-audit's spec records that these quick checks have been wrong, so findings come only from site-audit.

Missing required columns fail at load time with a clear message that names the file and the columns.

### 4.2 audits.csv (owned by site-audit)

**How a prospect is matched to its audit.** site-audit was run with zone-prospector's CSV as its input, and it copies each row's `place_id` into `row_key`. The desk joins on `row_key == place_id`. This was verified on real files: all 76 of 76 rows matched, with no `row-<n>` fallback keys.
- Matching is **not** by website URL. URLs vary (`http`/`https`, `www`, tracking parameters, deep links), and site-audit already normalizes and dedupes them.
- If there are several rows per place_id, keep the one with the latest `sa_audited_at` (on a tie, the later row in the file).
- A missing `audits.csv` is an error (not 76 × `not_in_audit`), so a wrong path is loud. An unknown `input_status` value is also an error.
- Used: `input_status`, `url_raw`, `sa_status`, `sa_score` (0-100, higher = healthier site), `sa_coverage`, `sa_provisional`, `sa_needs_manual_review`, `sa_top_findings` (split on ` | `), `sa_summary_text` (unescape `\n`), `sa_report_path`, `sa_psi_mobile`, `sa_audited_at`.

**Audit states.** Every prospect resolves to exactly one of these. The profile, email and script pages show the label, so a missing finding is never silent.

| State | When | Desk shows |
|---|---|---|
| `audited` | `input_status=audit`, `sa_status=complete` and `sa_score` set | score + findings + summary |
| `audit_failed` | `input_status=audit` and any other `sa_status` (blocked / unreachable / robots_disallowed), or no score. An unreachable site can carry `sa_score=0`; that score is ignored. | "Site could not be audited: <sa_status>". Findings missing. |
| `shared_site` | `input_status=duplicate` (same site as another prospect; site-audit copies that row's `sa_` values onto it) | the copied values + "Same website as another prospect" |
| `no_website` | `input_status=no_website` | "No website" (a sales angle in itself). No findings. |
| `skipped` | `input_status=skipped_not_target` (chain or national brand) | "Skipped by site-audit (not a target)" |
| `not_in_audit` | no `audits.csv` row for this place_id (prospect added after the audit run) | "Not audited yet. Run site-audit on the current CSV." |
| `site_changed` | `audited` or `shared_site`, but `url_raw` differs from the prospect's current `website` (after normalizing scheme, `www` and trailing `/`) | findings shown with a warning: "Audit was for <url_raw>; the CSV now lists <website>" |

In every state except `audited` and `shared_site`, the finding merge fields (`top_finding` etc.) render as `[missing: …]` and the email page shows the state instead of a summary.

The queue shows the state as a short badge next to `sa_score`. In the "new" list, `no_website` sorts with the worst sites (an empty site is the strongest opportunity), and `skipped` sorts last (after every tier). `sa_score` is only shown and sorted on for `audited`, `shared_site` and `site_changed`; other states count as "no score".

A `shared_site` row can copy blank or failed values (for example from a skipped chain or a blocked site). It stays `shared_site`; the profile shows the copied `sa_status`.

**site-audit files the desk reads.** `audits.csv` (columns above) and the reports next to it: `sa_report_path` (e.g. `reports/acme-com.html`) is relative to the audits.csv folder, and site-audit writes the internal copy beside it as `<slug>.internal.html` (site-audit SPEC: self-contained HTML, inline CSS, no JavaScript, no external requests). If site-audit renames these, the report links disappear rather than break.

**Which audits file.** `audits_csv` in the config points at one site-audit run. Today `output/prospects/` has 29 scored sites and `output/prospects-us/` has 1, so v1 uses `output/prospects/audits.csv`.

### 4.3 Docs (owned by me)

- Read from `DOCS_DIR` on every request. They are never copied.
- Only the names listed in `reference:` and `script:` are served. URLs map to config keys, never to raw filenames, so path traversal is impossible.

## 5. Pages

Every page is a plain GET URL that works in its own tab. A small header on every page shows: Queue · the prospect's name · Profile · Script · Email · Notes · Reference links, plus "CSV written N min ago" (from the file's modification time) so I can see when the data is stale. The header also shows the prospect's phone as a click-to-call link (§5.7), so it is on the script page during a call.

| URL | Page |
|---|---|
| `/` | **Queue** |
| `/p/{place_id}` | **Profile** |
| `/p/{place_id}/script` | **Script** |
| `/p/{place_id}/email` | **Email** |
| `/p/{place_id}/notes` | **Notes + outcome** |
| `/p/{place_id}/email?t=<template>` | Email page with a chosen template (§5.4) |
| `POST /p/{place_id}/email/sent` | "Mark sent": logs the email step and appends a notes line (§5.4) |
| `POST /p/{place_id}/email/refine` | **[fork] deferred, not built.** asks the local LLM to reword the draft; returns JSON, writes nothing (§5.8) |
| `/ref/{name}` | **Reference** doc |
| `/p/{place_id}/report/internal` | site-audit's full internal report (`<slug>.internal.html`: every section incl. Worth checking and the All checks table) |
| `/p/{place_id}/report` | site-audit's client report (`<slug>.html`) |
| `/p/{place_id}/history` | output of `prospector show PLACE_ID` in a `<pre>` block, unfiltered. It is zone-prospector's own report, so it can include its `Issues`/`Opener` lines; findings to quote come only from the profile, script and email pages. |

`place_id` must match `^[A-Za-z0-9_-]+$` and exist in a configured prospects.csv. Otherwise the server returns 404.

### 5.1 Queue

Two lists, each row linking to the profile.

- **Due:** `next_action` is set and `due_date <= today`. Sort by tier (A, B, C, blank last), then `score` descending, then `due_date`. This is the same order as `prospector due`.
- **New:** `last_event` is empty. Sort by tier, then `sa_score` ascending (worst site first, missing last), then `score` descending.
- Columns: tier, score, sa_score, name, zone (the slug from `call-desk.yaml`), next step, due/overdue, phone (a click-to-call link, §5.7), email ("email" when `email_best` is set, otherwise "no email"; the address itself is on the profile and email pages).
- `today` is passed into the queue functions, never called inside them, so tests can choose the date.

### 5.2 Profile (read-only)

Contact block (phone (click-to-call link), website, best email and whether it's generic, owner), Maps and organic rank facts, cadence state (last event, next step, due date), and the audit block (score, status, coverage, needs-review flag, top findings, and links to the internal and client reports, opening in a new tab; if the file is missing, the path is shown as text with "file not found"). The header shows a **Report** link (internal copy) on every prospect page when that file exists. There's a link to `/history` for the full event log.

### 5.3 Script

- `DOCS_DIR/<script>` rendered as Markdown with merge fields filled in.
- Merge syntax: `{{field}}`, filled by a simple regex replace (not Jinja), so the script can't run template logic.
- Fields: `business_name, owner_name, phone, website, category, rating, review_count, best_position, organic_rank, sa_score, top_finding, finding_2, finding_3, my_name`.
- A missing value renders as a highlighted `[missing: field]`. An unknown field renders as `[unknown: field]`.
- Values are HTML-escaped. markdown-it runs with raw HTML disabled (CommonMark + tables). Scraped business names count as untrusted input.
- How: each `{{field}}` is swapped for an inert random placeholder token, the Markdown is rendered, then the tokens are replaced with the escaped values. So a value is never parsed as Markdown or HTML (`*Best* Tax` shows with its asterisks).
- `{{website}}` becomes a clickable link (new tab) when it starts with `http://` or `https://`; otherwise plain text.
- `sa_score`, `top_finding`, `finding_2`, `finding_3` are filled only for `audited` and `shared_site` (see 4.2). For `site_changed` they show `[missing: …]` and the page shows the warning, so findings for a different site are never read out.
- Limitation: a merge field inside a Markdown link target (`[x]({{website}})`) is not supported.
- Branches are just `##` sections in the script (Opener, Gatekeeper, Voicemail, Owner, Not interested, Just send info). The page shows a jump-link list of the `##` headings at the top. There is no branching logic.
- If my script doesn't exist yet, `examples/call-script.example.md` provides a starter with these sections and merge fields.

### 5.4 Email

**Unchanged from v1:** `email_best` with a copy button; `sa_summary_text` in a `<pre>` with a Copy button (now under "Findings summary, for checking the draft"); no fallback to zone-prospector's `issues`.

**[fork] Draft from a template**

Why: on a real list (172 prospects) `owner_name` is blank for 97%, `top_finding` for 86%, and only 13 prospects have both an email and a finding. A single template full of merge fields would come out broken for most prospects. So the desk picks a template by the prospect's **situation**, and each template only uses fields that situation always has.

*Situation* (pure function, from the audit state in §4.2):

| Situation | When | Real count (with email) |
|---|---|---|
| `findings` | `audited` or `shared_site`, `sa_status=complete`, at least one top finding | 24 (13) |
| `clean_site` | `audited` or `shared_site`, `sa_status=complete`, score set, no top findings (site-audit: "nothing stood out") | 52 (31) |
| `no_website` | `no_website` | 59 (18) |
| `general` | everything else: `audit_failed`, `skipped`, `not_in_audit`, `site_changed`, a `shared_site` that copied a failed audit | 37 (15) |

*Which template is preselected:*
- CSV `next_action` is `email_1` → the `email_1` template for the prospect's situation.
- `email_2` / `email_3` → that template (they don't mention findings, so one each is enough).
- Anything else (a call step, or no next step) → `after_call`.
- A dropdown lists the other templates (`email_1` only in the prospect's own situation). Choosing one reloads the page with `?t=<key>`. Unknown keys get 404.

*Template files* (in `DOCS_DIR`, plain text, not Markdown):

```
Subject: a quick note about {{website_domain}}

Hi there,
…body…
--
{{my_name}}
Your Company Name
…
```

- Line 1 must be `Subject: …`, then a blank line, then the body.
- A line that is exactly `--` starts the **signature**. The desk shows the signature in its own read-only box below the body and adds it back when opening Thunderbird. The LLM never sees or changes it. The opt-out line lives in the signature, so it can never be dropped by accident.
- Merge fields: the same `{{field}}` syntax and values as the script (§5.3), as plain text. Missing → `[missing: field]`, unknown → `[unknown: field]`. Line breaks in values become spaces.
- New merge field `{{website_domain}}`: the website's host without scheme or `www.` (e.g. `example.com`). Also available on the script page.
- `[edit: …]` is a marker for a spot I must fill in by hand (for example a sentence about the call). The desk treats it like a missing field.
- Starter templates: `examples/email-*.example.txt` (committed, synthetic); my real ones live in `desk-docs/`.

*The page:*
- **To:** `email_best` + Copy (as v1), and a "generic" badge if `email_is_generic`.
- **Template:** the dropdown above, with the situation shown ("Situation: clean site").
- **Subject** (text input) and **Body** (textarea), both editable, filled from the template. **Signature** (read-only).
- **Open in Thunderbird** builds `mailto:ADDR?subject=…&body=…` (body + blank line + signature, line breaks as `%0D%0A`, every part `encodeURIComponent`-encoded) and follows it. Thunderbird opens a compose window; I review and press Send there.
- **The guard:** "Open in Thunderbird" is disabled, with the reason shown, while the subject, body or signature contains `[missing:`, `[unknown:`, `[edit:` or `{{`, or when there's no valid address. The check runs live as I type, so fixing the text re-enables it. **A placeholder can't be sent.**
- Copy buttons for subject and body+signature, as a fallback.
- If the mailto URL is over 8,000 characters, a warning suggests the Copy buttons instead (some handlers truncate long URLs).
- The draft is never saved. Reloading the page restarts from the template.

**[fork] Mark sent**

After sending in Thunderbird, I click **Mark email_N sent** (the CSV's `next_action`). This is the only way the email page writes anything.

- The button appears only when `next_action` starts with `email_`. Otherwise it reads **Add "emailed" to notes** and only appends a notes line (no `prospector log`), because the cadence step due is a call.
- `confirm("Log email_1 as sent?")` before posting.
- The form posts `template`, `event` (empty for the notes-only button) and `subject`; the body is never sent to the server. The server re-reads the CSV: if the email step due is no longer `event` (it was already logged, or the CSV changed), it refuses with 409 "Next step changed… Reload the page. Nothing was logged.", before creating or writing anything. The notes-only post is refused the same way if an email step has become due. A lock makes the check and the log one step, so even two simultaneous posts log once. An unknown `template` gets 400.
- Note: `emailed · <template key> · subject: <subject>` (subject at most 200 characters, line breaks collapsed). Passed as `--note=TEXT` like §5.6.
- Then the same steps as the outcome form: `log` → `export` → re-read → append a notes line → redirect back to the email page with a banner. The line looks like `- 2026-12-16 14:05 · email_1 · sent · subject: a quick note about example.com · next: call_1 due 2026-12-19`. Without a log: `- 2026-12-16 14:05 · emailed (not logged) · subject: …`.
- If the prospect has no notes file yet, it's created from the §5.6 template first (this is the one place besides opening the notes page that creates one).
- Errors are as in §5.6: 502 with prospector's message if `log` fails (nothing appended), the "CSV not refreshed" banner if `export` fails.
- The email body is not stored anywhere (Thunderbird's Sent folder has it). Only the subject goes into the log and notes.
- If the notes page is open in another tab, its next autosave reports a conflict because the file gained a line. Reload it; typed text is kept (§5.6).

### 5.5 Reference

`/ref/{name}` renders the configured doc as Markdown. An index of all reference docs is at `/ref`.

### 5.6 Notes + outcome

**Notes file**
- One Markdown file per prospect: `NOTES_DIR/<name-slug>--<place_id>.md`, for example `smith-accounting--ChIJabc123.md`. The slug makes the folder readable outside the app.
- Lookup is by the suffix `--<place_id>.md`, so renaming the slug part or the business is harmless, as long as the slug part has no `--` in it (the desk's own slugs never do). If two files match, the page shows an error instead of guessing.
- Created the first time the notes page is opened, from this template:

```markdown
# Smith Accounting

- place_id: ChIJabc123
- phone: (555) 010-0000
- website: https://example.com

## Notes

## Outcomes
```

- The page shows the **whole file** in a textarea. What I see is exactly what's on disk.

**Autosave**
- JS saves 2 s after I stop typing, on blur, and when the page is hidden. POST `/p/{id}/notes` with `{content, base_hash}`.
- The server compares `base_hash` with the SHA-256 of the file on disk:
  - match: write atomically (temp file + rename), return the new hash
  - mismatch: return 409 with no write. The page shows "File changed outside the desk. Reload (your text is kept below)".
- Every keystroke also writes the textarea to `localStorage` for that place_id, and the entry is cleared after a successful save. If the server is down or there's a conflict, nothing typed is lost.
- A status line shows "Saved 14:05:12", "Unsaved changes", "Saving…", "Server unreachable, kept in this browser" or "Conflict".
- On a conflict, autosave stops until reload. The backup is stored with the hash it was based on. After a reload: if that hash still matches the file, the backup is restored and saved; if not, the file is shown and the backup appears in a read-only "Your unsaved text" box (with Discard) so I can merge by hand.
- POST body limit: 1,000,000 characters. A POST for a prospect with no notes file (page never opened) gets 409 and creates nothing. Saves keep the file's permissions and its exact text (line endings, leading newline).

**Outcome form** (same page)

| Field | Notes |
|---|---|
| Event | Dropdown: the CSV's `next_action` step (preselected, e.g. `call_1`), then the stop events from config |
| Call result | Optional: connected / voicemail / gatekeeper / no_answer. Goes into the note only. A voicemail still counts as the call step being done. |
| Spoke to | Optional free text |
| Email I got | Optional. Goes into the note and the notes file (zone-prospector has no command to add a contact) |
| One-line summary | Optional |

Submitting does the following, in order:
1. Saves the textarea content using the same hash check. On conflict it stops and shows the error.
2. Builds the note: `"<call result> · spoke to <name> · email <addr> · <summary>"` (empty parts left out).
3. Runs `prospector log PLACE_ID EVENT --note NOTE` in `PROSPECTOR_DIR`, with a 30 s timeout.
4. On a non-zero exit, shows its stdout or stderr and changes nothing else.
5. On success:
   - runs `prospector export --zone <slug>`, then re-reads the CSV to get the new `next_action` and `due_date`.
   - appends one line to the notes file, e.g. `- 2026-11-19 14:05 · call_1 · voicemail · spoke to Linda · email: x@y.com · next: email_2 due 2026-11-26 · <summary>`. If export failed, the line says `next: unknown (CSV not refreshed)` and a banner says "Logged, but the CSV was not refreshed. Run `prospector export`."
   - redirects back to the notes page with a confirmation banner.

`do_not_contact` and `skip` ask "Are you sure?" with a plain `confirm()` before submitting.

Implementation details:
- The notes textarea is part of the outcome form (a plain form post), so the form carries the current text and base hash. The JS waits for any running autosave first, so its new hash goes with the form.
- Step 1 skips the write when the text is identical to the file, so an unchanged page never reports a false conflict. The form is validated after the save (so typed notes are never lost) and before anything is run: the event must be one the dropdown offered, the call result must be from config, the email must look like `a@b.c`, text fields are at most 200 characters, and line breaks are collapsed to spaces so a field can't add lines to the notes file.
- The note is passed as one argument, `--note=TEXT`, so a note starting with `-` can't be read as an option.
- If the prospect is no longer in the refreshed CSV (`skip`, `do_not_contact`), the line says `next: none (no longer in the CSV)` and the redirect goes to the queue with "Logged <event> for <name>. It is no longer in the CSV." The notes file stays.
- Error responses re-show the notes page (file as on disk) with the form values kept: 400 invalid form, 409 notes conflict (the submitted text appears in "Your unsaved text"), 502 `prospector log` failed.

### 5.7 [fork] Click-to-call

- The phone number is shown as `<a href="tel:+17065550100">(706) 555-0100</a>`: the text is exactly as in the CSV, and the link is built from digits only.
- `tel_uri(phone, country_code)` (pure): if the text holds any letter (`ext`, `x`), no link. Otherwise keep the digits: 10 digits → `tel:+<country_code><digits>`; the country code followed by 10 digits (11 digits for `1`) → `tel:+<digits>`; anything else → no link (plain text, as v1).
- Where: the header of every prospect page (so it's on the script page during a call), the queue's phone column, the profile's contact block.
- The browser hands the link to the system `tel:` handler (Linphone on my machine). The first click asks "Open Linphone?"; tick "always allow".
- The desk runs nothing, posts nothing, writes nothing and logs nothing. I log calls on the notes page when I choose, so several attempts before one log is fine.

### 5.8 [fork] Refine with the local LLM (optional)

> **Deferred: maybe a later addition.** Not built; the design below is kept for when it's picked up. Nothing in the code reads `OLLAMA_URL`/`OLLAMA_MODEL` yet, and there is no Refine route.

The LLM only **rewords** a template draft. It must not add facts. Accuracy comes from the template; the LLM adds tone and, for follow-ups, what I wrote in my notes.

- Shown only when `OLLAMA_URL` is set: a **Refine** button on the email page.
- POST `/p/{id}/email/refine` with JSON `{template, subject, body}` (body without signature; each at most 10,000 characters). Returns JSON. Writes nothing, logs nothing.
- The server builds the prompt from:
  - instructions: reword for a short, plain, honest cold email; keep every sentence that quotes a finding exactly as written; add no facts, numbers, prices, links, names or promises that aren't in the material; fill an `[edit: …]` marker only from my notes, otherwise leave it; leave `[missing: …]` and `[unknown: …]` markers in place; no greeting or sign-off changes beyond wording.
  - facts: business name, category, `website_domain`, situation, the top findings verbatim.
  - my notes file (last 4,000 characters), if it exists.
  - the draft.
  
  Facts, notes and draft are in clearly marked sections labelled as material, not instructions (scraped text is untrusted, §7).
- Calls Ollama's `POST /api/chat` with `stream: false`, a JSON `format` schema `{subject, body}`, temperature 0.2, thinking off, 180 s timeout. Uses Python's standard `urllib`, so no new dependency.
- **Fact check** (pure function; every failure is shown as a reason):
  1. Every finding sentence in the original draft appears word for word in the new body.
  2. Every URL, email address, domain and number (including `$` and `%`) in the new subject or body appears in the original draft, the facts or the notes.
  3. Every `[missing:` / `[unknown:` marker in the original is still there.
  4. The new body isn't empty and is at most 1.5 × the original's word count + 40; the subject is 1 to 120 characters.
- The result appears beside the template draft. **Use this** copies it into the Subject/Body fields, and the normal send guard (§5.4) still applies. If any check fails, the reasons are listed and **Use this** is disabled. I can still copy bits by hand or press Refine again.
- One refine at a time: the button is disabled while running, with the status "Refining… (usually 15–30 s)".
- Ollama not running, timeout, bad JSON → "Local AI unavailable: <reason>", and the draft is untouched.

## 6. CLI

| Command | Purpose |
|---|---|
| `call-desk serve [--port N]` | run the app on 127.0.0.1. Host is not configurable. |
| `call-desk check` | validate config, paths, CSV columns and docs (section 3) |
| `call-desk queue [--zone X]` | print the queue in the terminal (useful while building, and without a browser) |

## 7. Security and reliability

- Bind to `127.0.0.1` only.
- Only requests whose `Host` is `127.0.0.1` or `localhost` are answered (any port); anything else gets 400. This stops a DNS-rebinding web page from reading the desk's pages through my browser.
- Every POST checks that the `Origin` header (or `Referer` if Origin is missing) is `http://127.0.0.1:<port>` or `http://localhost:<port>`. Anything else gets 403. This stops a random website from making my browser log events. The port is the one the app is actually served on (`serve --port` wins over `DESK_PORT`). The check is middleware on every non-GET request, so new POST routes are covered automatically.
- Jinja autoescape is on. Markdown has raw HTML disabled.
- A prospect's website becomes a link only if it starts with `http://` or `https://` (scraped data could hold a `javascript:` URL). It opens in a new tab with `rel="noopener noreferrer"`.
- A CSV that can't be read gives a 500 page with the readable error, never a traceback.
- Subprocess calls use an argument list, never `shell=True`. User input is passed only as separate arguments.
- Notes paths come only from a validated place_id. Reference docs come only from config keys. Report paths come from `sa_report_path` but must resolve (after following symlinks) inside the audits.csv folder and end in `.html`; otherwise 404.
- Reports are served with `Content-Security-Policy: sandbox; default-src 'none'; img-src data:; style-src 'unsafe-inline'`, `X-Content-Type-Options: nosniff` and `Referrer-Policy: no-referrer`: the browser treats the report as its own script-free origin that can't reach the desk or make requests.
- Notes writes are atomic, so an interrupted save never leaves a half-written file.
- No secrets live in this repo. `.env` holds only paths (and, in the fork, the local Ollama URL and model name).
- `tel:` links are built from digits only, so a scraped phone value can't inject anything into the link.
- `mailto:` is offered only when `email_best` matches `^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$`, and every part is URL-encoded. Scraped data could hold `x@y.com?bcc=…`, which would add hidden recipients.
- The Ollama URL must be loopback (§3), so prospect data and notes never leave the machine. The refine route is a POST, so the Origin check covers it.
- Prompt injection: scraped values and notes go into the prompt as marked material. Its output only fills a textarea after the fact check, and nothing is ever sent or logged automatically, so the worst case is a bad draft I reject.
- "Mark sent" re-checks the CSV's `next_action` before logging, so a double click or a stale page can't log a step twice.

## 8. Layout

```
call-desk/
  pyproject.toml  README.md  .env.example  .gitignore  .python-version
  config/call-desk.yaml
  examples/call-script.example.md
  src/call_desk/
    cli.py          # Typer: serve, check, queue
    config.py       # .env + yaml -> pydantic models
    sources.py      # read + join prospects.csv and audits.csv -> Prospect
    queue.py        # due/new lists (pure)
    merge.py        # {{field}} replacement (pure); [fork] + website_domain, tel_uri
    drafts.py       # [fork] situation, template load/fill, signature split, fact check (pure)
    llm.py          # [fork] Ollama client (urllib), prompt building
    notes.py        # find/create/read/save/append notes files
    prospector.py   # subprocess wrapper: log, export, show
    web.py          # FastAPI app and routes
    templates/      # *.html.j2
    static/         # desk.css, desk.js (copy buttons, autosave)
  tests/
    fixtures/       # synthetic CSVs, docs, fake_prospector.py
```

Dependencies: `fastapi uvicorn jinja2 markdown-it-py pydantic pyyaml python-dotenv typer`. Dev: `pytest ruff httpx`.

Tooling matches site-audit and topic-miner: `uv_build`, ruff line-length 100, `select = ["E","F","I","UP","B"]`, Typer immutable-calls exemption, pytest `testpaths = ["tests"]`, `addopts = "-q"`.
