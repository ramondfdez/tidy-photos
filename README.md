# Tidy Photos

A local web app that sorts your photos, videos and other files into tidy folders by date.
**It never moves or deletes your originals**: it only reads them and writes sorted
copies into a new folder.

The interface is available in **English** and **Spanish** (switch with the EN/ES toggle
in the top bar; it defaults to your browser language).

## Requirements

- macOS (the folder picker and "Show in Finder" use `osascript`/`open`; on other systems
  you can type paths by hand).
- Python 3.10+. No external dependencies.

## Quick start

```bash
git clone https://github.com/ramondfdez/tidy-photos.git
cd tidy-photos
./start.sh                # opens http://127.0.0.1:8765
```

Or run it directly: `python3 app.py --port 9000 --no-browser`.

## How it works

A 4-step wizard:

1. **Source**: choose a folder (with the macOS picker or by typing the path) and analyze
   it: you get the number of photos, videos and other files, their size, and a chart per year.
2. **Organization**: choose how to sort, with a live preview of the resulting folders:
   - **By type and date**: `Photos/`, `Videos/`, `Stickers/` and `Others/`, and inside each one by date.
   - **By date only**: everything together, by date.
   - Group dates by **year**, **year and month**, or **year, month and day**.
   - Exact duplicates: set them aside in `_REVIEW/Duplicates` or don't copy them.
3. **Destination**: a new or empty folder (free disk space is checked).
4. **Sort**: live progress, estimated time left, and a cancel button.

Every run writes a `manifest.csv` recording where each copy came from.

Dates are read from the file name (`IMG_20240315_…`, `2024-03-15 …`) and fall back to the
file's modification date. Duplicates are detected by SHA-256, hashing only files that
share the same size.

Stickers and emojis (anything in a folder with "sticker" or "emoji" in its name, such as
WhatsApp's `WhatsApp Stickers/`, or image files named `STK-…`) get their own `Stickers/`
folder so they don't clutter your photos.

On macOS with APFS, copies are made with copy-on-write clones: they are near-instant and use
almost no extra disk space (a 50 GB library sorts in seconds). Elsewhere it falls back to a
regular copy.

## Command line

The sorting engine can be used without the UI:

```bash
python3 photo_sorter.py SOURCE DESTINATION \
  --mode type_date --grouping monthly --duplicates review
```

- `--mode`: `date` (default) or `type_date`.
- `--grouping`: `yearly`, `monthly` (default) or `daily`.
- `--duplicates`: `review` (default) or `skip`.

## Project layout

- `app.py`: local server and JSON API.
- `photo_sorter.py`: sorting engine (also a CLI).
- `static/`: web UI (plain HTML, CSS and JS; translations live in `static/i18n.js`).
- `test_photo_sorter.py`: tests.
- `start.sh`: launcher.

## Safety

- The server listens only on `127.0.0.1` and validates the `Host` and `Origin` headers.
- Originals are only opened for reading. The destination cannot be inside the source
  folder, nor contain it, and must be empty.
- A full run may need free space roughly equal to the size of the source when files cannot
  be cloned (different volume or non-APFS), since files are copied rather than moved.

## Tests

```bash
python3 -m unittest
```

## Adding a language

Add a new dictionary to `MESSAGES` (and a button to the language toggle) in
`static/i18n.js`. Missing keys fall back to English.
