#!/usr/bin/env python3
"""Add videos tagged "Approved for Publishing" to video_summary.yml.

Finds the video files under video_dir (from the YAML) that carry the approved
Finder tag and aren't in the YAML yet, and adds an entry for each with the
title and description set to TODO, for you to fill in. The uploader skips any
entry that still says TODO, so you can upload the finished ones and leave the
rest for later.

Left out:
  - files already in the YAML (by file name)
  - files the upload log says were uploaded
  - files tagged Published (e.g. ones you uploaded by hand)

The tag names come from settings.yml (see examples/settings.example.yml).
Nothing is sent to YouTube; this only reads Finder tags and edits the YAML.
The YAML is edited as text, so your comments and layout are kept, and the old
version is saved as video_summary.yml.bak. macOS only.

    python add_approved.py --dry-run    # show what would be added
    python add_approved.py
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys

import yaml

import mark_published as tags_mod
import yt_common as yt

HERE = os.path.dirname(os.path.abspath(__file__))
VIDEOS_FILE = "video_summary.yml"
UPLOAD_LOG = os.path.join(HERE, "upload_log.json")
VIDEO_TYPES = (".mov", ".mp4", ".m4v")
TODO = "TODO"


# ---- finding approved files -------------------------------------------------

def spotlight_tagged(root, tag):
    """Files under root with the Finder tag, via Spotlight. None if mdfind failed."""
    query = 'kMDItemUserTags == "{}"'.format(tag.replace("\\", "\\\\").replace('"', '\\"'))
    try:
        r = subprocess.run(["mdfind", "-onlyin", root, query],
                           capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if r.returncode != 0:
        return None
    return [line for line in r.stdout.splitlines() if line.strip()]


def walk_tagged(root, tag, read_tags=tags_mod.read_tags):
    """Files under root with the Finder tag, by reading each video's tags (slower)."""
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for name in sorted(filenames):
            if name.lower().endswith(VIDEO_TYPES) and not name.startswith("."):
                path = os.path.join(dirpath, name)
                try:
                    if tag in (tags_mod.tag_name(t) for t in read_tags(path)):
                        out.append(path)
                except (OSError, ValueError):
                    continue
    return out


def find_approved(root, settings, log, listed, find_tagged=None, read_tags=tags_mod.read_tags):
    """Returns (new files to add, counts of what was left out)."""
    if find_tagged is None:
        def find_tagged(root, tag):
            found = spotlight_tagged(root, tag)
            return walk_tagged(root, tag, read_tags) if found is None else found
    uploaded = {os.path.realpath(p) for p, e in log.items() if e.get("video_id")}
    left_out = {"in the YAML": 0, "uploaded": 0, "tagged published": 0}
    new = []
    for path in sorted(set(find_tagged(root, settings["approved"]))):
        if not path.lower().endswith(VIDEO_TYPES) or not os.path.isfile(path):
            continue
        if os.path.basename(path).casefold() in listed:
            left_out["in the YAML"] += 1
        elif os.path.realpath(path) in uploaded:
            left_out["uploaded"] += 1
        elif settings["published"] in _tag_names(path, read_tags):
            left_out["tagged published"] += 1
        else:
            new.append(path)
    return new, left_out


def _tag_names(path, read_tags):
    try:
        return {tags_mod.tag_name(t) for t in read_tags(path)}
    except (OSError, ValueError):
        return set()


# ---- writing entries --------------------------------------------------------

def yaml_string(s):
    return json.dumps(s, ensure_ascii=False)  # a JSON string is a valid YAML string


def entry_text(name, shoot, indent="  "):
    """One video entry with TODOs, as YAML text."""
    pad = indent + "  "
    lines = [f"{indent}- filename: {yaml_string(name)}",
             f"{pad}title: \"{TODO}\"",
             f"{pad}description: |",
             f"{pad}  {TODO}"]
    if shoot:
        lines += ["", f"{pad}  Record Date: {shoot.isoformat()}",
                  f"{pad}recordingDate: {shoot.isoformat()}"]
    lines.append(f"{pad}# hashtags: \"#amtrak\"")
    return "\n".join(lines) + "\n"


