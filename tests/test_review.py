"""Review-before-download, selective approval, local copy management and backlog limits."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from fixtures import *  # noqa: F401,F403
from dia import __main__ as cli
from dia.agent import Agent
from dia.config import load_config
from dia.store import Store

ITEMS = [GOOD, STATS, VIZ, MCPDB]                       # all four qualify (verified: 4 downloads in auto mode)
ZIPS = {"pingouin-lite": GOOD_ZIP, "chartkit": GOOD_ZIP, "duckdb-mcp": GOOD_ZIP}


def make_cfg(mode="review", **disc):
    cfg = json.loads(json.dumps(CFG))
    cfg["evaluation"]["download_mode"] = mode
    cfg["discovery"].update(disc)
    return cfg


class Env(unittest.TestCase):
    mode = "review"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("reports/daily", "database", "logs"):
            (self.tmp / d).mkdir(parents=True)
        self.store = Store(self.tmp / "database" / "t.sqlite")
        self.client = FakeClient(list(ITEMS), zips=dict(ZIPS))

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def agent(self, mode=None, day=0, cfg=None, client=None):
        return Agent(self.tmp, cfg or make_cfg(mode or self.mode), client or self.client, self.store, now=NOW + timedelta(days=day))

    def run_agent(self, mode=None, day=0, cfg=None, client=None):
        ag = self.agent(mode, day, cfg, client)
        ag.run(max_queries=1, use_trending=False)
        return ag

    def status(self, name):
        r = self.store.get_repo("acme/" + name)
        return r["status"] if r else None

    def folders(self):
        d = self.tmp / "discoveries"
        return sorted(p.name for p in d.glob("*/*") if p.is_dir()) if d.exists() else []

    def count(self, table):
        return self.store.db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


class ReviewModeTests(Env):
    def test_review_mode_scans_and_shortlists_but_downloads_nothing(self):
        ag = self.run_agent()
        self.assertEqual(ag.stats["awaiting_approval"], 4)
        self.assertEqual(ag.stats["downloaded"], 0)
        self.assertEqual(self.folders(), [])                                  # nothing kept
        self.assertEqual([p for p in (self.tmp / "database" / "staging").glob("*")], [])   # scanned snapshots discarded
        self.assertEqual({r["status"] for r in self.store.db.execute("SELECT status FROM repos")}, {"awaiting_approval"})
        text = (self.tmp / "reports" / "review" / "shortlist.md").read_text(encoding="utf-8")
        for needle in ("acme/storystats", "https://github.com/acme/storystats", "/100", "Licence", "Static security findings", "Practical value", "approve acme/storystats"):
            self.assertIn(needle, text)
        daily = (self.tmp / "reports" / "daily" / "2026-11-28.md").read_text(encoding="utf-8")
        self.assertIn("Awaiting your approval", daily)

    def test_default_is_review_and_auto_stays_available(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("DIA_DOWNLOAD_MODE", None)
            self.assertEqual(load_config(ROOT)["evaluation"]["download_mode"], "review")
            os.environ["DIA_DOWNLOAD_MODE"] = "auto"
            self.assertEqual(load_config(ROOT)["evaluation"]["download_mode"], "auto")
            os.environ["DIA_DOWNLOAD_MODE"] = "sometimes"
            with self.assertRaises(ValueError):
                load_config(ROOT)

    def test_github_actions_workflow_pins_auto_mode(self):
        wf = (ROOT / ".github" / "workflows" / "daily-discovery.yml").read_text(encoding="utf-8")
        self.assertIn("DIA_DOWNLOAD_MODE: auto", wf)

    def test_auto_mode_behaviour_is_unchanged(self):
        ag = self.run_agent("auto")
        self.assertEqual(ag.stats["downloaded"], 4)
        self.assertEqual(len(self.folders()), 4)
        self.assertEqual(self.status("storystats"), "downloaded")

    def test_dry_run_style_no_download_never_shortlists(self):
        ag = self.agent()
        ag.run(max_queries=1, use_trending=False, no_download=True)
        self.assertEqual(ag.stats["awaiting_approval"], 0)
        self.assertEqual(self.folders(), [])

    def test_shortlist_is_limited_and_ordered_and_the_rest_stay_in_the_backlog(self):
        cfg = make_cfg()
        cfg["evaluation"]["review_shortlist_max"] = 2
        ag = self.run_agent(cfg=cfg)
        self.assertEqual(ag.stats["awaiting_approval"], 2)
        self.assertEqual(ag.stats["held_for_next_review"], 2)
        self.assertEqual(self.store.backlog_size(), 2)
        top = {r["full_name"] for r in self.store.awaiting_approval()}
        self.assertNotIn("acme/duckdb-mcp", top)                              # lowest score (85) is the one held back
        ag2 = self.run_agent(day=1, cfg=cfg, client=FakeClient(list(ITEMS), zips=dict(ZIPS)))   # next run: the held-back candidates get their turn
        self.assertEqual(self.status("duckdb-mcp"), "awaiting_approval")
        self.assertEqual(self.count("repos"), 4)
        self.assertEqual(len(self.store.awaiting_approval()), 4)


class ApprovalTests(Env):
    def setUp(self):
        super().setUp()
        self.ag = self.run_agent()

    def test_only_approved_repositories_are_downloaded(self):
        res = self.ag.approve(["acme/storystats", "acme/chartkit"], allowed=("awaiting_approval",))
        self.assertTrue(all(r["ok"] for r in res), res)
        self.assertEqual(self.folders(), ["acme__chartkit", "acme__storystats"])
        self.assertEqual(self.status("storystats"), "downloaded")
        self.assertEqual(self.status("pingouin-lite"), "awaiting_approval")   # unselected: not downloaded, still on the shortlist
        self.assertEqual(self.status("duckdb-mcp"), "awaiting_approval")
        row = self.store.get_repo("acme/storystats")
        self.assertTrue((self.tmp / row["download_path"] / "_discovery" / "DISCOVERY.md").is_file())   # dossier written as before
        self.assertTrue((self.tmp / row["download_path"] / "UNTRUSTED.txt").is_file())

    def test_approval_does_not_bypass_security_checks(self):
        self.client.zips["storystats"] = QUARANTINE_ZIP                        # the repository changed after it was shortlisted
        res = self.ag.approve(["acme/storystats"], allowed=("awaiting_approval",))
        self.assertFalse(res[0]["ok"])
        self.assertEqual(self.status("storystats"), "quarantined_security")
        self.assertEqual(self.folders(), [])

    def test_approve_refuses_repos_that_are_not_on_the_shortlist(self):
        self.ag.approve(["acme/storystats"], allowed=("awaiting_approval",))
        res = self.ag.approve(["acme/storystats", "acme/unknown"], allowed=("awaiting_approval",))
        self.assertFalse(res[0]["ok"]); self.assertIn("status is 'downloaded'", res[0]["message"])
        self.assertFalse(res[1]["ok"]); self.assertIn("not in the discovery database", res[1]["message"])
        self.assertEqual(self.folders(), ["acme__storystats"])               # no second copy

    def test_rejection_keeps_the_record_and_is_never_reshortlisted(self):
        before_evals = self.count("evaluations")
        res = self.ag.reject(["acme/chartkit"])
        self.assertTrue(res[0]["ok"])
        self.assertEqual(self.status("chartkit"), "rejected_by_user")
        self.assertEqual(self.count("evaluations"), before_evals)             # history untouched
        self.assertIsNotNone(self.store.get_repo("acme/chartkit"))
        self.store.db.execute("UPDATE repos SET evaluated_pushed_at=? WHERE full_name='acme/chartkit'", (iso(120),)); self.store.db.commit()   # simulate a meaningful update
        ag2 = self.run_agent(day=1, client=FakeClient(list(ITEMS), zips=dict(ZIPS)))
        self.assertEqual(self.status("chartkit"), "rejected_by_user")        # not rediscovered or re-shortlisted
        self.assertGreaterEqual(ag2.stats["duplicates"], 1)
        self.assertEqual(self.folders(), [])
        log = self.store.db.execute("SELECT new_decision FROM classification_log WHERE full_name='acme/chartkit' ORDER BY id").fetchall()
        self.assertEqual([r[0] for r in log], ["awaiting_approval", "rejected_by_user"])

    def test_rejected_repository_can_still_be_approved_later(self):
        self.ag.reject(["acme/chartkit"])
        res = self.ag.approve(["acme/chartkit"], allowed=("awaiting_approval", "rejected_by_user"))
        self.assertTrue(res[0]["ok"], res)
        self.assertEqual(self.status("chartkit"), "downloaded")

    def test_reject_only_applies_to_shortlisted_repositories(self):
        self.ag.approve(["acme/storystats"], allowed=("awaiting_approval",))
        self.assertFalse(self.ag.reject(["acme/storystats"])[0]["ok"])
        self.assertEqual(self.status("storystats"), "downloaded")


class LocalCopyTests(Env):
    mode = "auto"

    def setUp(self):
        super().setUp()
        self.ag = self.run_agent()
        self.assertEqual(len(self.folders()), 4)

    def snapshot(self):
        return {t: self.count(t) for t in ("repos", "evaluations", "classification_log", "runs")}

    def test_delete_one_removes_only_that_folder_and_keeps_all_records(self):
        before = self.snapshot()
        report = (self.tmp / "reports" / "daily" / "2026-11-28.md").read_text(encoding="utf-8")
        res = self.ag.delete_local(["acme/chartkit"])
        self.assertTrue(res[0]["ok"], res)
        self.assertEqual(self.folders(), ["acme__duckdb-mcp", "acme__pingouin-lite", "acme__storystats"])
        row = self.store.get_repo("acme/chartkit")
        self.assertEqual((row["status"], row["download_path"], row["score"]), ("removed_local", None, 89))
        after = self.snapshot()
        self.assertEqual((after["repos"], after["evaluations"], after["runs"]), (before["repos"], before["evaluations"], before["runs"]))
        self.assertEqual(after["classification_log"], before["classification_log"] + 1)   # the deletion is itself logged
        self.assertEqual((self.tmp / "reports" / "daily" / "2026-11-28.md").read_text(encoding="utf-8"), report)   # reports untouched
        self.assertEqual(self.status("storystats"), "downloaded")

    def test_delete_multiple_and_delete_all(self):
        res = self.ag.delete_local(["acme/storystats", "acme/chartkit"])
        self.assertTrue(all(r["ok"] for r in res))
        self.assertEqual(self.folders(), ["acme__duckdb-mcp", "acme__pingouin-lite"])
        res = self.ag.delete_local(None)
        self.assertEqual(len(res), 2); self.assertTrue(all(r["ok"] for r in res))
        self.assertEqual(self.folders(), [])
        self.assertEqual(self.count("repos"), 4)                              # every discovery record is still there
        self.assertEqual({r[0] for r in self.store.db.execute("SELECT status FROM repos")}, {"removed_local"})

    def test_delete_refuses_unknown_and_not_downloaded_names(self):
        res = self.ag.delete_local(["acme/nothing"])
        self.assertFalse(res[0]["ok"])
        self.ag.delete_local(["acme/chartkit"])
        self.assertFalse(self.ag.delete_local(["acme/chartkit"])[0]["ok"])    # already removed

    def test_delete_never_touches_paths_outside_discoveries(self):
        outside = self.tmp / "keep-me"
        outside.mkdir(); (outside / "f.txt").write_text("x")
        self.store.db.execute("UPDATE repos SET download_path='../keep-me' WHERE full_name='acme/chartkit'"); self.store.db.commit()
        res = self.ag.delete_local(["acme/chartkit"])
        self.assertFalse(res[0]["ok"])
        self.assertTrue((outside / "f.txt").exists())
        self.assertEqual(self.status("chartkit"), "downloaded")

    def test_deleted_repository_is_not_silently_downloaded_again(self):
        self.ag.delete_local(["acme/chartkit"])
        self.store.db.execute("UPDATE repos SET evaluated_pushed_at=? WHERE full_name='acme/chartkit'", (iso(120),)); self.store.db.commit()   # meaningful update upstream
        self.run_agent(day=1, client=FakeClient(list(ITEMS), zips=dict(ZIPS)))
        self.assertEqual(self.status("chartkit"), "removed_local")
        self.assertNotIn("acme__chartkit", self.folders())

    def test_explicit_redownload_restores_the_copy_and_keeps_history(self):
        first_seen = self.store.get_repo("acme/chartkit")["first_seen"]
        n_eval = self.count("evaluations")
        self.ag.delete_local(["acme/chartkit"])
        res = self.ag.approve(["acme/chartkit"], allowed=("removed_local",))
        self.assertTrue(res[0]["ok"], res)
        row = self.store.get_repo("acme/chartkit")
        self.assertEqual(row["status"], "downloaded")
        self.assertTrue((self.tmp / row["download_path"] / "source").is_dir())
        self.assertEqual(row["first_seen"], first_seen)                       # discovery history not reset
        self.assertGreater(self.count("evaluations"), n_eval)                 # a new evaluation is appended, none removed
        logs = [r[0] for r in self.store.db.execute("SELECT new_decision FROM classification_log WHERE full_name='acme/chartkit' ORDER BY id")]
        self.assertEqual(logs, ["downloaded", "removed_local", "downloaded"])

    def test_redownload_only_works_for_removed_repositories(self):
        res = self.ag.approve(["acme/storystats"], allowed=("removed_local",))   # still downloaded: nothing to restore
        self.assertFalse(res[0]["ok"])
        self.assertEqual(len([f for f in self.folders() if "storystats" in f]), 1)

    def test_deleting_does_not_corrupt_duplicate_detection_or_reports(self):
        self.ag.delete_local(None)
        ag2 = self.run_agent(day=1, client=FakeClient(list(ITEMS), zips=dict(ZIPS)))
        self.assertEqual(ag2.stats["evaluated"], 0)
        self.assertEqual(ag2.stats["duplicates"], 4)
        self.assertEqual(self.folders(), [])
        self.assertEqual(self.store.db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        pool = [p.get("full_name") for p in ag2.workflow_pool()]
        self.assertEqual(pool, [])                                            # deleted copies are no longer "held in discoveries/"


class BacklogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.store = Store(self.tmp / "t.sqlite")

    def tearDown(self):
        self.store.close(); shutil.rmtree(self.tmp, ignore_errors=True)

    def add(self, n, start=0, size=50):
        self.store.backlog_add([(f"o/r{i}", {"full_name": f"o/r{i}", "pad": "x" * size}, None, float(i)) for i in range(start, start + n)])

    def age(self, names, days):
        old = (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.store.db.executemany("UPDATE backlog SET added_at=? WHERE full_name=?", [(old, n) for n in names])
        self.store.db.commit()

    def test_every_expired_row_is_removed_not_just_the_top_ones(self):
        self.add(100)                                                        # priorities 0..99
        self.age([f"o/r{i}" for i in range(0, 90)], days=40)                 # 90 expired rows, mostly LOW priority
        taken = self.store.backlog_take(5, 14)
        self.assertEqual(self.store.backlog_size(), 10)                      # the old implementation only inspected the 5 rows it took
        self.assertEqual([n for n, _, _ in taken], [f"o/r{i}" for i in range(99, 94, -1)])

    def test_backlog_is_capped_keeping_the_highest_priority(self):
        self.add(350)
        removed = self.store.backlog_prune(14, 300)
        self.assertEqual(removed, 50)
        self.assertEqual(self.store.backlog_size(), 300)
        names = {r[0] for r in self.store.db.execute("SELECT full_name FROM backlog")}
        self.assertIn("o/r349", names); self.assertIn("o/r50", names)
        self.assertNotIn("o/r49", names); self.assertNotIn("o/r0", names)

    def test_pruning_never_touches_history_tables(self):
        self.store.upsert_repo(GOOD, "data-storytelling", 80, "Very Good", "downloaded", None)
        self.store.record_evaluation("acme/storystats", 1, 80, "Very Good", "data-storytelling", "downloaded", "r", {})
        self.add(20); self.age([f"o/r{i}" for i in range(20)], 99)
        self.store.backlog_prune(14, 5)
        self.assertEqual(self.store.backlog_size(), 0)
        for t in ("repos", "evaluations"):
            self.assertEqual(self.store.db.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0], 1)

    def test_compaction_makes_the_database_file_smaller(self):
        self.add(600, size=6000)
        self.store.db.commit()
        path = self.tmp / "t.sqlite"
        big = path.stat().st_size
        self.store.backlog_prune(14, 10)
        self.assertTrue(self.store.compact(min_free_bytes=1000))
        self.assertLess(path.stat().st_size, big / 5)
        self.assertEqual(self.store.backlog_size(), 10)

    def test_agent_enforces_the_cap_on_overflow(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            for d in ("reports/daily", "database", "logs"):
                (tmp / d).mkdir(parents=True)
            store = Store(tmp / "database" / "b.sqlite")
            cfg = make_cfg("auto", max_candidates_per_run=3, other_probe_per_run=0, backlog_max_size=4)
            items = [meta(f"data-storytelling-tool-{i}", f"Data storytelling and automated insights tool number {i}", ["data-storytelling"]) for i in range(12)]
            ag = Agent(tmp, cfg, FakeClient(items, readmes={m["name"]: "# t\nshort" for m in items}), store, now=NOW)
            ag.run(max_queries=1, use_trending=False)
            self.assertEqual(store.backlog_size(), 4)                        # 9 overflowed, only the 4 best are kept
            store.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CommandLineTests(Env):
    """The real command-line entry points, with the GitHub client replaced by the offline fake."""

    def setUp(self):
        super().setUp()
        self.run_agent()
        self.store.close()
        (self.tmp / "configuration").mkdir()
        shutil.copy(ROOT / "configuration" / "config.json", self.tmp / "configuration" / "config.json")
        self.p = [mock.patch.dict(os.environ, {"DIA_ROOT": str(self.tmp)}), mock.patch.object(cli, "GitHubClient", lambda cfg, token: self.client)]
        for p in self.p:
            p.start()
        os.environ.pop("DIA_DOWNLOAD_MODE", None)
        self.store = Store(self.tmp / "database" / "t.sqlite")               # keep tearDown happy; commands use database/discoveries.sqlite
        shutil.copy(self.tmp / "database" / "t.sqlite", self.tmp / "database" / "discoveries.sqlite")

    def tearDown(self):
        for p in self.p:
            p.stop()
        super().tearDown()

    def cli(self, *args, answers=()):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(cli, "_ask", side_effect=list(answers)):
            code = cli.main(list(args))
        return code, out.getvalue()

    def db(self):
        return Store(self.tmp / "database" / "discoveries.sqlite")

    def test_shortlist_approve_list_delete_redownload_round_trip(self):
        code, out = self.cli("shortlist")
        self.assertEqual(code, 0); self.assertIn("4 repositories awaiting your approval", out)
        code, out = self.cli("approve", "acme/storystats", "acme/duckdb-mcp")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.folders(), ["acme__duckdb-mcp", "acme__storystats"])
        code, out = self.cli("downloads", "list")
        self.assertIn("acme/storystats", out); self.assertNotIn("acme/chartkit", out)
        code, out = self.cli("downloads", "delete", "acme/storystats", answers=["n"])   # asked, answered no -> nothing deleted
        self.assertNotEqual(code, 0); self.assertEqual(len(self.folders()), 2)
        code, out = self.cli("downloads", "delete", "acme/storystats", "--yes")
        self.assertEqual(code, 0, out); self.assertEqual(self.folders(), ["acme__duckdb-mcp"])
        code, out = self.cli("downloads", "redownload", "acme/storystats")
        self.assertEqual(code, 0, out); self.assertEqual(len(self.folders()), 2)
        code, out = self.cli("downloads", "delete", "--all", "--yes")
        self.assertEqual(code, 0, out); self.assertEqual(self.folders(), [])
        db = self.db()
        self.assertEqual(db.db.execute("SELECT COUNT(*) FROM repos").fetchone()[0], 4)
        db.close()

    def test_interactive_review_approves_some_and_rejects_others(self):
        # shortlist order is by score: storystats, pingouin-lite, chartkit (89 each, name order), duckdb-mcp (85)
        code, out = self.cli("review", answers=["a", "r", "s", "q"])
        self.assertEqual(code, 0, out)
        db = self.db()
        st = {r["full_name"]: r["status"] for r in db.db.execute("SELECT full_name, status FROM repos")}
        db.close()
        self.assertEqual(sorted(st.values()), ["awaiting_approval", "awaiting_approval", "downloaded", "rejected_by_user"])
        self.assertEqual(len(self.folders()), 1)

    def test_closed_stdin_at_a_confirmation_prompt_deletes_nothing(self):
        self.cli("approve", "acme/storystats")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(cli, "_ask", side_effect=EOFError), mock.patch.object(cli.sys, "stdin", mock.Mock(isatty=lambda: True)):
            code = cli.main(["downloads", "delete", "--all"])
        self.assertNotEqual(code, 0)
        self.assertEqual(self.folders(), ["acme__storystats"])

    def test_approve_all_requires_confirmation(self):
        code, _ = self.cli("approve", "--all", answers=["n"])
        self.assertNotEqual(code, 0); self.assertEqual(self.folders(), [])
        code, out = self.cli("approve", "--all", "--yes")
        self.assertEqual(code, 0, out); self.assertEqual(len(self.folders()), 4)


if __name__ == "__main__":
    unittest.main()
