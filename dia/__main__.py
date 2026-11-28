"""CLI: python run_agent.py <run|report|status|doctor> ..."""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from . import __version__, notify
from .agent import Agent
from .config import get_token, load_config, resolve_root
from .github import GitHubClient, GitHubError
from .store import Store
from .util import safe_text, setup_logging, utcnow

LOCK_STALE_S = 3 * 3600


class Lock:
    """Prevents two overlapping runs (e.g. manual run during the scheduled one)."""

    def __init__(self, path: Path):
        self.path = path

    def __enter__(self):
        if self.path.exists() and time.time() - self.path.stat().st_mtime > LOCK_STALE_S:
            self.path.unlink()
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            raise SystemExit("Another run appears to be in progress (lock file exists): " + str(self.path))
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return self

    def __exit__(self, *a):
        self.path.unlink(missing_ok=True)


def cmd_run(args, root: Path, cfg: dict, log) -> int:
    token = get_token(cfg)
    client = GitHubClient(cfg, token)
    db_path = root / "database" / "discoveries.sqlite"
    write = not args.dry_run
    if args.dry_run:
        tmp = Path(tempfile.mkdtemp()) / "dry.sqlite"
        if db_path.exists():
            shutil.copy(db_path, tmp)
        db_path = tmp
    store = Store(db_path)
    now = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.date else utcnow()
    try:
        with Lock(root / "database" / ".run.lock"):
            agent = Agent(root, cfg, client, store, write_outputs=write, now=now)
            res = agent.run(
                only_categories=args.categories.split(",") if args.categories else None,
                max_queries=args.max_queries, no_download=args.no_download or args.dry_run,
                max_downloads=args.max_downloads, use_trending=False if args.no_trending else None)
    finally:
        store.close()
    if args.dry_run:
        print(res["reports"][0])
    else:
        for p in res["reports"]:
            log.info("Report written: %s", p)
    return 0 if res["status"] == "ok" else 1


def cmd_evaluate(args, root, cfg, log) -> int:
    """Evaluate named repositories (owner/name) without touching history. --deep also stages and inspects the files."""
    from .downloader import discard, stage_repo
    client = GitHubClient(cfg, get_token(cfg))
    tmp = Path(tempfile.mkdtemp())
    store = Store(tmp / "eval.sqlite")
    agent = Agent(tmp, cfg, client, store, write_outputs=False)
    rows = []
    try:
        for fn in args.repos:
            try:
                meta = client.get_repo(fn)
            except GitHubError as e:
                rows.append({"repo": fn, "error": str(e)}); continue
            ev, rel, readme, sec, release = agent.stage1(meta)
            row = {"repo": meta["full_name"], "stars": meta.get("stargazers_count"), "level": rel.level, "category": rel.category, "kind": rel.kind,
                   "score": ev.total, "licence_clear": ev.licence_clear, "gates": ev.gates, "why": rel.reasons[0] if rel.reasons else ""}
            if args.deep and rel.level == "direct" and not ev.gates:
                stage = None
                try:
                    stage, xs = stage_repo(client, meta, tmp / "staging", cfg["download"])
                    ev2, rel2, scan, evidence = agent.stage2(meta, ev, rel, readme, release, sec, stage / "source")
                    row.update(level_after_files=rel2.level, score_after_files=ev2.total, security_risk=scan["risk"],
                               findings=[f"{f['severity']}:{f['check']}:{f['file']}" for f in scan["findings"][:6]], evidence=evidence["notes"][:2])
                except Exception as e:  # noqa: BLE001
                    row["deep_error"] = str(e)[:120]
                finally:
                    if stage is not None:
                        discard(stage)
            rows.append(row)
    finally:
        store.close()
        shutil.rmtree(tmp, ignore_errors=True)
    print(json.dumps(rows, indent=2, default=str))
    return 0


def cmd_reevaluate(args, root, cfg, log) -> int:
    client = GitHubClient(cfg, get_token(cfg))
    store = Store(root / "database" / "discoveries.sqlite")
    try:
        with Lock(root / "database" / ".run.lock"):
            res = Agent(root, cfg, client, store, write_outputs=args.apply).reevaluate_downloads(apply=args.apply)
    finally:
        store.close()
    print(json.dumps(res, indent=2, default=str))
    print("Applied: revoked items were MOVED (not deleted) to discoveries/_revoked/" if args.apply
          else "Dry run: nothing changed. Re-run with --apply to revoke failing items and refresh dossiers.")
    return 0


