"""Markdown reports: daily (decision-oriented), weekly, monthly."""
from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta, timezone

from . import workflows
from .util import iso, safe_text

QUALIFYING = ("downloaded", "would_download", "updated_already_downloaded", "awaiting_approval")
AGENT_KINDS = {"MCP server", "Claude Code skill/agent", "AI agent"}
STAGES = [  # typical analytical pipeline order
    ("research", "Acquire data (open data, scraping, document extraction)"),
    ("analytics", "Clean, validate and transform"),
    ("statistics", "Statistical analysis"),
    ("data-science", "Modelling / prediction / explanation"),
    ("visualisation", "Visualisation"),
    ("data-storytelling", "Insight generation, narrative and executive summary"),
    ("ai-automation", "Agent-assisted analysis and orchestration"),
    ("productivity", "Reproducible environment and documentation"),
]
COMBOS = [  # (stage A, stage B, what the combination gives you, first prototype step)
    ("research", "analytics", "Automated acquisition into validated data", "Fetch one public series, run the validation/cleaning tool on it, and fail the pipeline if checks do not pass."),
    ("analytics", "statistics", "Clean data straight into repeatable statistical analysis", "Pipe the cleaned table into the statistical tool and store its diagnostics next to the data."),
    ("statistics", "data-storytelling", "Statistical results explained in plain English", "Feed the statistical output to the narrative tool and check every number in the draft against the source."),
    ("analytics", "visualisation", "Validated data into reproducible charts", "Regenerate one recurring chart from the validated table on every refresh."),
    ("visualisation", "data-storytelling", "Charts with automatically drafted commentary", "Generate the chart set, then draft captions/summary and fact-check them."),
    ("ai-automation", "analytics", "An agent that can query and check your data", "Connect the agent to a READ-ONLY copy of one database and ask questions with known answers."),
    ("data-science", "data-storytelling", "Model explanations turned into stakeholder language", "Produce feature-importance output and draft a one-page explanation for a non-technical reader."),
]


def _link(it: dict) -> str:
    return f"[{it['full_name']}]({it['url']})"


def _status(it: dict, threshold: int) -> str:
    d = it["decision"]
    return {"downloaded": "Downloaded", "would_download": "Qualifies (dry run - not downloaded)",
            "awaiting_approval": "Awaiting your approval (not downloaded)", "rejected_by_user": "Rejected by you",
            "updated_already_downloaded": "Updated (existing copy kept)", "below_threshold": f"Direct but below {threshold}",
            "watchlist_indirect": "Manual-review watchlist (indirect)", "manual_review_licence": "Manual review (licence unclear)",
            "quarantined_security": "Quarantined (security)", "rejected_irrelevant": "Rejected (not relevant)",
            "rejected": "Rejected (policy gate)"}.get(d, d)


def _item_lines(i: int, it: dict, threshold: int) -> list[str]:
    L = [f"### {i}. {_link(it)}", "",
         f"- **Category**: {it['category_title']}  |  **Score**: {it['score']}/100 ({it['classification']})  |  **Confidence**: {it.get('confidence', '?')}  |  **Usefulness {it.get('usefulness_pct', '?')}% / Maturity {it.get('maturity_pct', '?')}%**  |  **Status**: {_status(it, threshold)}"
         + ("  |  **Meaningful update**" if it.get("action") == "updated" else ""),
         f"- **Type**: {it.get('project_type') or it.get('kind', '?')}" + (f"  |  **Capabilities detected**: {', '.join(it['capabilities'])}" if it.get("capabilities") else ""),
         f"- **What it does** [README]: {it['what_it_does']}",
         f"- **Why it is useful** [Heuristic]: {it['why_useful']}",
         f"- **Practical application** [Heuristic]: {it['practical_application']}",
         f"- **Licence**: {it['license']}  |  **Last push**: {it.get('pushed_at')}  |  **Stars**: {it.get('stars')} (informational only)"]
    if it.get("security_risk"):
        L.append(f"- **Static security scan**: risk level **{it['security_risk']}** (static checks only - not a safety guarantee)")
    if it.get("evidence_notes"):
        L.append("- **Repository evidence** [Verified]: " + "; ".join(it["evidence_notes"][:2]))
    L += ["- **Install** (quoted from README, never executed):", ""] + [f"    {c}" for c in (it.get("install") or [])[:3]] + [""]
    if it.get("is_claude_resource"):
        L += ["- **Claude Code resource**: see the 6-point assessment in its `DISCOVERY.md`. Never overwrite existing skills/config.", ""]
    if it.get("download_path"):
        L += [f"- **Local copy**: `{it['download_path']}`", ""]
    return L