def insert_entries(text, entries):
    """Add entry texts to the end of the videos: list, keeping everything else as is."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    start = next((i for i, line in enumerate(lines) if re.match(r"videos:", line)), None)
    if start is None:
        return "".join(lines) + "\nvideos:\n" + "".join(entries)
    # `videos: []` (or `videos:` with nothing) becomes a block list.
    lines[start] = re.sub(r"^videos:\s*(\[\s*\])?\s*", "videos:", lines[start].rstrip("\n")) + "\n"
    # The list ends at the next top-level key; insert before the blank and comment
    # lines that lead into it.
    end = next((i for i in range(start + 1, len(lines))
                if re.match(r"[A-Za-z_][\w-]*\s*:", lines[i])), len(lines))
    insert = end
    if end < len(lines):
        while insert > start + 1 and (not lines[insert - 1].strip()
                                      or lines[insert - 1].lstrip().startswith("#")):
            insert -= 1
    block = "".join(entries)
    if insert < len(lines):
        block += "\n"
    return "".join(lines[:insert] + [block] + lines[insert:])


def list_indent(text):
    m = re.search(r"^videos:.*\n(?:\s*(?:#.*)?\n)*?( *)- ", text, re.M)
    return m.group(1) if m else "  "


def listed_names(data):
    names = set()
    for vid in data.get("videos") or []:
        if isinstance(vid, dict) and vid.get("filename"):
            names.add(os.path.basename(str(vid["filename"])).casefold())
    return names


# ---- main -------------------------------------------------------------------

def main(argv=None, find_tagged=None, read_tags=tags_mod.read_tags):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--vids", default=VIDEOS_FILE, help="YAML file to add to")
    parser.add_argument("--log", default=UPLOAD_LOG, help="upload log from uploader.py")
    parser.add_argument("--settings", default=tags_mod.SETTINGS_FILE,
                        help="settings file with tag names (default: settings.yml here)")
    parser.add_argument("--dry-run", action="store_true", help="show what would be added")
    args = parser.parse_args(argv)

    if sys.platform != "darwin" and find_tagged is None:
        print("Finder tags only exist on macOS.")
        return 2
    if not os.path.exists(args.vids):
        print(f"ERROR {args.vids} not found. Copy examples/video_summary.example.yml to start one "
              "(it needs video_dir).")
        return 2
    settings, problems = tags_mod.load_settings(args.settings)
    for p in problems:
        print(f"ERROR {p}")
    if problems:
        return 2
    with open(args.vids) as f:
        text = f.read()
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as e:
        print(f"ERROR {args.vids} isn't valid YAML: {e}")
        return 2
    if not isinstance(data, dict):
        print(f"ERROR {args.vids} should be a block of settings with a videos: list")
        return 2
    base = os.path.dirname(os.path.abspath(args.vids))
    root = os.path.expanduser(str(data.get("video_dir") or "."))
    if not os.path.isabs(root):
        root = os.path.join(base, root)
    if not os.path.isdir(root):
        print(f"ERROR video_dir {root} doesn't exist")
        return 2
    log = {}
    if os.path.exists(args.log):
        with open(args.log) as f:
            log = json.load(f)

    print(f"Looking for files tagged \"{settings['approved']}\" under {root}...")
    new, left_out = find_approved(root, settings, log, listed_names(data), find_tagged, read_tags)
    skipped = ", ".join(f"{n} {why}" for why, n in left_out.items() if n)
    if not new:
        print("Nothing new to add." + (f" Left out: {skipped}." if skipped else ""))
        return 0

    # A bare name if it's unique under video_dir, else the path from video_dir.
    finder = yt.FileFinder(root)
    items = []
    for path in new:
        name = os.path.basename(path)
        found, problem = finder.find(name)
        if problem or os.path.realpath(found) != os.path.realpath(path):
            name = os.path.relpath(path, root)
        items.append((yt.date_stamp(name), name))
    items.sort(key=lambda it: (it[0] is None, it[0] or 0, it[1].casefold()))

    indent = list_indent(text)
    entries = [entry_text(name, shoot, indent) for shoot, name in items]
    new_text = insert_entries(text, entries)

    # Make sure the result still reads, with every new entry where it belongs.
    try:
        check = yaml.safe_load(new_text)
        added = listed_names(check) - listed_names(data)
        if added != {os.path.basename(n).casefold() for _, n in items}:
            raise ValueError("the new entries didn't land in the videos: list")
    except (yaml.YAMLError, ValueError, AttributeError) as e:
        print(f"ERROR couldn't add to {args.vids} safely ({e}); nothing changed")
        return 1

    for shoot, name in items:
        print(f"{'WOULD ADD' if args.dry_run else 'ADDED'} {name}")
    if args.dry_run:
        print(f"\n{len(items)} to add" + (f"; left out: {skipped}" if skipped else "") + ".")
        return 0
    shutil.copy2(args.vids, args.vids + ".bak")
    tmp = args.vids + ".tmp"
    with open(tmp, "w") as f:
        f.write(new_text)
    os.replace(tmp, args.vids)
    print(f"\n{len(items)} added to {args.vids} (old version: {args.vids}.bak)"
          + (f"; left out: {skipped}" if skipped else "") + ".")
    print(f"Fill in each title and description (search for {TODO}); the uploader skips entries "
          "that still say TODO.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
