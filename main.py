#!/usr/bin/env python3
"""Meridian HTTP server for Google Cloud Run with GitHub Actions pre-synthesized sync.

- Checks the pre-built GitHub edition (raw.githubusercontent.com/navzak/meridian-news/main/data/latest.json)
  first so Cloud Run Starter Tier delivers Gemini-synthesized 6:45 AM & 9:00 PM IST briefs
  instantly with ZERO secrets stored inside Cloud Run.
- Falls back cleanly to running local fetch_brief.run_fetch() if GitHub is unreachable or stale.
- Runs a background scheduler aligned to 06:15 & 20:40 IST (ready ahead of 06:45 AM & 09:00 PM IST).
- Zero third-party dependencies (stdlib only).
"""
from __future__ import annotations

import datetime as dt
import functools
import http.server
import json
import mimetypes
import os
import pathlib
import socketserver
import sys
import threading
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_brief  # noqa: E402

DATA_FILE = ROOT / "data" / "latest.json"
REMOTE_LATEST_URL = os.environ.get(
    "MERIDIAN_REMOTE_LATEST_URL",
    "https://raw.githubusercontent.com/navzak/meridian-news/main/data/latest.json",
).strip()
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
_REFRESH_LOCK = threading.Lock()
_LAST_ATTEMPT_TS = 0.0
_LAST_REMOTE_CHECK_TS = 0.0

mimetypes.add_type("application/manifest+json", ".webmanifest")
mimetypes.add_type("application/javascript; charset=utf-8", ".js")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("application/json; charset=utf-8", ".json")


def _load_latest() -> dict:
    if not DATA_FILE.exists():
        return {"edition_id": "", "articles": [], "story_count": 0}
    try:
        return json.loads(DATA_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"edition_id": "", "articles": [], "story_count": 0}


def _is_stale(payload: dict) -> bool:
    if not payload.get("articles"):
        return True
    _, _, current_edition_id = fetch_brief.latest_edition_boundary(dt.datetime.now(IST))
    return payload.get("edition_id") != current_edition_id


def _should_adopt_remote(local: dict, remote: dict) -> bool:
    if not remote or not remote.get("articles"):
        return False
    r_ed = remote.get("edition_id") or ""
    l_ed = local.get("edition_id") or ""
    if r_ed > l_ed:
        return True
    if r_ed == l_ed:
        r_ai = int(remote.get("ai_synthesized_count") or 0)
        l_ai = int(local.get("ai_synthesized_count") or 0)
        if r_ai > l_ai:
            return True
        if (remote.get("generated_at_ist") or "") > (local.get("generated_at_ist") or ""):
            return True
    return False


def _pull_remote_latest(local: dict, force: bool = False) -> dict | None:
    global _LAST_REMOTE_CHECK_TS
    if not REMOTE_LATEST_URL:
        return None
    now_ts = time.time()
    # Check GitHub at most once per 90 seconds unless forced
    if not force and (now_ts - _LAST_REMOTE_CHECK_TS) < 90:
        return None
    _LAST_REMOTE_CHECK_TS = now_ts
    try:
        # Cache-bust GitHub raw CDN cleanly
        sep = "&" if "?" in REMOTE_LATEST_URL else "?"
        url = f"{REMOTE_LATEST_URL}{sep}t={int(now_ts)}"
        req = urllib.request.Request(url, headers={"User-Agent": "MeridianServer/2.0"})
        with urllib.request.urlopen(req, timeout=8) as resp:
            remote = json.loads(resp.read(3_000_000).decode("utf-8"))
        if _should_adopt_remote(local, remote):
            DATA_FILE.parent.mkdir(parents=True, exist_ok=True)
            DATA_FILE.write_text(json.dumps(remote, ensure_ascii=False), encoding="utf-8")
            print(
                f"[meridian] synced remote GitHub edition {remote.get('edition_id')} "
                f"(ai={remote.get('ai_synthesized_count', 0)}, count={remote.get('story_count', 0)})",
                flush=True,
            )
            try:
                m_url = REMOTE_LATEST_URL.replace("data/latest.json", "data/markets.json")
                m_sep = "&" if "?" in m_url else "?"
                m_req = urllib.request.Request(f"{m_url}{m_sep}t={int(now_ts)}", headers={"User-Agent": "MeridianServer/2.0"})
                with urllib.request.urlopen(m_req, timeout=6) as m_resp:
                    m_raw = m_resp.read(200_000)
                (ROOT / "data" / "markets.json").write_bytes(m_raw)
            except Exception:
                pass
            return remote
    except Exception as exc:
        print(f"[meridian] remote sync skipped: {exc}", flush=True)
    return None