def shortlist_md(rows: list[dict], date_str: str) -> str:
    """Review shortlist: one card per repository waiting for approval. `rows` come from Store.awaiting_approval()."""
    L = [f"# Review shortlist - {date_str}", "",
         f"{len(rows)} repositor{'y' if len(rows) == 1 else 'ies'} qualified, were statically scanned and then discarded. **Nothing has been downloaded.**", "",
         "Approve what you want to keep: `python run_agent.py approve owner/name [owner/name ...]`, reject the rest: `python run_agent.py reject owner/name`, "
         "or go through them one by one: `python run_agent.py review`. Static checks are not a safety guarantee - read the code before using anything.", ""]
    if not rows:
        return "\n".join(L + ["_Nothing is waiting for approval._", ""])
    t_ = safe_text   # GitHub-supplied text is untrusted: strip terminal control characters and bidi overrides
    for i, r in enumerate(rows, 1):
        s = r["summary"]
        L += [f"## {i}. [{r['full_name']}]({r['url']})", "",
              f"- **Score**: {r['score']}/100 ({r['classification']})  |  **Confidence**: {s.get('confidence', '?')}  |  **Category**: {t_(s.get('category_title', r['category']))}  |  **Type**: {t_(s.get('project_type') or s.get('kind', '?'))}",
              f"- **Description**: {t_(r.get('description') or s.get('description') or '(none)')}",
              f"- **What it does** [README]: {t_(s.get('what_it_does', ''))}",
              f"- **Practical value** [Heuristic]: {t_(s.get('why_useful', ''))} {t_(s.get('practical_application', ''))}".rstrip(),
              f"- **Licence**: {t_(s.get('license', r.get('license')))}  |  **Last push**: {t_(r.get('pushed_at'))}"]
        counts = s.get("security_counts") or {}
        sec = f"risk level **{t_(s.get('security_risk', '?'))}**"
        if counts:
            sec += " - " + ", ".join(f"{t_(k)}: {t_(v)}" for k, v in counts.items() if v)
        L.append(f"- **Static security findings**: {sec} (static checks only)")
        for t in (s.get("security_top") or [])[:5]:
            L.append(f"    - {t_(t)}")
        L += [f"- **Decide**: `python run_agent.py approve {r['full_name']}`  |  `python run_agent.py reject {r['full_name']}`", ""]
    return "\n".join(L)


def _best(items, pred, key=lambda i: i["score"]):
    pool = [i for i in items if pred(i)]
    return max(pool, key=key) if pool else None


def winners(q: list[dict]) -> list[tuple[str, dict | None]]:
    is_agent = lambda i: i.get("kind") in AGENT_KINDS or (i.get("is_claude_resource") and i["category"] == "ai-automation")
    is_auto = lambda i: i.get("kind") in AGENT_KINDS | {"Command-line tool"} or i["category"] == "ai-automation" or i.get("automation", 0) >= 5
    return [
        ("Best overall discovery", _best(q, lambda i: True)),
        ("Best automation tool", _best(q, is_auto, key=lambda i: (i.get("automation", 0), i["score"]))),
        ("Best statistical tool", _best(q, lambda i: i["category"] == "statistics")),
        ("Best data storytelling tool", _best(q, lambda i: i["category"] == "data-storytelling")),
        ("Best AI agent or Claude Code skill", _best(q, is_agent)),
        ("Best visualisation tool", _best(q, lambda i: i["category"] == "visualisation")),
        ("Best research / data acquisition tool", _best(q, lambda i: i["category"] == "research")),
    ]


def build_section(q: list[dict], best_prior: dict) -> list[str]:
    by_cat = {}
    for it in sorted(q, key=lambda i: -i["score"]):
        by_cat.setdefault(it["category"], it)
    held = {c: {"full_name": b["full_name"], "url": b["url"], "score": b["score"], "earlier": True} for c, b in best_prior.items()}
    pool = {**held, **by_cat}  # today's discoveries take precedence over earlier ones
    L = ["Combinations are suggested only from tools that qualified (direct relevance, clear licence, static scan passed). "
         "Nothing below has been run together - treat each as a prototype to test in a sandbox.", ""]
    chain, gaps = [], []
    for cid, label in STAGES[:6]:
        if cid in pool:
            p = pool[cid]
            chain.append(f"**{label}** - [{p['full_name']}]({p['url']}) ({p['score']}/100{', earlier discovery' if p.get('earlier') else ''})")
        else:
            gaps.append(label)
    if len(chain) >= 2:
        L += ["**End-to-end evidence pipeline** (government dataset -> cleaning -> statistics -> visualisation -> automated insight -> executive report):", ""]
        L += [f"{n}. {c}" for n, c in enumerate(chain, 1)]
        if gaps:
            L += ["", "No qualifying tool yet for: " + "; ".join(gaps) + "."]
        L.append("")
    shown = 0
    for a, b, gain, step in COMBOS:
        if a in pool and b in pool and a != b:
            pa, pb = pool[a], pool[b]
            L += [f"- **{gain}**: [{pa['full_name']}]({pa['url']}) + [{pb['full_name']}]({pb['url']}). First prototype: {step}"]
            shown += 1
    if not shown and len(chain) < 2:
        L += ["Not enough qualifying discoveries across different stages yet to suggest a combination."]
    return L + [""]


