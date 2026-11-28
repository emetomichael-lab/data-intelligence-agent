"""Repository evaluation, rubric v3 (100 points) with separate usefulness / maturity views and a confidence rating.

PRACTICAL USEFULNESS (55)                         REPOSITORY MATURITY AND TRUST (45)
  relevance to data professionals   25  <- gate    reproducibility                 5
  demonstrable functionality        20             documentation                  10
  practical value / integration     10             maintenance and history        10
                                                   licence clarity                10
                                                   security and dependency risk   10

* Relevance is a MANDATORY gate: level must be 'direct'. Non-direct repos are capped at 64.
* "Demonstrable functionality" is only fully scored after the files were inspected (stage 2) and uses the
  project-type-aware validator (skill, MCP server, n8n workflow, notebook, script, package ... - no universal
  manifest requirement). README-only (stage 1) functionality is provisional and capped at 10 of 20.
* CONFIDENCE (High / Medium / Low) is reported next to the score. It reflects how much was verified, not how
  good the README sounds. 'Excellent' requires High confidence, so a brand-new repo with a polished README
  tops out at 'Very Good'.
* Unclear licences and serious security findings remain hard stops in agent.py."""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import relevance as R
from .util import days_since

PERMISSIVE = {"mit", "apache-2.0", "bsd-2-clause", "bsd-3-clause", "isc", "unlicense", "cc0-1.0", "0bsd", "mpl-2.0", "bsl-1.0", "zlib", "cc-by-4.0"}
COPYLEFT = {"gpl-2.0", "gpl-3.0", "lgpl-2.1", "lgpl-3.0", "agpl-3.0", "eupl-1.2"}
DATA_LANGS = {"python", "jupyter notebook", "r", "sql", "typescript", "javascript", "julia"}
RISKY_README = re.compile(r"(curl[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh|wget[^\n|]*\|\s*(ba)?sh|iex\s*\(|Invoke-Expression|--no-verify|verify\s*=\s*False|base64\s+-d|chmod\s+777)", re.I)
AUTOMATION_SIGNALS = [
    (r"\b(cli|command[- ]line)\b", 1, "CLI"),
    (r"\b(api|sdk|rest)\b", 1, "API/SDK"),
    (r"\b(pipeline|etl|elt|orchestrat\w*|schedul\w*|cron|batch)\b", 2, "pipelines/scheduling"),
    (r"\b(mcp|skills?|subagents?|agents?)\b", 1, "agent/MCP integration"),
    (r"\b(github actions?|docker|ci/cd|container)\b", 1, "CI/containers"),
    (r"\bautomat\w+", 1, "automation language"),
]
FORMATS = ["csv", "excel", "xlsx", "parquet", "json", "sql", "postgres", "mysql", "sqlite", "bigquery", "snowflake", "duckdb", "pdf", "dataframe", "notebook", "spreadsheet", "api"]
INSTALL_RX = r"pip install|npm (install|i )|npx |docker (run|pull)|conda install|uvx? |claude mcp add|install\.packages|remotes::install|/plugin |import (?:the )?workflow|devtools::install"


@dataclass
class Evaluation:
    total: int
    classification: str
    category: str
    relevance: dict
    breakdown: dict = field(default_factory=dict)
    flags: list = field(default_factory=list)
    gates: list = field(default_factory=list)   # hard stops: archived, fork, size ...
    licence_clear: bool = False
    security_provisional: bool = True
    confidence: str = "Low"
    confidence_reasons: list = field(default_factory=list)
    usefulness_pct: int = 0
    maturity_pct: int = 0
    verified: bool = False                       # True once the files were inspected

    @property
    def level(self) -> str:
        return self.relevance["level"]

    def to_dict(self) -> dict:
        return {k: getattr(self, k) for k in ("total", "classification", "category", "relevance", "breakdown", "flags", "gates", "licence_clear",
                                              "security_provisional", "confidence", "confidence_reasons", "usefulness_pct", "maturity_pct", "verified")}


def classify(total: int, confidence: str = "High") -> str:
    label = "Excellent" if total >= 85 else "Very Good" if total >= 75 else "Good" if total >= 65 else "Watchlist"
    if label == "Excellent" and confidence != "High":
        return "Very Good"          # a top rating must be earned with verified evidence
    return label