def refresh_if_needed(force: bool = False) -> dict:
    global _LAST_ATTEMPT_TS
    payload = _load_latest()

    # Always check GitHub Actions' pre-synthesized edition first (fast & carries AI synthesis!)
    remote = _pull_remote_latest(payload, force=force)
    if remote is not None:
        payload = remote
        if not _is_stale(payload) and int(payload.get("ai_synthesized_count") or 0) > 0:
            return payload

    # Keep current AI-synthesized edition intact when Cloud Run itself has no GEMINI_API_KEY
    if (
        not _is_stale(payload)
        and int(payload.get("ai_synthesized_count") or 0) > 0
        and not (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY"))
    ):
        return payload

    now_ts = time.time()
    if not force and not _is_stale(payload):
        return payload
    # Throttle local fallback retries to once per 2 minutes unless forced
    if not force and (now_ts - _LAST_ATTEMPT_TS) < 120:
        return payload
    if not _REFRESH_LOCK.acquire(blocking=False):
        return payload
    try:
        _LAST_ATTEMPT_TS = now_ts
        return fetch_brief.run_fetch(lookback_hours=18)
    except Exception as exc:
        print(f"[meridian] refresh error: {exc}", flush=True)
        return payload
    finally:
        _REFRESH_LOCK.release()


def _seconds_until_next_edition() -> float:
    now = dt.datetime.now(IST)
    candidates = [
        now.replace(hour=5, minute=45, second=15, microsecond=0),
        now.replace(hour=20, minute=10, second=15, microsecond=0),
        (now + dt.timedelta(days=1)).replace(hour=5, minute=45, second=15, microsecond=0),
    ]
    future = [c for c in candidates if c > now]
    return max(30.0, (min(future) - now).total_seconds())


def _scheduler_loop() -> None:
    time.sleep(2)
    refresh_if_needed(force=False)
    while True:
        wait_s = _seconds_until_next_edition()
        print(f"[meridian] next auto-refresh in {int(wait_s // 60)} min", flush=True)
        time.sleep(wait_s)
        refresh_if_needed(force=False)


class MeridianHandler(http.server.SimpleHTTPRequestHandler):
    def do_GET(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path == "/healthz":
            self._send_bytes(200, "text/plain; charset=utf-8", b"ok")
            return
        if clean_path == "/api/brief":
            force = "force=1" in self.path
            data = refresh_if_needed(force=force)
            self._send_bytes(
                200,
                "application/json; charset=utf-8",
                json.dumps(data, ensure_ascii=False).encode("utf-8"),
            )
            return
        if clean_path == "/favicon.ico":
            self.path = "/icons/apple-touch-icon.png"
        super().do_GET()

    def _send_bytes(self, code: int, ctype: str, body: bytes) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def end_headers(self) -> None:
        clean_path = self.path.split("?", 1)[0]
        if clean_path in ("/", "/index.html", "/sw.js", "/manifest.webmanifest") or clean_path.startswith("/data/"):
            self.send_header("Cache-Control", "no-cache, must-revalidate")
        elif clean_path.startswith(("/assets/", "/icons/")):
            self.send_header("Cache-Control", "public, max-age=86400")
        self.send_header("X-Content-Type-Options", "nosniff")
        super().end_headers()

    def log_message(self, format: str, *args) -> None:
        print(f"[meridian] {self.address_string()} - {format % args}", flush=True)


class ThreadedTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    threading.Thread(target=_scheduler_loop, daemon=True).start()
    handler = functools.partial(MeridianHandler, directory=str(ROOT))
    server = ThreadedTCPServer(("0.0.0.0", port), handler)
    print(f"[meridian] serving {ROOT} on 0.0.0.0:{port} (GitHub sync + 06:15/20:40 IST fallback)", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
