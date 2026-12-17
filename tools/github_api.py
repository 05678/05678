"""A small read-only GitHub API client (standard library only).

Every request is a GET or a GraphQL query, so retrying is safe. Each owner
(the account and every featured organization) may have its own token: in CI
these are GitHub App installation tokens, locally one `gh` token serves all.
"""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request

API = "https://api.github.com"
TIMEOUT = 30          # seconds per request
RETRIES = 3           # after the first attempt
RETRY_STATUS = {502, 503, 504}
MAX_PAGES = 20        # 100 items each: a hard bound on any listing


class ApiError(Exception):
    pass


class Client:
    def __init__(self, token: str, *, sleep=time.sleep, opener=urllib.request.urlopen):
        self._token = token
        self._sleep = sleep
        self._open = opener

    def _request(self, url: str, *, body: bytes | None = None, accept: str = "application/vnd.github+json") -> bytes:
        headers = {"Authorization": f"Bearer {self._token}", "Accept": accept,
                   "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "profile-stats"}
        if body is not None:
            headers["Content-Type"] = "application/json"
        delay = 2.0
        for attempt in range(RETRIES + 1):
            req = urllib.request.Request(url, data=body, headers=headers, method="POST" if body else "GET")
            try:
                with self._open(req, timeout=TIMEOUT) as resp:
                    return resp.read()
            except urllib.error.HTTPError as exc:
                if exc.code in RETRY_STATUS and attempt < RETRIES:
                    self._sleep(delay)
                    delay *= 2
                    continue
                # Only the path: a query string or body could carry private names into a log.
                raise ApiError(f"HTTP {exc.code} for {urllib.parse.urlsplit(url).path}") from None
            except (urllib.error.URLError, TimeoutError) as exc:
                if attempt < RETRIES:
                    self._sleep(delay)
                    delay *= 2
                    continue
                raise ApiError(f"network error for {urllib.parse.urlsplit(url).path}: "
                               f"{type(exc).__name__}") from None
        raise ApiError("unreachable")  # pragma: no cover

    def get(self, path: str) -> object:
        return json.loads(self._request(f"{API}/{path.lstrip('/')}"))

    def get_raw(self, path: str) -> bytes:
        return self._request(f"{API}/{path.lstrip('/')}", accept="application/vnd.github.raw+json")

    def get_url(self, url: str) -> bytes:
        """A public URL outside the API (avatars), without the token."""
        req = urllib.request.Request(url, headers={"User-Agent": "profile-stats"})
        with self._open(req, timeout=TIMEOUT) as resp:
            return resp.read()

    def paginate(self, path: str, key: str | None = None) -> list:
        """Every page of a listing (bounded by MAX_PAGES)."""
        out: list = []
        sep = "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            data = self.get(f"{path}{sep}per_page=100&page={page}")
            items = data[key] if key else data  # type: ignore[index]
            out.extend(items)
            if len(items) < 100:
                return out
        raise ApiError(f"more than {MAX_PAGES} pages for {path.split('?')[0]}")

    def graphql(self, query: str, variables: dict | None = None) -> dict:
        body = json.dumps({"query": query, "variables": variables or {}}).encode()
        result = json.loads(self._request(f"{API}/graphql", body=body))
        if result.get("errors"):
            kinds = sorted({e.get("type", "ERROR") for e in result["errors"]})
            raise ApiError(f"GraphQL errors: {', '.join(kinds)}")
        return result["data"]
