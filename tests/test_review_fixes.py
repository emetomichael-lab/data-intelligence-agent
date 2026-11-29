"""Regression tests for the issues found in the review of the review-before-download branch."""
import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fixtures import *  # noqa: F401,F403
from dia import __main__ as cli
from dia.agent import Agent
from dia.config import load_config
from dia.github import GitHubError
from dia.store import Store
from dia.util import safe_text
from test_review import Env, ITEMS, ZIPS, make_cfg


# ------------------------------------------------------------------ deletion path validation
class DeletionPathTests(Env):
    mode = "auto"

    def setUp(self):
        super().setUp()
        self.ag = self.run_agent()
        self.assertEqual(len(self.folders()), 4)

    def set_path(self, name, path):
        self.store.db.execute("UPDATE repos SET download_path=? WHERE full_name=?", (path, "acme/" + name)); self.store.db.commit()

    def test_a_category_folder_can_never_be_deleted(self):
        other = self.tmp / "discoveries" / "analytics" / "someone__else"
        other.mkdir(parents=True); (other / "keep.txt").write_text("x")
        self.set_path("duckdb-mcp", "discoveries/analytics")                  # the corrupted value that used to wipe the whole category
        res = self.ag.delete_local(["acme/duckdb-mcp"])
        self.assertFalse(res[0]["ok"], res)
        self.assertTrue((other / "keep.txt").exists())
        self.assertTrue((self.tmp / "discoveries" / "analytics" / "acme__duckdb-mcp").is_dir())
        self.assertEqual(self.status("duckdb-mcp"), "downloaded")             # nothing recorded as deleted

    def test_the_discoveries_root_and_outside_paths_are_refused(self):
        for bad in ("discoveries", ".", "..", "../outside", str(self.tmp), str(Path(tempfile.gettempdir()))):
            self.set_path("chartkit", bad)
            self.assertFalse(self.ag.delete_local(["acme/chartkit"])[0]["ok"], bad)
        self.assertEqual(len(self.folders()), 4)

    def test_another_repositorys_folder_is_refused(self):
        row = self.store.get_repo("acme/chartkit")
        self.set_path("storystats", row["download_path"])                     # storystats' record points at chartkit's folder
        res = self.ag.delete_local(["acme/storystats"])
        self.assertFalse(res[0]["ok"])
        self.assertTrue((self.tmp / row["download_path"]).is_dir())
        self.assertEqual(self.status("storystats"), "downloaded")

    def test_delete_all_skips_bad_records_but_deletes_the_good_ones(self):
        self.set_path("duckdb-mcp", "discoveries/analytics")
        res = self.ag.delete_local(None)
        self.assertEqual(sorted(r["ok"] for r in res), [False, True, True, True])
        self.assertEqual(self.folders(), ["acme__duckdb-mcp"])

    def test_exact_expected_shapes(self):
        lp = lambda fn, path: self.ag.local_copy_path({"full_name": fn, "download_path": path})
        base = (self.tmp / "discoveries").resolve()
        self.assertEqual(lp("acme/repo", "discoveries/analytics/acme__repo"), base / "analytics" / "acme__repo")
        self.assertEqual(lp("acme/repo", "discoveries/analytics/ACME__Repo"), base / "analytics" / "ACME__Repo")      # case as stored on disk
        self.assertEqual(lp("acme/repo", "discoveries/analytics/acme__repo@2026-11-28"), base / "analytics" / "acme__repo@2026-11-28")
        self.assertEqual(lp("acme/repo", "discoveries/analytics/acme__repo@2026-11-28-2"), base / "analytics" / "acme__repo@2026-11-28-2")
        for bad in ("discoveries/analytics/acme__repo-2",                      # a different repository whose name merely starts the same
                    "discoveries/analytics/acme__repository",
                    "discoveries/_revoked/acme__repo",                         # not a download slot
                    "discoveries/analytics/acme__repo/source",                 # too deep
                    "discoveries/acme__repo",                                  # too shallow
                    "discoveries/analytics", "discoveries", ""):
            self.assertIsNone(lp("acme/repo", bad), bad)


