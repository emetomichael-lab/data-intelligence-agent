"""Workflow-based recommendations: combine discovered tools into complete analytical workflows.

Honesty rules:
  * only repositories supplied by the caller are ever named (no invented tools);
  * a stage with no matching repository is reported as a GAP, never filled with a guess;
  * hand-offs are *inferred* from detected data formats and are explicitly NOT verified;
  * limitations are computed from the chosen repositories (languages, licences, confidence, security level)."""
from __future__ import annotations

from . import relevance as R

DATAPREP = ["data cleaning", "data wrangling", "data transformation", "pandas", "polars", "dataframe", "etl"]
WORKFLOWS = [
    {"id": "research", "name": "A. Automated research workflow",
     "goal": "Dataset discovery -> API extraction -> validation -> cleaning -> analysis -> report generation",
     "stages": [
         ("Dataset discovery", ["open data", "dataset search", "dataset discovery", "data portal", "government data", "public data", "ckan", "socrata", "sdmx", "data discovery"], ["research"], []),
         ("API / document extraction", ["web scraping", "web scraper", "structured extraction", "document extraction", "data extraction", "table extraction", "pdf table", "scraper"], ["research"], []),
         ("Validation", ["data validation", "data quality", "data observability", "data contract", "pandera", "great expectations", "data reconciliation"], ["analytics"], []),
         ("Cleaning", DATAPREP, ["analytics"], []),
         ("Analysis", ["statistical analysis", "data analysis", "exploratory data analysis", "regression", "hypothesis testing", "statistics"], ["statistics", "analytics"], []),
         ("Report generation", ["report generation", "automated report", "automated reporting", "executive summary", "quarto", "data storytelling"], ["data-storytelling"], []),
     ]},
    {"id": "statistics", "name": "B. Statistical analysis workflow",
     "goal": "Data preparation -> exploratory analysis -> hypothesis testing -> regression -> interpretation -> publication-ready results",
     "stages": [
         ("Data preparation", DATAPREP, ["analytics"], []),
         ("Exploratory analysis", ["exploratory data analysis", "data profiling", "eda"], ["analytics", "statistics"], []),
         ("Hypothesis testing", ["hypothesis testing", "hypothesis test", "statistical tests", "confidence interval", "a/b test", "effect size", "p value"], ["statistics"], []),
         ("Regression / modelling", ["regression", "statsmodels", "bayesian", "causal inference", "time series", "econometrics", "forecasting"], ["statistics"], []),
         ("Interpretation", ["explain statistical", "model explainability", "interpretability", "natural language generation", "narrative generation", "explainable ai"], ["data-storytelling", "data-science"], []),
         ("Publication-ready output", ["publication quality", "statistical graphics", "quarto", "report generation", "statistical report"], ["visualisation", "data-storytelling"], []),
     ]},
    {"id": "storytelling", "name": "C. Data storytelling workflow",
     "goal": "Raw dataset -> insight discovery -> chart selection -> narrative generation -> executive summary -> presentation",
     "stages": [
         ("Insight discovery", ["insight generation", "automated insights", "automated insight", "anomaly detection", "data analysis"], ["data-storytelling", "analytics"], []),
         ("Chart selection", ["chart recommendation", "visualization recommendation", "visualisation recommendation", "data visualization", "dataviz"], ["visualisation"], []),
         ("Narrative generation", ["narrative generation", "data narrative", "data storytelling", "natural language generation", "nlg"], ["data-storytelling"], []),
         ("Executive summary", ["executive summary", "summarization", "report generation"], ["data-storytelling"], []),
         ("Presentation", ["presentation generation", "slide generation", "presentation", "slides"], ["data-storytelling"], []),
     ]},
    {"id": "powerbi", "name": "D. Power BI workflow",
     "goal": "Data extraction -> SQL transformation -> Python preprocessing -> Power BI modelling -> DAX -> automated reporting",
     "stages": [
         ("Data extraction", ["etl", "data extraction", "data pipeline", "database"], ["analytics", "research"], []),
         ("SQL transformation", ["sql", "dbt", "sql query", "data warehouse", "data transformation"], ["analytics"], []),
         ("Python preprocessing", ["pandas", "polars", "data cleaning", "dataframe"], ["analytics"], []),
         ("Power BI modelling", ["power bi", "powerbi", "semantic model", "tabular model", "business intelligence", "tableau"], ["analytics"], []),
         ("DAX measures", ["dax", "tmdl"], ["analytics"], []),
         ("Automated reporting", ["automated reporting", "report generation", "scheduled refresh", "automated report"], ["data-storytelling", "analytics"], []),
     ]},
    {"id": "ai-analytics", "name": "E. AI analytics workflow",
     "goal": "Claude Code agent -> MCP data connection -> analytical Python tools -> automated validation -> insight explanation",
     "stages": [
         ("Claude Code agent / skill", ["claude code", "skill", "subagent", "data analyst agent", "data agent"], ["ai-automation"], ["Claude Code skill/agent", "AI agent"]),
         ("MCP data connection", ["database mcp", "postgres mcp", "sqlite mcp", "duckdb mcp", "bigquery mcp", "excel mcp", "mcp server", "text to sql"], ["ai-automation"], ["MCP server"]),
         ("Analytical Python tools", ["pandas", "statistical analysis", "data analysis", "polars", "duckdb"], ["analytics", "statistics"], []),
         ("Automated validation", ["data validation", "data quality", "pandera", "data observability"], ["analytics"], []),
         ("Insight explanation", ["insight generation", "automated insights", "narrative generation", "executive summary", "explain"], ["data-storytelling"], []),
     ]},
]


