"""Project-type-aware functionality validation (read-only; nothing is executed or imported).

A package manifest is NOT a universal requirement. Each project type has its own test for
"does this repository contain meaningful, usable functionality of this kind?":

  python_package, r_package, claude_skill, claude_subagent, mcp_server, n8n_workflow, notebook,
  python_script, js_tool, sql_project, viz_template, power_bi, research_framework, analytical_workflow

validate_all() returns every type that is present, each with {meaningful, points (0-8), notes}.
The best meaningful type decides `usable`; its points feed the functionality score."""
from __future__ import annotations

import json
import re
from pathlib import Path

SKIP = {"node_modules", ".git", "venv", ".venv", "__pycache__", "site-packages", "dist", "build", "vendor"}
VIZ_LIBS = re.compile(r"\b(d3|plotly|vega(?:-lite)?|echarts|chart\.js|chartjs|@observablehq/plot|altair|bokeh|highcharts|apexcharts|leaflet|deck\.gl|seaborn|matplotlib|ggplot2)\b", re.I)


class Index:
    """One walk of the repository; cached reads."""

    def __init__(self, src: Path, limit: int = 6000, finder=None):
        self.src = src
        self.finder = finder or (lambda text: [])
        self.files: list[str] = []
        self._cache: dict[str, str] = {}
        for p in src.rglob("*"):
            try:
                rel = p.relative_to(src).as_posix()
                if any(part in SKIP for part in rel.split("/")) or not p.is_file():
                    continue
            except (OSError, ValueError):
                continue
            self.files.append(rel)
            if len(self.files) >= limit:
                break

    def by_ext(self, *exts):
        return [f for f in self.files if f.lower().endswith(exts)]

    def has(self, name: str) -> bool:
        return any(f == name or f.endswith("/" + name) for f in self.files)

    def read(self, rel: str, cap: int = 200_000) -> str:
        if rel not in self._cache:
            try:
                p = self.src / rel
                self._cache[rel] = p.read_text("utf-8", "replace")[:cap] if p.stat().st_size < 3_000_000 else ""
            except OSError:
                self._cache[rel] = ""
        return self._cache[rel]

    def json(self, rel: str):
        try:
            return json.loads(self.read(rel, 2_000_000))
        except ValueError:
            return None


def _res(meaningful: bool, points: int, notes: list[str], data: int = 0) -> dict:
    """data = extra evidence (0-4) that the project is about DATA work, for project types that carry no imports to count."""
    return {"meaningful": meaningful, "points": min(8, points) if meaningful else 0, "notes": notes, "data": data}


def _frontmatter(txt: str) -> dict:
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n(.*)", txt, re.S)
    if not m:
        return {}
    fm = {}
    for ln in m.group(1).splitlines():
        k, _, v = ln.partition(":")
        if v.strip():
            fm[k.strip().lower()] = v.strip()
    fm["_body"] = m.group(2)
    return fm


def python_package(ix: Index):
    manifest = [f for f in ("pyproject.toml", "setup.py", "setup.cfg") if ix.has(f)]
    pys = [f for f in ix.by_ext(".py") if "/tests/" not in "/" + f and not f.split("/")[-1].startswith("test_")]
    pkg_dirs = {f.rsplit("/", 1)[0] for f in ix.files if f.endswith("/__init__.py")}
    defs = sum(len(re.findall(r"^\s*(?:async\s+)?def\s+\w+|^\s*class\s+\w+", ix.read(f), re.M)) for f in pys[:80])
    if not (manifest and pys and defs >= 5):
        return None
    tests = any("test" in f.lower() for f in ix.by_ext(".py"))
    return _res(True, 4 + (1 if pkg_dirs else 0) + (2 if tests else 0) + (1 if defs >= 25 else 0), [f"Python package: {manifest[0]}, {len(pys)} modules, {defs} functions/classes" + (", tests present" if tests else "")])


def r_package(ix: Index):
    rs = [f for f in ix.by_ext(".r") if f.startswith("R/") or "/R/" in f]
    fn = sum(len(re.findall(r"<-\s*function\s*\(", ix.read(f))) for f in rs[:60])
    if ix.has("DESCRIPTION") and rs and fn >= 3:
        return _res(True, 5 + (2 if any(f.startswith("tests/") for f in ix.files) else 0) + (1 if ix.by_ext(".rd") else 0), [f"R package: DESCRIPTION, {len(rs)} R files, {fn} functions"])
    if len(rs) >= 2 and fn >= 5:
        return _res(True, 3, [f"R scripts: {len(rs)} files, {fn} functions (no DESCRIPTION)"])


