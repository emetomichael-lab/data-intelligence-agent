# Data Intelligence Agent

An open-source agent that searches GitHub for tools that give **data professionals** a real capability - statistics and econometrics, SQL and databases, BI and Power BI, data quality, ML and forecasting, open-data research, data storytelling, AI analysts, Claude Code skills and MCP servers - and tells you which ones deserve your attention.

Each run it **discovers** candidates, **judges** them (relevance, functionality, maturity, licence, security), **shortlists the ones that qualify for your approval** and downloads only the ones you approve into a local folder with a dossier explaining what each one does and how you could use it, and writes a **daily report** with winners per category and suggested multi-tool workflows.

* Pure Python 3.11+ standard library: **nothing to install**.
* Never executes, imports or installs anything it downloads.
* Works unattended (GitHub Actions, Windows Task Scheduler or cron) - but **nothing is scheduled until you opt in**.

> **It is a research assistant, not an oracle.** Scores and categories are heuristics. Static security checks cannot prove code is safe. Always read a dossier and review code before using a discovery. See [Limitations](#limitations).

## Quick start (5 minutes)

```bash
git clone https://github.com/<your-account>/<this-repo>.git
cd <this-repo>
python run_agent.py doctor                 # checks Python, folders, network, GitHub quota
python run_agent.py run --dry-run          # search + evaluate, write nothing, print the report
python run_agent.py run --max-queries 6    # a small real run: qualifying repos are shortlisted for YOUR approval (nothing is downloaded yet)
python run_agent.py shortlist              # see what qualified
python run_agent.py approve owner/name     # download only the ones you choose into ./discoveries
```

Windows PowerShell and macOS/Linux use the same commands (`python` or `py` / `python3`). Run the offline tests any time: `python -m unittest discover -s tests`.

## Configuration

| What | Where | Notes |
|---|---|---|
| GitHub token (**recommended**) | environment variable `GITHUB_TOKEN`, or `configuration/.env` | Needs **no scopes** (public data only). Without it you get 10 searches/min and 60 core API calls/hour; with it 30/min and 5,000/hour. Copy `configuration/.env.example` to `configuration/.env`. The token is sent only to `api.github.com` and redacted from logs. |
| Failure alerts (optional) | `DIA_ALERT_WEBHOOK` (HTTPS Slack/Discord/Teams webhook) | Sends status and counts only. |
| Behaviour | `configuration/config.json` | Categories, queries, thresholds, caps. Put personal changes in `configuration/config.local.json` (git-ignored, deep-merged). |
| One-off overrides | `DIA_MAX_QUERIES`, `DIA_MAX_DOWNLOADS` | Handy for smoke tests. |

Useful settings: `discovery.max_queries_per_run` (40 anonymous / `max_queries_authenticated` 90), `evaluation.download_threshold` (75), `evaluation.download_mode` (`review` default, or `auto`), `evaluation.review_shortlist_max` (20 per run), `evaluation.max_downloads_per_run` (8, `auto` mode only), `discovery.backlog_max_size` (300) and `discovery.backlog_max_age_days` (14), `evaluation.min_confidence_to_download` (Medium), and the capability phrases per category (`categories.*.capabilities`). Raising `evaluation.rubric_version` makes every known repository get re-scored. `DIA_DOWNLOAD_MODE=auto|review` overrides the mode for one run.

## Review before downloading (default for local use)

In `review` mode a run searches, scores and **statically scans** every qualifying repository (the snapshot is staged briefly, then discarded) but **downloads nothing**. At most 20 candidates (direct relevance first, then score) are shortlisted per run; the rest return to the backlog for a later run. You decide:

```
python run_agent.py shortlist                          # list + write reports/review/shortlist.md (name, link, score, description, practical value, licence, security findings)
python run_agent.py review                             # go through them one by one: approve / reject / skip / quit
python run_agent.py approve owner/name [owner/name]    # download only these (re-checked and re-scanned first; --all asks for confirmation)
python run_agent.py reject owner/name                  # keep the record, never shortlist it again (you can still approve it later)
```

In `review`, quitting (`q`) or running out of input (Ctrl-D, closed stdin) **applies the decisions you already made**; repositories you skipped or did not reach stay on the shortlist. `shortlist.md` is refreshed after every approve/reject. Text from GitHub (descriptions, README excerpts) is shown with control characters removed. Settings are validated at start-up: an invalid `download_mode` or a `review_shortlist_max` outside 1 to 100 stops with a plain "Configuration error" message, and configuration files that predate these settings get the defaults (`review`, 20, 300).

Unselected repositories stay on the shortlist until you decide; rejected ones stay in the database so they are not rediscovered. Approval never bypasses the safety checks: a repository whose files now fail the security scan is quarantined, not downloaded.

### Managing downloaded repositories

```
python run_agent.py downloads list                          # what is on disk (size, path)
python run_agent.py downloads delete owner/name [...]       # delete those local folders (asks first; --yes skips the prompt)
python run_agent.py downloads delete --all                  # delete every downloaded folder
python run_agent.py downloads redownload owner/name         # fetch a deleted one again (re-checked and re-scanned)
```

Deleting removes **only the local folders** under `discoveries/`. The discovery database, evaluation history, audit log, duplicate detection and reports are untouched, the GitHub originals are untouched, and the repository is marked `removed_local` so no later run downloads it again on its own. Nothing is ever deleted automatically. Downloaded files live in `discoveries/`, entirely separate from `database/discoveries.sqlite`.

Set `evaluation.download_mode` to `auto` (in `configuration/config.local.json`) to get the previous behaviour of downloading qualifying repositories automatically. The GitHub Actions workflow pins `auto`, because its runner is temporary and keeps nothing.

## What you get

```
discoveries/<category>/<owner>__<repo>/
    source/                 the untrusted snapshot (never executed by the agent)
    _discovery/DISCOVERY.md what it does, relevance, example workflow, dependencies, licence, security findings, confidence
    _discovery/metadata.json
    UNTRUSTED.txt
reports/daily|weekly|monthly/   Markdown reports
reports/review/shortlist.md     repositories waiting for your approval (local working file)
database/discoveries.sqlite     your discovery history (duplicate detection, audit trail, backlog)
logs/agent.log                  run log (secrets redacted)
```

The **daily report** has the best discovery per category (and says *none qualified* instead of inventing a winner), the top discoveries with install commands quoted from their READMEs, workflow suggestions (research automation, statistics, storytelling, Power BI, AI analytics) with gaps and limitations stated, a manual-review watchlist, and what was rejected and why.

## How a repository is judged

1. **Relevance gate.** The repo's *name/description/topics* must state a specific data capability (e.g. "text to sql", "hypothesis testing", "data quality"). Generic words (agent, AI, automation, python, report) never count; offensive-security, marketing, crypto, gaming and general developer tooling are rejected. Only `direct` relevance can be downloaded; `indirect` goes to a manual-review watchlist.
2. **Project-type-aware inspection** of the downloaded files - no package manifest required. A Claude skill, MCP server, n8n workflow, notebook, SQL/dbt project, Power BI asset, script, JS/TS tool, R/Julia/Python package, visualisation template, research framework or reusable workflow each pass their own "meaningful functionality" test. Stubs and toy/course projects fail.
3. **Score /100**, shown as *practical usefulness* and *maturity & trust*, plus a **confidence** rating (High/Medium/Low). "Excellent" needs High confidence, so a polished README on a brand-new repo cannot earn it. Stars are not used.
4. **Hard stops:** unclear licence -> manual review; serious static security findings -> quarantined (snapshot discarded); archived/forks/oversized -> rejected.
5. **Security scan** (read-only): hard-coded credentials, install hooks, dangerous shell, obfuscation, executables, risky dependencies, suspicious network use, unsafe install instructions, Claude configuration risks. Every dossier lists checks completed, concerns, checks *not* performed and manual review required.

Every classification change is written to an append-only `classification_log`; nothing is deleted (revoked downloads are moved to `discoveries/_revoked/`).

## Daily operation (opt-in)

### Option A - GitHub Actions in your own repository (works while your PC is off)

1. Create **your own repository** from this one (GitHub **Use this template** / **Fork**, or push a clone to a new repo). **Prefer a private repository** - see the warning below.
2. *Settings -> Actions -> General -> Workflow permissions:* choose **Read and write permissions** (the run commits `database/discoveries.sqlite` and `reports/` back).
3. Optional *Settings -> Secrets and variables -> Actions -> New repository secret:* `DIA_GITHUB_TOKEN` (a no-scope fine-grained token; without it the built-in `GITHUB_TOKEN` is used) and `DIA_ALERT_WEBHOOK`.
4. Test it first (see **Test the workflow on a branch** below).
5. **Enable daily runs:** edit `.github/workflows/daily-discovery.yml`, uncomment the three `schedule:` lines near the top, commit to the default branch. It then runs every 24 hours at 05:17 UTC. To stop, comment them out again.

What the workflow does: runs the offline tests, runs `doctor`, runs the agent, commits **only** the database and reports (an allow-list check aborts if anything else is staged), uploads only the logs as a 14-day artifact, and opens an issue if the run fails. **Downloaded third-party snapshots are never committed or uploaded**: they exist only on the temporary runner and are discarded when it ends. To keep the downloaded code and dossiers locally, run the agent on your own machine (Option B or C).

> **Public repositories:** your discovery history and reports (names, scores and links of discovered repositories) become public, and the logs artifact is downloadable by any signed-in GitHub user. No third-party code is published. GitHub also disables scheduled workflows after 60 days without repository activity.

### Option B - Windows Task Scheduler (runs while your PC is on)

```powershell
powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -TestOnly     # verify first; registers a disabled throw-away task and removes it
powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -Time 06:30   # enable
powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -Status
powershell -ExecutionPolicy Bypass -File schedule\install_windows_task.ps1 -Unregister   # remove
```

Set `GITHUB_TOKEN` as a user environment variable (or in `configuration/.env`). It catches up after a missed run and never overlaps itself. In the default `review` mode a scheduled run only shortlists: nothing is downloaded until you run `shortlist` / `review` / `approve`. The backlog of not-yet-evaluated candidates is capped (300 rows, 14 days) and the database is compacted after pruning, so `database/discoveries.sqlite` stays small.

### Option C - cron (Linux/macOS)

See `schedule/crontab.example`.

## Test the workflow on a branch (`workflow_dispatch`)

1. Push the default branch (it contains the workflow with the schedule **off**), then create a branch: `git switch -c test-actions && git push -u origin test-actions`.
2. *Actions -> Daily GitHub Intelligence Run -> Run workflow* -> **Use workflow from: `test-actions`**, **dry_run = true** -> *Run workflow*. Expect all steps green, no commit.
3. Run again with **dry_run = false**. Expect a new commit **on `test-actions`** (not on the default branch) named `chore: daily discovery <date> [skip ci]` containing only `database/discoveries.sqlite` and `reports/...`, plus one artifact, `logs-<id>` (there is deliberately no discoveries artifact).
4. Run a third time. In the run's log the summary should show `duplicates` greater than 0 (the database persisted).
5. Optional failure test: add a bad `DIA_GITHUB_TOKEN` secret, run again, confirm the run fails and an issue "Daily discovery run failed ..." appears, then delete the secret.
6. Delete the branch when done: `git push origin --delete test-actions`.

CLI equivalent (with the GitHub CLI): `gh workflow run daily-discovery.yml --ref test-actions -f dry_run=true`, then `gh run watch`.

## Reliability and recovery

No overlapping runs (lock file, Task Scheduler `IgnoreNew`, Actions `concurrency`); retries with backoff; honours GitHub rate limits and falls back to search if the core quota is exhausted; failed runs still write reports and `logs/ALERT.txt`; `python run_agent.py status` shows HEALTHY / FAILING / STALE.

| Situation | Action |
|---|---|
| "Another run appears to be in progress" after a crash | delete `database/.run.lock` (it expires after 3 h anyway) |
| `logs/ALERT.txt` exists / status FAILING | read `logs/agent.log`; rate-limit failures clear next run; add a token |
| Database damaged | restore a backup, or delete it (history restarts; existing folders are never overwritten) |
| A download looks wrong | `python run_agent.py reevaluate --apply` (moves failures to `discoveries/_revoked/`) |
| Want to re-judge older rejections | `python run_agent.py reassess` |

Other commands: `evaluate owner/repo [--deep]` (judge named repos without writing history), `report weekly|monthly`, `status`.

## Third-party code and licensing

* **This project's licence (MIT, see `LICENSE`) covers only this repository's own code and documentation.**
* Repositories the agent downloads belong to their authors and stay under **their own licences**. They are stored only on the machine/runner where the agent runs, are excluded by `.gitignore`, and are never part of this repository. The agent refuses to download repositories without a clear licence, and each dossier records the licence and its obligations (e.g. copyleft). Comply with them before using or redistributing anything under `discoveries/`.
* Reports and dossiers quote short descriptions and install commands from the discovered projects' READMEs for attribution and convenience; follow the links to the originals.

## Limitations

* Relevance and project-type checks are rules, not comprehension: a polished single-purpose analysis can pass, a thin-README tool can be missed. The functionality check proves meaningful code or content of the right type exists - not that it works.
* Static security analysis has false positives and false negatives. Never run a download outside an isolated environment before reading it.
* Without a token coverage is limited by GitHub's anonymous quota. GitHub Trending is scraped and may change.
* A real GitHub Actions run depends on your repository settings - use the branch test above before enabling the schedule.

## Project layout and development

```
run_agent.py            entry point        dia/   the agent (github, relevance, projecttype, scoring, security, analyse, report, workflows, store, notify, agent)
configuration/          config.json, .env.example      schedule/  Windows + cron helpers
tests/                  offline unit tests (python -m unittest discover -s tests); acceptance.py and workflow_check.py are live/optional tools
docs/ACCEPTANCE_REPORT.md   evidence snapshot from the development validation
```

Contributions that fix false positives/negatives are welcome: add a test case first (`tests/test_security_precision.py`, `tests/test_relevance.py`). Security issues: see `SECURITY.md`.
