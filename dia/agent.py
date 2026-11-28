"""Orchestrator: plan queries -> discover -> dedupe -> stage-1 evaluate -> stage-2 verify (quarantine) -> promote -> report.

Decision vocabulary (stored with every evaluation):
  downloaded                 direct relevance, clear licence, no serious security finding, score >= threshold
  watchlist_indirect         indirectly useful / unproven: manual review list, never auto-downloaded
  manual_review_licence      direct relevance but licence unclear: manual review list
  quarantined_security       serious static finding: snapshot discarded, findings recorded
  rejected_irrelevant        general developer tool, unrelated, or not a reusable tool
  rejected                   hard gate (archived, fork, disabled, too large)
  below_threshold            direct relevance but score < threshold
  deferred / download_failed retried on a later run
  updated_already_downloaded meaningful update to something already held; local copy kept
  would_download             dry run only
  awaiting_approval          review mode: qualifies and was scanned; nothing downloaded until you approve it
  rejected_by_user / removed_local   your decisions (rejected from the shortlist / local copy deleted); history kept
"""
from __future__ import annotations

import logging
import re
import shutil
import traceback
from datetime import datetime, timedelta
from pathlib import Path

from . import analyse, notify, relevance as R, report, security
from .config import apply_defaults, validate
from .downloader import discard, promote, stage_repo
from .github import GitHubError, RateLimited
from .scoring import evaluate
from .store import Store
from .util import utcnow

log = logging.getLogger("dia")

USER_HELD = ("rejected_by_user", "removed_local")   # statuses set only by a human decision; automatic runs never overwrite them


