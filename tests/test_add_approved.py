import datetime
import json
import os
import sys

import pytest
import yaml

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import add_approved  # noqa: E402
import uploader  # noqa: E402

APPROVED = "Approved for Publishing"


@pytest.fixture
def lib(tmp_path):
    """A video_dir with dated folders and a YAML pointing at it."""
    root = tmp_path / "Finals"
    for rel in ["2026/06/A5 Arrives 20260627.mov", "2026/06/Close up of 537 20260627.mov",
                "2026/11/Ten BNSF 20261127.mp4", "2026/11/notes.txt", "2026/06/Done 20260627.mov",
                "2026/06/Hand 20260627.mov", "2026/06/Listed 20260627.mov"]:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(b"x")
    yml = tmp_path / "video_summary.yml"
    yml.write_text(
        "# my channel\n"
        f"video_dir: \"{root}\"\n"
        "\n"
        "defaults:\n"
        "  categoryId: \"19\"\n"
        "\n"
        "videos:\n"
        "  - filename: \"Listed 20260627.mov\"\n"
        "    title: \"Already here\"\n"
        "    description: |\n"
        "      Line one\n"
        "\n"
        "      Record Date: 2026-06-27\n"
        "\n"
        "# schedule comes after the list here\n"
        "schedule:\n"
        "  time: \"07:15\"\n")
    log = tmp_path / "upload_log.json"
    log.write_text(json.dumps({str(root / "2026/06/Done 20260627.mov"): {"video_id": "abc"}}))
    settings = tmp_path / "settings.yml"
    settings.write_text("")
    return {"root": root, "yml": yml, "log": log, "settings": settings}


def _tagged(root):
    names = ["A5 Arrives 20260627.mov", "Close up of 537 20260627.mov", "Ten BNSF 20261127.mp4",
             "notes.txt", "Done 20260627.mov", "Hand 20260627.mov", "Listed 20260627.mov"]
    return lambda r, tag: [str(p) for p in root.rglob("*") if p.name in names] if tag == APPROVED else []


def _read_tags(path):
    return ["Published\n2"] if os.path.basename(path).startswith("Hand") else [APPROVED + "\n5"]


def _run(lib, *extra):
    return add_approved.main(["--vids", str(lib["yml"]), "--log", str(lib["log"]),
                              "--settings", str(lib["settings"]), *extra],
                             find_tagged=_tagged(lib["root"]), read_tags=_read_tags)


def test_adds_new_approved_files_with_todos(lib, capsys):
    assert _run(lib) == 0
    out = capsys.readouterr().out
    data = yaml.safe_load(lib["yml"].read_text())
    names = [v["filename"] for v in data["videos"]]
    # Oldest shoot first, then by name; the listed, uploaded, hand-published and
    # non-video files are left out.
    assert names == ["Listed 20260627.mov", "A5 Arrives 20260627.mov",
                     "Close up of 537 20260627.mov", "Ten BNSF 20261127.mp4"]
    new = data["videos"][1]
    assert new["title"] == "TODO"
    assert new["description"] == "TODO\n\nRecord Date: 2026-06-27\n"
    assert new["recordingDate"] == datetime.date(2026, 6, 27)
    assert data["schedule"] == {"time": "07:15"}            # what came after is intact
    text = lib["yml"].read_text()
    assert text.startswith("# my channel\n")                  # comments kept
    assert "# hashtags: \"#amtrak\"" in text
    assert text.index("Ten BNSF") < text.index("# schedule comes after the list here")
    assert "1 in the YAML, 1 uploaded, 1 tagged published" in out
    assert (lib["yml"].parent / "video_summary.yml.bak").exists()


def test_running_again_adds_nothing(lib, capsys):
    _run(lib)
    before = lib["yml"].read_text()
    capsys.readouterr()
    assert _run(lib) == 0
    assert lib["yml"].read_text() == before
    assert "Nothing new to add" in capsys.readouterr().out


def test_dry_run_changes_nothing(lib, capsys):
    before = lib["yml"].read_text()
    assert _run(lib, "--dry-run") == 0
    assert lib["yml"].read_text() == before
    assert "WOULD ADD A5 Arrives 20260627.mov" in capsys.readouterr().out


def test_same_name_in_two_folders_gets_its_folder(lib):
    other = lib["root"] / "2025" / "A5 Arrives 20260627.mov"
    other.parent.mkdir(parents=True)
    other.write_bytes(b"x")
    _run(lib)
    names = [v["filename"] for v in yaml.safe_load(lib["yml"].read_text())["videos"]]
    assert os.path.join("2026", "06", "A5 Arrives 20260627.mov") in names


@pytest.mark.parametrize("videos_block", ["videos: []\n", "videos:\n", ""])
def test_empty_or_missing_videos_list(lib, videos_block):
    lib["yml"].write_text(f"video_dir: \"{lib['root']}\"\n{videos_block}")
    assert _run(lib) == 0
    data = yaml.safe_load(lib["yml"].read_text())
    assert len(data["videos"]) == 4


def test_insert_keeps_the_list_indent():
    text = "videos:\n- filename: a.mov\n  title: A\n"
    entry = add_approved.entry_text("b.mov", None, add_approved.list_indent(text))
    out = add_approved.insert_entries(text, [entry])
    assert [v["filename"] for v in yaml.safe_load(out)["videos"]] == ["a.mov", "b.mov"]


def test_quotes_in_file_names_survive():
    entry = add_approved.entry_text('He said "go" 20260627.mov', None)
    data = yaml.safe_load(add_approved.insert_entries("videos:\n", [entry]))
    assert data["videos"][0]["filename"] == 'He said "go" 20260627.mov'


def test_uploader_skips_unfinished_entries():
    assert uploader.is_unfinished({"title": "TODO"})
    assert uploader.is_unfinished({"title": "Real", "description": "TODO\n\nRecord Date: x"})
    assert not uploader.is_unfinished({"title": "Real", "description": "A TODOS list"})
    assert not uploader.is_unfinished({"title": "Real"})


def test_uploader_dry_run_reports_not_ready(tmp_path, capsys):
    (tmp_path / "a.mov").write_bytes(b"x")
    (tmp_path / "b.mov").write_bytes(b"y")
    f = tmp_path / "v.yml"
    f.write_text("videos:\n  - filename: a.mov\n    title: Ready\n"
                 "  - filename: b.mov\n    title: \"TODO\"\n")
    assert uploader.main(["--vids", str(f), "--dry-run", "--no-channel-check",
                          "--log", str(tmp_path / "l.json")]) == 0
    out = capsys.readouterr().out
    assert "NOT READY b.mov" in out
    assert "1 to upload" in out and "1 not ready (TODO)" in out
