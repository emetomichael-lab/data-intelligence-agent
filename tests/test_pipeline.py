"""End-to-end pipeline, duplicate detection, safe extraction, GitHub client resilience, reports, alerts. Offline."""
import io
import json
import shutil
import tempfile
import unittest
import urllib.error
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fixtures import *  # noqa: F401,F403
from dia import notify, report
from dia.agent import Agent
from dia.downloader import UnsafeArchive, safe_extract
from dia.github import GitHubClient, RateLimited, parse_trending
from dia.store import Store
from dia.util import redact


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("discoveries/data-storytelling", "discoveries/statistics", "reports/daily", "reports/weekly", "reports/monthly", "database", "logs"):
            (self.tmp / d).mkdir(parents=True)
        self.store = Store(self.tmp / "database" / "t.sqlite")

    def tearDown(self):
        self.store.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def run_agent(self, items, now=NOW, cfg=CFG, zips=None, **kw):
        client = FakeClient(items, zips)
        ag = Agent(self.tmp, cfg, client, self.store, now=now)
        res = ag.run(max_queries=2, use_trending=False, **kw)
        return client, ag, res

    def decisions(self, ag):
        return {i["full_name"].split("/")[1]: i["decision"] for i in ag.items}


class PipelineTests(Base):
    def test_full_cycle_only_direct_repos_download(self):
        client, ag, res = self.run_agent([GOOD, TUTORIAL, NOLIC, ARCHIVED, SECURITY, SEO, CODEREVIEW, WORD_REPORT])
        d = self.decisions(ag)
        self.assertEqual(d["storystats"], "downloaded")
        self.assertEqual(d["clean-it"], "manual_review_licence")          # direct but licence unclear -> manual list
        self.assertEqual(d["old-viz"], "rejected")                        # archived
        for n in ("python-data-science-course", "claude-bughunter", "seo-mcp", "review-skill"):
            self.assertEqual(d[n], "rejected_irrelevant", n)
        self.assertNotIn(d["docx-from-files"], ("downloaded",))
        self.assertEqual(client.downloads, ["acme/storystats"])
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["stats"]["downloaded"], 1)
        self.assertEqual(list((self.tmp / "database" / "staging").glob("*")), [])   # staging always emptied

    def test_dossier_has_required_sections_and_honest_security_language(self):
        self.run_agent([GOOD])
        dd = self.tmp / "discoveries" / "data-storytelling" / "acme__storystats"
        self.assertTrue((dd / "UNTRUSTED.txt").is_file() and (dd / "source" / "README.md").is_file())
        self.assertFalse((dd / "source" / "link").exists())               # symlink skipped
        t = (dd / "_discovery" / "DISCOVERY.md").read_text(encoding="utf-8")
        for needle in ["Direct relevance assessment", "What it actually does", "The problem it solves", "How I could use it in a real data project",
                       "Example workflow", "Installation and integration requirements", "Dependencies", "Licence", "Security findings",
                       "Static checks completed", "Security concerns identified", "Checks NOT performed", "Manual review required",
                       "Last meaningful update", "Reasons for recommending it", "Practical Value to a Data Analyst",
                       "pandas>=2", "narrate", "Supported by evidence inside the repository"]:
            self.assertIn(needle, t, needle)
        self.assertNotIn("completely safe", t.lower())
        self.assertIn("NOT a guarantee", t)
        meta_json = json.loads((dd / "_discovery" / "metadata.json").read_text(encoding="utf-8"))
        self.assertIn("checks_not_performed", meta_json["security"])

    def test_serious_static_finding_quarantines_and_discards(self):
        client, ag, res = self.run_agent([GOOD], zips={"storystats": QUARANTINE_ZIP})
        self.assertEqual(self.decisions(ag)["storystats"], "quarantined_security")
        self.assertEqual(res["stats"]["quarantined"], 1)
        self.assertEqual(list((self.tmp / "discoveries" / "data-storytelling").glob("*")), [])
        self.assertEqual(list((self.tmp / "database" / "staging").glob("*")), [])
        self.assertEqual(self.store.get_repo("acme/storystats")["status"], "quarantined_security")
        self.assertIn("install-script", ag.items[0]["reason"])

    def test_readme_claim_without_repository_evidence_goes_to_watchlist(self):
        client, ag, res = self.run_agent([GOOD], zips={"storystats": NO_EVIDENCE_ZIP})
        self.assertEqual(self.decisions(ag)["storystats"], "watchlist_indirect")
        self.assertEqual(list((self.tmp / "discoveries" / "data-storytelling").glob("*")), [])
        self.assertIn("downgraded after inspecting files", ag.items[0]["reason"] + " ".join(ag.items[0]["relevance_reasons"]))

    def test_script_project_without_any_manifest_is_accepted(self):
        zip_ = make_zip({"README.md": GOOD_README, "analysis.py": DATA_PY, "helpers.py": DATA_PY})
        client, ag, res = self.run_agent([GOOD], zips={"storystats": zip_})
        self.assertEqual(self.decisions(ag)["storystats"], "downloaded")
        self.assertIn("Python script", " ".join(ag.items[0].get("evidence_notes", [])))

    def test_duplicates_skipped_on_second_run(self):
        self.run_agent([GOOD, TUTORIAL])
        client, ag, res = self.run_agent([GOOD, TUTORIAL], now=NOW + timedelta(days=1))
        self.assertEqual((client.downloads, res["stats"]["duplicates"], res["stats"]["evaluated"]), ([], 2, 0))

    def test_meaningful_update_reevaluates_but_never_overwrites(self):
        self.run_agent([GOOD])
        client, ag, res = self.run_agent([dict(GOOD, pushed_at=iso(-40))], now=NOW + timedelta(days=41))
        self.assertEqual(self.decisions(ag)["storystats"], "updated_already_downloaded")
        self.assertEqual(client.downloads, [])
        cfg2 = json.loads(json.dumps(CFG)); cfg2["evaluation"]["redownload_on_update"] = True
        self.run_agent([dict(GOOD, pushed_at=iso(-80))], now=NOW + timedelta(days=81), cfg=cfg2)
        self.assertEqual(len(list((self.tmp / "discoveries" / "data-storytelling").glob("acme__storystats*"))), 2)

    def test_old_rubric_rows_are_rescored(self):
        self.run_agent([GOOD])
        self.store.db.execute("UPDATE repos SET rubric=1"); self.store.db.commit()
        action, why = self.store.classify_candidate("acme/storystats", GOOD["pushed_at"], 30, None, 40, 3000, 2)
        self.assertEqual(action, "retry"); self.assertIn("rubric", why)

    def test_established_projects_only_reevaluated_on_new_release(self):
        self.run_agent([dict(GOOD, stargazers_count=50000)])
        a, _ = self.store.classify_candidate("acme/storystats", iso(-100), 30, None, 50000, 3000, 2)
        b, _ = self.store.classify_candidate("acme/storystats", iso(-100), 30, "v9.9", 50000, 3000, 2)
        self.assertEqual((a, b), ("duplicate", "updated"))

    def test_download_cap_defers_extras(self):
        a, b = meta("storystats", GOOD["description"], GOOD["topics"]), meta("storystats-two", GOOD["description"], GOOD["topics"])
        client = FakeClient([a, b], readmes={**README_BY, "storystats-two": GOOD_README})
        ag = Agent(self.tmp, CFG, client, self.store, now=NOW)
        ag.run(max_queries=2, use_trending=False, max_downloads=1)
        self.assertEqual(len(client.downloads), 1)
        self.assertEqual(list(self.decisions(ag).values()).count("deferred"), 1)

    def test_dry_run_writes_nothing(self):
        client = FakeClient([GOOD])
        ag = Agent(self.tmp, CFG, client, self.store, write_outputs=False, now=NOW)
        ag.run(max_queries=1, use_trending=False, no_download=True)
        self.assertEqual((client.downloads, self.store.counts()["evaluations"], list((self.tmp / "reports" / "daily").glob("*.md"))), ([], 0, []))
        self.assertIn("would_download", self.decisions(ag).values())

    def test_query_rotation_prefers_least_recently_run(self):
        ag = Agent(self.tmp, CFG, FakeClient([]), self.store, now=NOW)
        first = ag.plan_queries(max_queries=6)
        for p in first:
            self.store.record_query(p["qid"], "x", 0)
        self.assertTrue({p["qid"] for p in first}.isdisjoint({p["qid"] for p in ag.plan_queries(max_queries=6)}))

    def test_queries_cover_all_eight_categories_and_three_windows(self):
        ag = Agent(self.tmp, CFG, FakeClient([]), self.store, now=NOW)
        plan = ag.plan_queries(max_queries=10_000)
        cats = {p["category"] for p in plan if p["category"]}
        self.assertEqual(len(cats), 8)
        for w in ("|new|", "|upd|", "|rise|"):
            self.assertTrue(any(w in p["qid"] for p in plan))
        self.assertTrue(any("org:" in p["q"] for p in plan))
        self.assertGreaterEqual(len(plan), 300)

    def test_every_run_touches_all_categories(self):
        ag = Agent(self.tmp, CFG, FakeClient([]), self.store, now=NOW)
        plan = ag.plan_queries(max_queries=16)
        self.assertGreaterEqual(len({p["category"] for p in plan if p["category"]}), 8)

    def test_reevaluate_revokes_previously_downloaded_offtopic_repo(self):
        # simulate a v1 download of the security repo
        folder = self.tmp / "discoveries" / "data-storytelling" / "acme__claude-bughunter"
        (folder / "source").mkdir(parents=True)
        (folder / "source" / "README.md").write_text(SECURITY_README)
        (folder / "source" / "SKILL.md").write_text("pentest payloads")
        self.store.upsert_repo(SECURITY, "data-storytelling", 82, "Very Good", "downloaded", None, "discoveries/data-storytelling/acme__claude-bughunter", None, 1)
        ag = Agent(self.tmp, CFG, FakeClient([SECURITY]), self.store, now=NOW)
        out = ag.reevaluate_downloads(apply=True)
        self.assertEqual(out[0]["verdict"], "REVOKE")
        self.assertFalse(folder.exists())
        self.assertTrue((self.tmp / "discoveries" / "_revoked" / "acme__claude-bughunter").exists())   # moved, not deleted
        self.assertNotEqual(self.store.get_repo("acme/claude-bughunter")["status"], "downloaded")


