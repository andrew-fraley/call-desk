"""Stand-in for zone-prospector's `prospector` command in tests.

FAKE_PROSPECTOR_MODE picks the behaviour of every command: ok (default), refuse (exit 1,
reason on stdout), crash (exit 2, traceback on stderr) or hang (sleeps past any test
timeout). FAKE_EXPORT_MODE does the same for `export` only.

FAKE_PROSPECTOR_RECORD, if set, is a file that gets one JSON line per call with the
arguments and working directory, so tests can check exactly how it was called.

`export` rewrites FAKE_EXPORT_CSV (if set) the way the real export would after the last
logged event: skip / do_not_contact remove the row, anything else sets last_event and
next_action / due_date (FAKE_NEXT_ACTION, FAKE_DUE_DATE).
"""

import csv
import json
import os
import sys
import time

REMOVED_BY_EXPORT = {"skip", "do_not_contact"}


def misbehave(mode: str, args: list[str]) -> int | None:
    if mode == "refuse":
        print(f"Unknown place_id: {args[1] if len(args) > 1 else ''}")
        return 1
    if mode == "crash":
        print(
            "Traceback (most recent call last):\nRuntimeError: database is locked", file=sys.stderr
        )
        return 2
    if mode == "hang":
        time.sleep(30)
        return 0
    return None


def last_logged() -> tuple[str, str] | None:
    record = os.environ.get("FAKE_PROSPECTOR_RECORD")
    if not record or not os.path.exists(record):
        return None
    with open(record, encoding="utf-8") as handle:
        calls = [json.loads(line)["args"] for line in handle]
    logs = [args for args in calls if args[:1] == ["log"]]
    return (logs[-1][1], logs[-1][2]) if logs else None


def export() -> int:
    path = os.environ.get("FAKE_EXPORT_CSV")
    logged = last_logged()
    if path and logged:
        place_id, event = logged
        with open(path, encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            fields, rows = reader.fieldnames, list(reader)
        if event in REMOVED_BY_EXPORT:
            rows = [row for row in rows if row["place_id"] != place_id]
        for row in rows:
            if row["place_id"] == place_id:
                row["last_event"] = f"{event} (2026-11-19)"
                row["next_action"] = os.environ.get("FAKE_NEXT_ACTION", "email_2")
                row["due_date"] = os.environ.get("FAKE_DUE_DATE", "2026-11-26")
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fields)
            writer.writeheader()
            writer.writerows(rows)
    print(f"Wrote prospects to {path}")
    return 0


def main() -> int:
    args = sys.argv[1:]
    record = os.environ.get("FAKE_PROSPECTOR_RECORD")
    if record:
        with open(record, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"args": args, "cwd": os.getcwd()}) + "\n")

    status = misbehave(os.environ.get("FAKE_PROSPECTOR_MODE", "ok"), args)
    if status is not None:
        return status

    if args[:1] == ["show"] and len(args) == 2:
        print(f"Business {args[1]}\n\nOutreach:\n  2026-11-01  email_1  <sent>\nNext: call_1")
        return 0
    if args[:1] == ["log"] and len(args) in (3, 4):
        print(f"Logged {args[2]} for {args[1]}.")
        return 0
    if args[:2] == ["export", "--zone"] and len(args) == 3:
        status = misbehave(os.environ.get("FAKE_EXPORT_MODE", "ok"), args)
        return export() if status is None else status
    print(f"fake prospector: unsupported arguments {args}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
