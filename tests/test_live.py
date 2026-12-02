"""The four calls on the live API, by the client and through an app's router and dependency. DATACIRCLE_LIVE=1 runs them:
13 calls, under the API's 60 a minute."""

import asyncio
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fastapi_datacircle import Datacircle, DatacircleClient, DatacircleError, datacircle_router

pytestmark = pytest.mark.skipif(os.environ.get("DATACIRCLE_LIVE") != "1", reason="DATACIRCLE_LIVE=1 calls the live API")


def test_the_client_live():
    async def calls():
        async with DatacircleClient() as client:
            response, apis = await client._call("/apis")
            assert response.headers["content-encoding"] == "gzip"
            assert {"api", "slug", "plans", "providers", "best"} <= set(apis[0])
            best = await client.best_plans("email-finder", limit=2)
            assert best["slug"] == "email-finder" and [plan["rank"] for plan in best["plans"]] == [1, 2]
            found = await client.search_plans(query="bright data", sort="price", limit=3)
            assert len(found["plans"]) == 3 and all(plan["provider"] == "Bright Data" for plan in found["plans"])
            prices = [plan["perThousand"] for plan in found["plans"]]
            assert prices == sorted(prices)
            provider = await client.provider("bright-data", plans="best")
            assert provider["slug"] == "bright-data" and all(len(api["plans"]) == 1 for api in provider["apis"])
            with pytest.raises(DatacircleError) as refused:
                await client.best_plans("nope")
            assert refused.value.status_code == 404 and refused.value.detail == "no API has the slug nope"
            assert "email-finder" in refused.value.body["slugs"]
            with pytest.raises(DatacircleError) as refused:
                await client.search_plans(limit=99)
            assert (refused.value.status_code, refused.value.detail) == (400, "limit must be 1 or more and 50 or less")

    asyncio.run(calls())


def test_an_app_live():
    app = FastAPI()
    app.include_router(datacircle_router(), prefix="/datacircle")

    @app.get("/best/{slug}")
    async def best(slug: str, datacircle: Datacircle):
        return await datacircle.best_plans(slug, limit=3)

    with TestClient(app) as web:
        assert web.get("/datacircle/apis").json()[0]["slug"]
        assert len(web.get("/datacircle/apis/email-finder/best?limit=2").json()["plans"]) == 2
        assert web.get("/datacircle/plans?api=email-finder&limit=1").json()["plans"][0]["api"] == "Employee email"
        assert "plans" not in web.get("/datacircle/providers/bright-data?plans=none").json()["apis"][0]
        refused = web.get("/datacircle/providers/nope")
        assert refused.status_code == 404 and refused.json()["detail"].startswith("no provider has the slug nope")
        assert [plan["rank"] for plan in web.get("/best/email-finder").json()["plans"]] == [1, 2, 3]
        assert web.get("/best/email-finder?limit=1").status_code == 200