def julia_package(ix: Index):
    jl = [f for f in ix.by_ext(".jl") if f.startswith("src/") or "/src/" in f]
    fn = sum(len(re.findall(r"^\s*function\s+\w+|^\s*\w+\([^)]*\)\s*=", ix.read(f), re.M)) for f in jl[:60])
    if ix.has("Project.toml") and jl and fn >= 4:
        return _res(True, 5 + (2 if any(f.startswith("test/") for f in ix.files) else 0) + (1 if ix.by_ext(".md") and any("docs/" in f for f in ix.files) else 0), [f"Julia package: Project.toml, {len(jl)} source files, {fn} functions"])


def claude_skill(ix: Index):
    good = []
    for f in ix.files:
        if f.split("/")[-1] == "SKILL.md":
            fm = _frontmatter(ix.read(f))
            if fm.get("name") and fm.get("description") and len(fm.get("_body", "")) >= 300:
                good.append(f)
    if good:
        extras = any("/scripts/" in "/" + f or "/references/" in "/" + f for f in ix.files)
        return _res(True, 4 + (2 if extras else 0) + (2 if len(good) >= 2 else 0), [f"{len(good)} Claude Code skill(s) with name, description and substantive instructions" + (" plus supporting scripts/references" if extras else "")])


def claude_subagent(ix: Index):
    good = []
    for f in ix.by_ext(".md"):
        if re.search(r"(^|/)agents/[^/]+\.md$", f):
            fm = _frontmatter(ix.read(f))
            if fm.get("name") and fm.get("description") and len(fm.get("_body", "")) >= 300:
                good.append(f)
    if good:
        return _res(True, 4 + min(3, len(good)), [f"{len(good)} subagent definition(s) with frontmatter and instructions"])


def mcp_server(ix: Index):
    code = ix.by_ext(".py", ".ts", ".js", ".mjs", ".go", ".rs")[:120]
    txt = {f: ix.read(f) for f in code}
    sdk = [f for f, t in txt.items() if re.search(r"FastMCP|mcp\.server|@modelcontextprotocol/sdk|McpServer|from mcp|import mcp\b|mcp-go|rmcp", t)]
    tools = sum(len(re.findall(r"@(?:\w+\.)?tool\b|\.tool\(|registerTool\(|server\.setRequestHandler\(\s*ListTools|Tool\(\s*name|AddTool\(", txt[f])) for f in sdk)
    if sdk and tools:
        return _res(True, 4 + min(3, tools) + (1 if ix.has(".mcp.json") or ix.has("mcp.json") else 0), [f"MCP server: SDK used in {len(sdk)} file(s), {tools} tool definition(s)"])


def n8n_workflow(ix: Index):
    wf, data_nodes = [], set()
    for f in ix.by_ext(".json"):
        t = ix.read(f, 400_000)
        if '"nodes"' in t and '"connections"' in t:
            d = ix.json(f)
            if isinstance(d, dict) and isinstance(d.get("nodes"), list) and len(d["nodes"]) >= 3 and d.get("connections"):
                if any("n8n" in str(n.get("type", "")) for n in d["nodes"] if isinstance(n, dict)):
                    wf.append((f, len(d["nodes"])))
                    for n in d["nodes"]:
                        t = str(n.get("type", "")).lower() if isinstance(n, dict) else ""
                        for k in ("postgres", "mysql", "mssql", "sheets", "excel", "spreadsheet", "airtable", "bigquery", "snowflake", "aggregate", "summarize", "sort", "merge", "code", "httprequest", "extractfromfile", "converttofile", "mongodb", "supabase", "sqlite", "csv"):
                            if k in t:
                                data_nodes.add(k)
    if wf:
        return _res(True, 4 + min(3, len(wf)) + (1 if max(n for _, n in wf) >= 8 else 0), [f"{len(wf)} importable n8n workflow(s), up to {max(n for _, n in wf)} nodes; data nodes: {', '.join(sorted(data_nodes)[:5]) or 'none'}"], data=min(4, 2 * len(data_nodes)))