def cmd_reassess(args, root, cfg, log) -> int:
    """Re-run the current evaluation over earlier decisions. Append-only audit trail in classification_log."""
    client = GitHubClient(cfg, get_token(cfg))
    store = Store(root / "database" / "discoveries.sqlite")
    try:
        with Lock(root / "database" / ".run.lock"):
            ag = Agent(root, cfg, client, store, write_outputs=True)
            res = ag.reassess(args.statuses.split(","), args.limit, args.min_score)
    finally:
        store.close()
    print(json.dumps({k: v for k, v in res.items() if k != "before"}, indent=2, default=str))
    return 0


def cmd_report(args, root, cfg, log) -> int:
    store = Store(root / "database" / "discoveries.sqlite")
    try:
        ag = Agent(root, cfg, None, store)
        ref = datetime.strptime(args.date, "%Y-%m-%d").replace(tzinfo=timezone.utc) if args.date else utcnow()
        print(ag.periodic(args.kind, ref))
    finally:
        store.close()
    return 0


def cmd_status(args, root, cfg, log) -> int:
    store = Store(root / "database" / "discoveries.sqlite")
    try:
        print(json.dumps(store.counts(), indent=2))
        h = notify.health(root, cfg)
        print(f"health: {h['state'].upper()} - {h['detail']}")
        if (root / "logs" / "ALERT.txt").exists():
            print("ALERT file present: " + str(root / "logs" / "ALERT.txt"))
        last = store.db.execute("SELECT id,started_at,finished_at,status,stats_json FROM runs ORDER BY id DESC LIMIT 5").fetchall()
        for r in last:
            print(dict(r))
    finally:
        store.close()
    return 0


def cmd_doctor(args, root, cfg, log) -> int:
    ok = True
    print(f"Data-Intelligence-Agent {__version__}  python {sys.version.split()[0]}  root={root}")
    token = get_token(cfg)
    print("GitHub token:", "present (value not shown)" if token else "NOT SET - unauthenticated limits: 10 searches/min, 60 core calls/hour")
    for d in ("database", "logs", "reports/daily", "discoveries"):
        p = root / d
        try:
            p.mkdir(parents=True, exist_ok=True)
            t = p / ".write-test"; t.write_text("x"); t.unlink()
            print(f"writable: {d}")
        except OSError as e:
            ok = False; print(f"NOT writable: {d} ({e})")
    print("Download mode:", cfg["evaluation"]["download_mode"], "(review = qualifying repositories wait for your approval; auto = download them)")
    print("Alert webhook:", "configured" if os.environ.get(cfg["notifications"]["webhook_env"]) else "not configured (optional)")
    h = notify.health(root, cfg)
    print(f"Run health: {h['state']} - {h['detail']}")
    try:
        data, _ = GitHubClient(cfg, token).get_json("/rate_limit")
        r = data["resources"]
        print(f"API reachable. search remaining {r['search']['remaining']}/{r['search']['limit']}, core remaining {r['core']['remaining']}/{r['core']['limit']}")
    except GitHubError as e:
        ok = False; print("GitHub API NOT reachable:", e)
    return 0 if ok else 1


_ask = input   # indirection so tests can answer prompts