class ReportTests(Base):
    def test_no_invented_winners_when_nothing_qualifies(self):
        _, ag, res = self.run_agent([TUTORIAL, SECURITY, SEO])
        md = res["reports"][0].read_text(encoding="utf-8")
        self.assertIn("No discovery fully qualified today", md)
        self.assertNotIn("Best statistical tool", md)
        self.assertIn("What You Can Build With These Discoveries", md)

    def test_winners_only_for_categories_that_have_a_qualifier(self):
        _, ag, res = self.run_agent([GOOD, STATS], zips={"pingouin-lite": make_zip({"README.md": STATS_README, "requirements.txt": "scipy\nstatsmodels\npandas\n", "pyproject.toml": "[project]\nname='p'\n", "s.py": DATA_PY})})
        md = res["reports"][0].read_text(encoding="utf-8")
        for s in ("Best statistical tool", "Best data storytelling tool", "Best overall discovery", "Best visualisation tool", "Best research / data acquisition tool"):
            self.assertIn(s, md)
        row = lambda label: [l for l in md.splitlines() if l.startswith(f"| {label}")][0]
        self.assertIn("pingouin-lite", row("Best statistical tool"))
        self.assertIn("storystats", row("Best data storytelling tool"))
        self.assertIn("_none qualified_", row("Best visualisation tool"))
        self.assertIn("_none qualified_", row("Best research / data acquisition tool"))
        self.assertIn("What You Can Build With These Discoveries", md)
        self.assertIn("NOT verified", md.split("What You Can Build")[1]) if "Limitations" in md else None
        self.assertNotIn("Automated acquisition into validated data", md)        # no invented combinations

    def test_watchlist_section_lists_indirect_and_licence_items(self):
        _, ag, res = self.run_agent([GOOD, NOLIC])
        md = res["reports"][0].read_text(encoding="utf-8")
        self.assertIn("Manual Review Watchlist", md)
        self.assertIn("clean-it", md.split("Manual Review Watchlist")[1])

    def test_weekly_and_monthly_from_history(self):
        # The store stamps evaluations with the clock; freeze that clock at NOW so the fixed report period below always contains them
        # (this test used to depend on the real date and failed once the wall clock passed 2026-11-28).
        with mock.patch("dia.store.utcnow", return_value=NOW):
            self.run_agent([GOOD])
        ag = Agent(self.tmp, CFG, None, self.store, now=NOW)
        self.assertIn("acme/storystats", ag.periodic("weekly", NOW).read_text(encoding="utf-8"))
        self.assertIn("Monthly Intelligence Report", ag.periodic("monthly", NOW).read_text(encoding="utf-8"))
        self.assertIn("acme/storystats", ag.periodic("monthly", NOW).read_text(encoding="utf-8"))
        # and the windows really are windows: a later week / month does not contain that evaluation
        self.assertNotIn("acme/storystats", ag.periodic("weekly", NOW + timedelta(days=8)).read_text(encoding="utf-8"))
        self.assertNotIn("acme/storystats", ag.periodic("monthly", NOW + timedelta(days=35)).read_text(encoding="utf-8"))

    def test_report_windows_have_exact_boundaries(self):
        day = lambda y, m, d: datetime(y, m, d, tzinfo=timezone.utc)
        # weekly = the seven calendar days ending with (and including) the reference day, whatever the time of day
        for ref in (day(2026, 11, 28), datetime(2026, 11, 28, 0, 0, 1, tzinfo=timezone.utc), datetime(2026, 11, 28, 23, 59, 59, tzinfo=timezone.utc)):
            self.assertEqual(report.window("weekly", ref), (day(2026, 11, 22), day(2026, 11, 29)), ref)
        self.assertEqual(report.window("weekly", day(2026, 12, 2)), (day(2026, 11, 26), day(2026, 12, 3)))      # crosses a month boundary
        self.assertEqual(report.window("weekly", day(2024, 3, 1)), (day(2024, 2, 24), day(2024, 3, 2)))        # leap year
        # monthly = the first of the month up to and including the reference day
        self.assertEqual(report.window("monthly", day(2026, 11, 28)), (day(2026, 11, 1), day(2026, 11, 29)))
        self.assertEqual(report.window("monthly", day(2026, 12, 1)), (day(2026, 12, 1), day(2026, 12, 2)))
        self.assertEqual(report.window("monthly", day(2026, 2, 28)), (day(2026, 2, 1), day(2026, 3, 1)))

    def test_history_is_selected_by_the_window_at_its_edges(self):
        stamps = {"acme/before": "2026-11-21T23:59:59Z", "acme/first-second": "2026-11-22T00:00:00Z",
                  "acme/last-second": "2026-11-28T23:59:59Z", "acme/after": "2026-11-29T00:00:00Z", "acme/october": "2026-10-31T12:00:00Z"}
        for name, stamp in stamps.items():
            with mock.patch("dia.store.utcnow", return_value=datetime.fromisoformat(stamp.replace("Z", "+00:00"))):
                self.store.record_evaluation(name, 1, 80, "Very Good", "statistics", "downloaded", "r", {})
        names = lambda kind: sorted(e["full_name"] for e in self.store.evaluations_between(*(report.iso(t) for t in report.window(kind, NOW))))
        self.assertEqual(names("weekly"), ["acme/first-second", "acme/last-second"])
        self.assertEqual(names("monthly"), ["acme/before", "acme/first-second", "acme/last-second"])   # not the 29th (after the window) nor October


