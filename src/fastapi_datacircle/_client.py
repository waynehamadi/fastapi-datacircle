"""The client of Datacircle's open API: find the best GTM APIs. The API needs no key: https://api.datacircle.dev/v1
(its spec: https://api.datacircle.dev/v1/openapi.json). More at https://datacircle.dev"""

import asyncio
import json
from typing import Any, Dict, Optional, Tuple
from urllib.parse import quote

import anyio
import httpx
from fastapi import HTTPException

BASE_URL = "https://api.datacircle.dev/v1"
VERSION = "0.1.0"
USER_AGENT = f"fastapi-datacircle/{VERSION}"


class DatacircleError(HTTPException):
    """A call that failed, as FastAPI's errors are: raised in a route, FastAPI answers with its status and the API's own
    words, as 404 "no API has the slug ...". An API that fails or can't be reached is a 502, one that doesn't answer
    within the timeout a 504."""

    def __init__(self, status_code: int, detail: str, api_status: Optional[int] = None, body: Optional[Dict[str, Any]] = None,
                 headers: Optional[Dict[str, str]] = None) -> None:
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        #: The API's status, None when it didn't answer.
        self.api_status = api_status
        #: The API's JSON answer, like {"error", "slugs"} for an unknown API.
        self.body = body

    def __str__(self) -> str:
        return self.detail


def _words(response: httpx.Response, body: Any) -> str:
    if isinstance(body, dict) and isinstance(body.get("error"), str) and body["error"]:
        return body["error"]
    return f"{response.status_code} {response.reason_phrase}".strip()


class DatacircleClient:
    """The four calls of Datacircle's open API, async. No key. Each gives the API's JSON as it is; a call that fails
    raises a DatacircleError in the API's words.

    timeout: seconds a call may take, the wait on a 429 too. transport: an httpx transport, for a proxy or a test."""

    def __init__(self, *, base_url: str = BASE_URL, timeout: float = 30.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._transport = transport
        self._http: Optional[httpx.AsyncClient] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._opened = False

    async def __aenter__(self) -> "DatacircleClient":
        return self

    async def __aexit__(self, *exc_info: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Closes the client's connections. A call after it opens new ones."""
        http, self._http, self._loop, self._opened = self._http, None, None, False
        if http is not None:
            await http.aclose()

    async def list_apis(self) -> list:
        """GET /apis: every API on the sheet, in its order, with its slug, its counts and its best plan."""
        return (await self._call("/apis"))[1]

    async def best_plans(self, slug: str, *, limit: Optional[int] = None) -> dict:
        """GET /apis/{slug}/best: the API's plans, best first by score, each with its rank. limit: 1 to 50, 10 when None."""
        return (await self._call(f"/apis/{quote(slug, safe='')}/best", {"limit": limit}))[1]

    async def search_plans(self, *, api: Optional[str] = None, query: Optional[str] = None, sort: Optional[str] = None,
                           limit: Optional[int] = None, offset: Optional[int] = None) -> dict:
        """GET /plans: every plan, or an API's, or those whose provider or plan name holds every word of query.
        sort: score (the default), provider or price. limit: 1 to 50, 10 when None."""
        return (await self._call("/plans", {"api": api, "query": query, "sort": sort, "limit": limit, "offset": offset}))[1]

    async def provider(self, slug: str, *, plans: Optional[str] = None) -> dict:
        """GET /providers/{slug}: one provider on each API it sells, with its rank there. plans: all (the default),
        best (its best plan on each API alone) or none (the ranks alone): a big provider's every plan is megabytes."""
        return (await self._call(f"/providers/{quote(slug, safe='')}", {"plans": plans}))[1]

    async def _call(self, path: str, params: Optional[Dict[str, Any]] = None) -> Tuple[httpx.Response, Any]:
        """Calls one path of the API: its answer and its JSON. A 429 is waited for once, on the API's Retry-After, when the
        wait ends within the timeout; else it is raised at once with its Retry-After."""
        query = {key: str(value) for key, value in (params or {}).items() if value is not None and value != ""}
        deadline = anyio.current_time() + self.timeout
        try:
            with anyio.fail_after(self.timeout):
                for attempt in range(2):
                    try:
                        response = await self._client().get(self.base_url + path, params=query)
                    except httpx.TimeoutException as error:
                        raise TimeoutError from error
                    except httpx.HTTPError as error:
                        raise DatacircleError(502, f"datacircle: {error or type(error).__name__}") from error
                    if response.status_code != 429 or attempt == 1:
                        break
                    try:
                        wait = int(response.headers.get("Retry-After", ""))
                    except ValueError:
                        wait = 60
                    wait = wait if 1 <= wait <= 60 else 60
                    if anyio.current_time() + wait >= deadline:
                        break
                    await anyio.sleep(wait)
        except TimeoutError as error:
            raise DatacircleError(504, f"datacircle: no answer in {self.timeout:g} s") from error
        try:
            body = json.loads(response.content)
        except ValueError:
            body = None
        if 400 <= response.status_code < 500:
            retry_after = response.headers.get("Retry-After") if response.status_code == 429 else None
            raise DatacircleError(response.status_code, _words(response, body), response.status_code,
                                  body if isinstance(body, dict) else None, {"Retry-After": retry_after} if retry_after else None)
        if not response.is_success or body is None:
            raise DatacircleError(502, f"datacircle: {response.status_code} {response.reason_phrase}".strip(), response.status_code)
        return response, body

    def _client(self) -> httpx.AsyncClient:
        """The httpx client of the running event loop: a client's connections belong to the loop that opened them,
        and a test client or asyncio.run() starts a new loop each time."""
        try:
            loop: Optional[asyncio.AbstractEventLoop] = asyncio.get_running_loop()
        except RuntimeError:  # trio
            loop = None
        if not self._opened or self._loop is not loop:
            # Some answers are over 10 MB whole: gzip is asked, and httpx unpacks it.
            self._http = httpx.AsyncClient(
                headers={"Accept": "application/json", "Accept-Encoding": "gzip, deflate", "User-Agent": USER_AGENT},
                timeout=self.timeout, transport=self._transport, follow_redirects=True)
            self._loop, self._opened = loop, True
        return self._http
