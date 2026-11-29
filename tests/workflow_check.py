"""GitHub Actions workflow validation and local replay (NOT part of the offline unit tests: needs PyYAML and, for `simulate`, network + git + bash).

  <python-with-pyyaml> tests/workflow_check.py validate     static validation of .github/workflows/daily-discovery.yml
  <python-with-pyyaml> tests/workflow_check.py simulate     replays the workflow's run-steps three times from a fresh checkout of a LOCAL bare
                                                            git remote (like an Actions runner): the run keeps nothing and pushes nothing
                                                            (the remote must stay unchanged), plus failure handling

What cannot be tested here (no repository/credentials): the real cron trigger, GitHub-hosted runners, secrets injection,
actions/upload-artifact, `gh issue create`. See the README checklist."""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WF = ROOT / ".github" / "workflows" / "daily-discovery.yml"
BASH = shutil.which("bash")
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + (f" - {detail}" if detail else ""))


def load():
    import yaml
    d = yaml.safe_load(WF.read_text(encoding="utf-8"))
    d["_on"] = d.get("on", d.get(True))     # PyYAML (YAML 1.1) parses the key `on` as boolean True
    return d


def next_fires(cron: str, n=3):
    m, h, dom, mon, dow = cron.split()
    assert dom == mon == dow == "*", "only daily crons are modelled"
    now = datetime.now(timezone.utc)
    t = now.replace(hour=int(h), minute=int(m), second=0, microsecond=0)
    if t <= now:
        t += timedelta(days=1)
    return [t + timedelta(days=i) for i in range(n)]