def notebook(ix: Index):
    good = 0
    for f in ix.by_ext(".ipynb")[:40]:
        d = ix.json(f)
        if isinstance(d, dict):
            cells = d.get("cells", [])
            code = [c for c in cells if c.get("cell_type") == "code" and "".join(c.get("source", [])).strip()]
            md = [c for c in cells if c.get("cell_type") == "markdown"]
            if len(code) >= 5 and len(md) >= 2:
                good += 1
    if good:
        return _res(True, 3 + min(3, good) + (1 if ix.by_ext(".csv", ".parquet", ".xlsx") else 0), [f"{good} substantive notebook(s) (>=5 code cells and explanatory markdown)"])


def python_script(ix: Index):
    best = []
    for f in ix.by_ext(".py")[:100]:
        t = ix.read(f)
        lines = [l for l in t.splitlines() if l.strip() and not l.strip().startswith("#")]
        defs = len(re.findall(r"^\s*def\s+\w+", t, re.M))
        if len(lines) >= 40 and (defs >= 2 or "__main__" in t):
            best.append((f, "argparse" in t or "click" in t or "typer" in t or "sys.argv" in t))
    if best:
        cli = any(c for _, c in best)
        return _res(True, 3 + (2 if cli else 0) + (1 if len(best) >= 3 else 0), [f"{len(best)} substantive Python script(s)" + (" with a command-line interface" if cli else "")])


def js_tool(ix: Index):
    pj = ix.json("package.json") if ix.has("package.json") else None
    code = [f for f in ix.by_ext(".js", ".ts", ".mjs", ".tsx") if ".min." not in f and "/test" not in f][:80]
    lines = sum(len(ix.read(f).splitlines()) for f in code)
    exp = sum(1 for f in code if re.search(r"module\.exports|export\s+(default|function|const|class)|^#!/usr/bin/env node", ix.read(f), re.M))
    if code and lines >= 120 and exp >= 1:
        entry = isinstance(pj, dict) and (pj.get("bin") or pj.get("main") or pj.get("exports"))
        return _res(True, 3 + (2 if entry else 0) + (2 if any("test" in f for f in ix.files) else 0), [f"JavaScript/TypeScript tool: {len(code)} source files, {lines} lines" + (", declared entry point" if entry else "")])


def sql_project(ix: Index):
    sqls = ix.by_ext(".sql")
    real = [f for f in sqls if re.search(r"\b(select|create\s+(table|view|or\s+replace)|insert\s+into|with\s+\w+\s+as)\b", ix.read(f), re.I)]
    dbt = ix.has("dbt_project.yml")
    if len(real) >= 3 or (dbt and real):
        return _res(True, 3 + (3 if dbt else 0) + (1 if any(f.endswith(("schema.yml", "sources.yml")) for f in ix.files) else 0) + (1 if len(real) >= 10 else 0), [f"SQL project: {len(real)} substantive .sql files" + (", dbt project" if dbt else "")], data=4)


def viz_template(ix: Index):
    code = [f for f in ix.by_ext(".html", ".js", ".ts", ".py", ".json", ".r", ".qmd", ".ipynb")][:150]
    libs, specs = set(), 0
    for f in code:
        t = ix.read(f, 100_000)
        libs.update(m.lower() for m in VIZ_LIBS.findall(t))
        if f.endswith(".json") and ('"mark"' in t and '"encoding"' in t or "vega.github.io/schema" in t or '"dataColors"' in t):
            specs += 1
    entry = ix.has("index.html") or specs or ix.by_ext(".pbiviz") or ix.has("pbiviz.json")
    if libs and (entry or len([f for f in code if f.endswith((".py", ".r", ".qmd", ".ipynb"))]) >= 2):
        return _res(True, 3 + min(3, len(libs)) + (2 if specs or ix.has("pbiviz.json") else 0), [f"Visualisation template using {', '.join(sorted(libs)[:4])}" + (f", {specs} chart/theme spec(s)" if specs else "")], data=4)


