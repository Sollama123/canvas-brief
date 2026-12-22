from __future__ import annotations

import http.client
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Tuple

from . import __version__

USER_AGENT = "canvas-brief/{} (local personal study planner)".format(__version__)
MAX_ATTEMPTS = 4
MAX_PAGES = 200


class CanvasError(Exception):
    """``status`` is the HTTP status, or 0 when Canvas never answered usefully."""

    def __init__(self, status: int, message: str, url: str = "") -> None:
        super().__init__(message)
        self.status = status
        self.message = message
        self.url = url


def _origin(url: str) -> Tuple[str, str]:
    parts = urllib.parse.urlsplit(url)
    return parts.scheme, parts.netloc.lower()


class _SameSiteRedirects(urllib.request.HTTPRedirectHandler):
    """urllib re-sends the Authorization header wherever a redirect points, so never leave Canvas."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # type: ignore[no-untyped-def]
        if _origin(newurl) != _origin(req.full_url):
            raise CanvasError(
                0,
                "That address sends visitors on to {}. Use your school's own Canvas "
                "address instead.".format(urllib.parse.urlsplit(newurl).netloc or "another site"),
                req.full_url,
            )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Canvas:
    """Minimal read-only client for the Canvas LMS REST API.

    Security note: Canvas personal access tokens inherit the full permissions of
    the account that created them. There is no read-only scope. So the read-only
    guarantee lives here: ``_fetch`` is the only place that opens a connection and
    it only ever sends GET. No code path in this project can submit an assignment,
    post a discussion reply, delete a file or change a grade, even by accident.
    """

    ALLOWED_METHODS = ("GET",)

    def __init__(self, base_url: str, token: str, timeout: int = 30, verbose: bool = False) -> None:
        if not base_url:
            raise CanvasError(0, "No Canvas address yet. Add it in Settings.")
        if not token:
            raise CanvasError(401, "No Canvas token on this Mac. Add one in Settings.")
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout = timeout
        self.verbose = verbose
        self.rate_remaining: Optional[float] = None
        self._opener = urllib.request.build_opener(_SameSiteRedirects)

    # ------------------------------------------------------------------ core

    def _log(self, message: str) -> None:
        if self.verbose:
            print("[canvas] " + message)

    def _url(self, path: str, params: Optional[Dict[str, Any]] = None) -> str:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        query = urllib.parse.urlencode(clean, doseq=True)
        return self.base_url + path + ("?" + query if query else "")

    def _fetch(self, url: str) -> Tuple[Any, Dict[str, str]]:
        """GET one URL as JSON, retrying throttling, server errors and dropped connections."""
        if _origin(url) != _origin(self.base_url):
            raise CanvasError(0, "Refused to send the Canvas token to another site.", url)

        last = CanvasError(0, "Canvas did not answer.", url)
        for attempt in range(MAX_ATTEMPTS):
            request = urllib.request.Request(url, method=self.ALLOWED_METHODS[0])
            request.add_header("Authorization", "Bearer " + self._token)
            request.add_header("Accept", "application/json")
            request.add_header("User-Agent", USER_AGENT)
            retry_after: Optional[str] = None
            try:
                with self._opener.open(request, timeout=self.timeout) as response:
                    headers = {k.lower(): v for k, v in response.getheaders()}
                    body = response.read()
                self._note_rate(headers)
                try:
                    return (json.loads(body.decode("utf-8")) if body else None), headers
                except ValueError:
                    raise CanvasError(
                        0,
                        "That address did not answer like Canvas. Use your school's Canvas "
                        "address, for example school.instructure.com.",
                        url,
                    )
            except urllib.error.HTTPError as exc:
                text = _read_error(exc)
                # Canvas throttles with 429, and older instances with a 403 that says so.
                throttled = exc.code == 429 or (exc.code == 403 and "rate limit" in text.lower())
                if not throttled and exc.code < 500:
                    # Canvas also answers 401 for "you may not see this"; only a refused
                    # token comes with a WWW-Authenticate header.
                    refused_token = exc.code == 401 and (
                        "WWW-Authenticate" in (exc.headers or {}) or "access token" in text.lower()
                    )
                    raise _http_error(
                        401 if refused_token else 403 if exc.code == 401 else exc.code, url
                    )
                last = CanvasError(
                    exc.code,
                    "Canvas is limiting requests. Try again in a minute."
                    if throttled
                    else "Canvas had a problem (HTTP {}). Try again later.".format(exc.code),
                    url,
                )
                retry_after = exc.headers.get("Retry-After") if exc.headers else None
            except (urllib.error.URLError, http.client.HTTPException, OSError) as exc:
                reason = getattr(exc, "reason", None) or exc
                last = CanvasError(0, "Could not reach Canvas ({}).".format(reason), url)

            if attempt < MAX_ATTEMPTS - 1:
                wait = _backoff(retry_after, attempt)
                self._log("retrying in {:.1f}s: {}".format(wait, last))
                time.sleep(wait)
        raise last

    def _note_rate(self, headers: Dict[str, str]) -> None:
        """Canvas sends fractional numbers here, e.g. "599.48"."""
        try:
            self.rate_remaining = float(headers["x-rate-limit-remaining"])
        except (KeyError, ValueError):
            return
        if self.rate_remaining < 100:
            time.sleep(0.5)  # the quota refills quickly; easing off beats being refused

    def _paginate(self, path: str, params: Optional[Dict[str, Any]] = None) -> Iterator[Any]:
        """Every item of a list endpoint, following Canvas' Link headers.

        Raises instead of returning a short list: the caller deletes what Canvas no
        longer lists, so "part of the answer" must never look like "the answer".
        """
        url: Optional[str] = self._url(path, {"per_page": "100", **(params or {})})
        for _ in range(MAX_PAGES):
            data, headers = self._fetch(str(url))
            if not isinstance(data, list):
                raise CanvasError(0, "Canvas sent something other than a list.", str(url))
            yield from data
            url = _next_link(headers.get("link", ""))
            if not url:
                return
        raise CanvasError(0, "Canvas kept sending more pages than expected.", str(url))

    # -------------------------------------------------------------- endpoints

    def self_user(self) -> Dict[str, Any]:
        data, _ = self._fetch(self._url("/api/v1/users/self"))
        if not isinstance(data, dict) or data.get("id") is None:
            raise CanvasError(0, "That address did not answer like Canvas.")
        return data

    def courses(self) -> List[Dict[str, Any]]:
        """Active courses with grades if the school allows it."""
        try:
            return list(
                self._paginate(
                    "/api/v1/courses",
                    {"enrollment_state": "active", "include[]": ["total_scores", "term"]},
                )
            )
        except CanvasError as exc:
            if exc.status != 403:
                raise
            # Some schools block grade includes; fall back to the bare list.
            return list(self._paginate("/api/v1/courses", {"enrollment_state": "active"}))

    def planner_items(self, start_date: str, end_date: str) -> List[Dict[str, Any]]:
        """The student's own dated feed: graded work, personal to-dos, calendar events."""
        return list(
            self._paginate(
                "/api/v1/planner/items", {"start_date": start_date, "end_date": end_date}
            )
        )

    def missing_submissions(self) -> List[Dict[str, Any]]:
        return list(self._paginate("/api/v1/users/self/missing_submissions"))

    def assignments(self, course_id: Any) -> List[Dict[str, Any]]:
        return list(
            self._paginate(
                "/api/v1/courses/{}/assignments".format(
                    urllib.parse.quote(str(course_id), safe="~")
                ),
                {"include[]": ["submission"], "order_by": "due_at"},
            )
        )