class Agent:
    def __init__(self, root: Path, cfg: dict, client, store: Store, write_outputs: bool = True, now: datetime | None = None):
        validate(apply_defaults(cfg))   # older/hand-built configurations get the defaults for newer settings; invalid values fail early
        self.root, self.cfg, self.client, self.store = root, cfg, client, store
        self.write_outputs = write_outputs
        self.now = now or utcnow()
        self.cats = cfg["categories"]
        self.ev_cfg = cfg["evaluation"]
        self.disc = cfg["discovery"]
        self.rcfg = cfg["relevance"]
        self.rubric = self.ev_cfg["rubric_version"]
        self.mode = self.ev_cfg["download_mode"]   # review: qualifying repos wait for approval | auto: download them
        self.stats = {"discovered": 0, "evaluated": 0, "downloaded": 0, "rejected": 0, "watchlist": 0, "quarantined": 0,
                      "duplicates": 0, "awaiting_approval": 0, "queries_run": 0, "queries_failed": 0, "notes": []}
        self.items: list[dict] = []
        self.release_budget = self.disc["release_check_budget"]
        self.staging_root = root / "database" / "staging"

    # ----------------------------------------------------------- query plan
    def plan_queries(self, only_categories: list[str] | None = None, max_queries: int | None = None) -> list[dict]:
        d = self.disc
        fmt = lambda days: (self.now - timedelta(days=days)).strftime("%Y-%m-%d")
        plan = {}
        for cid, c in self.cats.items():
            if only_categories and cid not in only_categories:
                continue
            for q in c["queries"]:
                plan[f"{cid}|new|{q}"] = {"category": cid, "q": f"{q} created:>={fmt(d['new_lookback_days'])} archived:false"}
                plan[f"{cid}|upd|{q}"] = {"category": cid, "q": f"{q} pushed:>={fmt(d['updated_lookback_days'])} stars:{d['min_stars_updated']}..{d['max_stars_updated']} archived:false"}
                plan[f"{cid}|rise|{q}"] = {"category": cid, "q": f"{q} created:>={fmt(d['rising_lookback_days'])} stars:>={d['min_stars_rising']} archived:false"}
        if not only_categories:
            for org in self.cfg.get("watch_orgs", []):
                plan[f"org|{org}"] = {"category": None, "q": f"org:{org} pushed:>={fmt(d['updated_lookback_days'])} archived:false"}
        ordered = self.store.order_queries(list(plan))   # least-recently-run first
        # round-robin across categories so every run touches ALL eight categories, not just the alphabetically first
        buckets: dict[str, list[str]] = {}
        for qid in ordered:
            buckets.setdefault(plan[qid]["category"] or "org", []).append(qid)
        rr, i = [], 0
        while any(buckets.values()):
            for b in sorted(buckets):
                if buckets[b]:
                    rr.append(buckets[b].pop(0))
            i += 1
        n = max_queries if max_queries is not None else (d["max_queries_authenticated"] if getattr(self.client, "token", None) else d["max_queries_per_run"])
        return [dict(plan[qid], qid=qid, sort="updated") for qid in rr[:n]]

    # ------------------------------------------------------------ discovery
    def discover(self, plan: list[dict], use_trending: bool) -> dict:
        found: dict[str, dict] = {}
        rate_limited = False
        for p in plan:
            try:
                items = self.client.search_repos(p["q"], p["sort"])
                self.stats["queries_run"] += 1
                self.store.record_query(p["qid"], p["category"] or "org", len(items))
                for m in items:
                    found.setdefault(m["full_name"].lower(), {"meta": m, "hint": p["category"]})
                log.info("query %-62s -> %d", p["qid"][:62], len(items))
            except RateLimited as e:
                self.stats["notes"].append(f"search rate limit reached after {self.stats['queries_run']} queries ({e})")
                log.warning("Stopping searches: %s", e)
                rate_limited = True
                break
            except GitHubError as e:
                self.stats["queries_failed"] += 1
                self.store.record_query(p["qid"], p["category"] or "org", 0, str(e)[:200])
                log.error("query failed %s: %s", p["qid"], e)
        if use_trending and not rate_limited:
            self._discover_trending(found)
        return found

    def _identity_hit(self, meta: dict) -> bool:
        r = R.assess(meta, None, self.cats, self.rcfg)
        return bool(r.id_strong or len(r.id_weak) >= 2) and not (r.negatives and not r.id_strong)

    def _discover_trending(self, found: dict):
        looked = 0
        for lang in self.disc["trending_languages"]:
            try:
                rows = self.client.trending(lang)
            except GitHubError as e:
                log.warning("trending(%s) unavailable: %s", lang, e)
                continue
            for r in rows:
                fn = r["full_name"].lower()
                stub = {"name": fn.split("/")[1], "description": r["description"], "topics": []}
                if fn in found or looked >= self.disc["trending_max_lookups"] or not self._identity_hit(stub):
                    continue
                try:
                    found[fn] = {"meta": self.client.get_repo(r["full_name"]), "hint": None}
                    looked += 1
                except RateLimited:
                    self.stats["notes"].append("core API rate limit reached during trending lookups")
                    return
                except GitHubError as e:
                    log.warning("trending lookup failed for %s: %s", fn, e)

    # ----------------------------------------------------------- evaluation
    def _release_tag(self, full_name: str) -> str | None:
        if self.release_budget <= 0:
            return None
        self.release_budget -= 1
        try:
            rel = self.client.latest_release(full_name)
            return rel.get("tag_name") if rel else None
        except RateLimited:
            self.release_budget = 0
        except GitHubError:
            pass
        return None

    def stage1(self, meta: dict, hint: str | None = None):
        """Metadata + README evaluation (no download). Returns (evaluation, relevance, readme, sec_md, release)."""
        branch = meta.get("default_branch") or "main"
        readme = sec = release = None
        try:
            readme = self.client.readme(meta["full_name"], branch)
        except RateLimited:
            pass
        except GitHubError as e:
            log.warning("could not fetch README for %s: %s", meta["full_name"], e)
        rel = R.assess(meta, readme, self.cats, self.rcfg, hint)
        if rel.level == "direct":  # only spend extra calls on credible candidates
            try:
                sec = self.client.has_file(meta["full_name"], branch, ["SECURITY.md", ".github/SECURITY.md"])
            except GitHubError:
                sec = None
            release = self._release_tag(meta["full_name"])
        ev = evaluate(meta, readme, self.cfg, hint, sec, release, rel)
        return ev, rel, readme, sec, release

    def stage2(self, meta: dict, ev, rel: R.Relevance, readme: str | None, release: str | None, sec_md, src: Path, hint=None):
        """Inspect the downloaded files: security scan + relevance evidence. Executes nothing."""
        scan = security.scan(src, readme, self.cfg["security"])
        evidence = R.verify_repository(src, rel, self.cats, self.ev_cfg["min_repo_evidence"])
        rel = R.apply_evidence(rel, evidence)
        locks = ("poetry.lock", "uv.lock", "Pipfile.lock", "package-lock.json", "pnpm-lock.yaml", "yarn.lock", "environment.yml", "renv.lock", "Manifest.toml", "dvc.lock", "conda-lock.yml")
        req = src / "requirements.txt"
        pinned = req.is_file() and len(re.findall(r"==", req.read_text("utf-8", "replace"))) >= 2
        disk = {"tests_dir": any(src.glob("tests")) or any(src.glob("test")) or any(src.glob("**/test_*.py")) or any(src.glob("**/*.test.*")),
                "ci_dir": (src / ".github" / "workflows").is_dir(),
                "examples": any(src.glob("examples")) or any(src.glob("example")) or any(src.glob("samples")) or any(src.glob("demo")) or any(src.glob("**/*.ipynb")),
                "lock": pinned or any((src / n).exists() for n in locks),
                "docker": (src / "Dockerfile").exists() or (src / ".devcontainer").exists() or (src / "docker-compose.yml").exists(),
                "evidence": evidence}
        ev2 = evaluate(meta, readme, self.cfg, hint, sec_md, release, rel, scan, disk)
        return ev2, rel, scan, evidence

    # ------------------------------------------------------------- process
    def process(self, found: dict, run_id: int, no_download: bool, max_downloads: int, force: bool = False):
        if not force:   # drain candidates that earlier runs found but had no capacity to evaluate
            for fn, meta, hint in self.store.backlog_take(self.disc["backlog_drain_per_run"], self.disc["backlog_max_age_days"], self.disc["backlog_max_size"]):
                found.setdefault(fn, {"meta": meta, "hint": hint, "backlog": True})
        self.stats["discovered"] = len(found)
        ident, other = [], []
        for fn, c in found.items():
            meta = c["meta"]
            row = self.store.get_repo(fn)
            if row and row["status"] in USER_HELD and not force:   # the user rejected it or deleted its local copy: only the user brings it back
                self.stats["duplicates"] += 1
                continue
            rel_tag = None
            if row and row["status"] not in ("deferred", "download_failed") and meta.get("pushed_at") and row["evaluated_pushed_at"] \
                    and meta["pushed_at"] > row["evaluated_pushed_at"]:
                rel_tag = self._release_tag(meta["full_name"])
            if force:
                action, reason = "reassess", "re-evaluated under the current rubric"
            else:
                action, reason = self.store.classify_candidate(
                    fn, meta.get("pushed_at"), self.ev_cfg["meaningful_update_days"], rel_tag,
                    meta.get("stargazers_count", 0) or 0, self.disc["established_star_threshold"], self.rubric)
            if action == "duplicate":
                self.stats["duplicates"] += 1
                continue
            pre = R.assess(meta, None, self.cats, self.rcfg, c["hint"])
            entry = (-(len(pre.id_strong) * 2 + len(pre.id_weak)), fn, c, action, reason, row)
            (ident if self._identity_hit(meta) else other).append(entry)
        ident.sort(key=lambda t: t[0])
        other.sort(key=lambda t: t[0])
        cap, ocap = self.disc["max_candidates_per_run"], self.disc["other_probe_per_run"]
        todo = ident[:cap] + other[:ocap]
        rest = ident[cap:]
        if rest and self.write_outputs and not force:   # persist the overflow instead of forgetting it
            self.store.backlog_add([(fn, c["meta"], c["hint"], float(-score)) for score, fn, c, *_ in rest])
        self.stats["backlog_saved"] = len(rest) if not force else 0
        self.stats["not_evaluated_identity_mismatch"] = max(0, len(other) - ocap)
        if rest:
            self.stats["notes"].append(f"{len(rest)} data-relevant candidates beyond the per-run evaluation cap ({cap}) were saved to the backlog for the next runs")

        passers, probes = [], 0
        for _, fn, c, action, reason, row in todo:
            meta = c["meta"]
            ev, rel, readme, sec, release = self.stage1(meta, c["hint"])
            if self.write_outputs:
                self.store.save_meta(meta)
                self.store.backlog_remove([fn])
            summ = analyse.make_summary(meta, ev, readme, release, self.cats)
            summ["action"] = action
            summ["is_claude_resource"] = rel.kind in ("MCP server", "Claude Code skill/agent")
            self.stats["evaluated"] += 1
            lvl = rel.level
            if ev.gates:
                self._finish(meta, ev, summ, "rejected", "rejected: " + ", ".join(ev.gates), run_id, release)
            elif lvl in ("unrelated", "general_dev", "not_a_tool"):
                self._finish(meta, ev, summ, "rejected_irrelevant", f"{lvl}: " + (rel.reasons[0] if rel.reasons else ""), run_id, release)
            elif lvl == "indirect":
                hard_neg = any(d != "general_dev" for d in rel.negatives)
                if (rel.id_strong and not hard_neg and ev.licence_clear and rel.artifact in ("tool", "unclear") and not no_download
                        and probes < self.disc["max_indirect_probes"]):
                    probes += 1   # identity claims a specific data capability: inspect the files before deciding
                    passers.append((ev, rel, meta, summ, readme, sec, release, row, reason, c["hint"]))
                else:
                    self._finish(meta, ev, summ, "watchlist_indirect", rel.reasons[0] if rel.reasons else "indirect relevance", run_id, release)
            elif not ev.licence_clear:
                self._finish(meta, ev, summ, "manual_review_licence", "direct relevance but licence unclear/absent: needs manual review", run_id, release)
            elif ev.total < self.ev_cfg["stage1_min"]:
                self._finish(meta, ev, summ, "below_threshold", f"provisional (README-only) score {ev.total} < {self.ev_cfg['stage1_min']}: not worth staging", run_id, release)
            else:
                passers.append((ev, rel, meta, summ, readme, sec, release, row, reason, c["hint"]))

        review = self.mode == "review" and not no_download
        if review:   # shortlist order: direct relevance first, then score
            passers.sort(key=lambda p: (p[1].level != "direct", -p[0].total))
        else:
            passers.sort(key=lambda p: -p[0].total)
        done = staged = shortlisted = parked = 0
        review_max = self.ev_cfg["review_shortlist_max"]
        for ev, rel, meta, summ, readme, sec, release, row, reason, hint in passers:
            already = row is not None and row["status"] == "downloaded"
            if already and not self.ev_cfg["redownload_on_update"]:
                self._finish(meta, ev, summ, "updated_already_downloaded", f"{reason}; existing local copy kept", run_id, release, keep_status="downloaded")
                continue
            if no_download:
                self._finish(meta, ev, summ, "would_download", "stage-1 qualifies; download skipped (--no-download/--dry-run)", run_id, release, status="evaluated")
                continue
            if review and (shortlisted >= review_max or staged >= review_max * 2):
                # shortlist is full: return the candidate to the front of the backlog for a later review
                if self.write_outputs:
                    self.store.backlog_add([(meta["full_name"].lower(), meta, hint, 1000.0 + ev.total)])
                parked += 1
                continue
            if not review and (done >= max_downloads or staged >= self.disc["max_staging_per_run"]):
                self._finish(meta, ev, summ, "deferred", "per-run cap reached; will be retried next run", run_id, release, status="deferred")
                continue
            staged += 1
            stage = None
            try:
                stage, xs = stage_repo(self.client, meta, self.staging_root, self.cfg["download"])
                self._decide_after_inspection(meta, ev, rel, summ, readme, sec, release, hint, stage, xs, run_id, review=review)
                if summ["decision"] == "downloaded":
                    done += 1
                    self.stats["downloaded"] += 1
                elif summ["decision"] == "awaiting_approval":
                    shortlisted += 1
                    self.stats["awaiting_approval"] += 1
            except Exception as e:  # noqa: BLE001 - one bad repo must not kill the run
                log.error("staging/inspection failed for %s: %s", meta["full_name"], e)
                log.debug("%s", traceback.format_exc())
                if stage and stage.exists():
                    discard(stage)
                self._finish(meta, ev, summ, "download_failed", f"{type(e).__name__}: {e}"[:200], run_id, release, status="download_failed")
        if parked:
            self.stats["held_for_next_review"] = parked
            self.stats["notes"].append(f"{parked} further qualifying candidate(s) exceeded the review shortlist limit ({review_max}) and were returned to the backlog for a later review")
        if self.write_outputs:
            self.store.backlog_prune(self.disc["backlog_max_age_days"], self.disc["backlog_max_size"])

    # ------------------------------------------------- review / approve / local copies
    def approve(self, names: list[str], allowed: tuple[str, ...], run_id: int | None = None) -> list[dict]:
        """Download exactly the named repositories (only those whose recorded status is in `allowed`). Every normal safety
        rule still applies: fresh metadata, staged extraction, static security scan, quarantine, relevance and score checks.
        Returns one {name, ok, decision, message} per name."""
        out = []
        own_run = run_id is None
        if own_run:
            run_id = self.store.start_run()
        for raw in names:
            name = raw.strip().strip("/").lower()
            row = self.store.get_repo(name)
            if row is None:
                out.append({"name": name, "ok": False, "decision": None, "message": "not in the discovery database"})
                continue
            if row["status"] not in allowed:
                out.append({"name": name, "ok": False, "decision": row["status"], "message": f"status is '{row['status']}'; this command accepts: {', '.join(allowed)}"})
                continue
            stage = None
            try:
                meta = self.client.get_repo(name)
                prior = self.store.latest_summary(name)
                ev, rel, readme, sec, release = self.stage1(meta, prior.get("hint"))
                summ = analyse.make_summary(meta, ev, readme, release, self.cats)
                summ["action"] = "approved"
                summ["is_claude_resource"] = rel.kind in ("MCP server", "Claude Code skill/agent")
                self.store.save_meta(meta)
                if ev.gates or not ev.licence_clear:
                    why = ", ".join(ev.gates) if ev.gates else "licence unclear or absent"
                    self._finish(meta, ev, summ, "rejected" if ev.gates else "manual_review_licence", f"approval refused on re-check: {why}", run_id, release)
                    out.append({"name": name, "ok": False, "decision": summ["decision"], "message": f"not downloaded: {why}"})
                    continue
                stage, xs = stage_repo(self.client, meta, self.staging_root, self.cfg["download"])
                self._decide_after_inspection(meta, ev, rel, summ, readme, sec, release, prior.get("hint"), stage, xs, run_id, review=False)
                ok = summ["decision"] == "downloaded"
                out.append({"name": name, "ok": ok, "decision": summ["decision"], "message": summ.get("download_path") if ok else summ["reason"]})
                if ok:
                    self.stats["downloaded"] += 1
            except Exception as e:  # noqa: BLE001 - one failing repository must not stop the others
                log.error("approve failed for %s: %s", name, e)
                if stage is not None and stage.exists():
                    discard(stage)
                out.append({"name": name, "ok": False, "decision": "download_failed", "message": f"{type(e).__name__}: {e}"[:200]})
        if own_run:
            self.store.finish_run(run_id, "ok", self.stats)
        self._refresh_shortlist()
        return out

    def reject(self, names: list[str]) -> list[dict]:
        out = []
        for raw in names:
            name = raw.strip().strip("/").lower()
            row = self.store.get_repo(name)
            if row is None or row["status"] != "awaiting_approval":
                out.append({"name": name, "ok": False, "message": "not on the shortlist" if row else "not in the discovery database"})
                continue
            self.store.set_user_status(name, "rejected_by_user", "rejected by the user during review; kept in history, will not be re-shortlisted")
            out.append({"name": name, "ok": True, "message": "rejected (record kept)"})
        self._refresh_shortlist()
        return out

    def _refresh_shortlist(self) -> None:
        """Keep reports/review/shortlist.md in step with the database after a decision (only if a shortlist exists or is pending)."""
        if not self.write_outputs:
            return
        try:
            if (self.root / "reports" / "review" / "shortlist.md").exists() or self.store.awaiting_approval():
                self.write_shortlist()
        except OSError as e:
            log.warning("could not refresh the shortlist file: %s", e)

    def local_copy_path(self, row) -> Path | None:
        """Resolved folder of a downloaded repository. Only an exact <root>/discoveries/<category>/<owner>__<repo>[@suffix] folder that
        belongs to THIS repository is accepted: never the discoveries root, a category folder, another repository's folder or anything outside."""
        if not row["download_path"]:
            return None
        base = (self.root / "discoveries").resolve()
        p = (self.root / row["download_path"]).resolve()
        if p.parent.parent != base or p.parent.name.startswith("_"):
            return None
        expected = row["full_name"].replace("/", "__").lower()
        name = p.name.lower()
        if name != expected and not name.startswith(expected + "@"):   # unique_dir() appends @date[-n] for repeat downloads
            return None
        return p

    def delete_local(self, names: list[str] | None) -> list[dict]:
        """Delete downloaded folders only (names=None -> every downloaded repository). Database rows, evaluations, the audit log
        and reports are kept; the repository is marked 'removed_local' so it is not silently downloaded again."""
        out = []
        rows = [r for r in self.store.downloaded_repos()] if names is None else []
        if names is not None:
            for raw in names:
                name = raw.strip().strip("/").lower()
                row = self.store.get_repo(name)
                if row is None or row["status"] != "downloaded":
                    out.append({"name": name, "ok": False, "message": "not a downloaded repository" if row else "not in the discovery database"})
                else:
                    rows.append(dict(row))
        for row in rows:
            p = self.local_copy_path(row)
            if p is None:
                out.append({"name": row["full_name"], "ok": False, "message": "recorded path is missing or outside discoveries/ - not touched"})
                continue
            if p.exists():
                discard(p)
                if p.exists():
                    out.append({"name": row["full_name"], "ok": False, "message": f"could not fully remove {row['download_path']}"})
                    continue
            self.store.set_user_status(row["full_name"], "removed_local", "local copy deleted by the user; history and evaluations kept", clear_download_path=True)
            out.append({"name": row["full_name"], "ok": True, "message": f"deleted {row['download_path']}"})
        return out

    def _decide_after_inspection(self, meta, ev, rel, summ, readme, sec, release, hint, stage: Path, xs: dict, run_id: int, review: bool = False):
        ev2, rel2, scan, evidence = self.stage2(meta, ev, rel, readme, release, sec, stage / "source", hint)
        summ2 = analyse.make_summary(meta, ev2, readme, release, self.cats)
        summ2.update(action=summ["action"], security_risk=scan["risk"], evidence_notes=evidence["notes"],
                     security_counts=scan["finding_counts"],
                     security_top=[f"{f['severity']}: {f['check']} {f['file']}" for f in scan["findings"][:5]])
        summ.clear(); summ.update(summ2)
        cl = analyse.detect_claude_resources(stage / "source", meta, readme)
        summ["is_claude_resource"] = cl["is_claude_resource"]
        high = [f for f in scan["findings"] if f["severity"] == "high"]
        if high and self.cfg["security"]["quarantine_on_high"]:
            discard(stage)
            self.stats["quarantined"] += 1
            self._finish(meta, ev2, summ, "quarantined_security",
                         f"{len(high)} serious static finding(s): " + "; ".join(f"{f['check']} in {f['file']}" for f in high[:3]), run_id, release, status="quarantined_security")
            return
        if rel2.level != "direct":
            discard(stage)
            self._finish(meta, ev2, summ, "watchlist_indirect", rel2.reasons[-1], run_id, release)
            return
        if ev2.total < self.ev_cfg["download_threshold"]:
            discard(stage)
            self._finish(meta, ev2, summ, "below_threshold", f"after inspection score {ev2.total} < {self.ev_cfg['download_threshold']}", run_id, release)
            return
        rank = {"Low": 0, "Medium": 1, "High": 2}
        if rank[ev2.confidence] < rank[self.ev_cfg["min_confidence_to_download"]]:
            discard(stage)
            self._finish(meta, ev2, summ, "watchlist_indirect", f"score {ev2.total} but confidence {ev2.confidence}: too little verified evidence", run_id, release)
            return
        if review:   # everything qualifies and has been scanned; the snapshot is discarded and the human decides whether it is kept
            discard(stage)
            summ["hint"] = hint
            self._finish(meta, ev2, summ, "awaiting_approval",
                         f"qualifies (score {ev2.total}, security risk {scan['risk']}); waiting for your approval - nothing downloaded", run_id, release, status="awaiting_approval")
            return
        cat_dir = self.root / "discoveries" / self.cats[ev2.category].get("folder", ev2.category)
        final = promote(stage, cat_dir, meta)
        deps = analyse.detect_dependencies(final / "source")
        analyse.write_dossier(final, meta, ev2, summ, readme, xs, self.cats, self.now.strftime("%Y-%m-%d"), scan, evidence, deps, cl)
        summ["download_path"] = str(final.relative_to(self.root)).replace("\\", "/")
        log.info("DOWNLOADED %s (%d, security risk %s) -> %s [%d files]", meta["full_name"], ev2.total, scan["risk"], summ["download_path"], xs["files"])
        self._finish(meta, ev2, summ, "downloaded", f"direct relevance confirmed, score {ev2.total}, security risk {scan['risk']}", run_id, release, download_path=summ["download_path"])

    def _finish(self, meta, ev, summ, decision, reason, run_id, release, status=None, keep_status=None, download_path=None):
        summ["decision"], summ["reason"] = decision, reason
        summ["relevance_level"] = ev.level
        if decision in ("rejected", "rejected_irrelevant", "below_threshold"):
            self.stats["rejected"] += 1
        elif decision in ("watchlist_indirect", "manual_review_licence"):
            self.stats["watchlist"] += 1
        summ["confidence"], summ["usefulness_pct"], summ["maturity_pct"] = ev.confidence, ev.usefulness_pct, ev.maturity_pct
        if self.write_outputs:
            st = keep_status or status or decision
            self.store.log_change(meta["full_name"], run_id, self.rubric, decision, ev.total, ev.level, ev.confidence, reason)
            self.store.upsert_repo(meta, ev.category, ev.total, ev.classification, st, release, download_path, ev.level, self.rubric, ev.relevance["kind"], ev.confidence, decision)
            self.store.record_evaluation(meta["full_name"], run_id, ev.total, ev.classification, ev.category, decision, reason, summ)
        self.items.append(summ)
        log.info("%-30s %3d %-10s %-11s conf=%-6s %s", meta["full_name"][:30], ev.total, ev.level, ev.classification, ev.confidence, decision)

    # ------------------------------------------------------ re-evaluation
    def reevaluate_downloads(self, apply: bool = False) -> list[dict]:
        """Re-score everything already downloaded under the current rubric, using the files already on disk."""
        out = []
        run_id = self.store.start_run() if (apply and self.write_outputs) else 0
        rows = self.store.db.execute("SELECT * FROM repos WHERE status='downloaded'").fetchall()
        for row in rows:
            fn = row["full_name"]
            try:
                meta = self.client.get_repo(fn)
            except GitHubError as e:
                out.append({"full_name": fn, "error": str(e)})
                continue
            ev, rel, readme, sec, release = self.stage1(meta, row["category"])
            src = self.root / (row["download_path"] or "") / "source"
            entry = {"full_name": fn, "old_score": row["score"], "stage1_level": rel.level, "stage1_score": ev.total, "stage1_reasons": rel.reasons}
            if src.is_dir():
                ev2, rel2, scan, evidence = self.stage2(meta, ev, rel, readme, release, sec, src, row["category"])
                high = [f for f in scan["findings"] if f["severity"] == "high"]
                entry.update(new_score=ev2.total, level=rel2.level, security_risk=scan["risk"], high_findings=[f"{f['check']}: {f['file']}" for f in high[:5]],
                             evidence=evidence["notes"], licence_clear=ev2.licence_clear)
                keep = rel2.level == "direct" and ev2.licence_clear and not high and ev2.total >= self.ev_cfg["download_threshold"]
                entry["verdict"] = "KEEP" if keep else "REVOKE"
                entry["why"] = "" if keep else ("; ".join(rel2.reasons[-1:]) if rel2.level != "direct" else "") or ("high security findings" if high else "") or ("licence unclear" if not ev2.licence_clear else "") or f"score {ev2.total} below threshold"
                if apply and self.write_outputs:
                    summ = analyse.make_summary(meta, ev2, readme, release, self.cats)
                    summ.update(action="reevaluated", security_risk=scan["risk"], evidence_notes=evidence["notes"])
                    if keep:
                        analyse.write_dossier(src.parent, meta, ev2, summ, readme, {"skipped": [], "files": scan["files_seen"]}, self.cats,
                                              self.now.strftime("%Y-%m-%d"), scan, evidence)
                        summ["download_path"] = row["download_path"]
                        self._finish(meta, ev2, summ, "downloaded", "re-validated under rubric v%d" % self.rubric, run_id, release, keep_status="downloaded", download_path=row["download_path"])
                    else:
                        qdir = self.root / "discoveries" / "_revoked"
                        qdir.mkdir(parents=True, exist_ok=True)
                        dest = qdir / src.parent.name
                        n = 2
                        while dest.exists():
                            dest = qdir / f"{src.parent.name}-{n}"; n += 1
                        shutil.move(str(src.parent), str(dest))
                        decision = "quarantined_security" if high else ("watchlist_indirect" if rel2.level == "indirect" else "rejected_irrelevant")
                        summ["download_path"] = None
                        self._finish(meta, ev2, summ, decision, "revoked after re-evaluation: " + entry["why"], run_id, release, status="revoked")
                        entry["moved_to"] = str(dest.relative_to(self.root))
            else:
                entry["verdict"] = "SKIP (no local files)"
            out.append(entry)
        if run_id:
            self.store.finish_run(run_id, "ok", {"reevaluated": len(out)})
        return out

    def reassess(self, statuses: list[str], limit: int, min_score: int = 0) -> dict:
        """Re-run the CURRENT evaluation on repositories that were earlier rejected, watch-listed, quarantined or revoked.
        Every change of classification is written to classification_log (append-only); nothing is deleted."""
        rows = self.store.repos_by_status(statuses, min_score)[:limit]
        self.disc = dict(self.disc, max_staging_per_run=max(self.disc["max_staging_per_run"], 80), max_indirect_probes=max(self.disc["max_indirect_probes"], 25))
        run_id = self.store.start_run()
        found, skipped = {}, 0
        for row in rows:
            meta = self.store.get_meta(row["full_name"])
            if meta is None:
                try:
                    meta = self.client.get_repo(row["full_name"])
                except GitHubError as e:
                    skipped += 1
                    log.warning("reassess: cannot fetch %s: %s", row["full_name"], e)
                    continue
            found[row["full_name"]] = {"meta": meta, "hint": row["category"]}
        before = {fn: self.store.get_repo(fn)["status"] for fn in found}
        self.process(found, run_id, False, self.ev_cfg["max_downloads_per_run"] * 3, force=True)
        changes = self.store.changes_for_run(run_id)
        self.store.finish_run(run_id, "ok", dict(self.stats, reassessed=len(found), skipped=skipped))
        self._sweep_staging()
        return {"run_id": run_id, "considered": len(rows), "reassessed": len(found), "skipped": skipped, "changes": changes, "before": before}

    # --------------------------------------------------------------- report
    def write_reports(self) -> list:
        written = []
        date_str = self.now.strftime("%Y-%m-%d")
        md = report.daily_report(date_str, self.stats, self.items, self.store.best_downloaded_by_category(),
                                 self.cfg["reports"]["top_n"], self.ev_cfg["download_threshold"], self.store.watchlist(15), self.workflow_pool())
        if not self.write_outputs:
            return [md]
        d = self.root / "reports" / "daily"
        d.mkdir(parents=True, exist_ok=True)
        p = d / f"{date_str}.md"
        if p.exists():
            p = d / f"{date_str}-{self.now.strftime('%H%M%S')}.md"
        p.write_text(md, encoding="utf-8")
        written.append(p)
        if self.now.weekday() == self.cfg["reports"]["weekly_on_weekday"]:
            written.append(self.periodic("weekly"))
        if self.now.day == self.cfg["reports"]["monthly_on_day"]:
            written.append(self.periodic("monthly", self.now - timedelta(days=1)))
        return written

    def write_shortlist(self) -> Path | None:
        """reports/review/shortlist.md: every repository currently awaiting your approval (git-ignored folder; local working file)."""
        rows = self.store.awaiting_approval()
        d = self.root / "reports" / "review"
        d.mkdir(parents=True, exist_ok=True)
        p = d / "shortlist.md"
        p.write_text(report.shortlist_md(rows, self.now.strftime("%Y-%m-%d")), encoding="utf-8")
        return p

    def workflow_pool(self) -> list[dict]:
        """Everything we may recommend combining: tools held in discoveries/ (latest evaluation) plus today's qualifiers."""
        pool = {}
        for r in self.store.latest_summaries(["downloaded", "updated_already_downloaded"]):
            cur = self.store.get_repo(r["full_name"])
            if cur is None or cur["status"] != "downloaded":   # local copy deleted: no longer held in discoveries/
                continue
            pool[r["full_name"]] = dict(r["summary"], decision="downloaded")
        for r in self.store.latest_summaries(["watchlist_indirect"]):
            if r["score"] >= 55 and r["full_name"] not in pool:
                pool[r["full_name"]] = dict(r["summary"], decision="watchlist_indirect")
        for it in self.items:
            if it["decision"] in report.QUALIFYING:
                pool[it["full_name"].lower()] = it
        return list(pool.values())

    def periodic(self, kind: str, ref: datetime | None = None) -> Path:
        ref = ref or self.now
        s, e = report.window(kind, ref)
        evals = self.store.evaluations_between(report.iso(s), report.iso(e))
        if kind == "weekly":
            y, w, _ = ref.isocalendar()
            name, title = f"{y}-W{w:02d}.md", f"Weekly Intelligence Report - {y}-W{w:02d}"
        else:
            name, title = f"{ref:%Y-%m}.md", f"Monthly Intelligence Report - {ref:%B %Y}"
        md = report.period_report(title, s, e, evals, self.ev_cfg["download_threshold"])
        d = self.root / "reports" / kind
        d.mkdir(parents=True, exist_ok=True)
        (d / name).write_text(md, encoding="utf-8")
        return d / name

    # ------------------------------------------------------------------ run
    def run(self, only_categories=None, max_queries=None, no_download=False, max_downloads=None, use_trending=None) -> dict:
        run_id = self.store.start_run()
        status = "ok"
        self._sweep_staging()
        try:
            plan = self.plan_queries(only_categories, max_queries)
            log.info("Run %d: %d queries planned (%s)", run_id, len(plan), "authenticated" if self.client.token else "UNAUTHENTICATED - low rate limits")
            found = self.discover(plan, self.disc["use_trending"] if use_trending is None else use_trending)
            self.process(found, run_id, no_download, max_downloads if max_downloads is not None else self.ev_cfg["max_downloads_per_run"])
            if self.stats["queries_run"] == 0 and plan:
                status = "failed"
                self.stats["notes"].append("no search query succeeded")
        except Exception as e:  # noqa: BLE001
            status = "failed"
            self.stats["notes"].append(f"fatal: {type(e).__name__}: {e}")
            log.error("Run failed: %s\n%s", e, traceback.format_exc())
        paths = []
        try:
            paths = self.write_reports()
            if self.write_outputs and self.mode == "review":
                paths.append(self.write_shortlist())
        except Exception as e:  # noqa: BLE001
            log.error("Report generation failed: %s", e)
            status = "failed"
            self.stats["notes"].append(f"report generation failed: {e}")
        self._sweep_staging()
        if self.write_outputs:
            self.store.finish_run(run_id, status, self.stats)
            try:
                self.store.compact()   # reclaim space freed by backlog pruning so the database file really shrinks
            except Exception as e:  # noqa: BLE001 - housekeeping must never fail a run
                log.warning("database compaction skipped: %s", e)
            notify.record_run(self.root, self.cfg, status, self.stats)
        log.info("Run %d finished: %s | discovered=%d evaluated=%d downloaded=%d rejected=%d watchlist=%d quarantined=%d duplicates=%d",
                 run_id, status, *(self.stats[k] for k in ("discovered", "evaluated", "downloaded", "rejected", "watchlist", "quarantined", "duplicates")))
        return {"status": status, "stats": self.stats, "reports": paths, "run_id": run_id}

    def _sweep_staging(self):
        """Staging holds only unreviewed snapshots in flight: always empty between runs."""
        if self.staging_root.is_dir():
            for p in self.staging_root.iterdir():
                if p.is_dir():
                    discard(p)
