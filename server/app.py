"""Zero-dependency Python HTTP + SSE server for the Naval Warfare Simulation."""

from __future__ import annotations

import json
import mimetypes
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlparse

from sim.catalog import load_catalog
from sim.engine import SimulationEngine
from sim.scenario_loader import list_scenarios, load_scenario


class SimRuntime:
    """Owns the active SimulationEngine and runs its real-time ticker thread."""

    def __init__(self, base_dir: Path, initial_scenario: str = "strait_intercept") -> None:
        self.base_dir = base_dir
        self.data_dir = base_dir / "data"
        self.web_dir = base_dir / "web"
        self.catalog = load_catalog(self.data_dir)
        self._lock = threading.RLock()
        self.engine: SimulationEngine = load_scenario(self.data_dir, initial_scenario, seed=42)
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._tick_loop, daemon=True)
        self._thread.start()

    def _tick_loop(self) -> None:
        last = time.monotonic()
        while not self._stop_event.is_set():
            now = time.monotonic()
            dt = now - last
            last = now
            with self._lock:
                self.engine.advance_realtime(dt)
            time.sleep(0.05)

    def reload_scenario(self, scenario_id: str, seed: Optional[int] = None) -> dict:
        with self._lock:
            self.engine = load_scenario(self.data_dir, scenario_id, seed=seed if seed is not None else int(time.time()) % 100000)
            return self.engine.get_snapshot(truth=False)

    def get_snapshot(self, truth: bool = False) -> dict:
        with self._lock:
            return self.engine.get_snapshot(truth=truth)

    def execute_command(self, cmd: dict) -> dict:
        with self._lock:
            return self.engine.execute_command(cmd)

    def stop(self) -> None:
        self._stop_event.set()


def make_handler(runtime: SimRuntime):
    class NavalSimHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args) -> None:
            # Keep terminal quiet except startup / errors
            return

        def _send_json(self, payload: dict, status: int = 200) -> None:
            body = json.dumps(payload).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json_body(self) -> dict:
            length = int(self.headers.get("Content-Length", "0"))
            if length <= 0:
                return {}
            raw = self.rfile.read(length)
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            if path == "/api/health":
                self._send_json({"ok": True})
                return

            if path == "/api/scenarios":
                self._send_json({"scenarios": list_scenarios(runtime.data_dir)})
                return

            if path == "/api/catalog":
                self._send_json(runtime.catalog.summary())
                return

            if path == "/api/state":
                truth = qs.get("truth", ["0"])[0] in ("1", "true", "True")
                self._send_json(runtime.get_snapshot(truth=truth))
                return

            if path == "/api/stream":
                truth = qs.get("truth", ["0"])[0] in ("1", "true", "True")
                self.send_response(HTTPStatus.OK)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                try:
                    while not runtime._stop_event.is_set():
                        snap = runtime.get_snapshot(truth=truth)
                        chunk = f"data: {json.dumps(snap)}\n\n".encode("utf-8")
                        self.wfile.write(chunk)
                        self.wfile.flush()
                        time.sleep(0.25)
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                    return
                return

            # Static files from web/
            rel = "index.html" if path in ("/", "") else path.lstrip("/")
            file_path = (runtime.web_dir / rel).resolve()
            if not str(file_path).startswith(str(runtime.web_dir.resolve())) or not file_path.is_file():
                self.send_error(HTTPStatus.NOT_FOUND, "Not Found")
                return
            mime, _ = mimetypes.guess_type(str(file_path))
            data = file_path.read_bytes()
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            try:
                body = self._read_json_body()
            except Exception as exc:
                self._send_json({"ok": False, "error": f"Invalid JSON: {exc}"}, status=400)
                return

            if path == "/api/command":
                res = runtime.execute_command(body)
                self._send_json(res, status=200 if res.get("ok", False) else 400)
                return

            if path == "/api/load_scenario":
                sid = body.get("scenario_id", "strait_intercept")
                try:
                    snap = runtime.reload_scenario(sid)
                    self._send_json({"ok": True, "snapshot": snap})
                except FileNotFoundError as exc:
                    self._send_json({"ok": False, "error": str(exc)}, status=404)
                return

            self.send_error(HTTPStatus.NOT_FOUND, "Unknown endpoint")

    return NavalSimHandler


def create_server(base_dir: Path, host: str = "127.0.0.1", port: int = 8765, initial_scenario: str = "strait_intercept"):
    runtime = SimRuntime(base_dir=base_dir, initial_scenario=initial_scenario)
    server = ThreadingHTTPServer((host, port), make_handler(runtime))
    server.daemon_threads = True
    return server, runtime
