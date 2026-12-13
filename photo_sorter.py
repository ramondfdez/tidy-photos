#!/usr/bin/env python3
"""Sort photo copies by date, optionally split by type (photos, videos, others).

Originals are only read: they are never moved or deleted.
"""

import argparse
import csv
import ctypes
import ctypes.util
import hashlib
import os
import re
import shutil
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

IGNORED = {".ds_store", ".nomedia"}
PHOTOS = {
    ".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".gif", ".bmp",
    ".tif", ".tiff", ".dng", ".raw", ".cr2", ".cr3", ".nef", ".arw",
}
VIDEOS = {".mp4", ".mov", ".m4v", ".3gp", ".avi", ".mkv", ".webm", ".mts", ".wmv"}
TYPE_FOLDERS = {"photo": "Photos", "video": "Videos", "sticker": "Stickers", "other": "Others"}
STICKER_MARKERS = ("sticker", "emoji")
MODES = ("date", "type_date")
GROUPINGS = ("yearly", "monthly", "daily")
DUPLICATES = ("review", "skip")
DUPLICATES_FOLDER = Path("_REVIEW") / "Duplicates"
DEFAULT_DESTINATION_NAME = "Sorted_Photos"
MANIFEST_NAME = "manifest.csv"
DATE_PATTERNS = (
    re.compile(r"(?<!\d)(20\d{2}|19\d{2})(\d{2})(\d{2})(?!\d)"),
    re.compile(r"(?<!\d)(20\d{2})[-_.](\d{2})[-_.](\d{2})(?!\d)"),
)


class SortError(ValueError):
    """A user-facing error. `code` and `params` let the UI translate the message."""

    def __init__(self, code: str, message: str, **params):
        super().__init__(message)
        self.code = code
        self.params = params


class Cancelled(Exception):
    pass


def list_files(source: Path) -> list[Path]:
    if not source.is_dir():
        raise SortError("source_missing", f"Folder not found: {source}", path=str(source))
    return sorted(
        p for p in source.rglob("*")
        if p.is_file() and p.name.lower() not in IGNORED
    )


def is_sticker(path: Path) -> bool:
    """Stickers and emojis (e.g. WhatsApp's `WhatsApp Stickers/` folder and `STK-…` files)."""
    if any(marker in part.lower() for part in path.parent.parts for marker in STICKER_MARKERS):
        return True
    name = path.name.lower()
    return path.suffix.lower() in PHOTOS and (
        name.startswith("stk-") or any(marker in name for marker in STICKER_MARKERS)
    )


def file_type(path: Path) -> str:
    if is_sticker(path):
        return "sticker"
    extension = path.suffix.lower()
    if extension in PHOTOS:
        return "photo"
    if extension in VIDEOS:
        return "video"
    return "other"


def file_date(path: Path) -> tuple[datetime, str]:
    """Return the file's date and where it came from: "name" or "mtime"."""
    for pattern in DATE_PATTERNS:
        match = pattern.search(path.name)
        if match:
            try:
                date = datetime(*map(int, match.groups()))
                if 1995 <= date.year <= datetime.now().year + 1:
                    return date, "name"
            except ValueError:
                pass
    return datetime.fromtimestamp(path.stat().st_mtime), "mtime"


def relative_folder(path: Path, date: datetime, mode: str, grouping: str) -> Path:
    parts = [TYPE_FOLDERS[file_type(path)]] if mode == "type_date" else []
    parts.append(f"{date:%Y}")
    if grouping in ("monthly", "daily"):
        parts.append(f"{date:%Y-%m}")
    if grouping == "daily":
        parts.append(f"{date:%Y-%m-%d}")
    return Path(*parts)


def validate_options(mode: str, grouping: str, duplicates: str) -> None:
    for name, value, allowed in (
        ("mode", mode, MODES),
        ("grouping", grouping, GROUPINGS),
        ("duplicates", duplicates, DUPLICATES),
    ):
        if value not in allowed:
            raise SortError("invalid_option", f"Invalid {name}: {value}", option=name, value=str(value))


def is_empty_folder(path: Path) -> bool:
    return not any(p.name != ".DS_Store" for p in path.iterdir())


def validate_paths(source: str | Path, destination: str | Path) -> tuple[Path, Path]:
    source_path = Path(source).expanduser().resolve()
    destination_path = Path(destination).expanduser().resolve()
    if not source_path.is_dir():
        raise SortError("source_missing", f"Source folder not found: {source_path}", path=str(source_path))
    if destination_path.is_relative_to(source_path):
        raise SortError("dest_inside_source", "The destination cannot be inside the source folder.")
    if source_path.is_relative_to(destination_path):
        raise SortError("dest_contains_source", "The destination cannot contain the source folder.")
    if destination_path.exists():
        if not destination_path.is_dir():
            raise SortError("dest_not_dir", f"The destination is not a folder: {destination_path}", path=str(destination_path))
        if not is_empty_folder(destination_path):
            raise SortError("dest_not_empty", "The destination folder already has files. Choose a new or empty folder.")
    return source_path, destination_path


def suggest_destination(folder: Path) -> Path:
    candidate, index = folder / DEFAULT_DESTINATION_NAME, 2
    while candidate.exists() and not (candidate.is_dir() and is_empty_folder(candidate)):
        candidate = folder / f"{DEFAULT_DESTINATION_NAME}_{index}"
        index += 1
    return candidate


