"""Loopback-only viewer for saved and live Decrypto games."""

import json
import os
import re
import threading
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from step_test import run_test

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"
VIEWER = ROOT / "viewer"
RUN_ID = re.compile(r"^step_test_\d{8}_\d{6}_\d{6}$")


class TestServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address):
        self.run_lock = threading.Lock()
        self.active_id = None
        super().__init__(address, TestHandler)

    def live_run(self):
        if self.active_id:
            return self.active_id
        for path in sorted(RESULTS.glob("step_test_*/step_test.json"), reverse=True):
            try:
                if time.time() - path.stat().st_mtime < 300 and json.loads(path.read_text()).get("status") == "running":
                    return path.parent.name
            except (OSError, ValueError):
                continue
        return None


class TestHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(VIEWER), **kwargs)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        super().end_headers()

    def list_directory(self, path):
        self.send_error(404)
        return None

    def send_json(self, value, status=200):
        content = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def snapshot(self, run_id):
        if not RUN_ID.fullmatch(run_id):
            raise FileNotFoundError
        path = RESULTS / run_id / "step_test.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        return {
            "id": run_id,
            "saved_at": datetime.fromtimestamp(path.stat().st_mtime, ZoneInfo("Asia/Tehran")).isoformat(),
            "active": self.server.live_run() == run_id,
            "data": data,
        }

    def do_GET(self):
        route = urlsplit(self.path).path
        if route == "/api/config":
            self.send_json({
                "model": os.getenv("LLM_MODEL_NAME", ""),
                "eve_model": os.getenv("EVE_MODEL_NAME", "gpt-6-luna"),
                "embedding_model": "text-embedding-3-small",
                "base_url": os.getenv("LLM_BASE_URL", ""),
                "active_id": self.server.live_run(),
                "configured": bool(os.getenv("LLM_API_KEY") and os.getenv("LLM_BASE_URL")),
            })
            return
        if route == "/api/runs":
            runs = []
            for path in sorted(RESULTS.glob("step_test_*/step_test.json"), reverse=True):
                try:
                    record = self.snapshot(path.parent.name)
                except (FileNotFoundError, ValueError):
                    continue
                data = record["data"]
                runs.append({key: record[key] for key in ("id", "saved_at", "active")} | {
                    "status": data.get("status"), "models": data.get("models"), "result": data.get("result"), "agent_mode": data.get("agent_mode", "llm"), "round_count": sum(bool(item.get("result")) for item in data["rounds"]) if "rounds" in data else (data.get("result") or {}).get("turns", 0)
                })
            self.send_json({"runs": runs, "active_id": self.server.live_run()})
            return
        if route.startswith("/api/runs/"):
            try:
                record = self.snapshot(route.removeprefix("/api/runs/"))
            except (FileNotFoundError, ValueError):
                self.send_json({"error": "Test not found."}, 404)
                return
            self.send_json(record)
            return
        if route.startswith("/api/"):
            self.send_json({"error": "Not found."}, 404)
            return
        if route in ("/recorded-example.html", "/step-test-preview.html", "/latest-game.html"):
            path = ROOT / "game_transcripts" / route.lstrip("/")
            if not path.is_file():
                self.send_error(404)
                return
            content = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return
        if route != "/" and not (VIEWER / route.lstrip("/")).resolve().is_relative_to(VIEWER):
            self.send_error(404)
            return
        super().do_GET()

    def do_POST(self):
        origin = self.headers.get("Origin")
        if origin and origin != "http://" + self.headers.get("Host", ""):
            self.send_json({"error": "Only same-origin requests are accepted."}, 403)
            return
        if urlsplit(self.path).path != "/api/tests":
            self.send_json({"error": "Not found."}, 404)
            return
        if self.headers.get("Content-Type", "").split(";")[0] != "application/json":
            self.send_json({"error": "Expected application/json."}, 415)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length < 1 or length > 4096:
                raise ValueError
            value = json.loads(self.rfile.read(length))
            model = value.get("model", os.getenv("LLM_MODEL_NAME", "")).strip()
            eve = value.get("eve_model", "gpt-6-luna").strip()
            seed = int(value.get("seed", 0))
            rounds = int(value.get("rounds", 8))
            agent_mode = value.get("agent_mode", "llm")
            if not model or not eve or len(model) > 160 or len(eve) > 160 or not 0 <= seed < 2**32 or not 1 <= rounds <= 8 or agent_mode not in ("llm", "embedding"):
                raise ValueError
        except (ValueError, TypeError, AttributeError):
            self.send_json({"error": "Provide valid model names and a seed between 0 and 4294967295."}, 400)
            return
        if not os.getenv("LLM_API_KEY") or not os.getenv("LLM_BASE_URL"):
            self.send_json({"error": "Configure LLM_API_KEY and LLM_BASE_URL in the local .env file."}, 400)
            return
        if self.server.live_run() or not self.server.run_lock.acquire(blocking=False):
            self.send_json({"error": "A test is already running.", "active_id": self.server.active_id}, 409)
            return
        run_id = "step_test_" + datetime.now(ZoneInfo("Asia/Tehran")).strftime("%Y%m%d_%H%M%S_%f")
        self.server.active_id = run_id
        ready = threading.Event()

        def execute():
            try:
                run_test(eve_model=eve, seed=seed, model_name=model, output_dir=RESULTS / run_id, on_update=ready.set, max_rounds=rounds, agent_mode=agent_mode, embedding_model=model)
            except Exception as error:
                print(f"Test {run_id} stopped: {type(error).__name__}", flush=True)
            finally:
                ready.set()
                self.server.active_id = None
                self.server.run_lock.release()

        threading.Thread(target=execute, daemon=True).start()
        ready.wait(timeout=2)
        self.send_json({"id": run_id}, 202)


def serve(port=8765):
    load_dotenv(ROOT / ".env")
    with TestServer(("127.0.0.1", port)) as server:
        print(f"DR soleymani lab: http://127.0.0.1:{port}", flush=True)
        print("Saved runs are available immediately. New games start only from Run game.", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    serve()
