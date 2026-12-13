#!/usr/bin/env python3
"""Tidy Photos: a local web app to sort copies of your photos from the browser."""

import argparse
import json
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from photo_sorter import (
    SortError,
    analyze,
    is_empty_folder,
    sort_files,
    suggest_destination,
    validate_options,
    validate_paths,
)

HOST = "127.0.0.1"
STATIC = Path(__file__).resolve().parent / "static"
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/app.css": ("app.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
    "/i18n.js": ("i18n.js", "text/javascript; charset=utf-8"),
}
SUGGESTED_SOURCES = (Path.home() / "Pictures",)
PICKER_PROMPTS = {
    "source": "Choose the folder with your photos",
    "destination": "Choose where to create the sorted copies",
}


class Conflict(SortError):
    pass


class Job:
    """State of the background sort, shared between requests."""

    def __init__(self):
        self._lock = threading.Lock()
        self.cancel = threading.Event()
        self._state = {"status": "idle"}

    def state(self):
        with self._lock:
            return {**self._state, "now": time.time()}

    def _update(self, **changes):
        with self._lock:
            self._state.update(changes)

    def _progress(self, phase, current, total, filename=""):
        with self._lock:
            if self._state.get("phase") != phase:
                self._state["phase_started"] = time.time()
            self._state.update(phase=phase, current=current, total=total, file=filename)

    def start(self, source, destination, options):
        with self._lock:
            if self._state["status"] == "running":
                raise Conflict("busy", "A sort is already running.")
            self.cancel.clear()
            now = time.time()
            self._state = {
                "status": "running", "phase": "preparing", "current": 0, "total": 0,
                "file": "", "started": now, "phase_started": now,
            }
        threading.Thread(
            target=self._run, args=(source, destination, options), daemon=True
        ).start()

    def _run(self, source, destination, options):
        try:
            result = sort_files(
                source, destination, progress=self._progress, cancel=self.cancel, **options
            )
            status = "cancelled" if result["cancelled"] else "done"
            self._update(status=status, result=result, finished=time.time())
        except Exception as error:  # shown in the UI
            self._update(
                status="error", error=str(error), finished=time.time(),
                error_code=getattr(error, "code", None),
                error_params=getattr(error, "params", {}),
            )

    def destination(self):
        with self._lock:
            result = self._state.get("result")
            return result["destination"] if result else None


def field(data, name):
    value = data.get(name)
    if not isinstance(value, str) or not value.strip():
        raise SortError("field_missing", f'Missing field "{name}".', field=name)
    return value.strip()


def action_scan(job, data):
    summary = analyze(field(data, "source"))
    summary["suggested_destination"] = str(suggest_destination(Path(summary["source"]).parent))
    return summary


def action_check_destination(job, data):
    _, destination = validate_paths(field(data, "source"), field(data, "destination"))
    existing = destination
    while not existing.exists():
        existing = existing.parent
    return {"exists": destination.exists(), "free": shutil.disk_usage(existing).free}


def action_sort(job, data):
    options = {key: field(data, key) for key in ("mode", "grouping", "duplicates")}
    validate_options(**options)
    source, destination = field(data, "source"), field(data, "destination")
    validate_paths(source, destination)
    job.start(source, destination, options)
    return {"ok": True}


def action_cancel(job, data):
    job.cancel.set()
    return {"ok": True}


def action_open(job, data):
    destination = job.destination()
    if not destination or not Path(destination).is_dir():
        raise SortError("no_result", "There is no results folder to open yet.")
    subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", destination], check=False)
    return {"ok": True}


def action_pick(job, data):
    name = field(data, "field")
    if name not in PICKER_PROMPTS:
        raise SortError("invalid_field", "Invalid field.")
    if sys.platform != "darwin":
        raise SortError("picker_unsupported", "The folder picker is only available on macOS. Type the path instead.")
    # The prompt is fixed (not browser-supplied), so there is no injection risk.
    script = f'POSIX path of (choose folder with prompt "{PICKER_PROMPTS[name]}")'
    process = subprocess.run(
        ["osascript", "-e", "activate", "-e", script], capture_output=True, text=True
    )
    if process.returncode != 0:
        return {"path": None}
    path = Path(process.stdout.strip())
    if name == "destination" and not is_empty_folder(path):
        path = suggest_destination(path)
    return {"path": str(path)}


ACTIONS = {
    "/api/scan": action_scan,
    "/api/check-destination": action_check_destination,
    "/api/sort": action_sort,
    "/api/cancel": action_cancel,
    "/api/open-result": action_open,
    "/api/pick-folder": action_pick,
}


def default_values():
    source = next((p for p in SUGGESTED_SOURCES if p.is_dir()), None)
    return {"source": str(source) if source else ""}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def _send(self, status, body, content_type):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, data, status=200):
        body = json.dumps(data, ensure_ascii=False).encode()
        self._send(status, body, "application/json; charset=utf-8")

    def _error(self, code, message, status=400, params=None):
        self._json({"error": message, "code": code, "params": params or {}}, status)

    def _is_local_request(self):
        # Stops other web pages open in the browser from using the API (DNS rebinding / CSRF).
        hosts = self.server.hosts
        origin = self.headers.get("Origin")
        return self.headers.get("Host") in hosts and (
            origin is None or origin.removeprefix("http://") in hosts
        )

    def do_GET(self):
        if not self._is_local_request():
            return self._error("forbidden", "Request not allowed.", 403)
        path = urlparse(self.path).path
        if path in STATIC_FILES:
            name, content_type = STATIC_FILES[path]
            return self._send(200, (STATIC / name).read_bytes(), content_type)
        if path == "/api/status":
            return self._json(self.server.job.state())
        if path == "/api/defaults":
            return self._json(default_values())
        self._error("not_found", "Not found.", 404)

    def do_POST(self):
        if not self._is_local_request():
            return self._error("forbidden", "Request not allowed.", 403)
        if self.headers.get_content_type() != "application/json":
            return self._error("json_required", "JSON expected.", 415)
        action = ACTIONS.get(urlparse(self.path).path)
        if not action:
            return self._error("not_found", "Not found.", 404)
        try:
            length = int(self.headers.get("Content-Length", 0))
            data = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(data, dict):
                raise SortError("bad_request", "Invalid request.")
            self._json(action(self.server.job, data))
        except Conflict as error:
            self._error(error.code, str(error), 409, error.params)
        except SortError as error:
            self._error(error.code, str(error), params=error.params)
        except (ValueError, OSError) as error:
            self._error("error", str(error))


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, port):
        super().__init__((HOST, port), Handler)
        self.hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
        self.job = Job()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = parser.parse_args()
    try:
        server = Server(args.port)
    except OSError:
        sys.exit(f"Port {args.port} is in use. Try --port {args.port + 1}.")
    url = f"http://127.0.0.1:{args.port}"
    print(f"Tidy Photos running at {url}  (Ctrl+C to quit)")
    if not args.no_browser:
        threading.Timer(0.5, webbrowser.open, args=(url,)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nBye.")


if __name__ == "__main__":
    main()
