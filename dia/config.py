"""Configuration loading. config.json is the default; config.local.json overrides
(deep-merged, git-ignored). Secrets come from environment variables or an
optional git-ignored configuration/.env file - never from config.json."""
from __future__ import annotations

import json
import os
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parent.parent


def deep_merge(base: dict, over: dict) -> dict:
    out = dict(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_dotenv(path: Path) -> None:
    """Minimal KEY=VALUE loader. Existing environment variables win."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, val = line.partition("=")
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def resolve_root() -> Path:
    return Path(os.environ.get("DIA_ROOT", DEFAULT_ROOT)).resolve()


def load_config(root: Path) -> dict:
    cfg_dir = root / "configuration"
    load_dotenv(cfg_dir / ".env")
    cfg = json.loads((cfg_dir / "config.json").read_text(encoding="utf-8"))
    local = cfg_dir / "config.local.json"
    if local.is_file():
        cfg = deep_merge(cfg, json.loads(local.read_text(encoding="utf-8")))
    # operational overrides (used by CI smoke tests and manual workflow runs)
    if os.environ.get("DIA_MAX_QUERIES"):
        cfg["discovery"]["max_queries_per_run"] = cfg["discovery"]["max_queries_authenticated"] = int(os.environ["DIA_MAX_QUERIES"])
    if os.environ.get("DIA_MAX_DOWNLOADS"):
        cfg["evaluation"]["max_downloads_per_run"] = int(os.environ["DIA_MAX_DOWNLOADS"])
    # review = qualifying repositories wait for your approval (default, local use); auto = download them (GitHub Actions workflow sets this)
    if os.environ.get("DIA_DOWNLOAD_MODE"):
        cfg["evaluation"]["download_mode"] = os.environ["DIA_DOWNLOAD_MODE"].strip().lower()
    if cfg["evaluation"].get("download_mode") not in ("review", "auto"):
        raise ValueError("evaluation.download_mode (or DIA_DOWNLOAD_MODE) must be 'review' or 'auto', got %r" % cfg["evaluation"].get("download_mode"))
    return cfg


def get_token(cfg: dict) -> str | None:
    return os.environ.get(cfg["github"].get("token_env", "GITHUB_TOKEN")) or None
