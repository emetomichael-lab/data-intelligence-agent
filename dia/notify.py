"""Run health + failure reporting.

* logs/last_run.json   written after every run (status, stats, time)
* logs/ALERT.txt       created when a run fails, removed by the next successful run
* optional webhook     set DIA_ALERT_WEBHOOK to a Slack/Discord/Teams-compatible incoming-webhook URL.
                       Opt-in only. The message contains the status and counts, never credentials.
* health()             'stale' detection: no successful run within notifications.stale_after_hours
"""
from __future__ import annotations

import json
import logging
import os
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .util import iso, parse_iso, redact, utcnow

log = logging.getLogger("dia")


def record_run(root: Path, cfg: dict, status: str, stats: dict) -> None:
    logs = root / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    now = utcnow()
    prev = {}
    p = logs / "last_run.json"
    if p.is_file():
        try:
            prev = json.loads(p.read_text("utf-8"))
        except ValueError:
            prev = {}
    rec = {"finished_at": iso(now), "status": status, "stats": stats,
           "last_success_at": iso(now) if status == "ok" else prev.get("last_success_at"),
           "consecutive_failures": 0 if status == "ok" else prev.get("consecutive_failures", 0) + 1}
    p.write_text(json.dumps(rec, indent=2, default=str), encoding="utf-8")
    alert = logs / "ALERT.txt"
    if status == "ok":
        alert.unlink(missing_ok=True)
        return
    msg = (f"Data-Intelligence-Agent run FAILED at {iso(now)} (consecutive failures: {rec['consecutive_failures']}).\n"
           f"Notes: {'; '.join(stats.get('notes', [])) or 'see logs/agent.log'}\nRecovery: see README 'Recovery and maintenance'.\n")
    alert.write_text(redact(msg), encoding="utf-8")
    send_webhook(cfg, msg)


def send_webhook(cfg: dict, text: str) -> bool:
    url = os.environ.get(cfg.get("notifications", {}).get("webhook_env", "DIA_ALERT_WEBHOOK"))
    if not url or not url.startswith("https://"):
        return False
    try:
        body = json.dumps({"text": redact(text), "content": redact(text)}).encode()
        req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json", "User-Agent": "Data-Intelligence-Agent"})
        urllib.request.urlopen(req, timeout=15).read()
        return True
    except Exception as e:  # noqa: BLE001 - alerting must never crash the run
        log.warning("alert webhook failed: %s", e)
        return False


def health(root: Path, cfg: dict) -> dict:
    p = root / "logs" / "last_run.json"
    if not p.is_file():
        return {"state": "never-run", "detail": "no run recorded yet"}
    rec = json.loads(p.read_text("utf-8"))
    last_ok = parse_iso(rec.get("last_success_at"))
    limit = cfg.get("notifications", {}).get("stale_after_hours", 36)
    age = None if last_ok is None else (datetime.now(timezone.utc) - last_ok).total_seconds() / 3600
    if rec["status"] != "ok":
        return {"state": "failing", "detail": f"last run failed ({rec['consecutive_failures']} in a row)", "record": rec}
    if age is not None and age > limit:
        return {"state": "stale", "detail": f"last success {age:.0f}h ago (> {limit}h): the scheduler may not be running", "record": rec}
    return {"state": "healthy", "detail": f"last success {age:.1f}h ago", "record": rec}