class NotifyTests(Base):
    def test_failed_run_writes_alert_and_success_clears_it(self):
        class Limited(FakeClient):
            def search_repos(self, q, sort="updated"):
                raise RateLimited("wait 3000s")
        res = Agent(self.tmp, CFG, Limited([]), self.store, now=NOW).run(max_queries=3, use_trending=False)
        self.assertEqual(res["status"], "failed")
        self.assertTrue((self.tmp / "logs" / "ALERT.txt").exists())
        self.assertEqual(notify.health(self.tmp, CFG)["state"], "failing")
        self.assertTrue(res["reports"][0].exists())                       # report still produced
        self.run_agent([GOOD])
        self.assertFalse((self.tmp / "logs" / "ALERT.txt").exists())
        self.assertEqual(notify.health(self.tmp, CFG)["state"], "healthy")

    def test_stale_detection(self):
        notify.record_run(self.tmp, CFG, "ok", {"notes": []})
        p = self.tmp / "logs" / "last_run.json"
        rec = json.loads(p.read_text()); rec["last_success_at"] = "2020-01-01T00:00:00Z"; p.write_text(json.dumps(rec))
        self.assertEqual(notify.health(self.tmp, CFG)["state"], "stale")

    def test_webhook_is_opt_in_and_https_only(self):
        import os
        os.environ.pop("DIA_ALERT_WEBHOOK", None)
        self.assertFalse(notify.send_webhook(CFG, "x"))
        os.environ["DIA_ALERT_WEBHOOK"] = "http://insecure.example/hook"
        try:
            self.assertFalse(notify.send_webhook(CFG, "x"))
        finally:
            os.environ.pop("DIA_ALERT_WEBHOOK")


