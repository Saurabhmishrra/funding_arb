"""Local live view. Polls the venues on a fixed cadence and serves the dashboard.

Unlike the published page, this one is not a snapshot: a background thread rescans
every --interval seconds and the browser reloads whenever the scan id changes.
Scans are held in memory and NOT written to snapshots/ — at a 60s cadence that
would be roughly half a gigabyte a day. The hourly launchd collector stays the
sole owner of persisted history, which is what the persistence panel reads.
"""
from __future__ import annotations

import argparse
import json
import threading
import time
import traceback
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import make_dashboard
from funding_arb.calibrate import CalibrationError, calibrate
from funding_arb.cli import ADAPTERS, collect
from funding_arb.normalize import apply_class_map, build_class_map
from funding_arb.pairs import enumerate_pairs
from funding_arb.rank import rank
from funding_arb.store import row_to_record

_state: dict = {"data": None, "html": None, "error": None, "scans": 0}
_lock = threading.Lock()


def scan_once(hold_days: float, min_oi: float) -> dict:
    quotes, references, failed, ref_failed = collect(ADAPTERS(), strict=False)
    if not quotes:
        raise RuntimeError(f"no venue returned data (failed: {', '.join(failed) or 'none'})")
    quotes = apply_class_map(quotes, build_class_map(quotes))
    report = calibrate(quotes, references)          # raises on unit drift
    ranked = rank(enumerate_pairs(quotes), hold_days=hold_days, min_oi_usd=min_oi,
                  now_ms=int(time.time() * 1000))
    run_id = uuid.uuid4().hex[:12]
    records = [row_to_record(r, run_id) for r in ranked]
    status = {"run_id": run_id, "ts": time.time(), "state": "ok",
              "failed_venues": failed, "reference_failed_venues": ref_failed,
              "hold_days": hold_days, "min_oi_usd": min_oi,
              "rows": len(records),
              "calibration_warnings": list(getattr(report, "failures", ()) or ()),
              "calibration_skipped": list(getattr(report, "skipped", ()) or ())}
    return make_dashboard.build_data(live=records, live_status=status)


def loop(interval: float, hold_days: float, min_oi: float) -> None:
    while True:
        started = time.time()
        try:
            data = scan_once(hold_days, min_oi)
            html = make_dashboard.render(data)
            with _lock:
                _state.update(data=data, html=html, error=None, scans=_state["scans"] + 1)
            print(f"[{time.strftime('%H:%M:%S')}] scan {_state['scans']}: "
                  f"{data['passing']}/{data['total_rows']} passing "
                  f"({time.time() - started:.1f}s)", flush=True)
        except CalibrationError as exc:
            with _lock:
                _state["error"] = f"calibration refused this scan: {exc}"
            print(f"[{time.strftime('%H:%M:%S')}] CALIBRATION ABORT", flush=True)
        except Exception as exc:  # keep serving the last good scan
            with _lock:
                _state["error"] = f"{type(exc).__name__}: {exc}"
            print(f"[{time.strftime('%H:%M:%S')}] scan failed: {exc}", flush=True)
            traceback.print_exc()
        time.sleep(max(5.0, interval - (time.time() - started)))


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype):
        raw = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        with _lock:
            html, data, err, scans = _state["html"], _state["data"], _state["error"], _state["scans"]
        if self.path.startswith("/api/data"):
            if data is None:
                return self._send(503, json.dumps({"error": err or "first scan in flight"}),
                                  "application/json")
            return self._send(200, json.dumps(data), "application/json")
        if html is None:
            msg = err or "Running the first scan — this takes a few seconds."
            return self._send(503, f"<meta http-equiv=refresh content=3>"
                                   f"<body style='font:14px system-ui;padding:40px'>{msg}</body>",
                              "text/html; charset=utf-8")
        return self._send(200, html, "text/html; charset=utf-8")

    def log_message(self, *a):  # keep the console to scan lines only
        pass


def main() -> int:
    p = argparse.ArgumentParser(prog="serve-live")
    p.add_argument("--port", type=int, default=8787)
    p.add_argument("--interval", type=float, default=60.0,
                   help="seconds between venue scans (default 60)")
    p.add_argument("--hold-days", type=float, default=7.0)
    p.add_argument("--min-oi", type=float, default=250_000.0)
    a = p.parse_args()
    if a.interval < 15:
        p.error("--interval below 15s risks venue rate limits (Variational allows 10 req/10s)")

    threading.Thread(target=loop, args=(a.interval, a.hold_days, a.min_oi), daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", a.port), Handler)
    print(f"live view  http://127.0.0.1:{a.port}   rescanning every {a.interval:g}s   ctrl-C to stop",
          flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