def readme_stats(readme: str | None) -> dict:
    r = readme or ""
    low = r.lower()
    return {
        "length": len(r),
        "headings": len(re.findall(r"^#{1,4}\s+\S", r, re.M)),
        "code_blocks": r.count("```") // 2,
        "images": len(re.findall(r"!\[[^\]]*\]\(|<img\s", r)),
        "has_install": bool(re.search(r"^#{1,4}\s*.*(install|setup|getting started|quick ?start|import)", r, re.M | re.I)) or bool(re.search(INSTALL_RX, low)),
        "has_usage": bool(re.search(r"^#{1,4}\s*.*(usage|example|quick ?start|tutorial|how to|demo|workflow|use)", r, re.M | re.I)),
        "mentions_tests": bool(re.search(r"\b(pytest|unittest|coverage|codecov)\b|workflows/|\btests?\b", low)),
        "risky_commands": [m.group(0)[:60] for m in RISKY_README.finditer(r)][:5],
    }


def licence_info(meta: dict, clear: list[str]) -> tuple[str, bool]:
    spdx = ((meta.get("license") or {}).get("spdx_id") or "").lower()
    return spdx, spdx in clear


def confidence_of(meta: dict, rel: R.Relevance, scan, disk, latest_release) -> tuple[str, list[str]]:
    pts, why = 0, []
    ev = (disk or {}).get("evidence") or rel.repo_evidence
    if disk is not None:
        pts += 2; why.append("+2 files inspected (not just the README)")
    else:
        why.append("0 files not inspected yet: README claims only")
    if scan is not None:
        pts += 1; why.append("+1 static security scan completed")
    if ev and ev.get("confirmed"):
        pts += 1; why.append("+1 data relevance confirmed by file contents")
    if ev and ev.get("usable"):
        pts += 1; why.append(f"+1 project type validated ({ev.get('project_type_label')})")
    age = days_since(meta.get("created_at")) or 0
    if age >= 90:
        pts += 1; why.append(f"+1 established ({age:.0f} days old)")
    else:
        why.append(f"0 young repository ({age:.0f} days old): little track record")
    if latest_release or (meta.get("forks_count") or 0) >= 3 or (meta.get("stargazers_count") or 0) >= 25:
        pts += 1; why.append("+1 independent signs of use (release, forks or stars; informational only)")
    if disk is not None and disk.get("tests_dir"):
        pts += 1; why.append("+1 tests present on disk")
    level = "High" if pts >= 6 else "Medium" if pts >= 4 else "Low"
    adopted = bool(latest_release) or (meta.get("forks_count") or 0) >= 3 or (meta.get("stargazers_count") or 0) >= 25
    if level == "High" and age < 90 and not adopted:
        level = "Medium"
        why.append("capped at Medium: a young repository with no independent signs of use cannot be High confidence")
    return level, why