def power_bi(ix: Index):
    arts = ix.by_ext(".pbix", ".pbit", ".pbip", ".tmdl", ".bim", ".dax", ".pbiviz")
    meas = sum(len(re.findall(r"\bmeasure\b|\bCALCULATE\s*\(|\bSUMX\s*\(", ix.read(f), re.I)) for f in arts if f.endswith((".tmdl", ".bim", ".dax")))
    if arts and (meas >= 3 or any(f.endswith((".pbix", ".pbit", ".pbiviz")) for f in arts)):
        return _res(True, 4 + min(3, meas // 3) + (1 if len(arts) >= 3 else 0), [f"Power BI assets: {len(arts)} file(s), {meas} DAX measure references"], data=4)


def research_framework(ix: Index):
    mds = [f for f in ix.by_ext(".md", ".qmd", ".rmd", ".rst") if f.split("/")[-1].lower() not in ("readme.md", "license.md", "changelog.md", "contributing.md", "code_of_conduct.md")]
    chars = sum(len(ix.read(f, 60_000)) for f in mds[:60])
    kw = len(re.findall(r"\b(template|framework|checklist|methodology|protocol|guide|workflow|rubric|worksheet)\b", " ".join(ix.read(f, 8000) for f in mds[:30]), re.I))
    tmpl = any("template" in f.lower() for f in ix.files)
    if len(mds) >= 4 and chars >= 8000 and (kw >= 6 or tmpl):
        terms = set(ix.finder(" ".join(ix.read(f, 20000) for f in mds[:40])))
        return _res(True, 3 + (2 if tmpl else 0) + (1 if len(mds) >= 10 else 0), [f"Documented framework: {len(mds)} guide/template documents ({chars // 1000}k chars)"], data=min(4, len(terms)))


def analytical_workflow(ix: Index):
    defs = [f for f in ("dvc.yaml", "Snakefile", "kedro", "dagster.yaml", "prefect.yaml", "airflow.cfg", "Makefile", "justfile", "workflow.yml", "dbt_project.yml") if ix.has(f)]
    dags = [f for f in ix.by_ext(".py") if re.search(r"\b(from airflow|import airflow|from dagster|import dagster|from prefect|import prefect|kedro)\b", ix.read(f, 30_000))]
    steps = len(ix.by_ext(".py", ".sql", ".r", ".sh")) + len(ix.by_ext(".ipynb"))
    mk = 0
    if ix.has("Makefile"):
        mk = len(re.findall(r"^[A-Za-z0-9_.-]+:(?!=)", ix.read("Makefile"), re.M))
    if (dags or (defs and (mk >= 3 or "Makefile" not in defs))) and steps >= 2:
        return _res(True, 3 + (2 if dags else 0) + (1 if len(defs) >= 2 else 0), [f"Reusable workflow definition ({', '.join(defs[:3]) or 'orchestrator DAGs'}) over {steps} steps"], data=2)


VALIDATORS = {"claude_skill": claude_skill, "claude_subagent": claude_subagent, "mcp_server": mcp_server, "n8n_workflow": n8n_workflow,
              "python_package": python_package, "r_package": r_package, "julia_package": julia_package, "notebook": notebook, "python_script": python_script,
              "js_tool": js_tool, "sql_project": sql_project, "viz_template": viz_template, "power_bi": power_bi,
              "research_framework": research_framework, "analytical_workflow": analytical_workflow}
LABEL = {"claude_skill": "Claude Code skill", "claude_subagent": "Claude Code subagent", "mcp_server": "MCP server", "n8n_workflow": "n8n workflow",
         "python_package": "Python package", "r_package": "R package", "julia_package": "Julia package", "notebook": "Jupyter notebook", "python_script": "Python script(s)",
         "js_tool": "JavaScript/TypeScript tool", "sql_project": "SQL project", "viz_template": "Visualisation template", "power_bi": "Power BI assets",
         "research_framework": "Research/storytelling framework", "analytical_workflow": "Reusable analytical workflow"}


def validate_all(src: Path, index: Index | None = None, finder=None) -> dict:
    ix = index or Index(src, finder=finder)
    found = {}
    for name, fn in VALIDATORS.items():
        try:
            r = fn(ix)
        except Exception:  # noqa: BLE001 - a validator bug must never break a run
            r = None
        if r:
            found[name] = r
    meaningful = {k: v for k, v in found.items() if v["meaningful"]}
    best = max(meaningful, key=lambda k: meaningful[k]["points"]) if meaningful else None
    return {"usable": bool(meaningful), "best": best, "best_label": LABEL.get(best) if best else None,
            "points": meaningful[best]["points"] if best else 0, "data_points": max((v.get("data", 0) for v in meaningful.values()), default=0),
            "types": sorted(meaningful), "detail": found,
            "notes": [f"{LABEL[k]}: {v['notes'][0]}" for k, v in sorted(meaningful.items(), key=lambda kv: -kv[1]["points"])][:3]
                     or ["no recognised project type contains meaningful, usable functionality"],
            "files": len(ix.files)}