# ------------------------------------------------------------------ configuration: validation, defaults, graceful errors
class ConfigBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "configuration").mkdir()
        shutil.copy(ROOT / "configuration" / "config.json", self.tmp / "configuration" / "config.json")
        self.env = mock.patch.dict(os.environ, {"DIA_ROOT": str(self.tmp)}); self.env.start()
        os.environ.pop("DIA_DOWNLOAD_MODE", None)

    def tearDown(self):
        self.env.stop(); shutil.rmtree(self.tmp, ignore_errors=True)

    def local(self, text):
        (self.tmp / "configuration" / "config.local.json").write_text(text, encoding="utf-8")

    def main(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.main(list(args))
        return code, out.getvalue(), err.getvalue()


class ConfigTests(ConfigBase):
    def test_invalid_mode_in_environment_is_a_plain_message(self):
        os.environ["DIA_DOWNLOAD_MODE"] = "sometimes"
        code, out, err = self.main("status")
        self.assertEqual(code, 2)
        self.assertIn("Configuration error", err); self.assertIn("download_mode", err)
        self.assertNotIn("Traceback", err + out)

    def test_invalid_mode_in_config_file_and_malformed_json_are_plain_messages(self):
        for text in ('{"evaluation": {"download_mode": "Manual"}}', '{"evaluation": '):
            self.local(text)
            code, out, err = self.main("status")
            self.assertEqual(code, 2, text)
            self.assertIn("Configuration error", err); self.assertNotIn("Traceback", err + out)

    def test_zero_or_invalid_shortlist_limits_are_rejected(self):
        for bad in ("0", "-3", '"20"', "true", "2.5", "101", "null"):
            self.local('{"evaluation": {"review_shortlist_max": %s}}' % bad)
            code, out, err = self.main("status")
            self.assertEqual(code, 2, bad)
            self.assertIn("review_shortlist_max", err); self.assertNotIn("Traceback", err + out)
            with self.assertRaises(ValueError):
                load_config(self.tmp)

    def test_valid_shortlist_limits_are_accepted(self):
        for ok in (1, 20, 100):
            self.local('{"evaluation": {"review_shortlist_max": %d}}' % ok)
            self.assertEqual(load_config(self.tmp)["evaluation"]["review_shortlist_max"], ok)

    def test_hand_built_configuration_with_a_bad_limit_fails_before_anything_runs(self):
        cfg = make_cfg(); cfg["evaluation"]["review_shortlist_max"] = 0
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "database").mkdir()
            store = Store(tmp / "database" / "t.sqlite")
            with self.assertRaises(ValueError):
                Agent(tmp, cfg, FakeClient([]), store, now=NOW)
            store.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def test_older_configuration_without_the_new_keys_gets_defaults(self):
        old = json.loads((ROOT / "configuration" / "config.json").read_text(encoding="utf-8"))
        for sect, key in (("evaluation", "download_mode"), ("evaluation", "review_shortlist_max"), ("discovery", "backlog_max_size")):
            del old[sect][key]
        (self.tmp / "configuration" / "config.json").write_text(json.dumps(old), encoding="utf-8")
        cfg = load_config(self.tmp)
        self.assertEqual((cfg["evaluation"]["download_mode"], cfg["evaluation"]["review_shortlist_max"], cfg["discovery"]["backlog_max_size"]), ("review", 20, 300))

    def test_agent_runs_with_a_configuration_that_lacks_the_new_keys(self):
        cfg = json.loads(json.dumps(CFG))
        for sect, key in (("evaluation", "download_mode"), ("evaluation", "review_shortlist_max"), ("discovery", "backlog_max_size")):
            cfg[sect].pop(key, None)
        tmp = Path(tempfile.mkdtemp())
        try:
            for d in ("reports/daily", "database", "logs"):
                (tmp / d).mkdir(parents=True)
            store = Store(tmp / "database" / "t.sqlite")
            ag = Agent(tmp, cfg, FakeClient(list(ITEMS), zips=dict(ZIPS)), store, now=NOW)
            ag.run(max_queries=1, use_trending=False)
            self.assertEqual((ag.mode, ag.stats["awaiting_approval"], ag.stats["downloaded"]), ("review", 4, 0))   # safe default: nothing downloaded
            store.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class DoctorModeTests(ConfigBase):
    class Offline:
        def __init__(self, cfg, token): pass
        def get_json(self, path): raise GitHubError("offline in tests")

    def doctor(self):
        with mock.patch.object(cli, "GitHubClient", self.Offline):
            return self.main("doctor")[1]

    def test_doctor_reports_the_mode_that_is_actually_in_force(self):
        self.assertIn("Download mode: review", self.doctor())
        os.environ["DIA_DOWNLOAD_MODE"] = "auto"
        self.assertIn("Download mode: auto", self.doctor())

    def test_workflow_pins_auto_for_both_doctor_and_the_run(self):
        text = (ROOT / ".github" / "workflows" / "daily-discovery.yml").read_text(encoding="utf-8")
        steps = ["- name:" + b for b in text.split("\n      - name:")[1:]]
        agent_steps = [b for b in steps if "run_agent.py doctor" in b or "run_agent.py run" in b]
        self.assertEqual(len(agent_steps), 2)
        for b in agent_steps:
            self.assertIn("DIA_DOWNLOAD_MODE: auto", b)


