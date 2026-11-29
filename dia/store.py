"""Persistent discovery history (SQLite). Drives duplicate detection, query
rotation and the weekly/monthly reports."""
from __future__ import annotations

import json
import sqlite3
from datetime import timedelta
from pathlib import Path

from .util import days_since, iso, utcnow

SCHEMA = """
CREATE TABLE IF NOT EXISTS repos(
  full_name TEXT PRIMARY KEY, url TEXT, category TEXT, description TEXT, language TEXT,
  license TEXT, stars INTEGER, created_at TEXT, pushed_at TEXT,
  first_seen TEXT, last_seen TEXT,
  score INTEGER, classification TEXT, status TEXT,
  last_evaluated TEXT, evaluated_pushed_at TEXT, evaluated_release TEXT,
  download_path TEXT, downloaded_at TEXT);
CREATE TABLE IF NOT EXISTS evaluations(
  id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT, run_id INTEGER, evaluated_at TEXT,
  score INTEGER, classification TEXT, category TEXT, decision TEXT, reason TEXT, summary_json TEXT);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, started_at TEXT, finished_at TEXT, status TEXT, stats_json TEXT);
CREATE TABLE IF NOT EXISTS backlog(
  full_name TEXT PRIMARY KEY, meta_json TEXT, hint TEXT, added_at TEXT, priority REAL);
CREATE TABLE IF NOT EXISTS repo_meta(
  full_name TEXT PRIMARY KEY, meta_json TEXT, saved_at TEXT);
CREATE TABLE IF NOT EXISTS classification_log(
  id INTEGER PRIMARY KEY AUTOINCREMENT, full_name TEXT, at TEXT, run_id INTEGER, rubric INTEGER,
  old_decision TEXT, new_decision TEXT, old_score INTEGER, new_score INTEGER, old_level TEXT, new_level TEXT,
  old_confidence TEXT, new_confidence TEXT, reason TEXT);
CREATE TABLE IF NOT EXISTS queries(
  qid TEXT PRIMARY KEY, category TEXT, last_run_at TEXT, last_count INTEGER, last_error TEXT);
"""


