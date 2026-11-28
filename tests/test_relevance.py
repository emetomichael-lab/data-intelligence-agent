"""Relevance classification + scoring gates. These encode the v1 failure (a security repo scoring 82)."""
import unittest

from fixtures import *  # noqa: F401,F403
from dia import relevance as R
from dia.scoring import classify, evaluate


def level(m, rd):
    return R.assess(m, rd, CFG["categories"], CFG["relevance"]).level


class RelevanceTests(unittest.TestCase):
    def test_direct_repos(self):
        for name, m, rd in [("storytelling", GOOD, GOOD_README), ("statistics", STATS, STATS_README), ("viz", VIZ, VIZ_README),
                            ("mcp-database", MCPDB, MCPDB_README), ("cleaning", NOLIC, NOLIC_README)]:
            with self.subTest(name):
                self.assertEqual(level(m, rd), "direct", R.assess(m, rd, CFG["categories"], CFG["relevance"]).reasons)

    def test_categories_follow_function(self):
        cat = lambda m, rd: R.assess(m, rd, CFG["categories"], CFG["relevance"]).category
        self.assertEqual(cat(GOOD, GOOD_README), "data-storytelling")
        self.assertEqual(cat(STATS, STATS_README), "statistics")
        self.assertEqual(cat(VIZ, VIZ_README), "visualisation")

    def test_offensive_security_repo_is_unrelated_despite_data_words_in_readme(self):
        r = R.assess(SECURITY, SECURITY_README, CFG["categories"], CFG["relevance"])
        self.assertEqual(r.level, "unrelated", r.reasons)
        self.assertIn("offensive_security", r.negatives)

    def test_sql_injection_tool_is_not_a_data_tool(self):
        self.assertIn(level(SQLMAP, "# sqlmap\nsql injection pip install " * 20), ("unrelated", "indirect"))
        self.assertNotEqual(level(SQLMAP, "# sqlmap\nsql injection pip install " * 20), "direct")

    def test_non_data_tools_rejected(self):
        for name, m in [("seo", SEO), ("code review", CODEREVIEW), ("formatter", FORMATTER), ("generic agent", GENERIC_AGENT)]:
            with self.subTest(name):
                self.assertIn(level(m, "# x\nan ai agent skill with python, automation, report and api. pip install x\n" * 8), ("unrelated", "general_dev"))

    def test_generic_words_alone_never_create_relevance(self):
        m = meta("thing", "AI agent automation workflow python api tool llm mcp skill report data analysis dashboard insights")
        r = R.assess(m, "# thing\n" + "agent automation workflow python report insight dashboard data analysis\n" * 30, CFG["categories"], CFG["relevance"])
        # 'data analysis' is a real capability phrase, but 'agent/automation/workflow/python/report/insight' must not add relevance
        self.assertNotIn("agent", r.id_strong + r.id_weak)
        self.assertNotIn("automation", r.id_strong + r.id_weak)

    def test_tutorial_and_one_off_analysis_are_not_tools(self):
        self.assertEqual(level(TUTORIAL, "pandas notebooks " * 40), "not_a_tool")
        self.assertEqual(level(ANALYSIS, "# EDA\nexploratory data analysis of the dataset, notebooks, pandas " * 10), "not_a_tool")

    def test_toy_dataset_and_course_style_projects_are_not_tools_even_with_install_steps(self):
        for name, desc in [("fashion-mnist-cnn", "End-to-end PyTorch image classification pipeline on Fashion-MNIST"),
                           ("car-price-prediction", "Car price prediction using machine learning with data visualization and pandas"),
                           ("titanic-ml", "Titanic survival prediction with regression and pandas dataframes")]:
            with self.subTest(name):
                self.assertEqual(level(meta(name, desc), readme("X", desc + " pip install -r requirements.txt")), "not_a_tool")

    def test_generic_word_report_tool_is_not_direct(self):
        self.assertNotEqual(level(WORD_REPORT, WORD_README), "direct")

    def test_missing_readme_cannot_be_direct(self):
        self.assertNotEqual(level(GOOD, None), "direct")

    def test_curated_list_is_indirect_at_best(self):
        m = meta("awesome-data-quality", "A curated list of data quality and data validation tools", ["awesome"])
        self.assertEqual(level(m, "# list\ndata quality data validation " * 20), "indirect")


class GateTests(unittest.TestCase):
    def test_strong_repo_scores_high_and_rubric_sums_to_100(self):
        ev = evaluate(GOOD, GOOD_README, CFG, None, True, "v1")
        self.assertGreaterEqual(ev.total, 70, ev.breakdown)
        self.assertEqual(sum(v["max"] for v in ev.breakdown.values()), 100)
        self.assertEqual(ev.confidence, "Low")                      # README-only: nothing verified yet
        self.assertLessEqual(ev.breakdown["functionality"]["points"], 10)
        self.assertTrue(ev.licence_clear)
        self.assertTrue(ev.security_provisional)

    def test_relevance_cannot_be_compensated(self):
        # perfect documentation, licence, maintenance and releases - but off-topic
        ev = evaluate(SECURITY, SECURITY_README, CFG, None, True, "v9")
        self.assertLessEqual(ev.total, 64)
        self.assertNotEqual(ev.level, "direct")
        ev2 = evaluate(CODEREVIEW, readme("ReviewSkill", "Reviews code and pull requests with a skill"), CFG, None, True, "v9")
        self.assertLessEqual(ev2.total, 64)

    def test_unclear_licence_flagged(self):
        self.assertFalse(evaluate(NOLIC, NOLIC_README, CFG).licence_clear)
        self.assertFalse(evaluate(meta("x", GOOD["description"], GOOD["topics"], lic="NOASSERTION"), GOOD_README, CFG).licence_clear)

    def test_stars_are_irrelevant(self):
        a = evaluate(meta("storystats", GOOD["description"], GOOD["topics"], stars=2), GOOD_README, CFG)
        b = evaluate(meta("storystats", GOOD["description"], GOOD["topics"], stars=90000), GOOD_README, CFG)
        self.assertEqual(a.total, b.total)

    def test_hard_gates(self):
        self.assertIn("archived", evaluate(ARCHIVED, GOOD_README, CFG).gates)
        self.assertIn("fork", evaluate(meta("f", "d", fork=True), "", CFG).gates)

    def test_classification_bands(self):
        self.assertEqual([classify(x) for x in (90, 80, 70, 40)], ["Excellent", "Very Good", "Good", "Watchlist"])

    def test_repository_evidence_downgrades_unsupported_claims(self):
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp()); (d / "notes.txt").write_text("nothing")
        rel = R.assess(GOOD, GOOD_README, CFG["categories"], CFG["relevance"])
        self.assertEqual(rel.level, "direct")
        ev = R.verify_repository(d, rel, CFG["categories"], 4)
        self.assertFalse(ev["confirmed"])
        self.assertEqual(R.apply_evidence(rel, ev).level, "indirect")

    def test_repository_evidence_confirms_real_data_code(self):
        import tempfile
        from pathlib import Path
        d = Path(tempfile.mkdtemp()); (d / "a.py").write_text(DATA_PY); (d / "requirements.txt").write_text("pandas\nscipy\n")
        rel = R.assess(GOOD, GOOD_README, CFG["categories"], CFG["relevance"])
        ev = R.verify_repository(d, rel, CFG["categories"], 4)
        self.assertTrue(ev["confirmed"], ev)
        self.assertIn("pandas", ev["libraries"])


if __name__ == "__main__":
    unittest.main()
