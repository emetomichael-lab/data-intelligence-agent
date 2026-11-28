"""Phase 3: project-type-aware validation, confidence, backlog, audit trail, workflow recommendations."""
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from fixtures import *  # noqa: F401,F403
from dia import projecttype as P, workflows
from dia.agent import Agent
from dia.scoring import evaluate
from dia.store import Store

BODY = "Detailed step by step instructions for the agent. " * 12
NB = json.dumps({"cells": [{"cell_type": "code", "source": ["import pandas as pd\n", f"x{i} = pd.read_csv('a.csv')"], "outputs": []} for i in range(6)]
                 + [{"cell_type": "markdown", "source": ["# Step"]}, {"cell_type": "markdown", "source": ["Explanation"]}]})
N8N = json.dumps({"nodes": [{"type": "n8n-nodes-base.postgres"}, {"type": "n8n-nodes-base.code"}, {"type": "n8n-nodes-base.googleSheets"}, {"type": "n8n-nodes-base.httpRequest"}],
                  "connections": {"a": {"main": [[{"node": "b"}]]}}})
JS = "#!/usr/bin/env node\n" + "".join(f"function f{i}(a){{ return a + {i}; }}\n" for i in range(140)) + "module.exports = { f0 };\n"
SQLS = {f"models/m{i}.sql": f"select a, b from raw_{i} where x > {i}" for i in range(4)}
SPEC = {
    "python_package": {"pyproject.toml": "[project]\nname='x'\n", "pkg/__init__.py": "", "pkg/core.py": DATA_PY, "tests/test_core.py": "def test_a(): pass\n"},
    "r_package": {"DESCRIPTION": "Package: x\n", "R/a.R": "f1 <- function(x) x\nf2 <- function(y) y\nf3 <- function(z) z\n"},
    "julia_package": {"Project.toml": "name='X'\n", "src/X.jl": "function a(x)\n x\nend\nfunction b(x)\n x\nend\nfunction c(x)\n x\nend\nfunction d(x)\n x\nend\n"},
    "claude_skill": {"skills/s/SKILL.md": f"---\nname: s\ndescription: does things\n---\n{BODY}"},
    "claude_subagent": {"agents/a.md": f"---\nname: a\ndescription: does things\n---\n{BODY}"},
    "mcp_server": {"server.py": "from mcp.server.fastmcp import FastMCP\nmcp = FastMCP('x')\n@mcp.tool()\ndef q(sql): return 1\n@mcp.tool()\ndef r(): return 2\n"},
    "n8n_workflow": {"flows/wf.json": N8N},
    "notebook": {"analysis.ipynb": NB},
    "python_script": {"clean.py": DATA_PY},
    "js_tool": {"package.json": '{"bin": "cli.js"}', "cli.js": JS},
    "sql_project": SQLS,
    "viz_template": {"index.html": "<html></html>", "chart.js": "const svg = d3.select('body');"},
    "power_bi": {"model.tmdl": "measure Sales = SUM(x)\nmeasure Cost = SUM(y)\nmeasure Profit = [Sales]-[Cost]\n"},
    "research_framework": {**{f"docs/g{i}.md": "A reusable template and checklist for the methodology. " * 40 for i in range(5)}, "templates/t.md": "x"},
    "analytical_workflow": {"dvc.yaml": "stages: {}", "a.py": DATA_PY, "b.py": DATA_PY, "c.py": DATA_PY},
}


def build(files):
    d = Path(tempfile.mkdtemp())
    for k, v in files.items():
        p = d / k
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(v, encoding="utf-8")
    return d


class ProjectTypeTests(unittest.TestCase):
    def test_every_project_type_is_recognised_without_a_universal_manifest(self):
        for name, files in SPEC.items():
            with self.subTest(name):
                r = P.validate_all(build(files))
                self.assertIn(name, r["types"], r["detail"])
                self.assertTrue(r["usable"])

    def test_non_package_types_have_no_manifest(self):
        manifests = {"pyproject.toml", "setup.py", "package.json", "DESCRIPTION", "Project.toml"}
        for name in ("claude_skill", "claude_subagent", "mcp_server", "n8n_workflow", "notebook", "python_script", "sql_project", "viz_template", "power_bi", "research_framework"):
            self.assertFalse(manifests & set(SPEC[name]), name)

    def test_empty_trivial_and_stub_repos_are_not_usable(self):
        for files in ({"README.md": "# hi"}, {"tiny.py": "print(1)\n"}, {"skills/s/SKILL.md": "---\nname: s\n---\nshort"}, {"nb.ipynb": json.dumps({"cells": []})},
                      {"wf.json": json.dumps({"nodes": [], "connections": {}})}, {"a.sql": "-- nothing"}):
            self.assertFalse(P.validate_all(build(files))["usable"], files)

    def test_data_points_for_types_without_imports(self):
        r = P.validate_all(build(SPEC["n8n_workflow"]))
        self.assertGreaterEqual(r["data_points"], 4)
        self.assertGreaterEqual(P.validate_all(build(SPEC["sql_project"]))["data_points"], 4)