class SafeExtractTests(unittest.TestCase):
    def run_zip(self, data):
        d = Path(tempfile.mkdtemp()); z = d / "a.zip"; z.write_bytes(data)
        return safe_extract(z, d / "out", 100, 1_000_000, 240), d / "out"

    def test_normal_and_symlink_skipped(self):
        stats, out = self.run_zip(GOOD_ZIP)
        self.assertTrue((out / "README.md").is_file() and not (out / "link").exists())
        self.assertIn("symlink", [r for _, r in stats["skipped"]])

    def test_hostile_archives_rejected(self):
        for files in ({"../../evil.txt": "x"}, {"/etc/evil": "x"}):
            with self.subTest(files), self.assertRaises(UnsafeArchive):
                self.run_zip(make_zip(files, prefix=""))
        with self.assertRaises(UnsafeArchive):
            self.run_zip(make_zip({"big.bin": "0" * 2_000_000}))

    def test_reserved_names_skipped(self):
        _, out = self.run_zip(make_zip({"aux.txt": "x", "ok.txt": "y"}))
        self.assertTrue((out / "ok.txt").exists() and not (out / "aux.txt").exists())


class FakeResp(io.BytesIO):
    headers = {}
    def __enter__(self): return self
    def __exit__(self, *a): return False


def http_error(code, headers=None):
    return urllib.error.HTTPError("http://x", code, "err", headers or {}, io.BytesIO(b""))


