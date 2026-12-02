"""The client on stand-ins of the API: an httpx MockTransport, and a real server on 127.0.0.1 for what goes on the wire."""

import asyncio
import gzip
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from fastapi_datacircle import USER_AGENT, DatacircleClient, DatacircleError

SLUGS = {"error": "no API has the slug nope", "slugs": ["email-finder", "linkedin-profile"]}


def run(coroutine):
    return asyncio.run(coroutine)


def on(handler, **options):
    return DatacircleClient(transport=httpx.MockTransport(handler), **options)


class Server:
    """A stand-in on 127.0.0.1 answering each request with answer(handler), which gives (status, headers, bytes)."""

    def __init__(self, answer):
        self.seen = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                outer.seen.append((self.path, dict(self.headers)))
                status, headers, body = answer(self)
                self.send_response(status)
                for key, value in headers.items():
                    self.send_header(key, value)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_gzip_asked_and_unpacked_on_the_wire():
    big = [{"api": "Employee email", "slug": "email-finder", "pad": "x" * 1000} for _ in range(2000)]
    server = Server(lambda handler: (200, {"Content-Type": "application/json", "Content-Encoding": "gzip"},
                                     gzip.compress(json.dumps(big).encode())))
    try:
        assert run(DatacircleClient(base_url=server.url).list_apis()) == big
        path, headers = server.seen[0]
        assert path == "/v1/apis"
        assert "gzip" in headers["Accept-Encoding"]
        assert headers["User-Agent"] == USER_AGENT
    finally:
        server.close()


def test_each_call_its_path_and_parameters():
    seen = []

    def handler(request):
        seen.append(request.url)
        return httpx.Response(200, json={"ok": True} if request.url.path != "/v1/apis" else [])

    async def calls():
        async with on(handler) as client:
            assert await client.list_apis() == []
            await client.best_plans("email-finder", limit=3)
            await client.best_plans("email-finder")
            await client.search_plans(api="Employee email", query="bright data", sort="price", limit=5, offset=10)
            await client.search_plans(query="", api=None)
            await client.provider("bright-data", plans="best")
            await client.provider("a/b c")

    run(calls())
    # httpx writes a space in a query as + or %20 by its version: the parameters are compared read back.
    assert [(url.host, url.raw_path.split(b"?")[0].decode(), list(url.params.multi_items())) for url in seen] == [
        ("api.datacircle.dev", "/v1/apis", []),
        ("api.datacircle.dev", "/v1/apis/email-finder/best", [("limit", "3")]),
        ("api.datacircle.dev", "/v1/apis/email-finder/best", []),
        ("api.datacircle.dev", "/v1/plans", [("api", "Employee email"), ("query", "bright data"), ("sort", "price"),
                                             ("limit", "5"), ("offset", "10")]),
        ("api.datacircle.dev", "/v1/plans", []),
        ("api.datacircle.dev", "/v1/providers/bright-data", [("plans", "best")]),
        ("api.datacircle.dev", "/v1/providers/a%2Fb%20c", []),
    ]


def test_refusals_in_the_apis_words():
    def handler(request):
        if "best" in request.url.path:
            return httpx.Response(404, json=SLUGS)
        return httpx.Response(400, json={"error": "limit must be 1 or more and 50 or less"})

    client = on(handler)
    with pytest.raises(DatacircleError) as found:
        run(client.best_plans("nope"))
    assert (found.value.status_code, found.value.api_status, found.value.detail) == (404, 404, "no API has the slug nope")
    assert found.value.body == SLUGS and str(found.value) == "no API has the slug nope"
    with pytest.raises(DatacircleError) as found:
        run(client.search_plans(limit=99))
    assert (found.value.status_code, found.value.detail) == (400, "limit must be 1 or more and 50 or less")


def test_a_429_waited_once_then_raised_with_its_retry_after():
    answers = []

    def handler(request):
        answers.append(time.monotonic())
        return httpx.Response(429, headers={"Retry-After": "1"}, json={"error": "too many calls"})

    with pytest.raises(DatacircleError) as found:
        run(on(handler).list_apis())
    assert len(answers) == 2 and answers[1] - answers[0] >= 0.9
    assert (found.value.status_code, found.value.headers, found.value.detail) == (429, {"Retry-After": "1"}, "too many calls")

    answers.clear()

    def then_ok(request):
        answers.append(1)
        return httpx.Response(429, headers={"Retry-After": "1"}) if len(answers) == 1 else httpx.Response(200, json=[])

    assert run(on(then_ok).list_apis()) == [] and len(answers) == 2


def test_a_429_past_the_timeout_raised_at_once():
    answers = []

    def handler(request):
        answers.append(1)
        return httpx.Response(429, headers={"Retry-After": "30"}, json={"error": "too many calls"})

    started = time.monotonic()
    with pytest.raises(DatacircleError) as found:
        run(on(handler, timeout=5).list_apis())
    assert time.monotonic() - started < 2 and len(answers) == 1
    assert found.value.status_code == 429 and found.value.headers == {"Retry-After": "30"}


def test_the_api_failing_is_a_502():
    with pytest.raises(DatacircleError) as found:
        run(on(lambda request: httpx.Response(500, text="boom")).list_apis())
    assert (found.value.status_code, found.value.api_status) == (502, 500)
    with pytest.raises(DatacircleError) as found:
        run(on(lambda request: httpx.Response(200, text="<html>hi</html>")).list_apis())
    assert found.value.status_code == 502
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        port = taken.getsockname()[1]
    with pytest.raises(DatacircleError) as found:
        run(DatacircleClient(base_url=f"http://127.0.0.1:{port}/v1").list_apis())
    assert found.value.status_code == 502 and found.value.api_status is None and found.value.detail.startswith("datacircle: ")


def test_no_answer_in_the_timeout_is_a_504():
    server = Server(lambda handler: (time.sleep(3), (200, {"Content-Type": "application/json"}, b"[]"))[1])
    try:
        started = time.monotonic()
        with pytest.raises(DatacircleError) as found:
            run(DatacircleClient(base_url=server.url, timeout=0.5).list_apis())
        assert time.monotonic() - started < 2
        assert (found.value.status_code, found.value.detail) == (504, "datacircle: no answer in 0.5 s")
    finally:
        server.close()


def test_one_client_across_event_loops():
    server = Server(lambda handler: (200, {"Content-Type": "application/json"}, b"[]"))
    try:
        client = DatacircleClient(base_url=server.url)
        assert run(client.list_apis()) == []
        assert run(client.list_apis()) == []
        run(client.aclose())
        assert run(client.list_apis()) == []
    finally:
        server.close()