def _confirm(prompt: str, yes: bool) -> bool:
    if yes:
        return True
    if not sys.stdin or not sys.stdin.isatty():
        print("Refusing to continue without confirmation: run this in a terminal, or pass --yes.")
        return False
    try:
        return _ask(prompt + " [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:   # no usable input (piped/closed stdin): treat as "no"
        print("\nNo answer received - nothing changed.")
        return False


def _open_agent(root, cfg, write=True):
    client = GitHubClient(cfg, get_token(cfg))
    store = Store(root / "database" / "discoveries.sqlite")
    return Agent(root, cfg, client, store, write_outputs=write), store


def _print_results(res: list[dict]) -> int:
    for r in res:
        print(("OK    " if r["ok"] else "SKIP  ") + safe_text(r["name"]) + " - " + safe_text(r["message"]))
    return 0 if all(r["ok"] for r in res) else 1


def cmd_shortlist(args, root, cfg, log) -> int:
    ag, store = _open_agent(root, cfg)
    try:
        p = ag.write_shortlist()
        rows = store.awaiting_approval()
    finally:
        store.close()
    print(f"{len(rows)} repositor{'y' if len(rows) == 1 else 'ies'} awaiting your approval (nothing downloaded). Details: {p}")
    for r in rows:
        print(safe_text(f"  {r['score']:>3}  {r['full_name']}  [{r['category']}]  licence {r['license']}  security risk {r['summary'].get('security_risk', '?')}"))
    if rows:
        print("Approve: python run_agent.py approve owner/name ...   Reject: python run_agent.py reject owner/name ...   One by one: python run_agent.py review")
    return 0


def cmd_approve(args, root, cfg, log) -> int:
    ag, store = _open_agent(root, cfg)
    try:
        names = [r["full_name"] for r in store.awaiting_approval()] if args.all else args.repos
        if not names:
            print("Nothing to approve. Name repositories (owner/name) or use --all.")
            return 1
        if args.all and not _confirm(f"Download all {len(names)} shortlisted repositories?", args.yes):
            return 1
        with Lock(root / "database" / ".run.lock"):
            res = ag.approve(names, allowed=("awaiting_approval", "rejected_by_user"))
    finally:
        store.close()
    return _print_results(res)


def cmd_reject(args, root, cfg, log) -> int:
    ag, store = _open_agent(root, cfg)
    try:
        names = [r["full_name"] for r in store.awaiting_approval()] if args.all else args.repos
        if not names:
            print("Nothing to reject. Name repositories (owner/name) or use --all.")
            return 1
        if args.all and not _confirm(f"Reject all {len(names)} shortlisted repositories (records are kept)?", args.yes):
            return 1
        res = ag.reject(names)
    finally:
        store.close()
    return _print_results(res)


def cmd_review(args, root, cfg, log) -> int:
    """Go through the shortlist one repository at a time: approve, reject or skip."""
    ag, store = _open_agent(root, cfg)
    try:
        rows = store.awaiting_approval()
        if not rows:
            print("Nothing is waiting for approval.")
            return 0
        if not sys.stdin or not sys.stdin.isatty():
            if _ask is input:
                print("review is interactive - run it in a terminal (or use approve / reject with names).")
                return 1
        yes, no = [], []
        for i, r in enumerate(rows, 1):
            s = r["summary"]
            print(safe_text(f"\n[{i}/{len(rows)}] {r['full_name']}  {r['url']}\n  score {r['score']}/100 ({r['classification']}), confidence {s.get('confidence', '?')}, licence {s.get('license', r['license'])}", one_line=False))
            print(safe_text(f"  {r.get('description') or s.get('description') or ''}"))
            print(safe_text(f"  value: {s.get('why_useful', '')}"))
            print(safe_text(f"  security: risk {s.get('security_risk', '?')} {s.get('security_counts') or ''}"))
            for t in (s.get("security_top") or [])[:3]:
                print("    - " + safe_text(t))
            while True:
                try:
                    a = _ask("  (a)pprove / (r)eject / (s)kip / (q)uit and apply decisions so far: ").strip().lower()[:1]
                except EOFError:   # input ended (closed stdin / Ctrl-D): same as quit - nothing is lost, nothing is guessed
                    print("\nInput ended - treated as quit; the decisions already made are applied.")
                    a = "q"
                if a in ("a", "r", "s", "q"):
                    break
            if a == "q":
                break
            (yes if a == "a" else no if a == "r" else []).append(r["full_name"])
        rej = ag.reject(no) if no else []
        res = []
        if yes:
            with Lock(root / "database" / ".run.lock"):
                res = ag.approve(yes, allowed=("awaiting_approval",))
        left = len(store.awaiting_approval())
    finally:
        store.close()
    print()
    code = _print_results(rej + res)
    downloaded = sum(1 for r in res if r["ok"])
    print(f"Downloaded {downloaded}, approved but not downloaded {len(res) - downloaded}, rejected {sum(1 for r in rej if r['ok'])}, still on the shortlist {left}.")
    return code


def _dir_size(p: Path) -> int:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) if p.is_dir() else 0


