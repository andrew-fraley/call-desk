# call-desk

call-desk is a small web page you run on your own computer for phone calls and
email follow-ups with local prospects. It shows one prospect at a time, with
their contact details, site findings and a call script, and it records what
happened. It only runs on your machine, and it does not send emails for you.

## Before you start

You need:

- **Python 3.12 or newer.** Check with `python3 --version`.
- **uv**, a free tool that installs everything else. Install it from
  https://docs.astral.sh/uv/getting-started/installation/
- **The two companion tools, in folders next to this one:**
  `zone-prospector` (finds the businesses) and `site-audit` (checks their
  websites). Keep the three folders side by side. call-desk reads the lists
  those tools produce.

No API keys are needed.

## Get it running (about 10 minutes)

Open a terminal in the call-desk folder, then run:

```bash
uv sync                          # installs everything the desk needs
cp .env.example .env             # creates your private settings file
uv run call-desk check           # shows where every folder is, and what is missing
```

Then fill in the folders the check reports as missing:

1. **Your docs.** Create a folder named `desk-docs` and copy the starter scripts
   from `examples/` into it, removing `.example` from each name. For example,
   `examples/call-script.example.md` becomes `desk-docs/call-script.md`. Write
   your own pricing, promo, agreement and objection pages next to them. A page
   you have not written just shows as "not configured".
2. **Your name.** Open `config/call-desk.yaml` and change `my_name` (the line
   that says `Your Name`). It fills in the email signatures.
3. **Check again:** `uv run call-desk check`. Lines marked `MISSING` are expected
   for the demo zone until you run zone-prospector and site-audit for it. The page
   still opens and says which zones are waiting for data.
   `check` also ends with a count of problems and exits with an error until the
   zone data exists. That is expected on a fresh install.

Start the desk:

```bash
uv run call-desk serve
```

Then open http://127.0.0.1:8000/ in your browser. Press Ctrl+C in the terminal to stop it.

## Where your files go

| Folder | What is in it | Shared? |
|---|---|---|
| `desk-docs/` | Your scripts, pricing and email templates | Never (git ignores it) |
| `notes/` | One notes file per prospect, written as you work | Never (git ignores it) |
| `.env` | Folder locations and settings | Never (git ignores it) |
| `config/call-desk.yaml` | Zones, call results, email templates | Yes, but change `my_name` to your own |
| `examples/` | Starter scripts and email templates | Yes |

The `.env` file says where the other tools' folders are. Relative paths start from
the call-desk folder, so `../zone-prospector` means the folder beside this one.

## Add a zone

A zone is one area that zone-prospector and site-audit have worked on. The
shipped config has one made-up zone, `demo-town`. To add a real one:

1. Run zone-prospector and site-audit for the area (see their READMEs).
2. Add an entry to `zones:` in `config/call-desk.yaml`, using the zone's folder name
   for `slug`, and the matching `prospects_csv` and `audits_csv` paths.
3. Run `uv run call-desk check` to confirm the files are found.

## Remove the demo and test data

When you are ready for real work, remove the demo data. Each step is safe.

**1. Remove the demo zone** by deleting its entry from `zones:` in `config/call-desk.yaml`.

**2. Clear your notes** (keeps the folder): delete the files inside `notes/`.

**3. Remove the starter files you do not want** from `desk-docs/`.

**4. Check again:**

```bash
uv run call-desk check
```

**Test data.** The automated tests use temporary folders outside this project, so
`uv run pytest` does not change `notes/`, `desk-docs/` or your data.

## Good to know

- Click-to-call links use the country code from `dial_country_code` in the config.
- Email drafts open in your own email program (for example Thunderbird). The desk
  never sends anything itself.

## Being careful with real people

- Calls and emails are your responsibility. Follow the rules where you live,
  including do-not-call and anti-spam rules.
- Honour every "do not contact" request. Log it, so the desk stops listing that prospect.
- Keep notes factual and polite. They stay on your machine.

## More detail

- [docs/SPEC.md](docs/SPEC.md): how the desk is designed

## License

MIT. See [LICENSE](LICENSE).
