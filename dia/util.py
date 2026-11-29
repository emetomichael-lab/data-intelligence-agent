"""Shared helpers: time handling, logging with secret redaction, slugs."""
from __future__ import annotations

import logging
import logging.handlers
import re
from datetime import datetime, timezone
from pathlib import Path

_SECRET_PATTERNS = [
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?i)(bearer|token)\s+[A-Za-z0-9_\-\.]{16,}"),
]


def redact(text: str) -> str:
    for pat in _SECRET_PATTERNS:
        text = pat.sub("[REDACTED]", text)
    return text


class RedactingFilter(logging.Filter):
    """Guarantees credentials can never reach a log file or the console."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact(record.getMessage())
        record.args = ()
        return True


# Control characters (ESC, BEL, CR, backspace, C1 controls) and bidirectional overrides: text taken from GitHub (descriptions, READMEs,
# file names) is untrusted and could otherwise rewrite the terminal or disguise what is shown. Letters, digits, punctuation, accents,
# emoji and ordinary spaces are untouched.
_UNSAFE_CODEPOINTS = (*range(0x00, 0x09), *range(0x0B, 0x20), *range(0x7F, 0xA0),   # C0 and C1 control characters (tab and newline are handled by one_line)
                      0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A))   # bidirectional marks, embeddings/overrides and isolates
_UNSAFE_TEXT = re.compile("[" + "".join(map(chr, _UNSAFE_CODEPOINTS)) + "]")


def safe_text(value, one_line: bool = True) -> str:
    """Make untrusted text safe to print or to write into a Markdown report."""
    s = "" if value is None else str(value)
    if one_line:
        s = re.sub(r"[\r\n\t]+", " ", s)
    return _UNSAFE_TEXT.sub("", s)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def parse_iso(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def iso(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def days_since(value: str | None, now: datetime | None = None) -> float | None:
    dt = parse_iso(value)
    if dt is None:
        return None
    return ((now or utcnow()) - dt).total_seconds() / 86400.0


def slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", text).strip("-") or "x"


def setup_logging(log_dir: Path, name: str = "dia", verbose: bool = False) -> logging.Logger:
    log_dir.mkdir(parents=True, exist_ok=True)
    logger = logging.getLogger(name)
    logger.setLevel(logging.DEBUG)
    logger.handlers.clear()
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s")
    fh = logging.handlers.RotatingFileHandler(
        log_dir / "agent.log", maxBytes=2_000_000, backupCount=10, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    fh.addFilter(RedactingFilter())
    fh.setLevel(logging.DEBUG)
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    ch.addFilter(RedactingFilter())
    ch.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.addHandler(fh)
    logger.addHandler(ch)
    logger.propagate = False
    return logger