def daily_report(date_str: str, stats: dict, items: list[dict], best_prior: dict, top_n: int, threshold: int, stored_watchlist: list | None = None, pool: list | None = None) -> str:
    ranked = sorted(items, key=lambda x: -x["score"])
    q = [i for i in ranked if i["decision"] in QUALIFYING]
    direct = [i for i in ranked if i.get("relevance_level") == "direct" and i["decision"] not in ("rejected",)]
    watch = [i for i in ranked if i["decision"] in ("watchlist_indirect", "manual_review_licence")]
    quar = [i for i in ranked if i["decision"] == "quarantined_security"]
    rej = [i for i in ranked if i["decision"] in ("rejected_irrelevant", "rejected")]
    L = [f"# Daily Intelligence Report - {date_str}", "", "## Daily Discovery Summary", "",
         "| Metric | Count |", "|---|---|",
         f"| Repositories discovered (unique search/trending hits) | {stats['discovered']} |",
         f"| Evaluated (new, updated or re-scored) | {stats['evaluated']} |",
         f"| **Downloaded** (direct relevance + clear licence + no serious finding + score >= {threshold}) | {stats['downloaded']} |",
         *([f"| **Awaiting your approval** (qualify and were scanned; nothing downloaded until you approve: `python run_agent.py shortlist`) | {stats['awaiting_approval']} |"]
           if stats.get("awaiting_approval") else []),
         f"| Manual-review watchlist (indirect relevance / unclear licence) | {stats.get('watchlist', 0)} |",
         f"| Quarantined for security findings (not kept) | {stats.get('quarantined', 0)} |",
         f"| Rejected (irrelevant, general developer tool, policy gate, or direct but below {threshold}) | {stats['rejected']} |",
         f"| Skipped as duplicates / unchanged | {stats['duplicates']} |",
         f"| Search queries run / failed | {stats['queries_run']} / {stats['queries_failed']} |", ""]
    if stats.get("notes"):
        L += ["**Run notes:** " + "; ".join(stats["notes"]), ""]
    L += ["## Best of the day", ""]
    if not q:
        L += ["_No discovery fully qualified today, so no winners are named._", ""]
    else:
        L += ["| Category | Winner | Score | Type |", "|---|---|---|---|"]
        for label, it in winners(q):
            L.append(f"| {label} | {_link(it) if it else '_none qualified_'} | {it['score'] if it else '-'} | {it.get('kind', '') if it else ''} |")
        L.append("")
        b = q[0]
        L += ["## Best Opportunity of the Day", "", f"**{_link(b)}** - {b['score']}/100 ({b['classification']}), {b['category_title']}, {b.get('kind', '')}.", "",
              f"{b['what_it_does']}", "", f"Why it deserves attention: {b['why_useful']}", "",
              f"A first experiment: {b['practical_application']}", ""]
    L += [f"## Top {top_n} Discoveries (direct relevance only)", ""]
    if not direct:
        L += ["_No directly relevant repositories were evaluated in this run._", ""]
    for n, it in enumerate(direct[:top_n], 1):
        L += _item_lines(n, it, threshold)
    recs = workflows.recommend(pool if pool is not None else q)
    viable = [w for w in recs if w["viable"]]
    L += ["## What You Can Build With These Discoveries", "",
          "Workflows assembled from today's qualifying discoveries plus tools already held in `discoveries/`. A stage with no suitable tool is shown as a gap, "
          "never filled with a guess, and **no integration is claimed as verified**.", ""]
    L += (workflows.render(recs, only_viable=True).splitlines() if viable else ["No complete workflow can be proposed yet."])
    L += ["", "Not yet viable (fewer than 3 stages covered): " + (", ".join(f"{w['name']} (gaps: {len(w['gaps'])})" for w in recs if not w["viable"]) or "none"), ""]
    L += ["## Integration Recommendations", ""]
    if not q:
        L += ["No integration candidates today."]
    else:
        L += ["| Repository | Effort | How to start | Expected benefit |", "|---|---|---|---|"]
        for it in q[:5]:
            eff, how = _effort(it)
            L.append(f"| {_link(it)} | {eff} | {how} | {it['score']}/100 - {it['stage']} |")
    L += ["", "## Manual Review Watchlist (not downloaded)", "",
          "Indirectly useful or unproven tools. They never download automatically; open the link if the description matches a need.", ""]
    if watch:
        for it in watch[:12]:
            L.append(f"- {_link(it)} - {it['score']} - {it['kind']} - {it['reason'][:170]}")
    else:
        L.append("- none new today")
    stored = [w for w in (stored_watchlist or []) if w["full_name"] not in {i['full_name'].lower() for i in watch}]
    if stored:
        L += ["", "Earlier watchlist entries (top by score): " + ", ".join(f"[{w['full_name']}]({w['url']}) ({w['score']})" for w in stored[:8])]
    if quar:
        L += ["", "## Quarantined (serious static findings; snapshots discarded)", ""]
        L += [f"- {_link(i)} - {i['reason'][:200]}" for i in quar]
    if rej:
        reasons = Counter(i["decision"] + ": " + i["reason"].split(":")[0][:40] for i in rej)
        L += ["", "## Rejected today (summary)", "", "; ".join(f"{k} x{v}" for k, v in reasons.most_common(6)), "", "Examples:"]
        L += [f"- {_link(i)} ({i['score']}) - {i['reason'][:150]}" for i in rej[:6]]
    L += ["", "---", "_Scores and categories are heuristics from GitHub metadata, README text and static file inspection. 'What it does' is the project's own claim, not verified by running it. Static security checks cannot prove safety. Downloads are untrusted until you review them._", ""]
    return "\n".join(L)