# ------------------------------------------------------------------ shortlist file stays in step with decisions
class ShortlistRefreshTests(Env):
    def setUp(self):
        super().setUp()
        self.ag = self.run_agent()
        self.path = self.tmp / "reports" / "review" / "shortlist.md"

    def text(self):
        return self.path.read_text(encoding="utf-8")

    def test_file_is_updated_after_approvals_and_rejections(self):
        self.assertIn("[acme/storystats]", self.text()); self.assertIn("4 repositories qualified", self.text())
        self.ag.approve(["acme/storystats"], allowed=("awaiting_approval",))
        self.assertNotIn("[acme/storystats]", self.text()); self.assertIn("[acme/chartkit]", self.text()); self.assertIn("3 repositories qualified", self.text())
        self.ag.reject(["acme/chartkit"])
        self.assertNotIn("[acme/chartkit]", self.text()); self.assertIn("2 repositories qualified", self.text())
        self.ag.reject(["acme/pingouin-lite", "acme/duckdb-mcp"])
        self.assertIn("Nothing is waiting for approval", self.text())

    def test_a_refused_approval_also_leaves_the_file(self):
        self.client.zips["storystats"] = QUARANTINE_ZIP
        self.assertFalse(self.ag.approve(["acme/storystats"], allowed=("awaiting_approval",))[0]["ok"])
        self.assertNotIn("[acme/storystats]", self.text())

    def test_no_file_is_created_when_nothing_is_pending_and_none_existed(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            for d in ("reports/daily", "database", "logs"):
                (tmp / d).mkdir(parents=True)
            store = Store(tmp / "database" / "t.sqlite")
            Agent(tmp, make_cfg("auto"), FakeClient([]), store, now=NOW).reject(["acme/none"])
            self.assertFalse((tmp / "reports" / "review").exists())
            store.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


# ------------------------------------------------------------------ interactive review: EOF, honest summary, safe output
class ReviewCliTests(Env):
    def setUp(self):
        super().setUp()
        evil = dict(GOOD, description=GOOD["description"] + " \x1b[2J\x1b]0;pwned\x07 " + chr(0x202E) + "evil-tail")
        self.client = FakeClient([evil if m is GOOD else m for m in ITEMS], zips=dict(ZIPS))
        self.run_agent(client=self.client)
        self.store.close()
        (self.tmp / "configuration").mkdir()
        shutil.copy(ROOT / "configuration" / "config.json", self.tmp / "configuration" / "config.json")
        self.p = [mock.patch.dict(os.environ, {"DIA_ROOT": str(self.tmp)}), mock.patch.object(cli, "GitHubClient", lambda cfg, token: self.client)]
        for p in self.p:
            p.start()
        os.environ.pop("DIA_DOWNLOAD_MODE", None)
        shutil.copy(self.tmp / "database" / "t.sqlite", self.tmp / "database" / "discoveries.sqlite")
        self.store = Store(self.tmp / "database" / "t.sqlite")

    def tearDown(self):
        for p in self.p:
            p.stop()
        super().tearDown()

    def cli(self, *args, answers=()):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(cli, "_ask", side_effect=list(answers)), mock.patch.object(cli.sys, "stdin", mock.Mock(isatty=lambda: True)):
            code = cli.main(list(args))
        return code, out.getvalue()

    def statuses(self):
        db = Store(self.tmp / "database" / "discoveries.sqlite")
        try:
            return {r["full_name"]: r["status"] for r in db.db.execute("SELECT full_name,status FROM repos")}
        finally:
            db.close()

    def test_end_of_input_acts_like_quit_and_keeps_earlier_decisions(self):
        code, out = self.cli("review", answers=["a", EOFError()])
        self.assertEqual(code, 0, out)
        self.assertIn("Input ended", out); self.assertNotIn("Traceback", out)
        st = self.statuses()
        self.assertEqual(sorted(st.values()), ["awaiting_approval"] * 3 + ["downloaded"])
        self.assertIn("Downloaded 1, approved but not downloaded 0, rejected 0, still on the shortlist 3.", out)

    def test_immediate_end_of_input_changes_nothing(self):
        code, out = self.cli("review", answers=[EOFError()])
        self.assertEqual(code, 0)
        self.assertEqual(set(self.statuses().values()), {"awaiting_approval"})
        self.assertEqual(self.folders(), [])

    def test_summary_counts_only_repositories_that_were_really_downloaded(self):
        first = sorted(self.statuses())[0]                                    # shortlist order: score desc, then name -> acme/chartkit first
        self.assertEqual(first, "acme/chartkit")
        self.client.zips["chartkit"] = QUARANTINE_ZIP                        # it changed upstream after being shortlisted
        code, out = self.cli("review", answers=["a", "a", "r", "q"])
        self.assertNotEqual(code, 0)                                         # one approval was refused
        self.assertIn("Downloaded 1, approved but not downloaded 1, rejected 1, still on the shortlist 1.", out)
        st = self.statuses()
        self.assertEqual(st["acme/chartkit"], "quarantined_security")
        self.assertEqual(sorted(st.values()), ["awaiting_approval", "downloaded", "quarantined_security", "rejected_by_user"])
        self.assertEqual(len(self.folders()), 1)

    def test_untrusted_text_is_stripped_of_terminal_control_characters(self):
        code, out = self.cli("review", answers=["s", "s", "s", "s"])          # skip all four so every card is displayed
        sl_code, sl_out = self.cli("shortlist")
        md = (self.tmp / "reports" / "review" / "shortlist.md").read_text(encoding="utf-8")
        for name, text in (("review", out), ("shortlist", sl_out), ("shortlist.md", md)):
            for ch in ("\x1b", "\x07", chr(0x202E)):
                self.assertNotIn(ch, text, f"{name} contains {ch!r}")
        self.assertIn("evil-tail", out)                                       # the readable text is kept
        self.assertIn("evil-tail", md)


class SafeTextTests(unittest.TestCase):
    def test_control_and_bidi_characters_are_removed(self):
        self.assertEqual(safe_text("a\x1b[31mred\x07\x08\x00b\x7f\x85c" + chr(0x202E) + chr(0x2066) + "d" + chr(0x200E)), "a[31mredbcd")
        self.assertEqual(safe_text("line\roverwrite"), "line overwrite")      # a bare carriage return can no longer overwrite earlier text

    def test_normal_text_is_unchanged(self):
        for s in ("Plain ASCII, punctuation: (a/b) [x] {y} #1 50% $2 & 'q' \"z\" - ok.", "Café résumé naïve", "日本語のテキスト", "emoji \U0001F642 ok", "tabs\tand spaces"):
            self.assertEqual(safe_text(s, one_line=False), s)
        self.assertEqual(safe_text("Café résumé"), "Café résumé")

    def test_newlines_collapse_when_one_line_and_survive_otherwise(self):
        self.assertEqual(safe_text("a\r\nb\n\nc\td"), "a b c d")
        self.assertEqual(safe_text("a\nb", one_line=False), "a\nb")

    def test_none_and_non_strings(self):
        self.assertEqual(safe_text(None), "")
        self.assertEqual(safe_text(89), "89")

    def test_every_bidirectional_control_character_is_removed(self):
        # the six characters that were once embedded raw in the source, then every other mark, embedding, override and isolate
        six = [0x200E, 0x200F, 0x202A, 0x202E, 0x2066, 0x2069]
        every = [0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)]
        self.assertEqual(len(six), 6)
        for cp in sorted(set(six + every)):
            self.assertEqual(safe_text("a" + chr(cp) + "b"), "ab", hex(cp))
            self.assertEqual(safe_text("a" + chr(cp) + "b", one_line=False), "ab", hex(cp))
        self.assertEqual(safe_text("".join(chr(cp) for cp in six)), "")
        # neighbouring ordinary characters are left alone (no accidental over-matching of the ranges)
        for cp in (0x200D, 0x2010, 0x2029, 0x202F, 0x2065, 0x206A):
            self.assertEqual(safe_text("a" + chr(cp) + "b"), "a" + chr(cp) + "b", hex(cp))

    def test_source_files_contain_no_hidden_bidirectional_characters(self):
        hidden = {0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)}
        offenders = []
        for folder in ("dia", "tests"):
            for path in sorted((ROOT / folder).glob("*.py")):
                text = path.read_text(encoding="utf-8")
                if any(ord(c) in hidden for c in text):
                    offenders.append(path.name)
        self.assertEqual(offenders, [], "write these characters as chr(0x....) or escapes, never raw")


if __name__ == "__main__":
    unittest.main()