def cmd_downloads(args, root, cfg, log) -> int:
    ag, store = _open_agent(root, cfg)
    try:
        if args.dcmd == "list":
            rows = store.downloaded_repos()
            tracked = set()
            for r in rows:
                p = ag.local_copy_path(r)
                tracked.add(p)
                size = _dir_size(p) / 1e6 if p else 0
                print(safe_text(f"{r['score']:>3}  {r['full_name']}  [{r['category']}]  {r['download_path']}  {size:.1f} MB") + ("" if p and p.exists() else "  (folder missing)"))
            print(f"{len(rows)} downloaded repositor{'y' if len(rows) == 1 else 'ies'} tracked in the database.")
            base = root / "discoveries"
            extra = [d for c in base.iterdir() if c.is_dir() and not c.name.startswith("_") for d in c.iterdir() if d.is_dir() and d.resolve() not in tracked] if base.is_dir() else []
            if extra:
                print(f"{len(extra)} folder(s) in discoveries/ are not tracked as downloaded (never touched by these commands): " + ", ".join(d.name for d in extra[:5]))
            return 0
        if args.dcmd == "delete":
            if not args.repos and not args.all:
                print("Name repositories (owner/name) or use --all.")
                return 1
            n = len(store.downloaded_repos()) if args.all else len(args.repos)
            what = "ALL downloaded repositories" if args.all else f"{n} downloaded repositor{'y' if n == 1 else 'ies'}"
            if not _confirm(f"Delete the local folders of {what}? Database records, history, reports and the GitHub originals are NOT touched.", args.yes):
                return 1
            with Lock(root / "database" / ".run.lock"):
                res = ag.delete_local(None if args.all else args.repos)
            return _print_results(res)
        if args.dcmd == "redownload":
            with Lock(root / "database" / ".run.lock"):
                res = ag.approve(args.repos, allowed=("removed_local",))
            return _print_results(res)
    finally:
        store.close()
    return 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="dia", description="Data Intelligence & Automation Discovery Agent")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="run one discovery cycle")
    r.add_argument("--dry-run", action="store_true", help="search and evaluate only; no downloads, no history written, report printed")
    r.add_argument("--no-download", action="store_true", help="record evaluations but download nothing")
    r.add_argument("--max-queries", type=int)
    r.add_argument("--max-downloads", type=int)
    r.add_argument("--categories", help="comma list, e.g. statistics,data-storytelling")
    r.add_argument("--no-trending", action="store_true")
    r.add_argument("--date", help="override today's date (YYYY-MM-DD)")
    rp = sub.add_parser("report", help="regenerate a weekly/monthly report from history")
    rp.add_argument("kind", choices=["weekly", "monthly"])
    rp.add_argument("--date")
    ev = sub.add_parser("evaluate", help="evaluate named repos (owner/name) without writing history")
    ev.add_argument("repos", nargs="+")
    ev.add_argument("--deep", action="store_true", help="also stage the files, run the security scan and evidence check, then discard")
    rv = sub.add_parser("reevaluate", help="re-score already-downloaded repos under the current rubric")
    rv.add_argument("--apply", action="store_true", help="move failing items to discoveries/_revoked and refresh dossiers")
    ra = sub.add_parser("reassess", help="re-evaluate earlier rejected/watch-listed/quarantined/revoked repos under the current rubric")
    ra.add_argument("--statuses", default="revoked,quarantined_security,watchlist_indirect,below_threshold,deferred,rejected_irrelevant")
    ra.add_argument("--limit", type=int, default=60)
    ra.add_argument("--min-score", type=int, default=0)
    sub.add_parser("status", help="show history counts and recent runs")
    sub.add_parser("doctor", help="check environment, credentials and API access")
    sub.add_parser("shortlist", help="list (and write reports/review/shortlist.md) the qualifying repositories waiting for your approval")
    sub.add_parser("review", help="go through the shortlist one by one: approve / reject / skip")
    ap_ = sub.add_parser("approve", help="download the named shortlisted repositories (owner/name ...)")
    ap_.add_argument("repos", nargs="*")
    ap_.add_argument("--all", action="store_true", help="approve every shortlisted repository")
    ap_.add_argument("--yes", action="store_true", help="do not ask for confirmation with --all")
    rj = sub.add_parser("reject", help="reject shortlisted repositories (the record is kept; they are not shortlisted again)")
    rj.add_argument("repos", nargs="*")
    rj.add_argument("--all", action="store_true")
    rj.add_argument("--yes", action="store_true")
    dl = sub.add_parser("downloads", help="manage the local copies in discoveries/ (history and evaluations are never deleted)")
    dls = dl.add_subparsers(dest="dcmd", required=True)
    dls.add_parser("list", help="show downloaded repositories")
    dd = dls.add_parser("delete", help="delete local folders of named repositories (or --all)")
    dd.add_argument("repos", nargs="*")
    dd.add_argument("--all", action="store_true")
    dd.add_argument("--yes", action="store_true", help="skip the confirmation prompt")
    dr = dls.add_parser("redownload", help="download again a repository whose local copy you deleted (re-checked and re-scanned)")
    dr.add_argument("repos", nargs="+")
    args = ap.parse_args(argv)

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = resolve_root()
    try:
        cfg = load_config(root)
    except ValueError as e:   # includes invalid download_mode / shortlist limit and malformed JSON: a plain message, no traceback
        print(f"Configuration error: {e}", file=sys.stderr)
        return 2
    log = setup_logging(root / "logs", verbose=args.verbose)
    try:
        return {"run": cmd_run, "evaluate": cmd_evaluate, "reevaluate": cmd_reevaluate, "reassess": cmd_reassess, "report": cmd_report, "status": cmd_status, "doctor": cmd_doctor,
                "shortlist": cmd_shortlist, "review": cmd_review, "approve": cmd_approve, "reject": cmd_reject, "downloads": cmd_downloads}[args.cmd](args, root, cfg, log)
    except SystemExit:
        raise
    except Exception as e:  # noqa: BLE001
        log.exception("fatal: %s", e)
        return 2


if __name__ == "__main__":
    sys.exit(main())