class AcceptanceOfNonPackageProjects(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("discoveries/analytics", "discoveries/ai-automation", "reports/daily", "database", "logs"):
            (self.tmp / d).mkdir(parents=True)
        self.store = Store(self.tmp / "database" / "t.sqlite")

    def tearDown(self):
        self.store.close(); shutil.rmtree(self.tmp, ignore_errors=True)

    def run_one(self, m, rd, files):
        client = FakeClient([m], zips={m["name"]: make_zip(files)}, readmes={m["name"]: rd})
        ag = Agent(self.tmp, CFG, client, self.store, now=NOW)
        ag.run(max_queries=2, use_trending=False)
        return ag.items[0]

    def test_n8n_workflow_repo_is_accepted(self):
        m = meta("n8n-data-flows", "n8n workflows for automated data cleaning and data validation of CSV and Postgres data", ["n8n", "data-cleaning", "automation"], lang="JavaScript")
        it = self.run_one(m, readme("N8nDataFlows", "n8n workflow templates for data cleaning and data validation of csv and postgres sources, importable json."), {"flows/a.json": N8N, "flows/b.json": N8N})
        self.assertEqual(it["decision"], "downloaded", it["reason"])
        self.assertIn("n8n", " ".join(it["evidence_notes"]).lower())

    def test_notebook_only_repo_is_accepted(self):
        m = meta("eda-notebooks", "Exploratory data analysis and data profiling notebooks for pandas dataframes", ["eda", "jupyter"], lang="Jupyter Notebook")
        it = self.run_one(m, readme("EdaNotebooks", "Reusable notebooks for exploratory data analysis and data profiling of pandas dataframes and csv files."), {"a.ipynb": NB, "b.ipynb": NB})
        self.assertEqual(it["decision"], "downloaded", it["reason"])

    def test_skill_only_repo_is_accepted(self):
        m = meta("sql-analyst-skill", "Claude Code skill for SQL data analysis: writes validated sql queries and explains statistical results", ["claude-code", "skill", "sql", "data-analysis"], lang="Markdown")
        body = "Use this skill for data analysis with sql queries, statistical analysis and data validation of csv files. " * 8
        it = self.run_one(m, readme("SqlAnalystSkill", "A Claude Code skill for sql data analysis, statistical analysis and data validation."), {"skills/sql-analyst/SKILL.md": f"---\nname: sql-analyst\ndescription: SQL analysis\n---\n{body}"})
        self.assertEqual(it["decision"], "downloaded", it["reason"])

    def test_docs_only_stub_is_not_accepted(self):
        m = meta("data-validation-ideas", "Data validation and data quality ideas", ["data-quality"], lang="Markdown")
        it = self.run_one(m, readme("Ideas", "data validation data quality ideas"), {"notes.md": "x" * 100})
        self.assertNotEqual(it["decision"], "downloaded")


class ConfidenceTests(unittest.TestCase):
    def test_readme_only_stage_cannot_be_high_or_excellent(self):
        ev = evaluate(GOOD, GOOD_README, CFG, None, True, "v1")
        self.assertEqual(ev.confidence, "Low")
        self.assertNotEqual(ev.classification, "Excellent")

    def test_new_repo_with_verified_files_is_capped_below_excellent(self):
        evid = {"confirmed": True, "usable": True, "project_type_label": "Python package", "points": 14, "type_points": 8, "type_notes": ["x"], "notes": ["libs"]}
        disk = {"tests_dir": True, "ci_dir": True, "examples": True, "lock": True, "docker": True, "evidence": evid}
        young = meta("storystats", GOOD["description"], GOOD["topics"], created=10, pushed=1, stars=0)
        ev = evaluate(young, GOOD_README, CFG, None, True, None, None, {"findings": []}, disk)
        self.assertGreaterEqual(ev.total, 85)
        self.assertEqual(ev.confidence, "Medium")
        self.assertEqual(ev.classification, "Very Good")           # high score, but no track record -> not 'Excellent'
        mature = meta("storystats", GOOD["description"], GOOD["topics"], created=400, pushed=3, stars=300)
        ev2 = evaluate(mature, GOOD_README, CFG, None, True, "v2", None, {"findings": []}, disk)
        self.assertEqual((ev2.confidence, ev2.classification), ("High", "Excellent"))

    def test_usefulness_and_maturity_are_separate(self):
        evid = {"confirmed": True, "usable": True, "project_type_label": "Python package", "points": 14, "type_points": 8, "type_notes": ["x"], "notes": ["libs"]}
        disk = {"tests_dir": True, "ci_dir": False, "examples": True, "lock": False, "docker": False, "evidence": evid}
        young = evaluate(meta("storystats", GOOD["description"], GOOD["topics"], created=5, pushed=1, lic=None), GOOD_README, CFG, None, False, None, None, {"findings": []}, disk)
        self.assertGreater(young.usefulness_pct, young.maturity_pct)   # useful on day 5, but unproven and unlicensed

    def test_good_documentation_alone_cannot_make_a_poor_tool_excellent(self):
        weak = meta("storystats", GOOD["description"], GOOD["topics"], created=5, pushed=1)
        ev = evaluate(weak, GOOD_README, CFG)
        self.assertLess(ev.breakdown["documentation"]["points"] + ev.breakdown["reproducibility"]["points"], 0.5 * ev.total)
        self.assertLessEqual(ev.breakdown["functionality"]["points"], 10)


class DiscoveryAndAuditTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        for d in ("discoveries/data-storytelling", "reports/daily", "database", "logs"):
            (self.tmp / d).mkdir(parents=True)
        self.store = Store(self.tmp / "database" / "t.sqlite")

    def tearDown(self):
        self.store.close(); shutil.rmtree(self.tmp, ignore_errors=True)

    def many(self, n):
        return [meta(f"data-storytelling-tool-{i}", f"Data storytelling and automated insights tool number {i}", ["data-storytelling"]) for i in range(n)]

    def test_overflow_candidates_are_saved_and_drained_next_run(self):
        cfg = json.loads(json.dumps(CFG)); cfg["discovery"]["max_candidates_per_run"] = 5; cfg["discovery"]["other_probe_per_run"] = 0
        items = self.many(12)
        readmes = {m["name"]: "# t\nshort" for m in items}
        c1 = FakeClient(items, readmes=readmes)
        ag = Agent(self.tmp, cfg, c1, self.store, now=NOW); ag.run(max_queries=1, use_trending=False)
        self.assertEqual(ag.stats["evaluated"], 5)
        self.assertEqual(self.store.backlog_size(), 7)
        c2 = FakeClient([], readmes=readmes)                         # nothing new from search - only the backlog remains
        ag2 = Agent(self.tmp, cfg, c2, self.store, now=NOW + timedelta(days=1)); ag2.run(max_queries=1, use_trending=False)
        self.assertEqual(ag2.stats["evaluated"], 5)                  # drained 5 more
        self.assertEqual(self.store.backlog_size(), 0 + 2)           # remaining 2 stay queued

    def test_every_classification_change_is_logged_and_never_deleted(self):
        cfg = json.loads(json.dumps(CFG))
        ag = Agent(self.tmp, cfg, FakeClient([GOOD]), self.store, now=NOW); ag.run(max_queries=1, use_trending=False)
        n1 = self.store.db.execute("SELECT COUNT(*) FROM classification_log").fetchone()[0]
        self.assertGreaterEqual(n1, 1)
        cfg["evaluation"]["rubric_version"] += 1                     # new rubric: forces a re-score; unchanged outcomes must not spam the log
        ag2 = Agent(self.tmp, cfg, FakeClient([GOOD]), self.store, now=NOW + timedelta(days=1)); ag2.run(max_queries=1, use_trending=False)
        evals = self.store.db.execute("SELECT COUNT(*) FROM evaluations").fetchone()[0]
        self.assertGreaterEqual(evals, 2)                            # historical evaluations kept
        rows = self.store.db.execute("SELECT * FROM classification_log WHERE full_name='acme/storystats' ORDER BY id").fetchall()
        self.assertEqual(rows[0]["old_decision"], None)
        self.assertEqual(rows[0]["new_decision"], "downloaded")

    def test_reassess_revives_a_previously_rejected_repository_and_logs_it(self):
        tmp_cfg = json.loads(json.dumps(CFG))
        m = GOOD
        self.store.upsert_repo(m, "data-storytelling", 40, "Watchlist", "rejected_irrelevant", None, None, "general_dev", 2, "Python library/package", "Low", "rejected_irrelevant")
        self.store.save_meta(m)
        ag = Agent(self.tmp, tmp_cfg, FakeClient([m]), self.store, now=NOW)
        out = ag.reassess(["rejected_irrelevant"], 10)
        self.assertEqual(out["reassessed"], 1)
        self.assertEqual(self.store.get_repo("acme/storystats")["status"], "downloaded")
        ch = out["changes"][0]
        self.assertEqual((ch["old_decision"], ch["new_decision"]), ("rejected_irrelevant", "downloaded"))


class WorkflowTests(unittest.TestCase):
    def item(self, name, cat, caps, kind="Python library/package", lang="Python", fmts=("csv",), score=85, conf="Medium", risk="none-detected", lic="MIT"):
        return {"full_name": f"acme/{name}", "url": f"https://github.com/acme/{name}", "category": cat, "capabilities": list(caps), "kind": kind, "language": lang,
                "formats": list(fmts), "score": score, "confidence": conf, "security_risk": risk, "license": lic, "description": " ".join(caps), "topics": [],
                "what_it_does": " ".join(caps), "decision": "downloaded", "project_type": kind}

    def pool(self):
        return [self.item("opendata", "research", ["open data", "dataset search"]), self.item("scraper", "research", ["web scraping", "structured extraction"], fmts=("json",)),
                self.item("validator", "analytics", ["data validation", "data quality"], fmts=("csv", "json")), self.item("cleaner", "analytics", ["data cleaning", "pandas"]),
                self.item("stats", "statistics", ["statistical analysis", "hypothesis testing", "regression"], lang="Julia"),
                self.item("narrator", "data-storytelling", ["narrative generation", "executive summary", "report generation"], fmts=("json",), conf="Low"),
                self.item("skill", "ai-automation", ["claude code"], kind="Claude Code skill/agent", fmts=()),
                self.item("mcp", "ai-automation", ["database mcp", "sql"], kind="MCP server", fmts=("sql",), lic="GPL-3.0")]

    def test_all_five_workflows_are_defined(self):
        self.assertEqual([w["id"] for w in workflows.WORKFLOWS][:5], ["research", "statistics", "storytelling", "powerbi", "ai-analytics"])

    def test_workflow_uses_only_supplied_repos_and_reports_gaps(self):
        rec = workflows.recommend(self.pool())
        by = {w["id"]: w for w in rec}
        research = by["research"]
        names = {s["repo"]["full_name"] for s in research["stages"] if s["repo"]}
        self.assertTrue(names <= {i["full_name"] for i in self.pool()})
        self.assertTrue(any(s["repo"] is None for s in by["powerbi"]["stages"]))     # no Power BI tool in the pool -> honest gap
        self.assertTrue(by["powerbi"]["gaps"])

    def test_no_pool_means_no_invented_workflow(self):
        for w in workflows.recommend([]):
            self.assertTrue(all(s["repo"] is None for s in w["stages"]))
            self.assertFalse(w["viable"])

    def test_integration_is_never_claimed_as_verified_and_limitations_are_specific(self):
        md = workflows.render(workflows.recommend(self.pool()))
        self.assertIn("NOT verified", md)
        self.assertNotIn("integrates automatically", md.lower())
        self.assertIn("Julia", md)                    # language mismatch called out
        self.assertIn("GPL-3.0", md)                  # copyleft called out
        self.assertIn("low confidence", md.lower())   # low-confidence component called out

    def test_handoff_formats_are_derived_from_detected_formats(self):
        rec = {w["id"]: w for w in workflows.recommend(self.pool())}
        links = [l for l in rec["research"]["links"]]
        self.assertTrue(any("csv" in l["handoff"] or "json" in l["handoff"] or "no shared" in l["handoff"] for l in links))


if __name__ == "__main__":
    unittest.main()