class Store:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self._migrate()

    def _migrate(self):
        cols = {r["name"] for r in self.db.execute("PRAGMA table_info(repos)")}
        for name, ddl in (("rubric", "INTEGER DEFAULT 0"), ("relevance", "TEXT"), ("kind", "TEXT"), ("confidence", "TEXT"), ("decision", "TEXT")):
            if name not in cols:
                self.db.execute(f"ALTER TABLE repos ADD COLUMN {name} {ddl}")
        self.db.commit()

    def close(self):
        self.db.commit()
        self.db.close()

    # ------------------------------------------------------------------ runs
    def start_run(self) -> int:
        cur = self.db.execute("INSERT INTO runs(started_at,status) VALUES(?,?)", (iso(utcnow()), "running"))
        self.db.commit()
        return cur.lastrowid

    def finish_run(self, run_id: int, status: str, stats: dict):
        self.db.execute("UPDATE runs SET finished_at=?,status=?,stats_json=? WHERE id=?",
                        (iso(utcnow()), status, json.dumps(stats), run_id))
        self.db.commit()

    # --------------------------------------------------------------- queries
    def order_queries(self, qids: list[str]) -> list[str]:
        """Least-recently-run first, so every query is eventually covered."""
        seen = {r["qid"]: r["last_run_at"] or "" for r in self.db.execute("SELECT qid,last_run_at FROM queries")}
        return sorted(qids, key=lambda q: (seen.get(q, ""), q))

    def record_query(self, qid: str, category: str, count: int, error: str | None = None):
        self.db.execute(
            "INSERT INTO queries(qid,category,last_run_at,last_count,last_error) VALUES(?,?,?,?,?) "
            "ON CONFLICT(qid) DO UPDATE SET last_run_at=excluded.last_run_at,last_count=excluded.last_count,last_error=excluded.last_error",
            (qid, category, iso(utcnow()), count, error))
        self.db.commit()

    # ----------------------------------------------------------------- repos
    def get_repo(self, full_name: str):
        return self.db.execute("SELECT * FROM repos WHERE full_name=?", (full_name.lower(),)).fetchone()

    def classify_candidate(self, full_name: str, pushed_at: str | None, meaningful_days: float,
                           latest_release: str | None = None, stars: int = 0, established_stars: int = 10**9,
                           rubric: int = 0) -> tuple[str, str]:
        """Returns (action, reason): action in new | updated | retry | duplicate."""
        row = self.get_repo(full_name)
        if row is None:
            return "new", "never seen before"
        self.db.execute("UPDATE repos SET last_seen=? WHERE full_name=?", (iso(utcnow()), full_name.lower()))
        if (row["rubric"] or 0) < rubric:
            return "retry", f"re-scoring under rubric v{rubric} (was v{row['rubric'] or 1})"
        if row["status"] in ("deferred", "download_failed"):
            return "retry", f"previous status was {row['status']}"
        if latest_release and row["evaluated_release"] and latest_release != row["evaluated_release"]:
            return "updated", f"new release {latest_release} (was {row['evaluated_release']})"
        a, b = pushed_at, row["evaluated_pushed_at"]
        if stars >= established_stars:
            return "duplicate", "established project: re-evaluated only when a new release is published"
        if a and b:
            delta = (days_since(b, None) or 0) - (days_since(a, None) or 0)
            if delta >= meaningful_days:
                return "updated", f"pushed {delta:.0f} days after last evaluation"
        return "duplicate", "already evaluated; no meaningful update"

    def upsert_repo(self, meta: dict, category: str, ev_total: int, classification: str, status: str,
                    release: str | None, download_path: str | None = None, relevance: str | None = None,
                    rubric: int = 0, kind: str | None = None, confidence: str | None = None, decision: str | None = None):
        now = iso(utcnow())
        fn = meta["full_name"].lower()
        old = self.get_repo(fn)
        lic = (meta.get("license") or {}).get("spdx_id")
        self.db.execute(
            "INSERT INTO repos(full_name,url,category,description,language,license,stars,created_at,pushed_at,"
            "first_seen,last_seen,score,classification,status,last_evaluated,evaluated_pushed_at,evaluated_release,download_path,downloaded_at,rubric,relevance,kind,confidence,decision) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(full_name) DO UPDATE SET category=excluded.category,description=excluded.description,language=excluded.language,"
            "license=excluded.license,stars=excluded.stars,pushed_at=excluded.pushed_at,last_seen=excluded.last_seen,score=excluded.score,"
            "classification=excluded.classification,status=excluded.status,last_evaluated=excluded.last_evaluated,"
            "evaluated_pushed_at=excluded.evaluated_pushed_at,evaluated_release=excluded.evaluated_release,"
            "download_path=COALESCE(excluded.download_path,repos.download_path),downloaded_at=COALESCE(excluded.downloaded_at,repos.downloaded_at),rubric=excluded.rubric,relevance=excluded.relevance,kind=excluded.kind,confidence=excluded.confidence,decision=excluded.decision",
            (fn, meta["html_url"], category, meta.get("description"), meta.get("language"), lic,
             meta.get("stargazers_count"), meta.get("created_at"), meta.get("pushed_at"),
             old["first_seen"] if old else now, now, ev_total, classification, status, now,
             meta.get("pushed_at"), release, download_path, now if download_path else None, rubric, relevance, kind, confidence, decision))
        self.db.commit()

    def record_evaluation(self, full_name: str, run_id: int, ev_total: int, classification: str,
                          category: str, decision: str, reason: str, summary: dict):
        self.db.execute(
            "INSERT INTO evaluations(full_name,run_id,evaluated_at,score,classification,category,decision,reason,summary_json) "
            "VALUES(?,?,?,?,?,?,?,?,?)",
            (full_name.lower(), run_id, iso(utcnow()), ev_total, classification, category, decision, reason, json.dumps(summary)))
        self.db.commit()

    # --------------------------------------------------------------- reports
    def evaluations_between(self, start_iso: str, end_iso: str) -> list[dict]:
        rows = self.db.execute("SELECT * FROM evaluations WHERE evaluated_at>=? AND evaluated_at<? ORDER BY score DESC",
                               (start_iso, end_iso)).fetchall()
        return [dict(r) | {"summary": json.loads(r["summary_json"] or "{}")} for r in rows]

    def evaluations_for_run(self, run_id: int) -> list[dict]:
        rows = self.db.execute("SELECT * FROM evaluations WHERE run_id=? ORDER BY score DESC", (run_id,)).fetchall()
        return [dict(r) | {"summary": json.loads(r["summary_json"] or "{}")} for r in rows]

    def best_downloaded_by_category(self) -> dict:
        out = {}
        for r in self.db.execute("SELECT * FROM repos WHERE status='downloaded' ORDER BY score DESC"):
            out.setdefault(r["category"], dict(r))
        return out

    # ----------------------------------------------------- backlog / meta / audit
    def save_meta(self, meta: dict):
        self.db.execute("INSERT INTO repo_meta(full_name,meta_json,saved_at) VALUES(?,?,?) ON CONFLICT(full_name) DO UPDATE SET meta_json=excluded.meta_json,saved_at=excluded.saved_at",
                        (meta["full_name"].lower(), json.dumps(meta), iso(utcnow())))

    def get_meta(self, full_name: str) -> dict | None:
        r = self.db.execute("SELECT meta_json FROM repo_meta WHERE full_name=?", (full_name.lower(),)).fetchone()
        return json.loads(r[0]) if r else None

    def backlog_add(self, items: list[tuple[str, dict, str | None, float]]):
        for fn, meta, hint, prio in items:
            self.db.execute("INSERT INTO backlog(full_name,meta_json,hint,added_at,priority) VALUES(?,?,?,?,?) "
                            "ON CONFLICT(full_name) DO UPDATE SET meta_json=excluded.meta_json,priority=excluded.priority",
                            (fn, json.dumps(meta), hint, iso(utcnow()), prio))
        self.db.commit()

    def backlog_prune(self, max_age_days: int = 14, max_size: int | None = None) -> int:
        """Remove EVERY expired backlog row, then keep only the `max_size` highest-priority rows. Returns rows removed.
        Only the queue of not-yet-evaluated candidates is trimmed: repos, evaluations and the audit log are never touched."""
        before = self.backlog_size()
        cutoff = iso(utcnow() - timedelta(days=max_age_days))
        self.db.execute("DELETE FROM backlog WHERE added_at < ?", (cutoff,))
        if max_size is not None and max_size >= 0:
            self.db.execute("DELETE FROM backlog WHERE full_name NOT IN "
                            "(SELECT full_name FROM backlog ORDER BY priority DESC, added_at DESC LIMIT ?)", (max_size,))
        self.db.commit()
        return before - self.backlog_size()

    def backlog_take(self, limit: int, max_age_days: int = 14, max_size: int | None = None) -> list[tuple[str, dict, str | None]]:
        self.backlog_prune(max_age_days, max_size)
        rows = self.db.execute("SELECT * FROM backlog ORDER BY priority DESC LIMIT ?", (limit,)).fetchall()
        return [(r["full_name"], json.loads(r["meta_json"]), r["hint"]) for r in rows]

    def compact(self, min_free_bytes: int = 1_000_000) -> bool:
        """SQLite never shrinks its file on DELETE; VACUUM after a large prune so the committed/backed-up database really gets smaller."""
        free = self.db.execute("PRAGMA freelist_count").fetchone()[0] * self.db.execute("PRAGMA page_size").fetchone()[0]
        if free < min_free_bytes:
            return False
        self.db.commit()
        self.db.execute("VACUUM")
        return True

    def backlog_remove(self, names: list[str]):
        for n in names:
            self.db.execute("DELETE FROM backlog WHERE full_name=?", (n,))
        self.db.commit()

    def backlog_size(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM backlog").fetchone()[0]

    def log_change(self, full_name: str, run_id: int, rubric: int, new_decision: str, new_score: int, new_level: str, new_conf: str, reason: str) -> bool:
        """Append-only audit trail. Written whenever a repository is first classified or its classification changes."""
        old = self.get_repo(full_name)
        od = (old["decision"] or old["status"]) if old else None
        ol, oc = (old["relevance"], old["confidence"]) if old else (None, None)
        if old and od == new_decision and old["score"] == new_score and ol == new_level and oc == new_conf:
            return False
        self.db.execute("INSERT INTO classification_log(full_name,at,run_id,rubric,old_decision,new_decision,old_score,new_score,old_level,new_level,old_confidence,new_confidence,reason) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (full_name.lower(), iso(utcnow()), run_id, rubric, od, new_decision, old["score"] if old else None, new_score, ol, new_level, oc, new_conf, reason[:300]))
        self.db.commit()
        return True

    def changes_for_run(self, run_id: int) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM classification_log WHERE run_id=? AND old_decision IS NOT NULL ORDER BY id", (run_id,))]

    def repos_by_status(self, statuses: list[str], min_score: int = 0) -> list[dict]:
        q = ",".join("?" * len(statuses))
        return [dict(r) for r in self.db.execute(f"SELECT * FROM repos WHERE status IN ({q}) AND score>=? ORDER BY score DESC", (*statuses, min_score))]

    def latest_summaries(self, decisions: list[str]) -> list[dict]:
        q = ",".join("?" * len(decisions))
        rows = self.db.execute(f"SELECT e.* FROM evaluations e JOIN (SELECT full_name, MAX(id) mid FROM evaluations GROUP BY full_name) m ON e.id=m.mid WHERE e.decision IN ({q})", decisions).fetchall()
        return [dict(r) | {"summary": json.loads(r["summary_json"] or "{}")} for r in rows]

    def watchlist(self, limit: int = 50) -> list[dict]:
        rows = self.db.execute("SELECT * FROM repos WHERE status IN ('watchlist_indirect','manual_review_licence') ORDER BY score DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------- review / local-copy management
    def awaiting_approval(self) -> list[dict]:
        """Shortlist: qualifying repos waiting for a human decision, with their latest stored evaluation summary."""
        rows = self.db.execute("SELECT r.*, (SELECT summary_json FROM evaluations e WHERE e.full_name=r.full_name ORDER BY e.id DESC LIMIT 1) AS summary_json "
                               "FROM repos r WHERE r.status='awaiting_approval' ORDER BY r.score DESC, r.full_name").fetchall()
        return [dict(r) | {"summary": json.loads(r["summary_json"] or "{}")} for r in rows]

    def downloaded_repos(self) -> list[dict]:
        return [dict(r) for r in self.db.execute("SELECT * FROM repos WHERE status='downloaded' ORDER BY category, full_name")]

    def latest_summary(self, full_name: str) -> dict:
        r = self.db.execute("SELECT summary_json FROM evaluations WHERE full_name=? ORDER BY id DESC LIMIT 1", (full_name.lower(),)).fetchone()
        return json.loads(r[0] or "{}") if r else {}

    def set_user_status(self, full_name: str, status: str, reason: str, run_id: int | None = None, clear_download_path: bool = False) -> bool:
        """Record a human decision (rejected_by_user / removed_local) without deleting any history: the repo row is kept,
        the change is appended to classification_log."""
        old = self.get_repo(full_name)
        if old is None:
            return False
        self.db.execute("INSERT INTO classification_log(full_name,at,run_id,rubric,old_decision,new_decision,old_score,new_score,old_level,new_level,old_confidence,new_confidence,reason) "
                        "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (old["full_name"], iso(utcnow()), run_id, old["rubric"], old["decision"] or old["status"], status, old["score"], old["score"],
                         old["relevance"], old["relevance"], old["confidence"], old["confidence"], reason[:300]))
        self.db.execute("UPDATE repos SET status=?, decision=?" + (", download_path=NULL" if clear_download_path else "") + " WHERE full_name=?",
                        (status, status, old["full_name"]))
        self.db.commit()
        return True

    def counts(self) -> dict:
        q = lambda sql: self.db.execute(sql).fetchone()[0]
        return {"repos_known": q("SELECT COUNT(*) FROM repos"),
                "awaiting_approval": q("SELECT COUNT(*) FROM repos WHERE status='awaiting_approval'"),
                "downloaded": q("SELECT COUNT(*) FROM repos WHERE status='downloaded'"),
                "evaluations": q("SELECT COUNT(*) FROM evaluations"),
                "runs": q("SELECT COUNT(*) FROM runs")}
