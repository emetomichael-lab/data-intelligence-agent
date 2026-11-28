"""Relevance classification: is this repository a genuine capability for data professionals?

Two stages:
  stage 1 (assess)            metadata identity (name/description/topics) + README support
  stage 2 (verify_repository) evidence found in the downloaded files themselves

Design rules (learned from the v1 failure where an offensive-security repo scored 82):
  * Generic words (agent, AI, automation, python, report, data) NEVER create relevance.
  * Relevance needs SPECIFIC capability phrases, and they must appear in the repo's identity
    (name / description / topics) - README mentions only support, never create, relevance.
  * Negative domains (offensive security, marketing, crypto, games, general developer tooling)
    override weak signals.
  * Only level == 'direct' may be auto-downloaded; 'indirect' goes to a manual-review watchlist.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import projecttype

_cache: dict[str, re.Pattern] = {}


def norm(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[-_]+", " ", (text or "").lower()))


def _pat(term: str) -> re.Pattern:
    p = _cache.get(term)
    if p is None:
        p = _cache[term] = re.compile(r"(?<![a-z0-9])" + re.escape(norm(term)) + r"(?:s|es)?(?![a-z0-9])")
    return p


def find_terms(text_norm: str, terms: list[str]) -> list[str]:
    return list(dict.fromkeys(t for t in terms if _pat(t).search(text_norm)))


@dataclass
class Relevance:
    level: str                       # direct | indirect | general_dev | unrelated | not_a_tool
    category: str
    points: int                      # 0..30 contribution to the score
    artifact: str                    # tool | educational | list | analysis_project | unclear
    kind: str                        # human description: "MCP server", "Python library" ...
    id_strong: list = field(default_factory=list)
    id_weak: list = field(default_factory=list)
    body_strong: list = field(default_factory=list)
    negatives: dict = field(default_factory=dict)
    reasons: list = field(default_factory=list)
    readme_available: bool = True
    repo_evidence: dict | None = None   # filled by stage 2

    def to_dict(self) -> dict:
        return dict(self.__dict__)

    @property
    def question_answers(self) -> dict:
        return {
            "genuine_capability_for_data_professionals": self.level == "direct",
            "specific_problem": ", ".join((self.id_strong + self.body_strong)[:6]) or "none identified",
            "actual_tool_framework_skill_or_workflow": self.artifact == "tool",
            "type": self.kind,
            "supported_by_repository_evidence": None if self.repo_evidence is None else bool(self.repo_evidence.get("confirmed")),
        }


def _kind(identity: str, readme_n: str, topics: list[str]) -> str:
    t = identity
    if re.search(r"(?<![a-z])mcp(?![a-z])|model context protocol", t) or "mcp server" in readme_n[:3000]:
        return "MCP server"
    if re.search(r"(?<![a-z])(claude code|skill|subagent)s?(?![a-z])", t):
        return "Claude Code skill/agent"
    if re.search(r"(?<![a-z])agent(s)?(?![a-z])", t):
        return "AI agent"
    if "pip install" in readme_n or re.search(r"(?<![a-z])(python )?(library|package|sdk)(?![a-z])", t):
        return "Python library/package"
    if re.search(r"npm (install|i) |npx ", readme_n):
        return "JavaScript/Node package"
    if re.search(r"(?<![a-z])(cli|command line)(?![a-z])", t):
        return "Command-line tool"
    if re.search(r"(?<![a-z])(template|cookiecutter|boilerplate)(?![a-z])", t):
        return "Project template"
    if re.search(r"(?<![a-z])(extension|plugin)(?![a-z])", t):
        return "Extension/plugin"
    if re.search(r"(?<![a-z])(app|application|platform|dashboard|server)(?![a-z])", t):
        return "Application/platform"
    return "Unclear"


def assess(meta: dict, readme: str | None, cats: dict, rcfg: dict, hint: str | None = None) -> Relevance:
    name = meta.get("name") or ""
    desc = meta.get("description") or ""
    topics = meta.get("topics") or []
    identity = norm(f"{name} {desc} {' '.join(topics)}")
    body_raw = (readme or "")[:12000]
    body = norm(body_raw)
    has_readme = bool(readme and len(readme) > 150)

    best = None
    for cid, c in cats.items():
        strong = [t for t in c["capabilities"] if not t.startswith("~")]
        weak = [t[1:] for t in c["capabilities"] if t.startswith("~")]
        i_s, i_w = find_terms(identity, strong), find_terms(identity, weak)
        b_s = find_terms(body, strong)
        b_w = find_terms(body, weak)
        score = 3 * len(i_s) + len(i_w) + min(len(b_s), 8) + 0.25 * min(len(b_w), 8) + (0.5 if cid == hint else 0)
        if best is None or score > best[0]:
            best = (score, cid, i_s, i_w, b_s, b_w)
    _, cat, i_s, i_w, b_s, b_w = best

    # a data capability stated in the identity of the repo
    data_identity = len(i_s) >= 1 or len(i_w) >= 2
    body_strength = len(b_s) + 0.5 * len(b_w)

    negatives = {}
    for dom, terms in rcfg["negative_domains"].items():
        hit = find_terms(identity, terms)
        if hit:
            negatives[dom] = hit
    neg_hard = {d: t for d, t in negatives.items() if d != "general_dev"}
    neg_dev = "general_dev" in negatives
    # README dominated by a hostile domain (e.g. a pentest tool that mentions SQL a lot)
    body_neg = []
    for dom, terms in rcfg["negative_domains"].items():
        if dom != "general_dev":
            body_neg += find_terms(body, terms)
    body_neg_dominates = len(set(body_neg)) >= 4 and len(set(body_neg)) > len(b_s) + len(i_s)

    # artifact type
    first = norm(body_raw[:1500])
    install_route = bool(re.search(r"pip install|npm (install|i )|npx |docker (run|pull)|conda install|uvx? |claude mcp add|/plugin |cargo install|go install|git clone", body))
    if find_terms(identity, rcfg["educational"]):
        artifact = "educational"
    elif find_terms(norm(f"{name} {desc}"), rcfg["list_terms"]):
        artifact = "list"
    elif find_terms(norm(f"{name} {desc}"), rcfg.get("analysis_project_strict", [])):
        artifact = "analysis_project"     # toy-dataset / course-style projects are not reusable tools even when they have install steps
    elif find_terms(norm(f"{name} {desc} {first}"), rcfg["analysis_project"]) and not install_route:
        artifact = "analysis_project"
    elif find_terms(identity, rcfg["artifact_terms"]) or install_route:
        artifact = "tool"
    else:
        artifact = "unclear"
    kind = _kind(identity, body, topics)

    why = []
    if artifact in ("educational", "analysis_project"):
        level = "not_a_tool"
        why.append(f"looks like {'learning material' if artifact == 'educational' else 'a one-off analysis project'}, not a reusable capability")
    elif artifact == "list":
        level = "indirect" if (data_identity or body_strength >= 3) else "unrelated"
        why.append("curated list, useful as a pointer for manual review only")
    elif data_identity:
        if neg_hard and not i_s:
            level = "unrelated"
            why.append("only weak data terms (" + ", ".join(i_w) + ") next to another domain: " + ", ".join(t for ts in neg_hard.values() for t in ts))
        elif neg_hard and len(i_s) < 2:
            level = "indirect"
            why.append(f"mixed signals: data capability ({', '.join(i_s + i_w)}) alongside {', '.join(t for ts in neg_hard.values() for t in ts)}")
        elif body_neg_dominates:
            level = "indirect"
            why.append("README is dominated by a non-data domain: " + ", ".join(sorted(set(body_neg))[:5]))
        elif neg_dev and (len(i_s) < 1 or body_strength < 3):
            level = "indirect"
            why.append("general developer-tool signals alongside weak data signals")
        elif not has_readme:
            level = "indirect"
            why.append("README missing or too short to confirm the claimed capability")
        elif body_strength >= 2 and artifact in ("tool", "unclear"):
            level = "direct"
            why.append(f"identity states a data capability ({', '.join(i_s + i_w)}) and the README substantiates it ({', '.join(b_s[:4]) or 'supporting terms'})")
        else:
            level = "indirect"
            why.append("identity claims a data capability but the README gives little supporting detail")
    else:
        if neg_hard:
            level = "unrelated"
            why.append("belongs to another domain: " + ", ".join(t for ts in neg_hard.values() for t in ts))
        elif len(b_s) >= 3 and body_strength >= 4 and not body_neg_dominates:
            level = "indirect"
            why.append(f"identity does not mention a data capability, but the README documents several: {', '.join(b_s[:5])}")
        elif neg_dev or find_terms(identity, rcfg["context_terms"]) or artifact == "tool":
            level = "general_dev"
            why.append("general developer/AI tooling; no data-specific capability in its name, description or topics")
        else:
            level = "unrelated"
            why.append("no data-professional capability found")

    if level == "direct":
        pts = 10 + min(8, 2 * len(i_s) + len(i_w)) + min(6, len(b_s)) + (2 if artifact == "tool" else 0) + (2 if len(topics) >= 3 else 0)
    elif level == "indirect":
        pts = min(14, 4 + 2 * len(i_s) + len(i_w) + min(4, len(b_s)))
    elif level == "general_dev":
        pts = min(4, len(b_s))
    else:
        pts = 0
    return Relevance(level, cat, min(30, pts), artifact, kind, i_s, i_w, b_s, negatives, why, has_readme)


# ----------------------------------------------------------------- stage 2: repository evidence
DATA_LIBS = {
    "pandas", "numpy", "scipy", "statsmodels", "sklearn", "xgboost", "lightgbm", "catboost", "duckdb", "polars", "pyarrow", "sqlalchemy", "sqlglot",
    "plotly", "matplotlib", "seaborn", "altair", "bokeh", "openpyxl", "xlsxwriter", "xlrd", "dbt", "great_expectations", "pandera", "evidently",
    "shap", "lime", "pymc", "prophet", "sktime", "darts", "statsforecast", "pyspark", "dask", "vaex", "ydata_profiling", "pandas_profiling",
    "nbformat", "papermill", "dagster", "prefect", "airflow", "kedro", "mlflow", "dvc", "geopandas", "folium", "pydeck", "streamlit", "dash",
    "psycopg2", "psycopg", "asyncpg", "pymysql", "pyodbc", "snowflake", "clickhouse_connect", "tabulate", "camelot", "pdfplumber", "tabula",
    "d3", "echarts", "vega", "vega-lite", "chart.js", "danfojs", "papaparse", "xlsx", "apache-arrow", "duckdb-wasm", "@observablehq/plot",
    "ggplot2", "dplyr", "tidyr", "shiny", "data.table",
}
DATA_IO = re.compile(r"(read_csv|read_excel|read_parquet|to_csv|to_sql|read_sql|DataFrame\(|\.groupby\(|SELECT\s.{1,80}\sFROM\s|CREATE TABLE|\.execute\(|openpyxl|csv\.(reader|DictReader)|json_normalize|\.describe\()", re.I)
IMPORT_PY = re.compile(r"^\s*(?:import|from)\s+([A-Za-z_][\w]*)", re.M)
IMPORT_JS = re.compile(r"""(?:from\s+|require\()\s*['"]((?:@[\w.-]+/)?[\w.-]+)""")
IMPORT_R = re.compile(r"(?:library|require)\(\s*['\"]?([\w.]+)")
PACKAGING = ["pyproject.toml", "setup.py", "setup.cfg", "package.json", "Dockerfile", "docker-compose.yml", "DESCRIPTION", "Cargo.toml", "go.mod",
             "cookiecutter.json", "copier.yml", "action.yml", "plugin.json", "pom.xml", "build.gradle"]
SKIP_DIRS = {"node_modules", ".git", "venv", ".venv", "__pycache__", "dist", "build", "vendor", "site-packages"}


def _iter_files(src: Path, limit: int = 4000):
    n = 0
    for p in src.rglob("*"):
        try:
            if any(part in SKIP_DIRS for part in p.relative_to(src).parts) or not p.is_file():
                continue
        except (OSError, ValueError):
            continue
        n += 1
        if n > limit:
            return
        yield p


def verify_repository(src: Path, rel: Relevance, cats: dict, min_evidence: int) -> dict:
    """Look for evidence inside the repository. Reads text only; executes nothing."""
    libs: dict[str, int] = {}
    io_hits: set[str] = set()
    sql_files = nb_files = 0
    claude_files: list[str] = []
    claude_terms: set[str] = set()
    all_strong = [t for c in cats.values() for t in c["capabilities"] if not t.startswith("~")]
    code_files = 0
    for p in _iter_files(src):
        suf = p.suffix.lower()
        relp = str(p.relative_to(src)).replace("\\", "/")
        if suf == ".sql":
            sql_files += 1
        if suf == ".ipynb":
            nb_files += 1
        is_agent_md = suf in (".md", ".json", ".yml", ".yaml") and (
            p.name in ("SKILL.md", "CLAUDE.md", ".mcp.json") or "/agents/" in "/" + relp or "/skills/" in "/" + relp or "/commands/" in "/" + relp or "/prompts/" in "/" + relp)
        if suf not in (".py", ".js", ".ts", ".mjs", ".r", ".jl", ".ipynb", ".sql", ".toml", ".txt", ".json", ".yml", ".yaml") and not is_agent_md:
            continue
        try:
            if p.stat().st_size > 400_000:
                continue
            txt = p.read_text("utf-8", "replace")
        except OSError:
            continue
        if suf == ".ipynb":   # imports live inside JSON strings: join the code cells so the import regexes can see them
            try:
                txt = "\n".join("".join(c.get("source", [])) for c in json.loads(txt).get("cells", []) if c.get("cell_type") == "code")
            except (ValueError, AttributeError):
                pass
        if suf in (".py", ".ipynb"):
            code_files += 1
            for m in IMPORT_PY.findall(txt):
                if m in DATA_LIBS:
                    libs[m] = libs.get(m, 0) + 1
        elif suf in (".js", ".ts", ".mjs"):
            code_files += 1
            for m in IMPORT_JS.findall(txt):
                if m in DATA_LIBS:
                    libs[m] = libs.get(m, 0) + 1
        elif suf == ".r":
            for m in IMPORT_R.findall(txt):
                if m in DATA_LIBS:
                    libs[m] = libs.get(m, 0) + 1
        elif p.name in ("requirements.txt", "package.json", "pyproject.toml", "environment.yml"):
            low = txt.lower().replace("-", "_")
            for lib in DATA_LIBS:
                if re.search(r"(?<![\w.])" + re.escape(lib.lower().replace("-", "_")) + r"(?![\w.])", low):
                    libs[lib] = libs.get(lib, 0) + 1
        if suf in (".py", ".js", ".ts", ".ipynb", ".sql", ".r"):
            for m in DATA_IO.finditer(txt):
                io_hits.add(m.group(1).lower()[:20])
        if is_agent_md:
            claude_files.append(relp)
            claude_terms.update(find_terms(norm(txt[:20000]), all_strong))
    pts = min(8, 2 * len(libs)) + (2 if (sql_files or nb_files) else 0) + (2 if len(io_hits) >= 2 else 0) + min(6, len(claude_terms))
    pts = min(16, pts)
    notes = []
    if libs:
        notes.append("data libraries used: " + ", ".join(sorted(libs)[:10]))
    if sql_files or nb_files:
        notes.append(f"{sql_files} SQL file(s), {nb_files} notebook(s)")
    if io_hits:
        notes.append("data I/O patterns in code: " + ", ".join(sorted(io_hits)[:6]))
    if claude_terms:
        notes.append(f"skill/agent/MCP files ({len(claude_files)}) mention data capabilities: " + ", ".join(sorted(claude_terms)[:6]))
    if not notes:
        notes.append("no data libraries, SQL, notebooks, data I/O or data-specific agent instructions found in the files")
    pt = projecttype.validate_all(src, finder=lambda t: find_terms(norm(t), all_strong))
    pts = min(16, pts + pt["data_points"])
    if pt["data_points"]:
        notes.append(f"data-oriented project type evidence +{pt['data_points']}")
    notes.append("usable functionality: " + ("; ".join(pt["notes"]) if pt["usable"] else pt["notes"][0]))
    return {"points": pts, "confirmed": pts >= min_evidence, "packaged": pt["usable"], "usable": pt["usable"], "project_type": pt["best"],
            "project_type_label": pt["best_label"], "project_types": pt["types"], "type_points": pt["points"], "type_notes": pt["notes"],
            "notes": notes, "libraries": sorted(libs),
            "claude_files": claude_files[:15], "claude_terms": sorted(claude_terms), "code_files": code_files}


def apply_evidence(rel: Relevance, ev: dict) -> Relevance:
    """Stage-2 outcome: a 'direct' claim that the files do not support is downgraded."""
    rel.repo_evidence = ev
    if rel.level == "direct" and ev["confirmed"] and not ev.get("packaged", True):
        rel.level = "indirect"
        rel.points = min(rel.points, 14)
        rel.reasons.append("downgraded after inspecting files: no recognised project type (package, skill, MCP server, n8n workflow, notebook, script, SQL/viz/workflow project...) contains meaningful usable functionality")
    elif rel.level == "direct" and not ev["confirmed"]:
        rel.level = "indirect"
        rel.points = min(rel.points, 14)
        rel.reasons.append("downgraded after inspecting files: " + ev["notes"][0])
    elif rel.level == "direct":
        rel.reasons.append("confirmed by repository contents: " + "; ".join(ev["notes"][:2]))
    elif (rel.level == "indirect" and ev["points"] >= 10 and ev.get("packaged") and rel.id_strong and rel.readme_available
          and not any(d != "general_dev" for d in rel.negatives) and rel.artifact in ("tool", "unclear")):
        # identity states a specific data capability but the README was thin: the files themselves prove it
        rel.level = "direct"
        rel.points = max(rel.points, 14 + min(8, 2 * len(rel.id_strong)))
        rel.reasons.append("upgraded after inspecting files (README support was thin): " + "; ".join(ev["notes"][:2]))
    return rel
