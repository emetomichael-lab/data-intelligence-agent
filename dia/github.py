"""GitHub access: Search API, raw README fetch, releases, Trending, zip download.

Stdlib only. Handles retries with exponential backoff, primary/secondary rate
limits (honours Retry-After and X-RateLimit-Reset), and never sends the token
to any host other than the configured API host."""
from __future__ import annotations

import json
import logging
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

log = logging.getLogger("dia")

NAME_RE = re.compile(r"^[A-Za-z0-9_.-]{1,100}$")


class GitHubError(Exception):
    pass


class NotFound(GitHubError):
    pass


class RateLimited(GitHubError):
    """Raised when the required wait exceeds max_rate_limit_wait_s."""


class GitHubClient:
    def __init__(self, cfg: dict, token: str | None = None, sleep=time.sleep, opener=None):
        g = cfg["github"]
        self.api_base = g["api_base"].rstrip("/")
        self.api_host = urlparse(self.api_base).netloc
        self.token = token
        self.timeout = g["timeout_s"]
        self.max_retries = g["max_retries"]
        self.max_wait = g["max_rate_limit_wait_s"]
        self.ua = g["user_agent"]
        self.search_delay = g["search_delay_auth_s"] if token else g["search_delay_unauth_s"]
        self.per_page = g["per_page"]
        self._sleep = sleep
        self._open = opener or urllib.request.urlopen
        self._last_search = 0.0
        self.requests_made = 0

    # ------------------------------------------------------------------ core
    def _headers(self, url: str, accept: str) -> dict:
        h = {"User-Agent": self.ua, "Accept": accept}
        if self.token and urlparse(url).netloc == self.api_host:
            h["Authorization"] = f"Bearer {self.token}"
            h["X-GitHub-Api-Version"] = "2022-11-28"
        return h

    def _wait_seconds(self, err: urllib.error.HTTPError) -> float | None:
        """Seconds to wait if this response is a rate-limit response, else None."""
        h = err.headers or {}
        if err.code not in (403, 429):
            return None
        if h.get("Retry-After"):
            try:
                return float(h["Retry-After"]) + 1
            except ValueError:
                return 30.0
        if h.get("X-RateLimit-Remaining") == "0" and h.get("X-RateLimit-Reset"):
            return max(0.0, float(h["X-RateLimit-Reset"]) - time.time()) + 1
        if err.code == 429:
            return 30.0
        return None  # a plain 403 (e.g. forbidden) is not a rate limit

    def request(self, url: str, accept: str = "application/vnd.github+json",
                max_bytes: int | None = None) -> tuple[bytes, dict]:
        attempt = 0
        while True:
            attempt += 1
            self.requests_made += 1
            req = urllib.request.Request(url, headers=self._headers(url, accept))
            try:
                with self._open(req, timeout=self.timeout) as resp:
                    body = resp.read(max_bytes + 1) if max_bytes else resp.read()
                    if max_bytes and len(body) > max_bytes:
                        raise GitHubError(f"response exceeded {max_bytes} bytes: {url}")
                    return body, dict(resp.headers)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    raise NotFound(url) from e
                wait = self._wait_seconds(e)
                if wait is not None:
                    if wait > self.max_wait:
                        raise RateLimited(f"rate limited; would need to wait {wait:.0f}s") from e
                    log.warning("Rate limited (HTTP %s). Waiting %.0fs", e.code, wait)
                    self._sleep(wait)
                    continue
                if e.code >= 500 and attempt <= self.max_retries:
                    delay = min(2 ** attempt, 30)
                    log.warning("HTTP %s from %s; retry %d in %ds", e.code, url, attempt, delay)
                    self._sleep(delay)
                    continue
                raise GitHubError(f"HTTP {e.code} for {url}") from e
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                if attempt <= self.max_retries:
                    delay = min(2 ** attempt, 30)
                    log.warning("Network error (%s); retry %d in %ds", e, attempt, delay)
                    self._sleep(delay)
                    continue
                raise GitHubError(f"network error for {url}: {e}") from e

    def get_json(self, path: str, params: dict | None = None):
        url = self.api_base + path
        if params:
            url += "?" + urllib.parse.urlencode(params)
        body, headers = self.request(url)
        return json.loads(body.decode("utf-8")), headers

    # ---------------------------------------------------------------- search
    def search_repos(self, query: str, sort: str = "updated") -> list[dict]:
        gap = self.search_delay - (time.monotonic() - self._last_search)
        if gap > 0:
            self._sleep(gap)
        self._last_search = time.monotonic()
        data, headers = self.get_json(
            "/search/repositories",
            {"q": query, "sort": sort, "order": "desc", "per_page": self.per_page},
        )
        if headers.get("X-RateLimit-Remaining") == "0":
            log.info("Search quota exhausted; next call will wait for reset")
        return data.get("items", [])

    def get_repo(self, full_name: str) -> dict:
        try:
            data, _ = self.get_json(f"/repos/{full_name}")
            return data
        except RateLimited:
            # the core quota is separate from the search quota: fall back to a search for this exact repository
            if not NAME_RE.match(full_name.split("/")[0]) or not NAME_RE.match(full_name.split("/")[-1]):
                raise
            for item in self.search_repos(f"repo:{full_name}"):
                if item["full_name"].lower() == full_name.lower():
                    return item
            raise NotFound(full_name)

    def latest_release(self, full_name: str) -> dict | None:
        try:
            data, _ = self.get_json(f"/repos/{full_name}/releases/latest")
            return data
        except NotFound:
            return None

    # ----------------------------------------------------- unmetered raw files
    def raw_file(self, full_name: str, branch: str, names: list[str], max_bytes=1_000_000) -> tuple[str, str] | None:
        for name in names:
            url = f"https://raw.githubusercontent.com/{full_name}/{urllib.parse.quote(branch)}/{name}"
            try:
                body, _ = self.request(url, accept="text/plain", max_bytes=max_bytes)
                return name, body.decode("utf-8", errors="replace")
            except NotFound:
                continue
            except RateLimited:
                raise
            except GitHubError as e:  # oversized or transient: treat this file as unavailable
                log.warning("skipping %s: %s", name, e)
                continue
        return None

    def readme(self, full_name: str, branch: str) -> str | None:
        got = self.raw_file(full_name, branch, ["README.md", "readme.md", "README.rst", "README.MD", "README", "Readme.md"])
        return got[1] if got else None

    def has_file(self, full_name: str, branch: str, names: list[str]) -> bool:
        return self.raw_file(full_name, branch, names, max_bytes=50_000) is not None

    # -------------------------------------------------------------- trending
    def trending(self, language: str = "", since: str = "daily") -> list[dict]:
        """Scrape github.com/trending (no official API). Returns [{full_name, description}]."""
        url = "https://github.com/trending" + (f"/{urllib.parse.quote(language)}" if language else "") + f"?since={since}"
        body, _ = self.request(url, accept="text/html", max_bytes=2_000_000)
        return parse_trending(body.decode("utf-8", errors="replace"))

    # -------------------------------------------------------------- download
    def download_zip(self, owner: str, repo: str, branch: str, dest: Path, max_bytes: int) -> int:
        if not (NAME_RE.match(owner) and NAME_RE.match(repo)):
            raise GitHubError(f"refusing suspicious repo name {owner}/{repo}")
        url = f"https://codeload.github.com/{owner}/{repo}/zip/refs/heads/{urllib.parse.quote(branch)}"
        body, _ = self.request(url, accept="application/zip", max_bytes=max_bytes)
        dest.write_bytes(body)
        return len(body)


def parse_trending(html: str) -> list[dict]:
    out = []
    for block in re.split(r'<article class="Box-row"', html)[1:]:
        m = re.search(r'<h2[^>]*>\s*<a[^>]*href="/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)"', block)
        if not m:
            continue
        d = re.search(r'<p[^>]*class="[^"]*col-9[^"]*"[^>]*>(.*?)</p>', block, re.S)
        desc = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", d.group(1))).strip() if d else ""
        out.append({"full_name": m.group(1), "description": desc})
    return out