def _effort(it: dict) -> tuple[str, str]:
    text = " ".join(it.get("install", [])).lower()
    kind = it.get("kind", "")
    if kind == "Claude Code skill/agent":
        return "Low", "copy into a throwaway test project under a new name; review first"
    if kind == "MCP server" or "mcp" in text:
        return "Medium", "register in a sandboxed project with read-only credentials; review its tool permissions"
    if "pip" in text or "uv" in text or "conda" in text:
        return "Low", "install into an isolated virtual environment"
    if "npm" in text or "npx" in text:
        return "Low-Medium", "install in a throwaway Node project first"
    if "docker" in text:
        return "Medium", "run in a container with no mounted secrets"
    return "Medium", "read the README to establish an install path"


def period_report(title: str, start: datetime, end: datetime, evals: list[dict], threshold: int, top_n: int = 15) -> str:
    seen, uniq = set(), []
    for e in evals:
        if e["full_name"] not in seen:
            seen.add(e["full_name"]); uniq.append(e)
    dl = [e for e in uniq if e["decision"] == "downloaded"]
    L = [f"# {title}", "", f"Period: {start:%Y-%m-%d} to {(end - timedelta(days=1)):%Y-%m-%d}", "",
         f"- Evaluations recorded: {len(evals)} ({len(uniq)} distinct repositories)", f"- Downloaded: {len(dl)}", "",
         "## Decisions", "", "| Decision | Count |", "|---|---|"]
    for k, v in Counter(e["decision"] for e in uniq).most_common():
        L.append(f"| {k} | {v} |")
    L += ["", "## By category (qualifying only)", "", "| Category | Qualifying | Best |", "|---|---|---|"]
    cats = {}
    for e in uniq:
        if e["decision"] in QUALIFYING:
            cats.setdefault(e["category"], []).append(e)
    for c, es in sorted(cats.items()):
        b = es[0]
        L.append(f"| {c} | {len(es)} | [{b['full_name']}]({b['summary'].get('url', '')}) {b['score']} |")
    L += ["", f"## Top {top_n} qualifying", ""]
    qs = [e for e in uniq if e["decision"] in QUALIFYING][:top_n]
    for n, e in enumerate(qs, 1):
        s = e["summary"]
        L.append(f"{n}. [{e['full_name']}]({s.get('url', '')}) - **{e['score']}** ({e['classification']}, {e['category']}, {s.get('kind', '')}) - {s.get('what_it_does', '')[:150]}")
    if not qs:
        L.append("_none_")
    L += ["", "## Manual-review watchlist this period", ""]
    wl = [e for e in uniq if e["decision"] in ("watchlist_indirect", "manual_review_licence")][:12]
    L += [f"- [{e['full_name']}]({e['summary'].get('url', '')}) - {e['score']} - {e['reason'][:150]}" for e in wl] or ["- none"]
    qq = [e for e in uniq if e["decision"] == "quarantined_security"]
    if qq:
        L += ["", "## Quarantined", ""] + [f"- {e['full_name']} - {e['reason'][:160]}" for e in qq]
    return "\n".join(L) + "\n"


def window(kind: str, today: datetime) -> tuple[datetime, datetime]:
    end = datetime(today.year, today.month, today.day, tzinfo=timezone.utc) + timedelta(days=1)
    if kind == "weekly":
        return end - timedelta(days=7), end
    first = datetime(today.year, today.month, 1, tzinfo=timezone.utc)
    return first, end