# --------------------------------------------------------------------- helpers


def _read_error(exc: urllib.error.HTTPError) -> str:
    with exc:
        try:
            return exc.read().decode("utf-8", errors="replace")
        except (OSError, http.client.HTTPException):
            return ""


def _http_error(status: int, url: str) -> CanvasError:
    if status == 401:
        message = (
            "Canvas rejected the token. It has probably expired or been deleted. "
            "Make a new one in Canvas > Account > Settings."
        )
    elif status == 403:
        message = "Canvas refused this request. Your school may limit what students can read."
    elif status == 404:
        message = "Canvas has nothing at that address."
    else:
        message = "Canvas refused the request (HTTP {}).".format(status)
    return CanvasError(status, message, url)


def _next_link(link_header: str) -> Optional[str]:
    """Extract the rel="next" URL from a Link header."""
    for part in (link_header or "").split(","):
        segments = part.split(";")
        if any('rel="next"' in attr.replace(" ", "") for attr in segments[1:]):
            return segments[0].strip().strip("<>")
    return None


def _backoff(retry_after: Optional[str], attempt: int) -> float:
    try:
        return max(0.0, min(30.0, float(retry_after or "")))
    except ValueError:
        # Jitter, so parallel requests that were refused together do not return together.
        return 0.75 * (2**attempt) * random.uniform(0.75, 1.25)