class ClientTests(unittest.TestCase):
    def client(self, responses, token=None):
        sleeps, it = [], iter(responses)
        def opener(req, timeout=0):
            r = next(it)
            if isinstance(r, Exception): raise r
            return r
        return GitHubClient(CFG, token, sleep=sleeps.append, opener=opener), sleeps

    def test_retries_5xx_with_backoff(self):
        c, sleeps = self.client([http_error(502), http_error(503), FakeResp(b'{"items": []}')])
        self.assertEqual(c.search_repos("x"), [])
        self.assertEqual(sleeps[-2:], [2, 4])

    def test_short_rate_limit_waits_long_one_raises(self):
        import time
        c, sleeps = self.client([http_error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 5)}), FakeResp(b'{"items": []}')])
        c.search_repos("x"); self.assertTrue(any(1 <= s <= 8 for s in sleeps))
        c2, _ = self.client([http_error(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(int(time.time()) + 3000)})])
        with self.assertRaises(RateLimited):
            c2.search_repos("x")

    def test_token_only_sent_to_api_host(self):
        c, _ = self.client([], token="ghp_" + "a" * 30)
        self.assertIn("Authorization", c._headers("https://api.github.com/x", "a"))
        self.assertNotIn("Authorization", c._headers("https://codeload.github.com/x", "a"))


class MiscTests(unittest.TestCase):
    def test_secret_redaction(self):
        out = redact("token ghp_" + "A" * 36 + " github_pat_" + "B" * 30 + " Bearer abcdefghijklmnopqrstuvwxyz")
        self.assertTrue("AAAA" not in out and "BBBB" not in out and "abcdefghijkl" not in out)

    def test_trending_parser(self):
        html = '<article class="Box-row"><h2 class="h3"><a href="/foo/bar">foo / bar</a></h2><p class="col-9 color-fg-muted">A <b>nice</b> tool</p></article>'
        self.assertEqual(parse_trending(html), [{"full_name": "foo/bar", "description": "A nice tool"}])

    def test_gitignore_blocks_third_party_code_and_secrets(self):
        gi = (ROOT / ".gitignore").read_text()
        for needle in ("discoveries/*/*", "database/staging/", "configuration/.env", "logs/*"):
            self.assertIn(needle, gi)


if __name__ == "__main__":
    unittest.main()
