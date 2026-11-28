"""Safe download + extraction of repository snapshots.

Nothing is executed or installed. Archives are fetched as zip (no git hooks,
no submodules), extracted defensively (zip-slip, symlinks, zip bombs, reserved
Windows names, over-long paths) and never overwrite an existing folder."""
from __future__ import annotations

import logging
import re
import shutil
import stat
import sys
import tempfile
import zipfile
from datetime import date
from pathlib import Path, PurePosixPath

log = logging.getLogger("dia")

WIN_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}
BAD_CHARS = re.compile(r'[<>:"|?*\x00-\x1f]')


class UnsafeArchive(Exception):
    pass


def _clean_parts(name: str) -> list[str] | None:
    """Return safe path parts (top-level dir stripped), [] to skip, None if hostile."""
    name = name.replace("\\", "/")
    if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
        return None
    parts = [p for p in PurePosixPath(name).parts if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    parts = parts[1:]  # strip "<repo>-<branch>/"
    for p in parts:
        if BAD_CHARS.search(p) or p.split(".")[0].lower() in WIN_RESERVED or p.endswith((" ", ".")):
            return []
    return parts


def _long(p: Path) -> Path:
    """Windows extended-length prefix so deep workspace paths cannot silently drop files."""
    prefix = "\\\\?\\"
    if sys.platform == "win32" and not str(p).startswith(prefix):
        return Path(prefix + str(p))
    return p


def safe_extract(zip_path: Path, dest: Path, max_files: int, max_extracted: int, max_path_len: int) -> dict:
    dest.mkdir(parents=True, exist_ok=True)
    root = dest.resolve()
    stats = {"files": 0, "bytes": 0, "skipped": []}
    with zipfile.ZipFile(zip_path) as z:
        infos = z.infolist()
        if len(infos) > max_files:
            raise UnsafeArchive(f"too many entries ({len(infos)} > {max_files})")
        if sum(i.file_size for i in infos) > max_extracted:
            raise UnsafeArchive("declared uncompressed size exceeds limit")
        for info in infos:
            parts = _clean_parts(info.filename)
            if parts is None:
                raise UnsafeArchive(f"hostile path in archive: {info.filename!r}")
            if not parts or info.is_dir():
                continue
            mode = info.external_attr >> 16
            if stat.S_ISLNK(mode):
                stats["skipped"].append((info.filename, "symlink"))
                continue
            target = root.joinpath(*parts)
            if len("/".join(parts)) > max_path_len:
                stats["skipped"].append((info.filename, "path too long"))
                continue
            if root != target.resolve() and root not in target.resolve().parents:
                raise UnsafeArchive(f"path escapes destination: {info.filename!r}")
            _long(target.parent).mkdir(parents=True, exist_ok=True)
            written = 0
            with z.open(info) as src, open(_long(target), "wb") as out:
                while chunk := src.read(65536):
                    written += len(chunk)
                    stats["bytes"] += len(chunk)
                    if written > info.file_size + 1024 or stats["bytes"] > max_extracted:
                        raise UnsafeArchive("archive expands beyond declared/allowed size")
                    out.write(chunk)
            stats["files"] += 1
    if stats["files"] == 0:
        raise UnsafeArchive(f"nothing extracted ({len(stats['skipped'])} entries skipped)")
    return stats


def unique_dir(base: Path, name: str) -> Path:
    """Never overwrite: owner__repo, then owner__repo@YYYY-MM-DD, then -2, -3 ..."""
    cand = base / name
    if not cand.exists():
        return cand
    cand = base / f"{name}@{date.today().isoformat()}"
    n = 2
    while cand.exists():
        cand = base / f"{name}@{date.today().isoformat()}-{n}"
        n += 1
    return cand


def stage_repo(client, meta: dict, staging_root: Path, dl_cfg: dict) -> tuple[Path, dict]:
    """Download + safely extract into a quarantine staging folder (NOT the discoveries tree yet)."""
    owner, repo = meta["full_name"].split("/", 1)
    branch = meta.get("default_branch") or "main"
    staging_root.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f"{owner}__{repo}-"[:60], dir=staging_root))
    try:
        zpath = stage / "snapshot.zip"
        size = client.download_zip(owner, repo, branch, zpath, dl_cfg["max_zip_mb"] * 1024 * 1024)
        stats = safe_extract(zpath, stage / "source", dl_cfg["max_files"], dl_cfg["max_extracted_mb"] * 1024 * 1024, dl_cfg["max_path_len"])
        stats["zip_bytes"] = size
        zpath.unlink()
        return stage, stats
    except Exception:
        shutil.rmtree(stage, ignore_errors=True)
        raise


def promote(stage: Path, category_dir: Path, meta: dict) -> Path:
    """Move an approved staged snapshot into discoveries/<category>/ (never overwrites)."""
    owner, repo = meta["full_name"].split("/", 1)
    category_dir.mkdir(parents=True, exist_ok=True)
    final = unique_dir(category_dir, f"{owner}__{repo}")
    notice = ("This snapshot was downloaded automatically and has NOT been reviewed.\n"
              "Do not run scripts, install dependencies, or give it credentials until you have read the code.\n"
              "See _discovery/DISCOVERY.md for the evaluation and static-scan notes.\n")
    (stage / "UNTRUSTED.txt").write_text(notice, encoding="utf-8")
    (stage / "_discovery").mkdir(exist_ok=True)
    shutil.move(str(stage), str(final))
    return final


def discard(stage: Path) -> None:
    shutil.rmtree(stage, ignore_errors=True)
    if stage.exists():  # Windows long paths / read-only files
        shutil.rmtree(_long(stage), ignore_errors=True)