def evaluate(meta: dict, readme: str | None, cfg: dict, hint: str | None = None, has_security_md: bool | None = None,
             latest_release: str | None = None, rel: R.Relevance | None = None, scan: dict | None = None,
             disk: dict | None = None) -> Evaluation:
    """disk = facts verified from the downloaded files: tests_dir, ci_dir, examples, lock, docker, evidence (verify_repository output)."""
    cats, ev_cfg = cfg["categories"], cfg["evaluation"]
    rel = rel or R.assess(meta, readme, cats, cfg["relevance"], hint)
    rs = readme_stats(readme)
    desc = meta.get("description") or ""
    topics = meta.get("topics") or []
    text = (R.norm(f"{meta.get('name', '')} {desc} {' '.join(topics)}") + " " + R.norm((readme or "")[:10000]))
    L = rs["length"]
    bd, flags = {}, []
    verified = disk is not None
    evid = (disk or {}).get("evidence") or rel.repo_evidence or {}

    # ---- 1. relevance (25)
    ev = [f"level = {rel.level.upper()} ({rel.kind}); category {rel.category}"] + rel.reasons
    if rel.id_strong or rel.id_weak:
        ev.append(f"identity capability terms: {', '.join(rel.id_strong + rel.id_weak)}")
    if rel.body_strong:
        ev.append(f"README supporting terms: {', '.join(rel.body_strong[:8])}")
    if rel.negatives:
        ev.append("negative-domain terms: " + "; ".join(f"{d}: {', '.join(t)}" for d, t in rel.negatives.items()))
    bd["relevance"] = {"points": round(rel.points * 25 / 30), "max": 25, "evidence": ev}

    # ---- 2. demonstrable functionality (20)
    fm = [x for x in FORMATS if re.search(r"(?<![a-z])" + x + r"(?![a-z])", text)]
    auto, ev = 0, []
    for pat, p, label in AUTOMATION_SIGNALS:
        if re.search(pat, text):
            auto += p
    if verified:
        f = 0
        tp = evid.get("type_points", 0)
        f += tp; ev.append(f"project type: {evid.get('project_type_label') or 'none recognised'} {tp}/8 ({'; '.join(evid.get('type_notes', [])[:1])})")
        dp = min(6, evid.get("points", 0) // 2)
        f += dp; ev.append(f"data evidence in files {dp}/6 ({'; '.join(evid.get('notes', [])[:1])})")
        t = (2 if disk.get("tests_dir") else 0) + (1 if disk.get("examples") else 0)
        f += t; ev.append(f"tests/examples on disk {t}/3")
        c = min(2, rs["code_blocks"])
        f += c; ev.append(f"README code examples {c}/2")
        s = 1 if auto >= 2 else 0
        f += s; ev.append(f"automation/entry surface {s}/1")
        bd["functionality"] = {"points": min(20, f), "max": 20, "evidence": ev + ["VERIFIED from repository files"]}
    else:
        f = 0
        if rs["has_install"]: f += 2; ev.append("install route in README 2")
        c = min(2, rs["code_blocks"]); f += c; ev.append(f"README code examples {c}/2")
        a = min(3, auto); f += a; ev.append(f"automation signals {a}/3")
        f += 2 if len(fm) >= 3 else (1 if fm else 0); ev.append(f"data inputs/outputs mentioned {fm[:4]}")
        bd["functionality"] = {"points": min(10, f), "max": 20, "evidence": ev + ["PROVISIONAL (README only, capped at 10/20) until the files are inspected"]}

    # ---- 3. practical value / integration (10)
    i, ev = 0, []
    lang = (meta.get("language") or "").lower()
    if lang in DATA_LANGS: i += 2; ev.append(f"data-friendly language ({meta.get('language')}) 2")
    elif lang: i += 1; ev.append(f"language {meta.get('language')} 1")
    if re.search(INSTALL_RX, text) or rs["has_install"]: i += 3; ev.append("clear install/import route 3")
    if len(fm) >= 2: i += 2; ev.append("works with common data formats 2")
    if re.search(r"(?<![a-z])(jupyter|notebook|vs ?code|excel|power ?bi|streamlit|claude|mcp|n8n|quarto)(?![a-z])", text): i += 2; ev.append("fits analyst tooling 2")
    if auto >= 2: i += 1; ev.append("automatable (CLI/API/pipeline) 1")
    bd["practical_integration"] = {"points": min(10, i), "max": 10, "evidence": ev or ["none"]}

    # ---- 4. reproducibility (5)
    r, ev = 0, []
    if verified:
        if disk.get("lock"): r += 2; ev.append("pinned/locked dependencies or environment file 2")
        if disk.get("docker"): r += 1; ev.append("container/devcontainer 1")
        if disk.get("tests_dir") or disk.get("examples"): r += 1; ev.append("tests or runnable examples 1")
    elif rs["has_install"] and rs["has_usage"]:
        r += 1; ev.append("README documents install and usage (unverified) 1")
    if rs["has_install"] and rs["has_usage"] and (not verified or r < 5): r += 1; ev.append("README gives run steps 1")
    bd["reproducibility"] = {"points": min(5, r), "max": 5, "evidence": ev or ["nothing verifiable"]}

    # ---- 5. documentation (10)
    d, ev = 0, []
    pts = 3 if L >= 2500 else 2 if L >= 1000 else 1 if L >= 400 else 0
    d += pts; ev.append(f"README depth {pts}/3 ({L} chars)")
    pts = 2 if rs["headings"] >= 4 else 1 if rs["headings"] >= 2 else 0
    d += pts; ev.append(f"structure {pts}/2")
    if rs["has_usage"]: d += 2; ev.append("usage/example section 2")
    if rs["has_install"]: d += 1; ev.append("install section 1")
    if rs["images"]: d += 1; ev.append("images/diagrams 1")
    if topics and desc: d += 1; ev.append("description + topics 1")
    bd["documentation"] = {"points": min(10, d), "max": 10, "evidence": ev}

    # ---- 6. maintenance and history (10)
    m, ev = 0, []
    since = days_since(meta.get("pushed_at"))
    created = days_since(meta.get("created_at"))
    if since is not None:
        pts = 4 if since <= 7 else 3 if since <= 30 else 2 if since <= 90 else 1 if since <= 180 else 0
        m += pts; ev.append(f"last push {since:.0f} days ago {pts}/4")
    if created is not None and since is not None:
        span = created - since
        pts = 3 if (created >= 90 and span > 60) else 1 if span > 14 else 0
        m += pts; ev.append(f"development history: {span:.0f} days between creation and last push, repo age {created:.0f} days {pts}/3")
    if latest_release: m += 2; ev.append("published release 2/2")
    if disk is not None and disk.get("ci_dir"): m += 1; ev.append("CI workflows on disk 1/1")
    bd["maintenance"] = {"points": min(10, m), "max": 10, "evidence": ev}

    # ---- 7. licence clarity (10)
    spdx, clear = licence_info(meta, ev_cfg["clear_licences"])
    if spdx in PERMISSIVE: lic, e = 10, f"permissive licence ({spdx})"
    elif spdx in COPYLEFT: lic, e = (6 if spdx.startswith("agpl") else 8), f"copyleft licence ({spdx}) - check obligations"
    elif spdx and spdx != "noassertion": lic, e = 4, f"non-standard licence ({spdx}) - read it"
    else: lic, e = 0, "no recognised licence: all rights reserved by default"
    bd["licence"] = {"points": lic, "max": 10, "evidence": [e]}

    # ---- 8. security & dependency risk (10)
    if scan is None:
        sec, ev, prov = 6, ["PROVISIONAL: static scan not yet run (metadata + README only)"], True
        if rs["risky_commands"]:
            sec -= 3; flags.append("risky commands in README"); ev.append(f"README contains risky commands: {rs['risky_commands'][:2]}")
    else:
        prov = False
        c = {"high": 0, "medium": 0, "low": 0}
        for fnd in scan["findings"]:
            if fnd["severity"] in c: c[fnd["severity"]] += 1
        sec = 10 - 5 * min(2, c["high"]) - min(5, 2 * c["medium"]) - min(2, c["low"])
        ev = [f"static scan: {c['high']} high, {c['medium']} medium, {c['low']} low findings (not a safety guarantee)"]
        if has_security_md: sec += 1; ev.append("SECURITY.md present +1")
    bd["security"] = {"points": max(0, min(10, sec)), "max": 10, "evidence": ev}

    total = sum(v["points"] for v in bd.values())
    if rel.level != "direct":
        total = min(total, 64)
        flags.append(f"relevance: {rel.level}")
    conf, conf_why = confidence_of(meta, rel, scan, disk, latest_release)
    if conf == "Low" and rel.level == "direct" and total >= 75:
        flags.append("high score but LOW confidence: unverified or too new to trust")
    gates = []
    if meta.get("archived"): gates.append("archived")
    if meta.get("disabled"): gates.append("disabled")
    if meta.get("fork") and ev_cfg.get("skip_forks", True): gates.append("fork")
    size = meta.get("size", 0) or 0
    if size > ev_cfg.get("max_repo_size_kb", 204800): gates.append(f"too large ({size} KB)")
    use_pts = sum(bd[k]["points"] for k in ("relevance", "functionality", "practical_integration"))
    mat_pts = sum(bd[k]["points"] for k in ("reproducibility", "documentation", "maintenance", "licence", "security"))
    return Evaluation(total, classify(total, conf), rel.category, rel.to_dict(), bd, flags, gates, clear, prov, conf, conf_why,
                      round(100 * use_pts / 55), round(100 * mat_pts / 45), verified)