def validate():
    wf = load()
    check("YAML parses", isinstance(wf, dict) and "jobs" in wf)
    on = wf["_on"]
    raw = WF.read_text(encoding="utf-8")
    sched_on = "schedule" in on
    cm = re.search(r'^\s*#\s*-\s*cron:\s*"([^"]+)"', raw, re.M)
    sched = (on.get("schedule") or [{}])[0].get("cron", "") if sched_on else (cm.group(1) if cm else "")
    check("daily schedule is OFF by default (commented out) so nothing runs without the owner's approval", not sched_on and bool(cm), "uncomment 3 lines to enable" if cm else "no commented schedule block found")
    check("the (commented) schedule is a valid 5-field cron", len(sched.split()) == 5, sched)
    fires = next_fires(sched)
    gaps = {(b - a) for a, b in zip(fires, fires[1:])}
    check("when enabled the cron fires every 24 hours", gaps == {timedelta(days=1)}, "next: " + ", ".join(f.strftime("%Y-%m-%d %H:%M UTC") for f in fires))
    check("manual trigger (workflow_dispatch) with dry_run input", "workflow_dispatch" in on and "dry_run" in (on["workflow_dispatch"] or {}).get("inputs", {}))
    perms = wf.get("permissions", {})
    check("workflow-level permissions are read-only (contents: read, nothing else)", perms == {"contents": "read"}, str(perms))
    check("the workflow can only be started by hand (workflow_dispatch is the only trigger)", set(on) == {"workflow_dispatch"}, str(sorted(on)))
    job_perms = {n: j.get("permissions") for n, j in wf["jobs"].items()}
    check("there is exactly one job and it sets no permissions of its own (it inherits contents: read)", list(wf["jobs"]) == ["discover"] and job_perms == {"discover": None}, str(job_perms))
    raw_nocomment = "\n".join(l.split("#", 1)[0] for l in raw.splitlines())
    check("no write permission anywhere in the file: no ': write', no 'write-all', no issues/pull-requests/actions/packages scopes",
          not re.search(r":\s*write\b|write-all", raw_nocomment) and not re.search(r"^\s*(issues|pull-requests|actions|packages|deployments|statuses|checks|id-token|security-events|discussions|attestations):", raw_nocomment, re.M))
    check("concurrency prevents overlapping runs", wf.get("concurrency", {}).get("group") and wf["concurrency"].get("cancel-in-progress") is False)
    job = wf["jobs"]["discover"]
    check("job timeout set", isinstance(job.get("timeout-minutes"), int), str(job.get("timeout-minutes")))
    steps = job["steps"]
    names = [s.get("name", s.get("uses", "")) for s in steps]
    check("every step is named or uses an action", all(s.get("name") or s.get("uses") for s in steps))
    uses = [s["uses"] for s in steps if "uses" in s]
    check("all actions pinned to a major version", all(re.search(r"@v\d+$", u) for u in uses), ", ".join(uses))
    py = [s for s in steps if str(s.get("uses", "")).startswith("actions/setup-python")]
    check("Python environment: setup-python with an explicit version", py and isinstance(py[0]["with"]["python-version"], str), str(py[0]["with"] if py else ""))
    i_test = next(i for i, s in enumerate(steps) if "unittest" in s.get("run", ""))
    i_run = next(i for i, s in enumerate(steps) if "run_agent.py" in s.get("run", "") and " run" in s["run"])
    check("offline tests run before any network step", i_test < i_run)
    runs = [s for s in steps if "run" in s]
    ok_syntax, bad = True, ""
    for s in runs:
        text = re.sub(r"\$\{\{[^}]*\}\}", "X", s["run"])
        r = subprocess.run([BASH, "-n"], input=text, capture_output=True, text=True)
        if r.returncode:
            ok_syntax, bad = False, r.stderr[:200]
    check("every run: block passes `bash -n`", ok_syntax, bad)
    flat = "\n".join(s["run"] for s in runs)
    check("secrets are never interpolated into shell text", "secrets." not in flat and "set -x" not in flat and not re.search(r"echo[^\n]*(TOKEN|SECRET)", flat))
    envd = [s for s in steps if "env" in s]
    check("token reaches the agent only through step env", any("GITHUB_TOKEN" in s["env"] and "secrets." in str(s["env"]["GITHUB_TOKEN"]) for s in envd),
          "DIA_GITHUB_TOKEN with fallback to the built-in token")
    agent_steps = [s for s in steps if re.search(r"run_agent\.py (run|doctor)", s.get("run", ""))]
    check("every step that runs the agent or doctor pins DIA_DOWNLOAD_MODE=auto, so Actions behaviour is unchanged and doctor reports the real mode",
          len(agent_steps) == 2 and all(str(s.get("env", {}).get("DIA_DOWNLOAD_MODE")) == "auto" for s in agent_steps))
    all_steps = [s for j in wf["jobs"].values() for s in j["steps"]]
    all_text = "\n".join(s.get("run", "") for s in all_steps)
    check("no step commits, pushes or stages anything: the database and reports can never be published by this workflow",
          not re.search(r"\bgit\s+(commit|push|add|config|reset|pull|rebase|tag)\b", all_text) and "discoveries.sqlite" not in all_text and "reports/" not in all_text, "no git write commands in any step")
    chk = [s for s in steps if str(s.get("uses", "")).startswith("actions/checkout")]
    check("checkout does not persist the token in .git/config", len(chk) == 1 and chk[0].get("with", {}).get("persist-credentials") is False, str(chk[0].get("with") if chk else ""))
    check("first-party actions are on the current major version (v7)", all(re.search(r"^actions/(checkout|setup-python|upload-artifact)@v7$", u) for u in uses), ", ".join(uses))
    ups = [s for s in steps if str(s.get("uses", "")).startswith("actions/upload-artifact")]
    check("only the logs artifact is uploaded, always runs, bounded retention", len(ups) == 1 and "always()" in str(ups[0].get("if", "")) and "retention-days" in ups[0]["with"] and str(ups[0]["with"]["path"]).strip() == "logs/")
    check("the database, reports and downloaded snapshots are never uploaded as artifacts", not any(re.search(r"discoveries|database|reports", str(s.get("with", {}))) for s in ups))
    check("artifact paths exist in the project layout", (ROOT / "logs").is_dir())
    check("nothing in the workflow talks to the GitHub API with write intent (no gh CLI, no issue/PR creation)",
          not re.search(r"\bgh\s+(issue|pr|api|release|run|workflow)\b|api\.github\.com/repos|GH_TOKEN|\bgithub\.token\b", raw_nocomment))
    check("referenced commands exist", (ROOT / "run_agent.py").is_file() and (ROOT / "tests").is_dir() and "doctor" in flat)
    return all(ok for _, ok, _ in results)


def run_steps(wf, cwd: Path, env: dict, failed_before=False):
    """Execute the workflow's `run:` steps (honouring always()/failure()) with bash. Returns [(name, rc)]."""
    out, failed = [], failed_before
    for s in wf["jobs"]["discover"]["steps"]:
        if "run" not in s:
            continue
        cond = str(s.get("if", ""))
        if "failure()" in cond and not failed:
            out.append((s["name"], "skipped (no failure)")); continue
        if cond and "always()" not in cond and "failure()" not in cond and "inputs.dry_run" not in cond and failed:
            out.append((s["name"], "skipped (previous failure)")); continue
        if not cond and failed:
            out.append((s["name"], "skipped (previous failure)")); continue
        text = re.sub(r"\$\{\{\s*inputs\.dry_run\s*\}\}", "false", s["run"])
        text = re.sub(r"\$\{\{[^}]*\}\}", "SIMULATED", text)
        if "gh issue" in text:
            out.append((s["name"], "NOT EXECUTED (needs gh + GitHub)")); continue
        step_env = {k: str(v) for k, v in (s.get("env") or {}).items() if "${{" not in str(v)}   # literal step env (e.g. DIA_DOWNLOAD_MODE: auto) exactly as Actions would set it
        r = subprocess.run([BASH, "-e", "-c", text], cwd=cwd, env={**env, **step_env}, capture_output=True, text=True)
        out.append((s["name"], r.returncode if not r.returncode else f"{r.returncode}: " + re.sub(r"\s+", " ", (r.stdout + r.stderr)[-350:])))
        if r.returncode:
            failed = True
            (cwd / "logs").mkdir(exist_ok=True)
            (cwd / "logs" / f"step-{len(out)}.err").write_text((r.stdout + r.stderr)[-3000:], encoding="utf-8")
    return out


