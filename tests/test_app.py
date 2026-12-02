"""The dependency and the router through FastAPI apps and their TestClient, on a stand-in of the API."""

import json

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient

from fastapi_datacircle import Datacircle, DatacircleClient, DatacircleError, datacircle_router, get_datacircle

SLUGS = {"error": "no API has the slug nope", "slugs": ["email-finder", "linkedin-profile"]}
# Bytes as the API sends them: spaced, keys in its order. The router passes them on untouched.
APIS = b'[{"api": "Employee email", "slug": "email-finder", "best": {"provider": "GetProspect", "score": 70.1}}]'


def stand_in(seen):
    def handler(request):
        seen.append(str(request.url))
        path = request.url.path
        if path == "/v1/apis":
            return httpx.Response(200, content=APIS, headers={"Content-Type": "application/json"})
        if path == "/v1/apis/nope/best" or path == "/v1/providers/nope":
            return httpx.Response(404, json=SLUGS)
        if request.url.params.get("limit") == "99":
            return httpx.Response(400, json={"error": "limit must be 1 or more and 50 or less"})
        if path == "/v1/apis/busy/best":
            return httpx.Response(429, headers={"Retry-After": "60"}, json={"error": "more than 60 calls in a minute"})
        return httpx.Response(200, json={"path": path, "params": dict(request.url.params)})

    return DatacircleClient(transport=httpx.MockTransport(handler))


def app_with(app_client, **router):
    app = FastAPI()
    if app_client is not None:
        app.state.datacircle = app_client

    @app.get("/best/{slug}")
    async def best(slug: str, datacircle: Datacircle):
        return await datacircle.best_plans(slug, limit=3)

    app.include_router(datacircle_router(**router), prefix="/datacircle", tags=["Datacircle"])
    return app


def test_the_dependency_gives_the_apps_client():
    seen = []
    with TestClient(app_with(stand_in(seen))) as web:
        answer = web.get("/best/email-finder")
        assert answer.status_code == 200
        assert answer.json() == {"path": "/v1/apis/email-finder/best", "params": {"limit": "3"}}
        refused = web.get("/best/nope")
        assert (refused.status_code, refused.json()) == (404, {"detail": "no API has the slug nope"})
    assert seen == ["https://api.datacircle.dev/v1/apis/email-finder/best?limit=3",
                    "https://api.datacircle.dev/v1/apis/nope/best?limit=3"]


def test_the_shared_client_when_the_app_sets_none():
    app = FastAPI()

    @app.get("/which")
    async def which(datacircle: Datacircle):
        return {"same": datacircle is get_datacircle.__globals__["_shared"]}

    with TestClient(app) as web:
        assert web.get("/which").json() == {"same": True}


def test_the_router_answers_each_call():
    seen = []
    with TestClient(app_with(stand_in(seen))) as web:
        apis = web.get("/datacircle/apis")
        assert apis.status_code == 200 and apis.content == APIS
        assert apis.headers["content-type"] == "application/json"
        assert web.get("/datacircle/apis/email-finder/best?limit=3").json()["params"] == {"limit": "3"}
        found = web.get("/datacircle/plans", params={"api": "Employee email", "query": "bright data", "sort": "price",
                                                     "limit": "5", "offset": "10", "other": "x"})
        assert found.json()["params"] == {"api": "Employee email", "query": "bright data", "sort": "price", "limit": "5",
                                          "offset": "10"}
        assert web.get("/datacircle/providers/bright-data?plans=best").json() == {
            "path": "/v1/providers/bright-data", "params": {"plans": "best"}}
        assert web.get("/datacircle/providers/a%20b").json()["path"] == "/v1/providers/a b"
        assert web.get("/datacircle/plans").json()["params"] == {}
    assert seen[-2:] == ["https://api.datacircle.dev/v1/providers/a%20b", "https://api.datacircle.dev/v1/plans"]


def test_the_routers_refusals_in_the_apis_status_and_words():
    with TestClient(app_with(stand_in([]))) as web:
        assert (web.get("/datacircle/apis/nope/best").status_code, web.get("/datacircle/apis/nope/best").json()) == (
            404, {"detail": "no API has the slug nope"})
        assert web.get("/datacircle/plans?limit=99").json() == {"detail": "limit must be 1 or more and 50 or less"}
        assert web.get("/datacircle/plans?limit=99").status_code == 400
        busy = web.get("/datacircle/apis/busy/best")
        assert (busy.status_code, busy.headers["retry-after"]) == (429, "60")
        assert web.post("/datacircle/apis").status_code == 405


def test_the_apis_own_error_through_a_handler():
    app = app_with(stand_in([]))

    @app.exception_handler(DatacircleError)
    async def datacircle_error(request: Request, exc: DatacircleError):
        return JSONResponse(exc.body or {"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)

    with TestClient(app) as web:
        assert web.get("/datacircle/providers/nope").json() == SLUGS
        assert web.get("/best/nope").json() == SLUGS


def test_dependency_overrides_reach_the_router_too():
    seen = []
    app = app_with(None)
    app.dependency_overrides[get_datacircle] = lambda: stand_in(seen)
    with TestClient(app) as web:
        assert web.get("/datacircle/apis").content == APIS
        assert web.get("/best/email-finder").status_code == 200
    assert len(seen) == 2


def test_a_router_of_its_own_client():
    seen, others = [], []
    with TestClient(app_with(stand_in(others), client=stand_in(seen))) as web:
        web.get("/datacircle/apis")
        web.get("/best/email-finder")
    assert len(seen) == 1 and len(others) == 1


def test_the_four_paths_in_the_apps_docs():
    spec = TestClient(app_with(None)).get("/openapi.json").json()
    assert sorted(spec["paths"]) == ["/best/{slug}", "/datacircle/apis", "/datacircle/apis/{slug}/best",
                                     "/datacircle/plans", "/datacircle/providers/{slug}"]
    plans = spec["paths"]["/datacircle/plans"]["get"]
    assert plans["summary"] == "Search the plans" and plans["tags"] == ["Datacircle"]
    assert [parameter["name"] for parameter in plans["parameters"]] == ["api", "query", "sort", "limit", "offset"]
    assert "datacircle.dev" in plans["description"]
    assert "404" in spec["paths"]["/datacircle/providers/{slug}"]["get"]["responses"]
    assert json.dumps(spec)
