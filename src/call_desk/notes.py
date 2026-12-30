"""Per-prospect notes files: NOTES_DIR/<name-slug>--<place_id>.md.

The file on disk is the source of truth. Saves are compare-and-swap on the file's SHA-256
(a stale base hash means someone else changed the file: refuse, never overwrite) and
atomic (temp file + rename, so an interrupted save never leaves half a file).
"""

import hashlib
import os
import re
import tempfile
import threading
from datetime import date
from pathlib import Path

from call_desk.sources import Prospect

SUFFIX = ".md"
# FastAPI runs sync handlers in a thread pool: serialise read-compare-write.
_lock = threading.Lock()


class NotesError(Exception):
    """The notes file can't be used (e.g. two files claim the same place_id)."""


class NotesConflict(Exception):
    """The file changed since the page loaded it. Nothing was written."""

    def __init__(self, current_hash: str):
        super().__init__("File changed outside the desk.")
        self.current_hash = current_hash


def slugify(name: str) -> str:
    """'Fir & Sons, CPAs' -> 'fir-sons-cpas'. Never contains '--'."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return slug[:60].strip("-") or "prospect"


def content_hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def find(notes_dir: Path, place_id: str) -> Path | None:
    """The notes file for place_id, matched by its '--<place_id>.md' suffix.

    The slug part may be renamed freely, as long as it doesn't contain '--' (that keeps a
    place_id which itself contains '--' from matching another prospect's file).
    """
    if not notes_dir.is_dir():
        return None
    ending = f"--{place_id}{SUFFIX}"
    matches = sorted(
        path
        for path in notes_dir.iterdir()
        if path.name.endswith(ending) and "--" not in path.name[: -len(ending)] and path.is_file()
    )
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise NotesError(f"More than one notes file for {place_id} in {notes_dir}: {names}")
    return matches[0] if matches else None


def template(prospect: Prospect, today: date) -> str:
    return (
        f"# {prospect.name}\n"
        "\n"
        f"- place_id: {prospect.place_id}\n"
        f"- phone: {prospect.phone}\n"
        f"- website: {prospect.website}\n"
        f"- created: {today.isoformat()}\n"
        "\n"
        "## Notes\n"
        "\n"
        "## Outcomes\n"
    )


def find_or_create(notes_dir: Path, prospect: Prospect, today: date) -> Path:
    """Existing notes file, or a new one from the template. Never overwrites."""
    existing = find(notes_dir, prospect.place_id)
    if existing is not None:
        return existing
    notes_dir.mkdir(exist_ok=True)  # the parent must already exist (call-desk check)
    path = notes_dir / f"{slugify(prospect.name)}--{prospect.place_id}{SUFFIX}"
    try:
        # "x" = exclusive create: if another request created it first, use that one.
        with path.open("x", encoding="utf-8", newline="") as handle:
            handle.write(template(prospect, today))
    except FileExistsError:
        pass
    return path


def read(path: Path) -> tuple[str, str]:
    """(content, sha256 of the bytes on disk)."""
    data = path.read_bytes()
    return data.decode("utf-8", errors="replace"), content_hash(data)


def _write_atomic(path: Path, data: bytes) -> None:
    handle, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        # mkstemp makes the temp file private (0600); keep the original file's permissions.
        if path.exists():
            os.fchmod(handle, path.stat().st_mode & 0o777)
        with os.fdopen(handle, "wb") as temp:
            temp.write(data)
            temp.flush()
            os.fsync(temp.fileno())
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def save(path: Path, content: str, base_hash: str) -> str:
    """Replace the file if it is still the version the page loaded. Returns the new hash."""
    data = content.encode("utf-8")
    with _lock:
        current = content_hash(path.read_bytes())
        if current != base_hash:
            raise NotesConflict(current)
        _write_atomic(path, data)
    return content_hash(data)


def append_line(path: Path, line: str) -> str:
    """Append one line (used for outcome lines). Returns the new hash."""
    with _lock:
        data = path.read_bytes()
        if data and not data.endswith(b"\n"):
            data += b"\n"
        data += line.rstrip("\n").encode("utf-8") + b"\n"
        _write_atomic(path, data)
    return content_hash(data)