def _text(it: dict) -> str:
    return R.norm(" ".join([it["full_name"].split("/")[-1], it.get("description") or "", " ".join(it.get("capabilities") or []), " ".join(it.get("topics") or [])]))


def _match(it: dict, terms, cats, kinds) -> tuple[int, list[str]]:
    hits = R.find_terms(_text(it), terms)
    sc = 3 * len(hits) + (2 if it.get("category") in cats and hits else 0) + (3 if it.get("kind") in kinds else 0)
    if not hits and not (kinds and it.get("kind") in kinds):
        return 0, []
    return sc, hits


def recommend(pool: list[dict]) -> list[dict]:
    out = []
    for w in WORKFLOWS:
        stages = []
        for label, terms, cats, kinds in w["stages"]:
            best = None
            for it in pool:
                sc, hits = _match(it, terms, cats, kinds)
                if sc and (best is None or (sc, it.get("score", 0)) > (best[0], best[1].get("score", 0))):
                    best = (sc, it, hits)
            stages.append({"label": label, "repo": best[1] if best else None, "matched": best[2] if best else []})
        chosen = [s for s in stages if s["repo"]]
        links = []
        for a, b in zip(chosen, chosen[1:]):
            fa, fb = set(a["repo"].get("formats") or []), set(b["repo"].get("formats") or [])
            shared = sorted(fa & fb)
            req = []
            for s in (a, b):
                k = s["repo"].get("kind", "")
                if k == "MCP server":
                    req.append(f"{s['repo']['full_name'].split('/')[1]}: MCP client configuration plus READ-ONLY database credentials")
                elif k == "Claude Code skill/agent":
                    req.append(f"{s['repo']['full_name'].split('/')[1]}: a Claude Code project where the skill is installed (copied under a new name)")
            if (a["repo"].get("language") or "") != (b["repo"].get("language") or "") and a["repo"].get("language") and b["repo"].get("language"):
                req.append(f"bridge {a['repo']['language']} -> {b['repo']['language']} (exchange files on disk or call one from the other)")
            links.append({"from": a["label"], "to": b["label"], "from_repo": a["repo"]["full_name"], "to_repo": b["repo"]["full_name"],
                          "handoff": (f"likely via {', '.join(shared)} (inferred, unverified)" if shared else "no shared data format detected - an adapter/conversion step is needed"),
                          "requires": req})
        repos = {s["repo"]["full_name"]: s["repo"] for s in chosen}
        lim = ["Integration between these tools is NOT verified: none of them was run together by this agent."]
        langs = sorted({r.get("language") for r in repos.values() if r.get("language")})
        if len(langs) > 1:
            lim.append("Mixed languages/runtimes: " + ", ".join(langs) + " - expect glue code.")
        for r in repos.values():
            if str(r.get("license", "")).lower().startswith(("gpl", "agpl", "lgpl")):
                lim.append(f"{r['full_name']} is copyleft ({r['license']}): check obligations before combining or distributing.")
            if r.get("confidence") == "Low":
                lim.append(f"{r['full_name']} has LOW confidence (little verified or too new): treat as an experiment.")
            if r.get("security_risk") in ("medium", "high"):
                lim.append(f"{r['full_name']} static scan risk level is {r['security_risk']}: review the findings in its dossier first.")
            if r.get("decision") not in (None, "downloaded", "would_download", "updated_already_downloaded"):
                lim.append(f"{r['full_name']} is only on the manual-review watchlist (not vetted).")
        gaps = [s["label"] for s in stages if not s["repo"]]
        if gaps:
            lim.append("No suitable repository found yet for: " + ", ".join(gaps) + ".")
        out.append({"id": w["id"], "name": w["name"], "goal": w["goal"], "stages": stages, "links": links, "gaps": gaps,
                    "limitations": lim, "viable": len(chosen) >= 3, "integration_verified": False})
    return out


def render(recs: list[dict], only_viable: bool = False) -> str:
    L = []
    for w in recs:
        if only_viable and not w["viable"]:
            continue
        done = sum(1 for s in w["stages"] if s["repo"])
        L += [f"### {w['name']}  ({done}/{len(w['stages'])} stages covered)", "", f"_{w['goal']}_", ""]
        if not w["viable"]:
            L += ["Not enough suitable discoveries yet to propose this workflow.", ""]
            if w["gaps"]:
                L += ["Gaps: " + ", ".join(w["gaps"]), ""]
            continue
        L += ["| Stage | Repository | Why it matches | Confidence | Security scan |", "|---|---|---|---|---|"]
        for s in w["stages"]:
            r = s["repo"]
            L.append(f"| {s['label']} | " + (f"[{r['full_name']}]({r['url']}) ({r.get('score', '?')}/100)" if r else "**gap - no suitable repository**")
                     + f" | {', '.join(s['matched'][:3]) if r else '-'} | {r.get('confidence', '?') if r else '-'} | {r.get('security_risk') or 'not scanned' if r else '-'} |")
        L.append("")
        if w["links"]:
            L += ["**Hand-offs and integration requirements** (inferred; NOT verified):", ""]
            for l in w["links"]:
                L.append(f"- {l['from']} -> {l['to']}: {l['handoff']}." + ("  Requires: " + "; ".join(l["requires"]) + "." if l["requires"] else ""))
            L.append("")
        L += ["**Limitations:**", ""] + [f"- {x}" for x in w["limitations"]] + [""]
    return "\n".join(L) if L else "No workflow could be assembled from the current discoveries.\n"
