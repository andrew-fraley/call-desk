import os
import stat
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest

from call_desk import notes
from call_desk.sources import load_zone
from tests.test_sources import fixture_zone

TODAY = date(2026, 11, 19)


@pytest.fixture
def prospect():
    return next(p for p in load_zone(fixture_zone()) if p.place_id == "PID_NOAUDIT")


@pytest.mark.parametrize(
    ("name", "slug"),
    [
        ("Fir & Sons, CPAs", "fir-sons-cpas"),
        ("  --Weird--  Name!! ", "weird-name"),
        ("Café Tax", "caf-tax"),
        ("!!!", "prospect"),
        ("x" * 100, "x" * 60),
    ],
)
def test_slugify(name, slug):
    assert notes.slugify(name) == slug
    assert "--" not in notes.slugify(name)


def test_create_writes_template_once(tmp_path: Path, prospect):
    notes_dir = tmp_path / "notes"
    path = notes.find_or_create(notes_dir, prospect, TODAY)
    assert path == notes_dir / "fir-sons-cpas--PID_NOAUDIT.md"
    assert path.read_text(encoding="utf-8") == (
        "# Fir & Sons, CPAs\n\n"
        "- place_id: PID_NOAUDIT\n"
        "- phone: (555) 010-0000\n"
        "- website: https://fir.example\n"
        "- created: 2026-11-19\n\n"
        "## Notes\n\n"
        "## Outcomes\n"
    )
    path.write_text("my own edits\n", encoding="utf-8")
    again = notes.find_or_create(notes_dir, prospect, date(2027, 1, 1))
    assert again == path
    assert path.read_text(encoding="utf-8") == "my own edits\n"
    assert len(list(notes_dir.iterdir())) == 1


def test_create_does_not_overwrite_a_racing_file(tmp_path: Path, prospect, monkeypatch):
    notes_dir = tmp_path / "notes"
    notes_dir.mkdir()
    target = notes_dir / "fir-sons-cpas--PID_NOAUDIT.md"
    # Simulate another request creating the file between find() and open("x").
    monkeypatch.setattr(notes, "find", lambda *_: None)
    target.write_text("created by the other request\n", encoding="utf-8")
    assert notes.find_or_create(notes_dir, prospect, TODAY) == target
    assert target.read_text(encoding="utf-8") == "created by the other request\n"


def test_find_by_suffix_after_renaming_slug(tmp_path: Path, prospect):
    path = notes.find_or_create(tmp_path, prospect, TODAY)
    renamed = path.with_name("my-favourite-client--PID_NOAUDIT.md")
    path.rename(renamed)
    assert notes.find(tmp_path, "PID_NOAUDIT") == renamed
    # And the business being renamed in the CSV doesn't create a second file.
    assert notes.find_or_create(tmp_path, replace(prospect, name="New Name"), TODAY) == renamed


def test_find_ignores_other_prospects_and_non_matches(tmp_path: Path):
    (tmp_path / "a--PID_X.md").write_text("x")
    (tmp_path / "a--PID_XY.md").write_text("x")
    (tmp_path / "PID_X.md").write_text("x")  # no "--" separator
    (tmp_path / "a--PID_X.md.bak").write_text("x")
    assert notes.find(tmp_path, "PID_X") == tmp_path / "a--PID_X.md"


def test_place_id_containing_double_dash_does_not_match_another(tmp_path: Path):
    (tmp_path / "shop--A--B.md").write_text("notes for place_id A--B")
    assert notes.find(tmp_path, "A--B") == tmp_path / "shop--A--B.md"
    assert notes.find(tmp_path, "B") is None


def test_two_matching_files_is_an_error(tmp_path: Path):
    (tmp_path / "one--PID_X.md").write_text("1")
    (tmp_path / "two--PID_X.md").write_text("2")
    with pytest.raises(notes.NotesError, match="one--PID_X.md, two--PID_X.md"):
        notes.find(tmp_path, "PID_X")


def test_find_in_missing_dir(tmp_path: Path):
    assert notes.find(tmp_path / "nope", "PID_X") is None


def test_read_returns_content_and_hash(tmp_path: Path):
    path = tmp_path / "a--P.md"
    path.write_bytes("héllo\n".encode())
    content, digest = notes.read(path)
    assert content == "héllo\n"
    assert digest == notes.content_hash("héllo\n".encode())


def test_save_with_matching_hash(tmp_path: Path):
    path = tmp_path / "a--P.md"
    path.write_text("old\n", encoding="utf-8")
    _, base = notes.read(path)
    new_hash = notes.save(path, "new\n", base)
    assert path.read_text(encoding="utf-8") == "new\n"
    assert new_hash == notes.read(path)[1]
    assert [p.name for p in tmp_path.iterdir()] == ["a--P.md"]  # no temp files left


def test_save_conflict_leaves_file_untouched(tmp_path: Path):
    path = tmp_path / "a--P.md"
    path.write_text("original\n", encoding="utf-8")
    _, base = notes.read(path)
    path.write_text("edited in my editor\n", encoding="utf-8")
    before = path.read_bytes()
    with pytest.raises(notes.NotesConflict) as exc:
        notes.save(path, "typed in the desk\n", base)
    assert path.read_bytes() == before
    assert exc.value.current_hash == notes.content_hash(before)


def test_save_keeps_permissions(tmp_path: Path):
    path = tmp_path / "a--P.md"
    path.write_text("x\n", encoding="utf-8")
    path.chmod(0o640)
    notes.save(path, "y\n", notes.read(path)[1])
    assert stat.S_IMODE(path.stat().st_mode) == 0o640


def test_failed_write_leaves_original_and_no_temp(tmp_path: Path, monkeypatch):
    path = tmp_path / "a--P.md"
    path.write_text("safe\n", encoding="utf-8")
    base = notes.read(path)[1]

    def broken_replace(*_):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError, match="disk full"):
        notes.save(path, "new\n", base)
    assert path.read_text(encoding="utf-8") == "safe\n"
    assert [p.name for p in tmp_path.iterdir()] == ["a--P.md"]


def test_save_preserves_exact_text(tmp_path: Path):
    path = tmp_path / "a--P.md"
    path.write_text("x", encoding="utf-8")
    text = "\nleading newline\r\nwindows line\n  trailing spaces  \n\n"
    notes.save(path, text, notes.read(path)[1])
    assert path.read_bytes() == text.encode()


def test_append_line(tmp_path: Path):
    path = tmp_path / "a--P.md"
    path.write_text("## Outcomes", encoding="utf-8")  # no trailing newline
    digest = notes.append_line(path, "- 2026-11-19 14:05 · call_1 · voicemail")
    notes.append_line(path, "- second\n")
    assert path.read_text(encoding="utf-8") == (
        "## Outcomes\n- 2026-11-19 14:05 · call_1 · voicemail\n- second\n"
    )
    assert digest != notes.read(path)[1]