def analyze(source: str | Path) -> dict:
    """Quick summary (without reading file contents) for the preview."""
    path = Path(source).expanduser().absolute()
    files = list_files(path)
    count, size = Counter(), Counter()
    months = {kind: Counter() for kind in TYPE_FOLDERS}
    undated = 0
    for file in files:
        kind = file_type(file)
        date, origin = file_date(file)
        count[kind] += 1
        size[kind] += file.stat().st_size
        months[kind][f"{date:%Y-%m}"] += 1
        undated += origin == "mtime"
    return {
        "source": str(path),
        "total": len(files),
        "bytes": sum(size.values()),
        "by_type": {kind: count[kind] for kind in TYPE_FOLDERS},
        "bytes_by_type": {kind: size[kind] for kind in TYPE_FOLDERS},
        "months": {kind: dict(sorted(c.items())) for kind, c in months.items()},
        "undated": undated,
    }


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def find_duplicates(files, notify, cancel=None):
    """Return (unique, [(duplicate, kept)]). Only files sharing a size are hashed."""
    sizes = {file: file.stat().st_size for file in files}
    size_count = Counter(sizes.values())
    candidates = sum(n for n in size_count.values() if n > 1)
    kept: dict[str, Path] = {}
    unique, duplicates, checked = [], [], 0
    for file in files:
        if size_count[sizes[file]] == 1:
            unique.append(file)
            continue
        if cancel and cancel.is_set():
            raise Cancelled
        digest = file_hash(file)
        checked += 1
        notify("hashing", checked, candidates, file.name)
        if digest in kept:
            duplicates.append((file, kept[digest]))
        else:
            kept[digest] = file
            unique.append(file)
    return unique, duplicates


_clonefile = None


def clone_file(source: Path, target: Path) -> bool:
    """Try an APFS copy-on-write clone: instant and uses no extra disk space."""
    global _clonefile
    if sys.platform != "darwin":
        return False
    if _clonefile is None:
        libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
        libc.clonefile.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32]
        _clonefile = libc.clonefile
    return _clonefile(os.fsencode(source), os.fsencode(target), 0) == 0


def copy_file(source: Path, target: Path) -> None:
    if not clone_file(source, target):
        shutil.copy2(source, target)


def available_path(folder: Path, name: str) -> Path:
    target, index = folder / name, 1
    while target.exists():
        path = Path(name)
        target = folder / f"{path.stem}_{index}{path.suffix}"
        index += 1
    return target


def sort_files(
    source: str | Path,
    destination: str | Path,
    mode: str = "date",
    grouping: str = "monthly",
    duplicates: str = "review",
    progress=None,
    cancel=None,
) -> dict:
    """Copy `source` into `destination` sorted by `mode`/`grouping`.

    `progress(phase, current, total, filename)` is called with phase "listing",
    "hashing" or "copying". Setting the `cancel` event stops the run early.
    """
    validate_options(mode, grouping, duplicates)
    source_path, destination_path = validate_paths(source, destination)
    notify = progress or (lambda *_: None)
    notify("listing", 0, 0, "")
    files = list_files(source_path)
    result = {
        "files": len(files),
        "copies": 0,
        "duplicates": 0,
        "duplicates_skipped": 0,
        "by_type": dict.fromkeys(TYPE_FOLDERS, 0),
        "bytes": 0,
        "destination": str(destination_path),
        "manifest": str(destination_path / MANIFEST_NAME),
        "cancelled": False,
    }
    try:
        unique, repeated = find_duplicates(files, notify, cancel)
    except Cancelled:
        result["cancelled"] = True
        return result

    tasks = [(file, None, "") for file in unique]
    rows = []
    if duplicates == "review":
        tasks += [(file, DUPLICATES_FOLDER, str(kept)) for file, kept in repeated]
    else:
        rows += [
            ["duplicate_skipped", file_type(f), str(f), "", str(kept)]
            for f, kept in repeated
        ]
        result["duplicates_skipped"] = len(repeated)

    destination_path.mkdir(parents=True, exist_ok=True)
    try:
        for index, (file, folder, kept) in enumerate(tasks, 1):
            if cancel and cancel.is_set():
                result["cancelled"] = True
                break
            kind = file_type(file)
            if folder is None:
                folder = relative_folder(file, file_date(file)[0], mode, grouping)
            copy = available_path(destination_path / folder, file.name)
            copy.parent.mkdir(parents=True, exist_ok=True)
            copy_file(file, copy)
            result["bytes"] += copy.stat().st_size
            if kept:
                result["duplicates"] += 1
                rows.append(["duplicate", kind, str(file), str(copy), kept])
            else:
                result["copies"] += 1
                result["by_type"][kind] += 1
                rows.append(["copied", kind, str(file), str(copy), ""])
            notify("copying", index, len(tasks), file.name)
    finally:
        with (destination_path / MANIFEST_NAME).open("w", newline="") as manifest:
            writer = csv.writer(manifest)
            writer.writerow(["action", "type", "source", "copy", "kept"])
            writer.writerows(rows)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source")
    parser.add_argument("destination")
    parser.add_argument("--mode", choices=MODES, default="date",
                        help="date: YEAR/... · type_date: Photos|Videos|Others/YEAR/...")
    parser.add_argument("--grouping", choices=GROUPINGS, default="monthly")
    parser.add_argument("--duplicates", choices=DUPLICATES, default="review")
    args = parser.parse_args()
    try:
        print(sort_files(args.source, args.destination, args.mode, args.grouping, args.duplicates))
    except SortError as error:
        parser.exit(1, f"error: {error}\n")
