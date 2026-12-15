"""Update notifications without polling every hour.

Two channels, both using plain HTTPS:

* **Push (default)**: every install keeps one long-lived subscription open to
  a public notification broker (ntfy by default, open source and
  self-hostable). The release workflow publishes one short message there
  ("v1.14") when a release is created, so the app reacts within seconds
  instead of waiting for the next hourly check.
* **Feed fallback**: if the subscription cannot be established, the app reads
  the public GitHub release feed (``/releases.atom``). Feeds carry no API
  rate limit, so this fallback is cheaper than polling the REST API.

Whatever the channel, the version announced is only used as a *hint*: the
authoritative data (tag, date, release page) is read from the GitHub feed
before anything is shown, and the "Check now" button still asks the REST API.

The only data leaving the machine is the version event (a small SUBSCRIBE/
GET to the broker) and the unauthenticated GitHub requests. Nothing about the
user, the PC or the actions performed is ever sent.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

DEFAULT_REPO = "MateoNova/Phonemote"
CACHE_SECONDS = 3600
FAIL_RETRY_SECONDS = 300
REQUEST_TIMEOUT = 5.0
PUSH_TIMEOUT = 120.0
FALLBACK_SECONDS = 900

DEFAULT_NOTIFY_SERVER = "https://ntfy.sh"
DEFAULT_NOTIFY_TOPIC = "phonemote-releases"

_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_VERSION_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")
_TITLE_VERSION_RE = re.compile(r"\bv(\d+(?:\.\d+)*)\b", re.IGNORECASE)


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


# ---------------------------------------------------------------------------
# GitHub REST API (used by the "Check now" button)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# GitHub release feed (used by the push fallback; no API rate limit)
# ---------------------------------------------------------------------------

def feed_url(repo: str = DEFAULT_REPO) -> str:
    """Return the Atom feed URL, honoring ``MANDO_UPDATE_FEED_URL``."""
    return (os.environ.get("MANDO_UPDATE_FEED_URL")
            or f"https://github.com/{repo}/releases.atom")


def parse_feed(text: str) -> dict:
    """Read the newest versioned entry from an Atom releases feed."""
    root = ET.fromstring(text)
    for entry in root.findall(f"{_ATOM_NS}entry"):
        title = (entry.findtext(f"{_ATOM_NS}title") or "").strip()
        # Feed titles look like "v1.14" or "Phonemote v1.14": find the tag.
        match = _TITLE_VERSION_RE.search(title)
        if match:
            tag = "v" + match.group(1)
        elif version_tuple(title) is not None:
            tag = title
        else:
            continue
        url = ""
        for link in entry.findall(f"{_ATOM_NS}link"):
            if link.get("rel") in (None, "alternate"):
                url = str(link.get("href") or "")
                break
        return {
            "tag": tag,
            "url": url,
            "published_at": (entry.findtext(f"{_ATOM_NS}updated") or "").strip(),
            "prerelease": False,
        }
    raise ValueError("release feed has no version entry")


def fetch_latest_feed(repo: str = DEFAULT_REPO,
                      timeout: float = REQUEST_TIMEOUT) -> dict:
    """GET the public releases.atom feed; same shape as fetch_latest_release."""
    request = urllib.request.Request(
        feed_url(repo), headers={"User-Agent": "Phonemote-update-feed"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return parse_feed(response.read().decode("utf-8", "replace"))


def _now_iso() -> str:
    """Return the current UTC time as an ISO-8601 string ending in ``Z``."""
    return (datetime.now(timezone.utc).isoformat(timespec="seconds")
            .replace("+00:00", "Z"))


class UpdateChecker:
    """Thread-safe, cached update check. Failures are retried after a while."""

    def __init__(self, current: str, repo: str = DEFAULT_REPO,
                 enabled: bool = True, fetcher=None, feed_fetcher=None) -> None:
        """Set up the checker for ``current``; injectable fetchers for tests.

        Args:
            current: The installed version to compare releases against.
            repo: GitHub ``owner/name`` whose releases are checked.
            enabled: When false, :meth:`check` reports no update is available.
            fetcher: Callable for the REST API check (defaults to
                :func:`fetch_latest_release`).
            feed_fetcher: Callable for the feed fallback (defaults to
                :func:`fetch_latest_feed`).
        """
        self.current = current
        self.repo = repo
        self.enabled = enabled
        self._fetcher = fetcher or fetch_latest_release
        self._feed_fetcher = feed_fetcher or fetch_latest_feed
        self._lock = threading.Lock()
        self._latest = ""
        self._url = ""
        self._published_at = ""
        self._source: str | None = None
        self._checked_at: float | None = None
        self._error: str | None = None
        self.available = False

    # -- read-only view --------------------------------------------------
    @property
    def checked_at(self) -> float | None:
        """Unix timestamp of the last check, or ``None`` before the first."""
        with self._lock:
            return self._checked_at

    def snapshot(self) -> dict:
        """Return a thread-safe copy of the latest check result."""
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> dict:
        """Assemble the snapshot dict; the caller must hold the lock."""
        return {
            "enabled": self.enabled,
            "current": self.current,
            "latest": self._latest or None,
            "available": bool(self.available),
            "url": self._url or None,
            "published_at": self._published_at or None,
            "checked_at": (_now_iso() if self._checked_at else None),
            "source": self._source,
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
                self._apply(self._fetcher(self.repo), "api")
            except Exception as first:  # noqa: BLE001 - offline / rate limit
                try:
                    # The feed has no rate limit; it is the cheaper fallback.
                    self._apply(self._feed_fetcher(self.repo), "feed")
                except Exception:  # noqa: BLE001 - both channels are down
                    self._error = type(first).__name__
                    self.available = False
            finally:
                self._checked_at = time.time()
            return self._snapshot_locked()

    def refresh_from_feed(self) -> dict:
        """Cheap refresh used when a push event arrives (no REST API call)."""
        with self._lock:
            if not self.enabled:
                return self._snapshot_locked()
            try:
                self._apply(self._feed_fetcher(self.repo), "feed")
            except Exception:  # noqa: BLE001 - keep the previous snapshot
                pass
            finally:
                self._checked_at = time.time()
            return self._snapshot_locked()

    def _apply(self, release: dict, source: str) -> None:
        """Store a fetched release and decide whether it beats ``current``."""
        latest = str(release.get("tag") or "").strip()
        if version_tuple(latest) is None:
            raise ValueError("release has no numeric tag")
        self._latest = latest.lstrip("vV")
        self._url = str(release.get("url") or "")
        self._published_at = str(release.get("published_at") or "")
        self._source = source
        self.available = compare_versions(self._latest, self.current) > 0
        self._error = None


# ---------------------------------------------------------------------------
# Push subscription (ntfy-compatible broker)
# ---------------------------------------------------------------------------

class PushWatcher:
    """Keep one long-lived subscription open; reconnect forever in a thread.

    ``on_message`` receives the broker message payload (for releases this is
    just the version tag, e.g. "v1.14"). ``on_fallback`` runs when the stream
    cannot be established or drops, at most every ``FALLBACK_SECONDS``.
    """

    def __init__(self, on_message, on_fallback=None, server: str | None = None,
                 topic: str | None = None, enabled: bool = True,
                 opener=None) -> None:
        """Store the broker settings; the subscription opens on ``start``.

        Args:
            on_message: Called with each broker message payload.
            on_fallback: Called (at most every ``FALLBACK_SECONDS``) when the
                stream is unavailable.
            server: ntfy-compatible broker base URL (defaults to ntfy.sh).
            topic: Broker topic name (defaults to the release topic).
            enabled: When false, :meth:`start` does nothing.
            opener: URL opener for tests (defaults to ``urlopen``).
        """
        self.on_message = on_message
        self.on_fallback = on_fallback
        self.enabled = enabled
        self.server = (server or DEFAULT_NOTIFY_SERVER).rstrip("/")
        self.topic = (topic or DEFAULT_NOTIFY_TOPIC).strip("/")
        self._opener = opener or urllib.request.urlopen
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def url(self) -> str:
        """The SSE endpoint this watcher subscribes to."""
        return f"{self.server}/{self.topic}/sse"

    def start(self) -> "PushWatcher":
        """Spawn the background listener thread and return ``self``."""
        if self.enabled and self._thread is None:
            self._thread = threading.Thread(
                target=self._run, name="phonemote-push", daemon=True)
            self._thread.start()
        return self

    def stop(self) -> None:
        """Signal the listener thread to close its connection and exit."""
        self._stop.set()

    # -- internals -------------------------------------------------------
    def _run(self) -> None:
        """Thread body: listen and reconnect forever with exponential backoff."""
        delay = 2.0
        last_fallback = 0.0
        while not self._stop.is_set():
            clean = False
            try:
                self._listen()
                clean = True
            except Exception:  # noqa: BLE001 - any network/protocol failure
                clean = False
            if self._stop.is_set():
                break
            now = time.time()
            if self.on_fallback and now - last_fallback >= FALLBACK_SECONDS:
                last_fallback = now
                try:
                    self.on_fallback()
                except Exception:  # noqa: BLE001 - fallback is best effort
                    pass
            wait = 2.0 if clean else delay
            if self._stop.wait(wait):
                break
            delay = 2.0 if clean else min(delay * 2, 300.0)

    def _listen(self) -> None:
        """Open the SSE stream and dispatch each line until it drops."""
        request = urllib.request.Request(
            self.url,
            headers={"Accept": "text/event-stream",
                     "User-Agent": "Phonemote-push"},
        )
        with self._opener(request, timeout=PUSH_TIMEOUT) as response:
            status = getattr(response, "status", 200)
            if status != 200:
                raise ConnectionError(f"broker answered {status}")
            while not self._stop.is_set():
                line = response.readline()
                if not line:
                    raise ConnectionError("subscription closed")
                self._handle_line(line)

    def _handle_line(self, raw) -> None:
        """Parse one SSE line and call ``on_message`` for valid messages."""
        if isinstance(raw, bytes):
            line = raw.decode("utf-8", "replace").strip()
        else:
            line = str(raw).strip()
        if not line.startswith("data:"):
            return
        try:
            payload = json.loads(line[5:].strip())
        except ValueError:
            return
        if not isinstance(payload, dict) or payload.get("event") != "message":
            return
        message = payload.get("message")
        if isinstance(message, str) and message.strip():
            self.on_message(message.strip())
