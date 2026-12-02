# fastapi-datacircle

Find the best GTM APIs. We benchmark all the GTM APIs and we put the results on our website. GTM means go-to-market. GTM APIs are the APIs sales and marketing teams use.

Our website: https://datacircle.dev

With this package, a FastAPI app calls the public Datacircle API at https://api.datacircle.dev/v1. You need no key and no account.

| Method | What the method gives | Call |
| --- | --- | --- |
| `list_apis()` | Every GTM API on Datacircle, with the API's slug, number of plans, number of providers and best plan | `GET /apis` |
| `best_plans(slug, limit=)` | One API's plans, best score out of 100 first. Each plan comes with a rank and a price per 1,000 calls | `GET /apis/{slug}/best` |
| `search_plans(api=, query=, sort=, limit=, offset=)` | Plans that match a provider or plan name, on all APIs or on one API. You can sort them by score, provider or price | `GET /plans` |
| `provider(slug, plans=)` | The APIs a provider sells, and the provider's rank on each API | `GET /providers/{slug}` |

The package has a router too. The router answers `GET /apis`, `GET /apis/{slug}/best`, `GET /plans` and `GET /providers/{slug}` from your app's own address. The package works on FastAPI 0.95 or later, with Python 3.9 or later.

## Install

```bash
pip install fastapi-datacircle
```

## Use the client in a route

```python
from fastapi import FastAPI
from fastapi_datacircle import Datacircle

app = FastAPI()


@app.get("/best/{slug}")
async def best(slug: str, datacircle: Datacircle):
    return await datacircle.best_plans(slug, limit=3)
```

`Datacircle` is a FastAPI dependency. The dependency gives your route the client. Run the app with `fastapi dev main.py`. `GET /best/email-finder` answers with the three best plans to find a person's work email. Each plan has a rank, a provider, a score, a price per 1,000 emails and a page on datacircle.dev.

## Include the router

```python
from fastapi import FastAPI
from fastapi_datacircle import datacircle_router

app = FastAPI()
app.include_router(datacircle_router(), prefix="/datacircle", tags=["Datacircle"])
```

| Path on your app | Datacircle API call |
| --- | --- |
| `GET /datacircle/apis` | `GET /apis` |
| `GET /datacircle/apis/{slug}/best?limit=3` | `GET /apis/{slug}/best` |
| `GET /datacircle/plans?api=&query=&sort=&limit=&offset=` | `GET /plans` |
| `GET /datacircle/providers/{slug}?plans=best` | `GET /providers/{slug}` |

The router sends the Datacircle API only the Datacircle API's own query parameters. The router answers with the Datacircle API's JSON unchanged. You see the four paths in your app's `/docs`.

## Errors

A call that fails raises a `DatacircleError`. A `DatacircleError` is a FastAPI `HTTPException`. FastAPI answers with the API's status and the API's message, like a 404 and `{"detail": "no API has the slug bright-data"}`.

| Case | Status |
| --- | --- |
| The API refuses the call, like an unknown slug or a limit over 50 | The API's own 400 or 404 |
| More than 60 calls in a minute from your server | 429, after one retry at the API's wait time |
| The API fails or can't be reached | 502 |
| No answer within `timeout` | 504 |

`exc.api_status` is the API's status. `exc.body` is the API's answer. On an unknown slug, `exc.body` holds the list of every API slug. On a 429, `exc.headers` holds the API's `Retry-After`.

The default answer drops the API's full body. To send the full body, like the list of slugs, add a handler:

```python
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi_datacircle import DatacircleError, datacircle_router

app = FastAPI()
app.include_router(datacircle_router(), prefix="/datacircle")


@app.exception_handler(DatacircleError)
async def datacircle_error(request: Request, exc: DatacircleError):
    return JSONResponse(exc.body or {"error": exc.detail}, status_code=exc.status_code, headers=exc.headers)
```

With this handler, `GET /datacircle/apis/bright-data/best` answers with a 404 and `{"error": "no API has the slug bright-data", "slugs": [...]}`.

## Your own client

By default, the whole app shares one client. To set the timeout, put your own client in `app.state.datacircle`:

```python
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi_datacircle import DatacircleClient, datacircle_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with DatacircleClient(timeout=10) as client:
        app.state.datacircle = client
        yield


app = FastAPI(lifespan=lifespan)
app.include_router(datacircle_router(), prefix="/datacircle")
```

The `Datacircle` dependency and the router both use `app.state.datacircle`. You can pass a client to `datacircle_router(client)` too. `timeout` is in seconds per call. `timeout` covers the wait after a 429 too. The default `timeout` is 30 seconds.

To call the API outside FastAPI, use the client alone:

```python
import asyncio

from fastapi_datacircle import DatacircleClient


async def main():
    async with DatacircleClient() as datacircle:
        found = await datacircle.search_plans(query="bright data", sort="price", limit=5)
        for plan in found["plans"]:
            print(plan["api"], plan["plan"], plan["perThousand"])


asyncio.run(main())
```

## Ask for less

`provider(slug)` gives every plan of the provider on each API. For a big provider, the answer is many megabytes. Pass `plans="best"` to get the provider's best plan on each API. Pass `plans="none"` to get the ranks alone. On the router, add `?plans=best` or `?plans=none` to the URL.

## In your tests

Override `get_datacircle` to give your routes your own client, such as a client on an `httpx.MockTransport`. This example uses the app from the section "Use the client in a route", saved in `main.py`:

```python
import httpx
from fastapi.testclient import TestClient
from fastapi_datacircle import DatacircleClient, get_datacircle

from main import app

stand_in = httpx.MockTransport(lambda request: httpx.Response(200, json={"plans": []}))
app.dependency_overrides[get_datacircle] = lambda: DatacircleClient(transport=stand_in)


def test_best():
    assert TestClient(app).get("/best/email-finder").json() == {"plans": []}
```

Routes of `datacircle_router()` get the stand-in client too.

## Links

- Datacircle: https://datacircle.dev
- The API's spec: https://api.datacircle.dev/v1/openapi.json
- The meaning of each key in a plan: https://datacircle.dev/fields

## License

MIT
