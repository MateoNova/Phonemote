"""Update checking against the public GitHub Releases API.

Phonemote keeps its privacy promise: the only network request this module makes
is one unauthenticated ``GET`` to GitHub, at most once per ``CACHE_SECONDS``.
The result lives in memory; nothing is written to disk and no data leaves the
machine apart from that request.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
from datetime import datetime, timezone

DEFAULT_REPO = "MateoNova/Phonemote"
CACHE_SECONDS = 3600
FAIL_RETRY_SECONDS = 300
REQUEST_TIMEOUT = 5.0

_VERSION_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")


def version_tuple(text: object) -> tuple[int, ...] | None:
    """Turn "1.12" / "v1.12.0" into (1, 12) / (1, 12, 0); None if not numeric."""
    if not isinstance(text, str):
        return None
    match = _VERSION_RE.match(text.strip())
    if not match:
        return None
    return tuple(int(part) for part in match.group(1).split("."))


def compare_versions(left: str, right: str) -> int:
    """Return -1, 0 or 1 comparing two numeric versions. Raises ValueError."""
    a, b = version_tuple(left), version_tuple(right)
    if a is None or b is None:
        raise ValueError("versions must look like 1.2.3")
    length = max(len(a), len(b))
    a += (0,) * (length - len(a))
    b += (0,) * (length - len(b))
    return (a > b) - (a < b)


def fetch_latest_release(repo: str = DEFAULT_REPO,
                         timeout: float = REQUEST_TIMEOUT) -> dict:
    """GET /repos/<repo>/releases/latest; returns the fields we care about."""
    url = (os.environ.get("MANDO_UPDATE_URL")
           or f"https://api.github.com/repos/{repo}/releases/latest")
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/vnd.github+json",
            "User-Agent": "Phonemote-update-check",
        },
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("unexpected GitHub response")
    return {
        "tag": str(payload.get("tag_name") or ""),
        "url": str(payload.get("html_url") or ""),
        "published_at": str(payload.get("published_at") or ""),
        "prerelease": bool(payload.get("prerelease")),
    }


def _now_iso() -> str:
    return (datetime.now(timezone.utc).isoformat(timespec="seconds")
            .replace("+00:00", "Z"))


class UpdateChecker:
    """Thread-safe, cached update check. Failures are retried after a while."""

    def __init__(self, current: str, repo: str = DEFAULT_REPO,
                 enabled: bool = True, fetcher=None) -> None:
        self.current = current
        self.repo = repo
        self.enabled = enabled
        self._fetcher = fetcher or fetch_latest_release
        self._lock = threading.Lock()
        self._latest = ""
        self._url = ""
        self._published_at = ""
        self._checked_at: float | None = None
        self._error: str | None = None
        self.available = False

    # -- read-only view --------------------------------------------------
    @property
    def checked_at(self) -> float | None:
        with self._lock:
            return self._checked_at

    def snapshot(self) -> dict:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> dict:
        return {
            "enabled": self.enabled,
            "current": self.current,
            "latest": self._latest or None,
            "available": bool(self.available),
            "url": self._url or None,
            "published_at": self._published_at or None,
            "checked_at": (_now_iso() if self._checked_at else None),
            "error": self._error,
        }

    # -- the actual check ------------------------------------------------
    def check(self, force: bool = False) -> dict:
        """Return a snapshot, asking GitHub only when the cache is stale."""
        with self._lock:
            if not self.enabled:
                self._error = None
                return self._snapshot_locked()

            now = time.time()
            if self._checked_at is not None and not force:
                ttl = FAIL_RETRY_SECONDS if self._error else CACHE_SECONDS
                if now - self._checked_at < ttl:
                    return self._snapshot_locked()

            try:
                release = self._fetcher(self.repo)
                latest = str(release.get("tag") or "").strip()
                if version_tuple(latest) is None:
                    raise ValueError("release has no numeric tag")
                self._latest = latest.lstrip("vV")
                self._url = str(release.get("url") or "")
                self._published_at = str(release.get("published_at") or "")
                self.available = compare_versions(self._latest, self.current) > 0
                self._error = None
            except Exception as exc:  # noqa: BLE001 - offline / rate limit / bad reply
                self._error = type(exc).__name__
                self.available = False
            finally:
                self._checked_at = time.time()
            return self._snapshot_locked()
