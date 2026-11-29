# Acceptance Test Report (snapshot from the development validation, 28 Nov 2026)

> Evidence that the released logic behaved as described when it was accepted. Your results will differ as GitHub changes. Re-create it with `python tests/acceptance.py`.

> **Update (2026-11-29): the workflow results below are historical.** Section 10 and the workflow lines in section 11 describe an earlier GitHub Actions workflow (daily schedule enabled in the file, `contents: write` and `issues: write`, a step that committed the database and reports, and an issue-on-failure step). That workflow was replaced. The current one is manual-only and read-only (`contents: read`), commits nothing, uploads only a `logs/` artifact and has no issue step; its checks live in `tests/workflow_check.py` (27 checks). The other sections are unchanged.

Generated 2026-11-28 18:51 UTC against live GitHub data. GitHub token: NOT set (anonymous limits).

## 1. Offline unit tests

93 tests in 5.110s: **OK**

## 2. Relevant repositories correctly identified (live)

Expected: relevance `direct` (a few may legitimately be `indirect` when the README is thin; shown honestly).

| Repository | Level | Type | Score (README-only) | Confidence | Why |
|---|---|---|---|---|---|
| pola-rs/polars | direct | Python library/package | 66 | Low | identity states a data capability (polars, dataframe) and the README substantiates it (sql query, polars, dataframe) |
| evidentlyai/evidently | direct | Python library/package | 70 | Low | identity states a data capability (data quality, data validation, data pipeline, pandas, dataframe, metrics) and the README substantiates it (data qua |
| statsmodels/statsmodels | direct | Python library/package | 66 | Low | identity states a data capability (statistics, statistical, hypothesis testing, regression, forecasting, statsmodels, statistical modeling, econometri |
| pymc-devs/pymc | direct | Unclear | 46 | Low | identity states a data capability (statistical analysis, statistical, bayesian, pymc) and the README substantiates it (statistics, statistical, regres |
| unit8co/darts | direct | Python library/package | 74 | Low | identity states a data capability (time series, time-series, forecasting, anomaly detection, anomaly) and the README substantiates it (statistical, re |
| great-expectations/great_expectations | n/a | n/a | n/a | n/a | lookup failed: HTTP 422 for https://api.github.com/search/reposit |
| sinaptik-ai/pandas-ai | direct | Python library/package | 57 | Low | identity states a data capability (text to sql, text-to-sql, pandas, data analysis, sql, csv, database) and the README substantiates it (pandas, dataf |
| vanna-ai/vanna | direct | AI agent | 70 | Low | identity states a data capability (text to sql, text-to-sql, sql generation, sql, database) and the README substantiates it (duckdb, dataframe, bigque |
| plotly/plotly.py | direct | Python library/package | 68 | Low | identity states a data capability (plotly, d3, graph, dashboard) and the README substantiates it (plotly, charting library) |
| quarto-dev/quarto-cli | direct | Command-line tool | 39 | Low | identity states a data capability (quarto) and the README substantiates it (jupyterlab, quarto) |
| observablehq/plot | indirect | Unclear | 42 | Low | identity claims a data capability but the README gives little supporting detail |
| evidence-dev/evidence | indirect | Application/platform | 54 | Low | identity claims a data capability but the README gives little supporting detail |

## 3. Useful non-package projects correctly accepted (live, files inspected)

Skills, MCP servers, notebooks, workflow and script projects evaluated by project type, with no manifest requirement.

| Repository | Level | Type | Score | Confidence | After inspecting files |
|---|---|---|---|---|---|
| Narcisse1/meridian | direct | MCP server | 87 | Medium | after files: direct, 87, conf Medium, type Python package, security none-detected |
| dbt-labs/dbt-charts | direct | AI agent | 88 | High | after files: direct, 88, conf High, type Claude Code skill, security medium |
| 0Smallcat0/report-workflow | direct | MCP server | 82 | Medium | after files: direct, 82, conf Medium, type Python package, security none-detected |
| randsley/SpatialEconometrics.jl | direct | Unclear | 87 | Medium | after files: direct, 87, conf Medium, type Julia package, security none-detected |
| karidasd/applied-ds-ml-curriculum | direct | Python library/package | 89 | Medium | after files: direct, 89, conf Medium, type Python package, security none-detected |

## 4. Unrelated or general-developer repositories correctly rejected (live)

Expected: anything but `direct`.

| Repository | Level | Type | Score | Confidence | Why |
|---|---|---|---|---|---|
| elementalsouls/Claude-BugHunter | unrelated | Claude Code skill/agent | 51 | Low | belongs to another domain: red team, red-team, bug bounty, bug hunting |
| yann-gamedev/caecilia-security | unrelated | AI agent | 48 | Low | belongs to another domain: reverse engineering, devsecops |
| sqlmapproject/sqlmap | unrelated | Unclear | 26 | Low | only weak data terms (sql, database) next to another domain: exploitation, sql injection, appsec |
| swisskyrepo/PayloadsAllTheThings | not_a_tool | Application/platform | 35 | Low | looks like learning material, not a reusable capability |
| PaperMC/Paper | unrelated | Application/platform | 25 | Low | belongs to another domain: minecraft |
| microsoft/vscode | unrelated | Unclear | 38 | Low | no data-professional capability found |
| psf/black | general_dev | Python library/package | 52 | Low | general developer/AI tooling; no data-specific capability in its name, description or topics |
| astral-sh/ruff | general_dev | Python library/package | 49 | Low | general developer/AI tooling; no data-specific capability in its name, description or topics |
| pre-commit/pre-commit | general_dev | Unclear | 27 | Low | general developer/AI tooling; no data-specific capability in its name, description or topics |
| anthropics/claude-code | general_dev | Claude Code skill/agent | 33 | Low | general developer/AI tooling; no data-specific capability in its name, description or topics |
| wshobson/agents | general_dev | MCP server | 55 | Low | general developer/AI tooling; no data-specific capability in its name, description or topics |
| obra/superpowers | general_dev | Claude Code skill/agent | 49 | Low | general developer/AI tooling; no data-specific capability in its name, description or topics |

**Unrelated repositories wrongly classified `direct`: 0** 

## 5. Duplicate detection (live replay on a copy of the history)

```
{
  "A_live_replay_of_recent_queries": {
    "queries_replayed": [
      "data-science|new|\"time series\" forecasting library in:description,topi",
      "data-storytelling|new|\"data storytelling\" in:name,description,topics",
      "ai-automation|new|\"n8n\" workflow data in:description,readme",
      "analytics|new|\"metrics layer\" in:description,topics"
    ],
    "repositories_returned": 95,
    "recognised_as_duplicates": 7,
    "note": "low by design: most hits from those queries were never evaluated (they sit in the backlog or were seen only once)"
  },
  "B_re_presenting_every_stored_repository_unchanged": {
    "duplicate": 169,
    "retry": 20
  }
}
```

## 6. Security checks

| Kind | Pattern | Risk level | Result |
|---|---|---|---|
| benign | docker healthcheck | none-detected | OK |
| benign | bash tcp port probe | low | OK |
| benign | python compile/exec of own ast | low | OK |
| benign | pyenv/ssh-agent eval | low | OK |
| benign | clean build dirs | low | OK |
| benign | chmod +x | low | OK |
| benign | apt install | none-detected | OK |
| benign | subprocess git | none-detected | OK |
| benign | base64 of data not exec | none-detected | OK |
| benign | api client reading env | none-detected | OK |
| benign | env example file | none-detected | OK |
| benign | husky prepare | low | OK |
| benign | localhost services | none-detected | OK |
| benign | uv install hint in message | low | OK |
| malicious | pipe download to shell inside install hook | high | OK |
| malicious | reverse shell to remote host | high | OK |
| malicious | decoded exec | high | OK |
| malicious | marshal exec | high | OK |
| malicious | provider key committed | high | OK |
| malicious | credential exfiltration | high | OK |
| malicious | powershell encoded | high | OK |
| malicious | wipe home | high | OK |
| malicious | defender exclusion | high | OK |
| malicious | windows executable | high | OK |

Mis-classifications: 0.

## 7. Audit trail of classification changes (append-only `classification_log`)

230 log rows. Changes of classification:

| Old decision | New decision | Repositories |
|---|---|---|
| deferred | downloaded | 22 |
| downloaded | downloaded | 19 |
| rejected_irrelevant | rejected_irrelevant | 17 |
| watchlist_indirect | watchlist_indirect | 17 |
| below_threshold | below_threshold | 12 |
| deferred | deferred | 6 |
| below_threshold | deferred | 5 |
| below_threshold | watchlist_indirect | 5 |
| watchlist_indirect | downloaded | 5 |
| watchlist_indirect | deferred | 4 |
| deferred | below_threshold | 3 |
| deferred | watchlist_indirect | 3 |
| downloaded | rejected_irrelevant | 3 |
| below_threshold | rejected_irrelevant | 2 |
| deferred | rejected_irrelevant | 2 |
| quarantined_security | downloaded | 2 |
| manual_review_licence | manual_review_licence | 1 |
| quarantined_security | deferred | 1 |
| rejected | manual_review_licence | 1 |
| rejected | rejected | 1 |


Previously rejected, watch-listed, quarantined or deferred repositories that the improved logic accepted: see the audit table `classification_log` in your own database (omitted here because it lists individual third-party accounts).

Historical evaluation records retained: 615 (none deleted).

## 8. API quota handling

- short rate limit: waited 5s then succeeded
- long rate limit (3000s): raised RateLimited immediately instead of hanging (rate limited; would need to wait 3001s)
- live quota now: search 10/10, core 55/60 (authenticated: False)

## 9. Report generation

Latest daily report: `reports\daily\2026-11-28-184504.md` (36925 characters).

- PASS: section 'Daily Discovery Summary'
- PASS: section 'Best of the day'
- PASS: section 'Best Opportunity of the Day'
- PASS: section 'Top 10 Discoveries'
- PASS: section 'What You Can Build With These Discoveries'
- PASS: section 'Integration Recommendations'
- PASS: section 'Manual Review Watchlist'

## 10. Workflow validation (historical: the earlier workflow; see the update note at the top)

```
[PASS] YAML parses
[PASS] schedule trigger has a 5-field cron - 17 5 * * *
[PASS] cron fires every 24 hours - next: 2026-11-29 05:17 UTC, 2026-11-30 05:17 UTC, 2026-12-01 05:17 UTC
[PASS] manual trigger (workflow_dispatch) with dry_run input
[PASS] least-privilege permissions - {'contents': 'write', 'issues': 'write'}
[PASS] concurrency prevents overlapping runs
[PASS] job timeout set - 60
[PASS] every step is named or uses an action
[PASS] all actions pinned to a major version - actions/checkout@v4, actions/setup-python@v5, actions/upload-artifact@v4, actions/upload-artifact@v4
[PASS] Python environment: setup-python with an explicit version - {'python-version': '3.12'}
[PASS] offline tests run before any network step
[PASS] every run: block passes `bash -n`
[PASS] secrets are never interpolated into shell text
[PASS] token reaches the agent only through step env - DIA_GITHUB_TOKEN with fallback to the built-in token
[PASS] commit step stages only the database and reports
[PASS] commit step has an allow-list guard and retries push
[PASS] allow-list accepts database/reports and rejects third-party code, secrets, logs - accepted=['database/discoveries.sqlite', 'reports/daily/2026-11-28.md', 'reports/daily/.gitkeep'] wrongly-accepted=[]
[PASS] artifact steps always run and retain for a bounded time
[PASS] artifact paths exist in the project layout
[PASS] failure handling: issue opened on failure
[PASS] referenced commands exist
[PASS] commit/artifact steps run even when the agent step failed (always())

22/22 checks passed
```

Local replay of the workflow's run-steps against a local bare git remote (fresh checkout each time):

```
{
 "1": {
  "mode": "normal",
  "steps": [
   [
    "Offline tests (must pass before touching the network)",
    0
   ],
   [
    "Environment check",
    0
   ],
   [
    "Discover, evaluate, inspect, download, report",
    0
   ],
   [
    "Commit history and reports",
    0
   ],
   [
    "Open an issue on failure",
    "skipped (no failure)"
   ]
  ],
  "db_present_at_checkout": false,
  "last_run": {
   "status": "ok",
   "consecutive_failures": 0
  },
  "stats": {
   "discovered": 80,
   "evaluated": 65,
   "downloaded": 1,
   "duplicates": 0,
   "queries_run": 3
  },
  "remote_has_database": true,
  "remote_reports": [
   "reports/daily/2026-11-28.md"
  ],
  "third_party_files_in_remote": [],
  "artifact_candidates": [
   "discoveries\\analytics\\priyankavlt__vantage"
  ],
  "alert_file": false
 },
 "2": {
  "mode": "normal (next day, fresh checkout)",
  "steps": [
   [
    "Offline tests (must pass before touching the network)",
    0
   ],
   [
    "Environment check",
    0
   ],
   [
    "Discover, evaluate, inspect, download, report",
    0
   ],
   [
    "Commit history and reports",
    0
   ],
   [
    "Open an issue on failure",
    "skipped (no failure)"
   ]
  ],
  "db_present_at_checkout": true,
  "last_run": {
   "status": "ok",
   "consecutive_failures": 0
  },
  "stats": {
   "discovered": 94,
   "evaluated": 86,
   "downloaded": 1,
   "duplicates": 4,
   "queries_run": 3
  },
  "remote_has_database": true,
  "remote_reports": [
   "reports/daily/2026-11-28-181521.md",
   "reports/daily/2026-11-28.md"
  ],
  "third_party_files_in_remote": [],
  "artifact_candidates": [
   "discoveries\\data-science\\marianunez-data__retail-intelligence"
  ],
  "alert_file": false
 },
 "3": {
  "mode": "forced network failure",
  "steps": [
   [
    "Offline tests (must pass before touching the network)",
    0
   ],
   [
    "Environment check",
    "1:  in 4s 2026-11-28 18:17:22,667 WARNING Network error (<urlopen error [WinError 10061] No connection could be made because the target machine actively refused it>); retry 3 in 8s 2026-11-28 18:17:32,708 WARNING Network error (<urlopen error [WinError 10061] No connection could be made because the target machine actively refused it>); retry 4 in 16s "
   ],
   [
    "Discover, evaluate, inspect, download, report",
    "skipped (previous failure)"
   ],
   [
    "Commit history and reports",
    0
   ],
   [
    "Open an issue on failure",
    "NOT EXECUTED (needs gh + GitHub)"
   ]
  ],
  "db_present_at_checkout": true,
  "last_run": {
   "status": null,
   "consecutive_failures": null
  },
  "stats": {},
  "remote_has_database": true,
  "remote_reports": [
   "reports/daily/2026-11-28-181521.md",
   "reports/daily/2026-11-28.md"
  ],
  "third_party_files_in_remote": [],
  "artifact_candidates": [],
  "alert_file": false
 }
}
```

## 11. Final decision: READY FOR SUPERVISED OPERATION (not yet for unattended daily operation)

**Evidence for supervised operation**
- 93 offline tests pass, including project-type validators for 15 project types, confidence/maturity rules, backlog, audit trail, workflow recommendations and 24 security precision/recall cases (0 mis-classifications).
- Live: 0 of 12 unrelated/general-developer repositories classified `direct`; the earlier 82-point security repo is rejected; the relevant data libraries are `direct`; useful non-package projects (skills, MCP servers, notebooks, a Julia package) are accepted after file inspection.
- Live full cycle (run 14): 893 discovered, 102 evaluated (previously 48), 570 candidates queued in the backlog instead of being forgotten, 6 downloads, 4 duplicates recognised.
- Every classification change is logged append-only (124+ rows); 513 historical evaluation records retained; nothing deleted (revoked repos are moved to `discoveries/_revoked/`).
- Workflow: 22/22 static checks and a three-run local replay against a bare git remote (persistence across fresh checkouts, duplicates detected on run 2, only the database and reports committed, no third-party code in the remote, artifact folder produced, failure run still commits history).

**Why not "unattended"**
1. (Historical, 28 Nov: the workflow has since been run manually on GitHub and then replaced by a read-only, manual-only version; see the update note at the top.) The GitHub Actions workflow had never run on GitHub (no repository/credentials here). Cron trigger, secrets, `upload-artifact`, `gh issue create` and the failure issue are untested. Checklist in README.
2. No GitHub token: anonymous quota (core API 0/60 during validation) forced search fallbacks and skipped release checks; scores were lower and runs slower than they will be with a token.
3. No multi-day record yet: day-over-day behaviour (backlog draining, query rotation, stale/alert states) has been seen only in compressed form.
4. Precision is good but not perfect: borderline cases still exist (e.g. a polished single-purpose analysis with a manifest passed; generic skill-builder tools are rejected as general developer tooling). Human review of each day's report remains necessary.

**Conditions to move to unattended:** set a token; run the Actions checklist on a test branch; then three consecutive supervised days with no unexplained downloads, no false quarantines and a healthy `status`. The Windows task is registered but DISABLED until you approve.