def simulate():
    wf = load()
    work = Path(tempfile.mkdtemp(prefix="wf-sim-"))
    seed = work / "seed"
    shutil.copytree(ROOT, seed, ignore=shutil.ignore_patterns("__pycache__", ".git", "discoveries", "logs", "*.sqlite", "*.sqlite-journal", "staging", "reports", "config.local.json", ".env"))
    for d in ("discoveries/analytics", "discoveries/statistics", "discoveries/data-science", "discoveries/ai-automation", "discoveries/data-storytelling", "discoveries/visualisation", "discoveries/research", "discoveries/productivity", "logs", "reports/daily", "reports/weekly", "reports/monthly"):
        (seed / d).mkdir(parents=True, exist_ok=True)
        (seed / d / ".gitkeep").write_text("")
    g = lambda *a, cwd=None: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True, check=True)
    remote = work / "origin.git"
    g("init", "--bare", "-b", "main", str(remote))
    g("init", "-b", "main", cwd=seed); g("config", "user.email", "t@t", cwd=seed); g("config", "user.name", "t", cwd=seed)
    g("add", "-A", cwd=seed); g("commit", "-m", "baseline", cwd=seed); g("remote", "add", "origin", str(remote), cwd=seed); g("push", "origin", "main", cwd=seed)
    base_env = {**os.environ, "DIA_MAX_QUERIES": "3", "DIA_MAX_DOWNLOADS": "1", "PYTHONIOENCODING": "utf-8", "GIT_AUTHOR_NAME": "t", "GIT_COMMITTER_NAME": "t",
                "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_EMAIL": "t@t"}
    base_env.pop("GITHUB_TOKEN", None); base_env.pop("DIA_ROOT", None)
    summary = {}
    for n, mode in ((1, "normal"), (2, "normal (next day, fresh checkout)"), (3, "forced network failure")):
        runner = work / f"runner{n}"
        subprocess.run(["git", "clone", "-q", str(remote), str(runner)], check=True)
        subprocess.run(["git", "config", "user.email", "t@t"], cwd=runner); subprocess.run(["git", "config", "user.name", "t"], cwd=runner)
        env = dict(base_env)
        if n == 3:
            env.update(HTTPS_PROXY="http://127.0.0.1:9", HTTP_PROXY="http://127.0.0.1:9")
        had_db = (runner / "database" / "discoveries.sqlite").exists()
        res = run_steps(wf, runner, env)
        rec = json.loads((runner / "logs" / "last_run.json").read_text()) if (runner / "logs" / "last_run.json").exists() else {}
        pushed = subprocess.run(["git", "ls-tree", "-r", "--name-only", "HEAD"], cwd=runner, capture_output=True, text=True).stdout.split()
        remote_files = subprocess.run(["git", "--git-dir", str(remote), "ls-tree", "-r", "--name-only", "main"], capture_output=True, text=True).stdout.split()
        third_party = [f for f in remote_files if f.startswith("discoveries/") and not f.endswith(".gitkeep")]
        art = [str(p.relative_to(runner)) for p in (runner / "discoveries").glob("*/*") if p.is_dir() and not p.name.startswith(".")]
        summary[n] = {"mode": mode, "steps": res, "db_present_at_checkout": had_db, "last_run": {k: rec.get(k) for k in ("status", "consecutive_failures")},
                      "stats": {k: rec.get("stats", {}).get(k) for k in ("discovered", "evaluated", "downloaded", "duplicates", "queries_run")} if rec else {},
                      "remote_has_database": "database/discoveries.sqlite" in remote_files, "remote_reports": [f for f in remote_files if f.startswith("reports/") and f.endswith(".md")],
                      "third_party_files_in_remote": third_party, "artifact_candidates": art, "alert_file": (runner / "logs" / "ALERT.txt").exists()}
        print(f"\n=== run {n}: {mode} ===")
        print(json.dumps(summary[n], indent=2, default=str))
    out = ROOT / "reports" / "acceptance" / "workflow_simulation.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, indent=2, default=str), encoding="utf-8")
    shutil.rmtree(work, ignore_errors=True)
    return summary


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "validate"
    if cmd == "validate":
        ok = validate()
        print(f"\n{sum(1 for _, o, _ in results if o)}/{len(results)} checks passed")
        sys.exit(0 if ok else 1)
    simulate()
