"""Static (read-only) analysis of a downloaded snapshot + discovery dossier.

Nothing here executes downloaded code. Every statement carries an evidence
label: [Verified] = read from GitHub metadata or files on disk, [README] =
the project's own claim, [Heuristic] = this agent's inference."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

from .util import days_since

INSTALL_RE = re.compile(r"^\s*(\$\s*)?((pip3?|python -m pip|uv( pip)?|conda|mamba|npm|pnpm|yarn|npx|docker|brew|cargo|go install|git clone|claude mcp add|uvx|pipx)\b.*)$", re.I)
def first_paragraph(readme: str | None, limit: int = 600) -> str:
    if not readme:
        return ""
    text = re.sub(r"<!--.*?-->", "", readme, flags=re.S)
    text = re.sub(r"<[^>]+>", "", text)
    for block in re.split(r"\n\s*\n", text):
        b = "\n".join(l for l in block.strip().splitlines() if not l.lstrip().startswith("#")).strip()
        if not b or b.startswith(("#", "![", "[![", "|", "```", "---", "===")):
            continue
        if len(re.sub(r"[^A-Za-z]", "", b)) < 40:
            continue
        b = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", b)
        b = re.sub(r"[*`]+", "", b)
        return re.sub(r"\s+", " ", b)[:limit]
    return ""


def readme_install_commands(readme: str | None, limit: int = 6) -> list[str]:
    cmds = []
    for block in re.findall(r"```[a-zA-Z]*\n(.*?)```", readme or "", re.S):
        for line in block.splitlines():
            m = INSTALL_RE.match(line)
            if m and len(line) < 200:
                cmds.append(m.group(2).strip())
    return list(dict.fromkeys(cmds))[:limit]


def detect_dependencies(src: Path) -> dict:
    deps: dict[str, list[str]] = {}

    def add(k, items):
        if items:
            deps[k] = items[:25]
    f = src / "requirements.txt"
    if f.is_file():
        add("requirements.txt", [l.strip() for l in f.read_text("utf-8", "replace").splitlines() if l.strip() and not l.startswith(("#", "-"))])
    f = src / "pyproject.toml"
    if f.is_file():
        try:
            d = tomllib.loads(f.read_text("utf-8", "replace"))
            add("pyproject.toml", list(d.get("project", {}).get("dependencies", [])) or list(d.get("tool", {}).get("poetry", {}).get("dependencies", {}).keys()))
        except Exception:
            deps["pyproject.toml"] = ["(unparseable)"]
    f = src / "package.json"
    if f.is_file():
        try:
            d = json.loads(f.read_text("utf-8", "replace"))
            add("package.json", sorted({**d.get("dependencies", {})}.keys()))
        except Exception:
            deps["package.json"] = ["(unparseable)"]
    for name in ("environment.yml", "Pipfile", "go.mod", "Cargo.toml", "DESCRIPTION", "Dockerfile", "docker-compose.yml"):
        if (src / name).is_file():
            deps.setdefault("other manifests", []).append(name)
    return deps


def detect_claude_resources(src: Path | None, meta: dict, readme: str | None) -> dict:
    found = []
    for pat, kind in [] if src is None else [("**/SKILL.md", "Claude skill"), ("CLAUDE.md", "Claude project config"), (".mcp.json", "MCP config"),
                      (".claude/agents/*.md", "Claude subagent"), ("agents/*.md", "Claude subagent (probable)"),
                      (".claude/commands/*.md", "Claude slash command"), (".claude-plugin/*", "Claude plugin manifest")]:
        for p in list(src.glob(pat))[:5]:
            found.append((kind, str(p.relative_to(src)).replace("\\", "/")))
    text = " ".join([meta.get("name") or "", meta.get("description") or "", " ".join(meta.get("topics") or [])]).lower()
    if re.search(r"\bmcp\b|model context protocol", text):
        found.append(("MCP server (from name/topics)", "-"))
    if re.search(r"claude[- ]code|claude skill", text + " " + (readme or "")[:3000].lower()):
        found.append(("Claude Code related (from description/README)", "-"))
    return {"is_claude_resource": bool(found), "evidence": found[:10]}


STAGE = {  # category -> (pipeline stage, what the capability buys an analyst, workflow template)
    "analytics": ("clean / validate / transform / report",
                  "cuts the manual effort of {caps}, and makes those steps repeatable instead of one-off spreadsheet work",
                  ["Take a recent extract ({fmts}) that normally needs hand-cleaning or hand-built reporting.",
                   "Run {tool} on a copy of that data in an isolated environment and compare its output with your current process.",
                   "Keep the checks/queries it produces under version control and schedule them for the next refresh.",
                   "Feed the cleaned, validated table into your usual analysis or dashboard."]),
    "statistics": ("statistical analysis and diagnostics",
                   "gives you tested implementations of {caps} so analyses are consistent, documented and quicker to defend",
                   ["Load the dataset for a question you must answer with evidence ({fmts}).",
                    "Use {tool} for the test/model, and record assumptions and diagnostics it reports.",
                    "Cross-check one result against a method you already trust before relying on it.",
                    "Export estimates and intervals for the write-up."]),
    "data-science": ("modelling, evaluation and monitoring",
                     "lets you build, explain or monitor models ({caps}) without rebuilding the plumbing each time",
                     ["Start from a prepared feature table ({fmts}).",
                      "Benchmark {tool} against your current baseline on a held-out set.",
                      "Use its explanations/diagnostics to justify feature and model choices.",
                      "Wire monitoring or evaluation output into the regular reporting cycle."]),
    "ai-automation": ("AI-assisted analysis and extraction",
                      "delegates repetitive analytical or extraction work ({caps}) to an agent, with you reviewing the output",
                      ["Point {tool} at a READ-ONLY copy of a database or a folder of documents ({fmts}) - never production credentials.",
                       "Ask it a question you already know the answer to and check its query/working.",
                       "Once trusted, use it to draft first-pass analyses or extractions that you then verify.",
                       "Keep its generated queries/code in your repository for review."]),
    "data-storytelling": ("insight generation and communication",
                          "turns analytical results into explanations and narratives ({caps}) for non-technical readers, saving the blank-page problem",
                          ["Take a finished results table or chart set ({fmts}).",
                           "Run {tool} to draft the narrative/summary/slides.",
                           "Verify every number and claim in the draft against the source output.",
                           "Edit tone for the audience and publish the report."]),
    "visualisation": ("charting and design",
                      "gives you reproducible, scriptable charts ({caps}) in place of hand-built ones",
                      ["Choose one recurring chart or dashboard you rebuild by hand.",
                       "Recreate it with {tool} from {fmts} data.",
                       "Apply accessibility checks (contrast, colour-blind safe palette).",
                       "Regenerate automatically whenever the data refreshes."]),
    "research": ("data acquisition and provenance",
                 "automates finding, retrieving and documenting source data ({caps}) so research is reproducible",
                 ["Identify the public dataset or documents you need ({fmts}).",
                  "Use {tool} to retrieve/extract them, recording source URL, date and licence.",
                  "Validate the retrieved data before it enters your pipeline.",
                  "Store retrieval code alongside the analysis for reproducibility."]),
    "productivity": ("project environment and workflow",
                     "improves the analyst's working environment ({caps}): consistent structure, notebooks, orchestration or documentation",
                     ["Pick a new or existing analysis project as the pilot.",
                      "Add {tool} in a branch/copy, not your live project.",
                      "Measure whether it removes friction (setup time, rerun time, documentation gaps).",
                      "Adopt it in the project template if it does."]),
}
FORMAT_WORDS = ["csv", "excel", "parquet", "json", "sql", "postgres", "mysql", "sqlite", "bigquery", "snowflake", "duckdb", "pdf", "spreadsheet", "notebook"]


def readme_features(readme: str | None, limit: int = 6) -> list[str]:
    if not readme:
        return []
    lines = readme.splitlines()
    out, in_feat = [], False
    for ln in lines:
        if re.match(r"^#{1,4}\s", ln):
            in_feat = bool(re.search(r"feature|what it|capabilit|highlight|why|overview|key", ln, re.I))
            continue
        m = re.match(r"^\s*[-*]\s+(.{12,160})$", ln)
        if m and in_feat:
            out.append(re.sub(r"[*`]+|\[([^\]]+)\]\([^)]*\)", lambda x: x.group(1) or "", m.group(1)).strip())
    return out[:limit]


def _formats(readme: str | None, meta: dict) -> list[str]:
    t = ((readme or "")[:8000] + " " + (meta.get("description") or "")).lower()
    return [f for f in FORMAT_WORDS if re.search(r"(?<![a-z])" + f + r"(?![a-z])", t)][:5]


def practical_value(meta: dict, ev, readme: str | None) -> dict:
    rel = ev.relevance
    cat = ev.category
    stage, benefit, steps = STAGE[cat]
    caps = ", ".join((rel["id_strong"] + rel["id_weak"] + rel["body_strong"])[:4]) or "the capabilities it documents"
    fmts = _formats(readme, meta)
    fm = "/".join(fmts) if fmts else "your usual data files"
    tool = meta["name"]
    return {"stage": stage, "benefit": benefit.format(caps=caps), "formats": fmts,
            "workflow": [s.format(tool=tool, fmts=fm) for s in steps]}


def make_summary(meta: dict, ev, readme: str | None, release: str | None, cats: dict) -> dict:
    """Compact per-repo record stored in the DB and used by reports."""
    cat, rel = ev.category, ev.relevance
    pv = practical_value(meta, ev, readme)
    para = first_paragraph(readme)
    desc = meta.get("description") or ""
    caps = (rel["id_strong"] + rel["id_weak"])[:5]
    top = sorted(((k, v) for k, v in ev.breakdown.items() if k != "relevance"), key=lambda kv: -kv[1]["points"] / kv[1]["max"])[:3]
    return {
        "full_name": meta["full_name"], "url": meta["html_url"], "category": cat, "category_title": cats[cat]["title"],
        "score": ev.total, "classification": ev.classification, "flags": ev.flags, "gates": ev.gates,
        "relevance_level": rel["level"], "kind": rel["kind"], "capabilities": caps, "relevance_reasons": rel["reasons"],
        "licence": (meta.get("license") or {}).get("spdx_id") or "None detected", "licence_clear": ev.licence_clear,
        "license": (meta.get("license") or {}).get("spdx_id") or "None detected",
        "language": meta.get("language"), "stars": meta.get("stargazers_count"),
        "created_at": meta.get("created_at"), "pushed_at": meta.get("pushed_at"), "release": release,
        "what_it_does": para or desc or "(no description available)", "description": desc,
        "problem": ("Targets " + ", ".join(caps) + ". ") if caps else "",
        "why_useful": f"{pv['benefit'][0].upper() + pv['benefit'][1:]}. Strongest scored areas: " + ", ".join(f"{k.replace('_', ' ')} ({v['points']}/{v['max']})" for k, v in top) + ".",
        "practical_application": pv["workflow"][1] if len(pv["workflow"]) > 1 else "",
        "stage": pv["stage"], "functionality": ev.breakdown["functionality"]["points"],
        "confidence": ev.confidence, "confidence_reasons": ev.confidence_reasons, "usefulness_pct": ev.usefulness_pct, "maturity_pct": ev.maturity_pct,
        "project_type": (rel.get("repo_evidence") or {}).get("project_type_label"), "formats": pv["formats"],
        "automation": sum(int(m.group(1)) for e in ev.breakdown["functionality"]["evidence"] for m in [re.search(r"\+(\d+)$", e)] if m),
        "install": readme_install_commands(readme) or ["(no install commands found in README - read the README before installing)"],
        "topics": meta.get("topics") or [], "security_risk": None, "evidence_notes": [],
    }


def claude_section(cl: dict, deps: dict, scan: dict) -> str:
    if not cl["is_claude_resource"]:
        return "Not detected as a Claude Code resource (no SKILL.md, agent, command, plugin or MCP configuration files found).\n"
    cfg_findings = [f for f in scan["findings"] if f["check"] in ("claude-config", "prompt-injection-pattern")]
    lines = ["Detected: " + "; ".join(f"{k} (`{p}`)" if p != "-" else k for k, p in cl["evidence"]), "",
             "1. **Capability added** [Heuristic]: reusable instructions or tooling an agent can load for the task described above.",
             "2. **Problem solved** [README]: see 'What it actually does'.",
             "3. **Integrable into an existing Claude Code project?** [Heuristic]: usually yes by *copying* the skill/agent folder into a throwaway test project under a new name. Do NOT overwrite existing skills or settings; diff first.",
             f"4. **Extra dependencies** [Verified from manifests]: {', '.join(deps) if deps else 'none detected'}.",
             "5. **Configuration**: read the README. MCP servers are registered with `claude mcp add` or `.mcp.json` - review the exact command and arguments first.",
             f"6. **Safe to use?** [NOT established]: static scan raised {len(cfg_findings)} Claude-configuration finding(s)" + (": " + "; ".join(f['detail'][:90] for f in cfg_findings[:3]) if cfg_findings else "") + ". Skills and MCP servers run with your permissions - review every file before enabling and grant no credentials."]
    return "\n".join(lines) + "\n"


def _sec_section(scan: dict) -> list[str]:
    out = ["### Static checks completed", ""] + [f"- {c}" for c in scan["checks_completed"]]
    out += ["", f"Files seen: {scan['files_seen']}; text files scanned: {scan['text_files_scanned']}" + (" (scan truncated at the file limit)" if scan["truncated"] else ""), "",
            "### Security concerns identified", ""]
    if scan["findings"]:
        for f in scan["findings"]:
            loc = f"`{f['file']}`" + (f":{f['line']}" if f["line"] else "")
            out.append(f"- **{f['severity'].upper()}** [{f['check']}] {loc} - {f['detail']}")
        extra = {k: v for k, v in scan["finding_counts"].items() if v > sum(1 for f in scan["findings"] if f["check"] == k)}
        if extra:
            out.append(f"- (more matches not listed: {extra})")
    else:
        out.append("- None detected by the checks above. This does NOT mean the repository is safe.")
    if scan["outbound_hosts_referenced"]:
        out.append("- Hosts referenced in code (review that each is expected): " + ", ".join(scan["outbound_hosts_referenced"]))
    out += ["", "### Checks NOT performed", ""] + [f"- {c}" for c in scan["checks_not_performed"]]
    out += ["", "### Manual review required", ""] + [f"- {c}" for c in scan["manual_review_required"]]
    out += ["", f"_{scan['disclaimer']}_", ""]
    return out


def write_dossier(repo_dir: Path, meta: dict, ev, summary: dict, readme: str | None, extract_stats: dict, cats: dict,
                  discovered_on: str, scan: dict, evidence: dict, deps: dict | None = None, cl: dict | None = None) -> dict:
    src = repo_dir / "source"
    deps = deps if deps is not None else detect_dependencies(src)
    cl = cl or detect_claude_resources(src, meta, readme)
    rel = ev.relevance
    pv = practical_value(meta, ev, readme)
    feats = readme_features(readme)
    since = days_since(meta.get("pushed_at"))
    lic = summary["licence"]
    spdx = lic.lower()
    top = sorted(((k, v) for k, v in ev.breakdown.items() if k != "relevance"), key=lambda kv: -kv[1]["points"] / kv[1]["max"])[:3]
    qa = {"Genuine capability for data professionals?": "Yes - classified DIRECT" if rel["level"] == "direct" else rel["level"],
          "Specific problem it addresses": ", ".join((rel["id_strong"] + rel["id_weak"] + rel["body_strong"])[:6]) or "not identified",
          "Actual tool / library / skill / agent / workflow?": f"{rel['kind']} (artifact: {rel['artifact']})",
          "Can it improve an existing data workflow?": f"Pipeline stage: {pv['stage']} [Heuristic]",
          "Supported by evidence inside the repository?": ("Yes: " + "; ".join(evidence['notes'][:3])) if evidence["confirmed"] else "NO: " + evidence["notes"][0]}
    o = [f"# {meta['full_name']}", "",
         "> **Untrusted download.** Nothing here has been executed or installed. Evidence labels: **[Verified]** GitHub metadata or files on disk; **[README]** the project's own claim, untested; **[Heuristic]** this agent's inference.", "",
         "## 1-3. Identity", "",
         f"- **Repository / URL** [Verified]: [{meta['full_name']}]({meta['html_url']})",
         f"- **Category**: {summary['category_title']}",
         f"- **Overall score**: {ev.total}/100 ({ev.classification}); discovered {discovered_on}",
         f"- **Confidence**: **{ev.confidence}** - " + "; ".join(ev.confidence_reasons),
         f"- **Practical usefulness**: {ev.usefulness_pct}%  |  **Maturity and trust**: {ev.maturity_pct}%  (kept separate on purpose: a new repo can be very useful yet unproven)",
         f"- **Project type(s) detected on disk** [Verified]: {', '.join(evidence.get('type_notes', [])) or 'none'}", "",
         "## 4. Direct relevance assessment", ""]
    o += [f"- **{k}** {v}" for k, v in qa.items()]
    o += ["", "Why this classification:"] + [f"- {r}" for r in rel["reasons"]]
    o += ["", "## 5. What it actually does", "", "[README] " + summary["what_it_does"], ""]
    if feats:
        o += ["Features the README lists:"] + [f"- {f}" for f in feats] + [""]
    o += [f"Detected type [Heuristic]: **{rel['kind']}**. Repository evidence [Verified]: " + "; ".join(evidence["notes"]), "",
          "## 6. The problem it solves", "",
          (summary["problem"] or "") + "[Heuristic, derived from the capability terms in the repository's name/description/topics and README. Confirm in the README.]", "",
          "## 7. How I could use it in a real data project [Heuristic]", "",
          f"It sits at the **{pv['stage']}** stage. " + pv["benefit"][0].upper() + pv["benefit"][1:] + ".", "",
          "## 8. Example workflow [Heuristic - not tested]", ""]
    o += [f"{i}. {s}" for i, s in enumerate(pv["workflow"], 1)]
    o += ["", "## 9. Installation and integration requirements", "",
          "Commands quoted from the README - **never executed by the agent**. Review first; use a virtual environment or container with no credentials:", "",
          "```", *summary["install"], "```", "",
          "Integration note: copy or install into a throwaway project first. Do not overwrite existing configuration or skills.", "",
          "## 10. Dependencies [Verified from manifests]", ""]
    o += [f"- `{k}`: {', '.join(v)}" for k, v in deps.items()] or ["- No standard dependency manifest found."]
    o += ["", "Dependency vulnerabilities (OSV/CVE) were NOT checked.", "",
          f"## 11. Licence [Verified]", "", f"- **{summary['license']}** - " + ("recognised open-source licence." if summary["licence_clear"] else "NOT a recognised standard licence: confirm terms before any use.")
          + (" Copyleft: check obligations before reuse." if spdx.startswith(("gpl", "agpl", "lgpl")) else ""), "",
          "## 12. Security findings", ""]
    o += _sec_section(scan)
    o += ["### Claude Code integration", "", claude_section(cl, deps, scan), "",
          "## 13. Last meaningful update", "",
          f"- Last push [Verified]: {meta.get('pushed_at')}" + (f" ({since:.0f} days before this run)" if since is not None else ""),
          f"- Latest release [Verified]: {summary['release'] or 'none found / not checked'}",
          "- A push is not necessarily a meaningful change; commit history was not reviewed.", "",
          "## 14. Reasons for recommending it", ""]
    o += [f"- Passes the mandatory relevance gate as DIRECT ({rel['kind']}, {summary['category_title']})."]
    o += [f"- Strong in: " + ", ".join(f"{k.replace('_', ' ')} ({v['points']}/{v['max']})" for k, v in top) + "."]
    o += [f"- Licence clear ({summary['license']}); static scan risk level: **{scan['risk']}**."]
    o += ["- Caveats: heuristic score; no code was run; manual review required before use.", "",
          "## Practical Value to a Data Analyst", "",
          f"**Benefit [Heuristic]:** {pv['benefit'][0].upper() + pv['benefit'][1:]}.",
          f"**Where it fits:** {pv['stage']}." + (f" It mentions working with {', '.join(pv['formats'])}." if pv['formats'] else ""),
          f"**First experiment:** {pv['workflow'][1]}",
          f"**What to verify before relying on it:** that its output matches your existing method on a known dataset, and the security items above.", "",
          "## Score breakdown", ""]
    for k, v in ev.breakdown.items():
        o.append(f"- **{k.replace('_', ' ')}** {v['points']}/{v['max']}: " + "; ".join(v["evidence"]))
    (repo_dir / "_discovery").mkdir(exist_ok=True)
    (repo_dir / "_discovery" / "DISCOVERY.md").write_text("\n".join(o) + "\n", encoding="utf-8")
    (repo_dir / "_discovery" / "metadata.json").write_text(json.dumps(
        {"summary": summary, "evaluation": ev.to_dict(), "dependencies": deps, "claude": cl, "security": scan, "repo_evidence": evidence,
         "extract": {k: v for k, v in extract_stats.items() if k != "skipped"}}, indent=2, default=str), encoding="utf-8")
    return {"deps": deps, "claude": cl}
