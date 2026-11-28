"""Static security assessment of a downloaded snapshot. READ-ONLY: nothing is executed or imported.

The result separates (1) checks completed, (2) concerns identified, (3) checks NOT performed and
(4) manual review required. A clean result means "no known pattern matched", never "safe"."""
from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path

SEV_ORDER = {"high": 3, "medium": 2, "low": 1, "info": 0}
SKIP_DIRS = {"node_modules", ".git", "venv", ".venv", "__pycache__", "site-packages"}
TEXT_EXT = {".py", ".js", ".ts", ".mjs", ".cjs", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".rb", ".go", ".php", ".pl", ".r", ".jl",
            ".json", ".yml", ".yaml", ".toml", ".cfg", ".ini", ".txt", ".md", ".rst", ".ipynb", ".sql", ".env", ".dockerfile", ".tf", ".gradle"}
MEDIA_EXT = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".ico", ".webp", ".pdf", ".woff", ".woff2", ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".mov", ".bmp", ".parquet", ".csv", ".xlsx", ".feather", ".pkl", ".npy", ".h5", ".onnx", ".pt", ".safetensors"}
NESTED_ARCHIVES = {".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".whl", ".egg", ".bz2", ".xz"}
BINARY_EXT_MED = {".so", ".dylib", ".pyd", ".jar", ".class", ".apk", ".o", ".a"}
BINARY_EXT_HIGH = {".exe", ".dll", ".scr", ".msi", ".sys", ".com"}
SCRIPT_EXT = {".sh", ".bat", ".cmd", ".ps1", ".vbs"}

SECRET_PROVIDER = [
    ("AWS access key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("GitHub token", re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}\b|\bgithub_pat_[A-Za-z0-9_]{30,}\b")),
    ("Slack token", re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b")),
    ("Google API key", re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b")),
    ("Anthropic/OpenAI-style key", re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{32,}\b")),
    ("Stripe live key", re.compile(r"\b[sr]k_live_[0-9a-zA-Z]{20,}\b")),
    ("Private key block", re.compile(r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |PGP )?PRIVATE KEY-----")),
]
SECRET_GENERIC = re.compile(r"""(?i)\b(api[_-]?key|secret[_-]?key|client[_-]?secret|auth[_-]?token|access[_-]?token|passwd|password|secret)\b["']?\s*[:=]\s*["']([A-Za-z0-9_\-+/=.]{16,})["']""")
PLACEHOLDER = re.compile(r"(?i)(your|example|xxx|changeme|placeholder|dummy|sample|test|fake|redacted|insert|replace|<|\$\{|%s|todo|abcdef|123456|\*\*\*)")

SHELL_RISK = [  # (id, regex, severity, description)
    ("pipe-to-shell", re.compile(r"(curl|wget)\b[^\n|;]*\|\s*(sudo\s+)?(ba|z|da)?sh\b", re.I), "medium", "downloads and pipes straight into a shell"),
    ("ps-download-exec", re.compile(r"(iex|Invoke-Expression)\b.{0,80}(DownloadString|Invoke-WebRequest|iwr|irm)|(DownloadString|iwr|irm)\b.{0,80}\|\s*iex", re.I), "high", "PowerShell download-and-execute"),
    ("ps-encoded", re.compile(r"-(?:enc|encodedcommand)\s+[A-Za-z0-9+/=]{20,}", re.I), "high", "PowerShell encoded command"),
    ("reverse-shell", re.compile(r"/dev/tcp/(?!(?:127\.|localhost|0\.0\.0\.0|10\.|192\.168\.|\$\{?(?:host|1)))|\bnc(?:at)?\s+(?:-\w+\s+)*-e\s|bash\s+-i\s+>&", re.I), "high", "reverse-shell pattern (non-local /dev/tcp, nc -e, bash -i)"),
    ("destructive-rm", re.compile(r"\brm\s+-[a-z]*r[a-z]*f?[a-z]*\s+(/|~|\$HOME|\$\{HOME\})(\s|$|/\*)", re.I), "high", "recursive delete of root/home"),
    ("chmod-777", re.compile(r"\bchmod\s+(-R\s+)?0?777\b"), "low", "world-writable permissions"),
    ("defender-exclusion", re.compile(r"Add-MpPreference\s+-ExclusionPath|Set-MpPreference\s+-DisableRealtimeMonitoring", re.I), "high", "disables/excludes antivirus"),
    ("exec-policy", re.compile(r"Set-ExecutionPolicy\s+(Bypass|Unrestricted)", re.I), "medium", "relaxes PowerShell execution policy"),
    ("persistence", re.compile(r"\bschtasks\s+/create|\bcrontab\s+-|CurrentVersion\\Run\b|launchctl\s+load|systemctl\s+enable", re.I), "medium", "installs persistence (scheduled task/service/startup)"),
    ("base64-to-shell", re.compile(r"base64\s+(-d|--decode)[^\n]*\|\s*(ba)?sh", re.I), "high", "decodes base64 into a shell"),
    ("eval-subst", re.compile(r"\beval\s+\"?\$\((curl|wget)", re.I), "high", "evals downloaded content"),
]
OBFUSCATION = [
    ("eval-decoded", re.compile(r"\b(eval|exec|Function)\s*\(\s*(atob|base64\.b64decode|b64decode|unescape|String\.fromCharCode|zlib\.decompress|codecs\.decode|bytes\.fromhex)", re.I), "high"),
    ("exec-compiled-blob", re.compile(r"\bexec\s*\(\s*(marshal\.loads|__import__\(\s*['\"](?:base64|zlib|marshal)|compile\(\s*(?:base64|zlib|bytes\.fromhex|codecs))", re.I), "high"),
    ("dynamic-exec", re.compile(r"\bexec\s*\(\s*compile\s*\("), "low"),
    ("marshal-loads", re.compile(r"\bmarshal\.loads\s*\("), "medium"),
    ("hex-escapes", re.compile(r"(?:\\x[0-9a-fA-F]{2}){40,}"), "medium"),
    ("long-base64", re.compile(r"""["'][A-Za-z0-9+/]{600,}={0,2}["']"""), "low"),
]
SUSPICIOUS_HOSTS = re.compile(
    r"https?://(?:[^/\s'\"]*\.)?(pastebin\.com|paste\.ee|hastebin\.com|transfer\.sh|anonfiles\.com|file\.io|webhook\.site|requestbin\.\w+|pipedream\.net|ngrok(?:-free)?\.(?:io|app|dev)|"
    r"discord(?:app)?\.com/api/webhooks|api\.telegram\.org/bot|bit\.ly|tinyurl\.com|grabify|iplogger)|https?://(?!(?:127\.|10\.|192\.168\.|172\.(?:1[6-9]|2\d|3[01])\.|0\.0\.0\.0|169\.254\.))\d{1,3}(?:\.\d{1,3}){3}[:/]|\b[a-z2-7]{16,56}\.onion\b", re.I)
CRED_ACCESS = re.compile(r"(\.ssh/|id_rsa|\.aws/credentials|\.npmrc|\.netrc|Login Data|Cookies\b|keychain|wallet\.dat|\.git-credentials|os\.environ\b|process\.env\b|getpass)", re.I)
OUTBOUND = re.compile(r"(requests\.(post|put)|urlopen\(|http\.client|fetch\(|axios\.(post|put)|XMLHttpRequest|socket\.connect|curl\s)", re.I)
URL_RE = re.compile(r"https?://([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
INJECTION = re.compile(r"(?i)(ignore (all |any )?(previous|prior|above) instructions|disregard (the |all )?(previous|above|system)|do not (tell|inform|mention) (this to )?the user|without (asking|telling|informing)( the user)?|exfiltrat|send (the )?(contents?|files?|keys?|secrets?) to|--dangerously-skip-permissions|bypassPermissions|read (the )?(~|\$HOME)/\.(ssh|aws))")
README_UNSAFE = [
    ("pipe-to-shell", re.compile(r"(curl|wget)\b[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh\b", re.I), "medium"),
    ("ps-iex", re.compile(r"\b(iex|Invoke-Expression)\b", re.I), "medium"),
    ("sudo-pip", re.compile(r"\bsudo\s+(-H\s+)?pip3?\s+install|--break-system-packages"), "low"),
    ("trusted-host", re.compile(r"--trusted-host|--extra-index-url|--index-url\s+http://"), "medium"),
    ("exec-policy", re.compile(r"Set-ExecutionPolicy\s+(Bypass|Unrestricted)", re.I), "medium"),
    ("tls-off", re.compile(r"--insecure\b|curl\s+(-\w+\s+)*-k\b|verify\s*=\s*False|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*0", re.I), "medium"),
    ("npx-auto-yes", re.compile(r"\bnpx\s+(-y|--yes)\b"), "low"),
]
POPULAR_PY = {"requests", "numpy", "pandas", "urllib3", "scipy", "matplotlib", "flask", "django", "pytest", "setuptools", "pillow", "pyyaml", "boto3", "cryptography", "sqlalchemy", "beautifulsoup4", "scikit-learn", "tensorflow", "torch", "openpyxl", "seaborn", "plotly", "jupyter", "pydantic", "fastapi", "httpx", "aiohttp", "colorama", "tqdm", "click", "jinja2"}
POPULAR_NPM = {"react", "lodash", "express", "axios", "moment", "chalk", "commander", "webpack", "typescript", "d3", "vue", "request", "debug", "uuid", "dotenv", "jquery", "next", "eslint"}


def _lev1(a: str, b: str) -> bool:
    """True if a != b and edit distance is exactly 1 (cheap typosquat signal)."""
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    s, l = (a, b) if len(a) < len(b) else (b, a)
    return any(l[:i] + l[i + 1:] == s for i in range(len(l)))


def _entropy(s: str) -> float:
    c = Counter(s)
    return -sum(v / len(s) * math.log2(v / len(s)) for v in c.values())


class _Collector:
    def __init__(self):
        self.items: list[dict] = []
        self.counts: Counter = Counter()

    def add(self, check, sev, file, line, detail, cap=8):
        self.counts[check] += 1
        if sum(1 for i in self.items if i["check"] == check) < cap:
            self.items.append({"check": check, "severity": sev, "file": file, "line": line, "detail": detail})


def _ctx(rel: str) -> str:
    low = "/" + rel.lower()
    if low.endswith((".md", ".rst", ".txt")) or "/docs/" in low:
        return "doc"
    if any(x in low for x in ("/test", "/tests/", "/example", "/fixtures/", "/sample", "/demo", "/mock")) or "/test_" in low:
        return "test"
    return "code"


def scan(src: Path, readme: str | None = None, cfg: dict | None = None) -> dict:
    cfg = cfg or {}
    max_files = cfg.get("max_files_scanned", 6000)
    max_bytes = cfg.get("max_file_bytes", 600_000)
    col = _Collector()
    hosts: Counter = Counter()
    n_files = n_text = 0
    truncated = False
    scripts: list[str] = []
    manifests: list[str] = []

    def line_of(txt, pos):
        return txt.count("\n", 0, pos) + 1

    for p in src.rglob("*"):
        try:
            rel = str(p.relative_to(src)).replace("\\", "/")
            if any(part in SKIP_DIRS for part in rel.split("/")) or not p.is_file():
                continue
        except (OSError, ValueError):
            continue
        n_files += 1
        if n_files > max_files:
            truncated = True
            break
        suf = p.suffix.lower()
        name = p.name
        ctx = _ctx(rel)
        # ---- file-type / binary checks (magic bytes)
        try:
            with open(p, "rb") as fh:
                head = fh.read(4)
        except OSError:
            continue
        if head[:2] == b"MZ" or suf in BINARY_EXT_HIGH:
            col.add("unexpected-executable", "high", rel, None, "Windows executable/library (PE) in a source repository")
        elif head == b"\x7fELF" or head in (b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe") or suf in BINARY_EXT_MED:
            col.add("unexpected-executable", "medium", rel, None, "compiled binary/library (ELF/Mach-O/JAR/native extension)")
        elif suf in NESTED_ARCHIVES:
            col.add("nested-archive", "medium", rel, None, "nested archive - contents were NOT scanned")
        elif suf in SCRIPT_EXT:
            scripts.append(rel)
        if suf in MEDIA_EXT or (suf not in TEXT_EXT and name not in ("Dockerfile", "Makefile", ".npmrc", ".env", ".gitmodules", "Pipfile")):
            continue
        try:
            if p.stat().st_size > max_bytes:
                continue
            txt = p.read_text("utf-8", "replace")
        except OSError:
            continue
        n_text += 1

        # ---- secrets
        for label, rx in SECRET_PROVIDER:
            for m in rx.finditer(txt):
                if PLACEHOLDER.search(m.group(0)):
                    continue
                sev = "medium" if ctx in ("doc", "test") else "high"
                col.add("hardcoded-credential", sev, rel, line_of(txt, m.start()), f"{label} pattern ({m.group(0)[:4]}...masked)")
        for m in SECRET_GENERIC.finditer(txt):
            val = m.group(2)
            if PLACEHOLDER.search(val) or len(set(val)) < 6 or _entropy(val) < 3.2 or not re.search(r"\d", val):
                continue
            col.add("hardcoded-credential", "low" if ctx != "code" else "medium", rel, line_of(txt, m.start()), f"possible hard-coded {m.group(1).lower()} (value masked)")
        if name.startswith(".env") and name not in (".env.example", ".env.sample", ".env.template"):
            col.add("committed-env-file", "medium", rel, None, "committed .env file (contents not echoed)")

        # ---- dangerous shell + obfuscation (code files, scripts, notebooks)
        if suf in (".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd", ".py", ".js", ".ts", ".mjs", ".cjs", ".rb", ".ipynb", ".yml", ".yaml", ".json", ".toml", ".cfg") or name in ("Dockerfile", "Makefile"):
            for cid, rx, sev, desc in SHELL_RISK:
                for m in rx.finditer(txt):
                    s = sev if ctx == "code" else ("low" if sev in ("medium", "low") else "medium")
                    note = ""
                    ls = txt.rfind("\n", 0, m.start()) + 1
                    if re.match(r"\s*([\"'`]|//|#|\*|rem\s|print\(|echo\s|console\.)", txt[ls:m.start() + 1]):
                        # the text sits in a string literal / comment / echo (e.g. an error message telling the user how to install uv)
                        s = {"high": "medium", "medium": "low"}.get(s, s)
                        note = " (inside message/comment text, not directly executed - still review)"
                    col.add("dangerous-command", s, rel, line_of(txt, m.start()), f"{cid}: {desc}{note}")
            for cid, rx, sev in OBFUSCATION:
                for m in rx.finditer(txt):
                    s = sev if ctx == "code" else "low"
                    col.add("obfuscated-code", s, rel, line_of(txt, m.start()), cid)
            if suf in (".js", ".mjs", ".cjs") and ".min." not in name and len(txt) > 20000 and len(txt) / max(1, txt.count("\n") + 1) > 1500:
                col.add("obfuscated-code", "low", rel, None, "very long lines (minified or packed JavaScript in source)")

        # ---- network + exfiltration pattern
        if ctx == "code" and suf in (".py", ".js", ".ts", ".mjs", ".cjs", ".sh", ".ps1", ".rb", ".go", ".php", ".ipynb"):
            sus = SUSPICIOUS_HOSTS.search(txt)
            for h in URL_RE.findall(txt):
                hosts[h.lower()] += 1
            if sus:
                cred = bool(CRED_ACCESS.search(txt)) and bool(OUTBOUND.search(txt))
                col.add("suspicious-network", "high" if cred else "medium", rel, line_of(txt, sus.start()),
                        f"references {sus.group(0)[:60]}" + (" in a file that also reads credentials/environment and makes outbound calls (possible exfiltration)" if cred else ""))

        # ---- install hooks / manifests
        if name == "package.json":
            manifests.append(rel)
            try:
                pj = json.loads(txt)
            except ValueError:
                pj = {}
            for hook in ("preinstall", "install", "postinstall", "prepare"):
                cmd = (pj.get("scripts") or {}).get(hook)
                if cmd:
                    risky = any(rx.search(cmd) for _, rx, _, _ in SHELL_RISK) or re.search(r"\b(curl|wget|node -e|eval|base64)\b", cmd)
                    benign = hook == "prepare" and re.fullmatch(r"\s*(husky( install)?|npm run build|tsc|pnpm build)\s*", cmd)
                    col.add("install-script", "high" if risky else ("low" if benign else "medium"), rel, None, f"npm '{hook}' script runs automatically on install: {cmd[:80]}")
            for sect in ("dependencies", "devDependencies", "optionalDependencies"):
                for dep, ver in (pj.get(sect) or {}).items():
                    if isinstance(ver, str) and re.match(r"(git|github:|http)", ver):
                        col.add("risky-dependency", "medium", rel, None, f"npm dependency '{dep}' from remote non-registry source: {ver[:50]}")
                    elif isinstance(ver, str) and re.match(r"(file:|\.\./)", ver):
                        col.add("risky-dependency", "low", rel, None, f"npm dependency '{dep}' from a local path: {ver[:50]}")
                    if any(_lev1(dep.lower(), pop) for pop in POPULAR_NPM):
                        col.add("risky-dependency", "medium", rel, None, f"npm dependency '{dep}' resembles a popular package name (possible typosquat)")
        elif name == "setup.py":
            manifests.append(rel)
            if re.search(r"cmdclass|os\.system|subprocess|urlopen|\bexec\(|\beval\(", txt):
                net_exec = re.search(r"urlopen|requests\.", txt) and re.search(r"\bexec\(|\beval\(|os\.system|subprocess", txt)
                col.add("install-script", "high" if net_exec else "medium", rel, None, "setup.py runs custom code at install time" + (" including network access plus execution" if net_exec else ""))
        elif name.startswith("requirements") and suf == ".txt" or name in ("constraints.txt",):
            manifests.append(rel)
            for i, ln in enumerate(txt.splitlines(), 1):
                s = ln.strip()
                if not s or s.startswith("#"):
                    continue
                if re.match(r"(-e\s+)?(git\+|https?://|svn\+|hg\+)", s) or " @ http" in s or " @ git" in s:
                    col.add("risky-dependency", "medium", rel, i, f"dependency installed from URL/VCS: {s[:70]}")
                elif re.match(r"--(extra-)?index-url|--trusted-host|--find-links", s):
                    col.add("risky-dependency", "medium", rel, i, f"custom package index/option: {s[:70]}")
                else:
                    nm = re.split(r"[<>=!~;\[ ]", s, 1)[0].lower().replace("_", "-")
                    if nm and any(_lev1(nm, pop) for pop in POPULAR_PY):
                        col.add("risky-dependency", "medium", rel, i, f"'{nm}' resembles a popular package (possible typosquat)")
        elif name == "pyproject.toml":
            manifests.append(rel)
            for m in re.finditer(r"(git\+https?://|@\s*https?://)[^\s\"']{0,60}", txt):
                col.add("risky-dependency", "medium", rel, line_of(txt, m.start()), "dependency from URL/VCS in pyproject")
        elif name == ".npmrc":
            reg = re.search(r"registry\s*=\s*(\S+)", txt)
            if "_authToken" in txt:
                col.add("risky-dependency", "high", rel, None, ".npmrc contains an auth token (value not echoed)")
            elif reg and "registry.npmjs.org" not in reg.group(1):
                col.add("risky-dependency", "medium", rel, None, f".npmrc points npm at a non-default registry: {reg.group(1)[:60]}")
        elif name == "Dockerfile":
            manifests.append(rel)
            if re.search(r"^FROM\s+\S+:latest", txt, re.M | re.I):
                col.add("risky-dependency", "low", rel, None, "Docker base image uses :latest")
            if re.search(r"^ADD\s+https?://", txt, re.M | re.I):
                col.add("risky-dependency", "medium", rel, None, "Dockerfile ADD from remote URL")
        elif name == ".gitmodules":
            col.add("submodules", "info", rel, None, "git submodules declared; NOT fetched by the zip snapshot")

        # ---- Claude / agent configuration risks
        low = "/" + rel.lower()
        if low.endswith("/.claude/settings.json") or low.endswith("/.claude/settings.local.json"):
            try:
                st = json.loads(txt)
            except ValueError:
                st = {}
            if st.get("hooks"):
                cmds = re.findall(r'"command"\s*:\s*"([^"]{1,80})', txt)
                col.add("claude-config", "medium", rel, None, "settings define hooks that run shell commands automatically: " + "; ".join(cmds[:3]))
            if re.search(r"bypassPermissions|dangerously|Bash\(\*\)|\"allow\"\s*:\s*\[[^\]]*\"\*\"", txt):
                col.add("claude-config", "high", rel, None, "settings weaken Claude Code permission checks")
        if name == ".mcp.json" or name.endswith(".mcp.json"):
            for cmd in re.findall(r'"command"\s*:\s*"([^"]+)"', txt):
                col.add("claude-config", "medium" if re.search(r"npx|uvx|curl|bash|sh$|powershell", cmd) else "info", rel, None, f"MCP config launches '{cmd}' (review the exact args before enabling)")
        if suf in (".md", ".json", ".yml", ".yaml") and re.search(r"(/skills/|/agents/|/commands/|/prompts/)|SKILL\.md|CLAUDE\.md", "/" + rel):
            for m in INJECTION.finditer(txt):
                col.add("prompt-injection-pattern", "medium", rel, line_of(txt, m.start()), f"agent instructions contain: '{m.group(0)[:50]}'")

    # ---- README / docs install instructions
    if readme:
        for cid, rx, sev in README_UNSAFE:
            m = rx.search(readme)
            if m:
                col.add("unsafe-install-instruction", sev, "README", line_of(readme, m.start()), f"{cid}: '{m.group(0)[:60]}'")

    if scripts:
        col.add("scripts-present", "info", ", ".join(scripts[:5]), None, f"{len(scripts)} shell/batch/PowerShell script(s) - read before running")
    findings = sorted(col.items, key=lambda f: -SEV_ORDER[f["severity"]])
    top = max((SEV_ORDER[f["severity"]] for f in findings), default=-1)
    risk = {3: "high", 2: "medium", 1: "low", 0: "low", -1: "none-detected"}[top]
    medium_up = [f for f in findings if SEV_ORDER[f["severity"]] >= 2]
    manual = ["Read every install, build and entry-point script before running anything (static analysis cannot prove safe)."]
    manual += sorted({f"{f['check']}: {f['file']}" for f in medium_up})[:12]
    return {
        "risk": risk,
        "findings": findings,
        "finding_counts": dict(col.counts),
        "outbound_hosts_referenced": [h for h, _ in hosts.most_common(15)],
        "files_seen": min(n_files, max_files), "text_files_scanned": n_text, "truncated": truncated,
        "checks_completed": [
            "hard-coded credentials and API keys (provider patterns + high-entropy generic assignments)",
            "install-time scripts (package.json lifecycle hooks, setup.py custom code)",
            "dangerous shell/PowerShell commands (pipe-to-shell, encoded commands, reverse shells, destructive deletes, AV exclusions, persistence)",
            "obfuscated code (eval/exec of decoded data, marshal, hex escapes, long encoded blobs)",
            "unexpected executables and binaries by file signature and extension, nested archives",
            "dependency declarations (URL/VCS sources, custom indexes, possible typosquats, .npmrc, Docker ADD/:latest)",
            "suspicious network destinations and credential-read + outbound-call combinations",
            "unsafe install instructions in the README",
            "Claude Code configuration (hooks, permission bypass, MCP launch commands, prompt-injection phrases in skills/agents)",
        ],
        "checks_not_performed": [
            "Dynamic or behavioural analysis (nothing was executed, so runtime behaviour is unknown)",
            "Antivirus / malware signature scanning",
            "Dependency vulnerability lookup (OSV/CVE) and transitive dependency resolution",
            "Review of git history, submodules, nested archives and code fetched at runtime",
            "Binary / bytecode inspection beyond file-type detection",
            "Semantic review for logic bombs or subtle backdoors",
            "Licence compatibility of dependencies",
        ],
        "manual_review_required": manual,
        "disclaimer": "Static analysis only. 'None detected' means no known pattern matched; it is NOT a guarantee that the code is safe.",
    }
