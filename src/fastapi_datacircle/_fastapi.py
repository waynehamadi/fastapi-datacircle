"""The dependency that gives a route the client, and the router that answers the API's four calls from the app's address."""

from typing import Annotated, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response

from ._client import DatacircleClient

_shared = DatacircleClient()


def get_datacircle(request: Request) -> DatacircleClient:
    """The dependency: app.state.datacircle when the app set its own client there, else one client the whole process
    shares."""
    return getattr(request.app.state, "datacircle", None) or _shared


#: A route's parameter typed Datacircle is given the client: async def route(datacircle: Datacircle).
Datacircle = Annotated[DatacircleClient, Depends(get_datacircle)]

# The API's own words for its parameters. Each is passed on as it is, so the API's 400 answers a wrong one in its words.
_LIMIT = "How many plans to give, 1 to 50. 10 when left out."
_API = "The API, its name or its slug as /apis gives them, in any case. Every API when left out or empty."
_QUERY = "Words that must all appear in the provider's or plan's name, ignoring case and accents. Every plan when left out or empty."
_SORT = "score, the default: best first, as on the sheet at datacircle.dev. provider: A to Z. price: $ per 1,000, lowest first."
_OFFSET = "How many found plans to skip first. 0 when left out."
_PLANS = ("Which of the provider's plans each API gives: all, the default; best, its best plan there alone; none, no plans "
          "key. A big provider's every plan is megabytes.")
_ANSWERS = {400: {"description": "The API refused a parameter, in its words"},
            404: {"description": "No API or provider has the slug"},
            429: {"description": "More than 60 calls in a minute from the app's address"},
            502: {"description": "The API failed or couldn't be reached"},
            504: {"description": "The API didn't answer within the client's timeout"}}


def datacircle_router(client: Optional[DatacircleClient] = None) -> APIRouter:
    """An APIRouter to include, as app.include_router(datacircle_router(), prefix="/datacircle"): GET /apis,
    /apis/{slug}/best, /plans and /providers/{slug} below its prefix answer with the API's JSON as it sent it, the API's
    own query parameters passed on. A call that fails raises a DatacircleError: the app answers with the API's status and
    words. client: the client to call, else the one the Datacircle dependency gives."""
    router = APIRouter(responses=_ANSWERS)

    def given(app_client: DatacircleClient = Depends(get_datacircle)) -> DatacircleClient:
        return client or app_client

    Client = Annotated[DatacircleClient, Depends(given)]

    async def answer(datacircle: DatacircleClient, path: str, params: Optional[dict] = None) -> Response:
        # The API's bytes as they came: an answer re-encoded by FastAPI costs seconds on a big provider's.
        response, _ = await datacircle._call(path, params)
        return Response(response.content, media_type="application/json")

    @router.get("/apis", summary="List the APIs", response_description="Every API on the sheet")
    async def list_apis(datacircle: Client) -> Response:
        """Every API on the sheet, in its order, with its slug, how many plans and providers it has, its best plan and its
        pages. From Datacircle: https://datacircle.dev"""
        return await answer(datacircle, "/apis")

    @router.get("/apis/{slug}/best", summary="Who is best for an API", response_description="The API's best plans")
    async def best_plans(datacircle: Client, slug: str,
                         limit: Annotated[Optional[str], Query(description=_LIMIT)] = None) -> Response:
        """The API's plans best first by score, as the sheet and its best page order them, each with its rank. From
        Datacircle: https://datacircle.dev"""
        return await answer(datacircle, f"/apis/{quote(slug, safe='')}/best", {"limit": limit})

    @router.get("/plans", summary="Search the plans", response_description="The plans found and their total")
    async def search_plans(datacircle: Client,
                           api: Annotated[Optional[str], Query(description=_API)] = None,
                           query: Annotated[Optional[str], Query(description=_QUERY)] = None,
                           sort: Annotated[Optional[str], Query(description=_SORT)] = None,
                           limit: Annotated[Optional[str], Query(description=_LIMIT)] = None,
                           offset: Annotated[Optional[str], Query(description=_OFFSET)] = None) -> Response:
        """Every plan on the sheet, or an API's, or those whose provider or plan name holds every word of query. From
        Datacircle: https://datacircle.dev"""
        return await answer(datacircle, "/plans", {"api": api, "query": query, "sort": sort, "limit": limit, "offset": offset})

    @router.get("/providers/{slug}", summary="One provider on every API", response_description="The provider's ranks")
    async def provider(datacircle: Client, slug: str,
                       plans: Annotated[Optional[str], Query(description=_PLANS)] = None) -> Response:
        """The provider's plans on each API it sells and its rank on each. From Datacircle: https://datacircle.dev"""
        return await answer(datacircle, f"/providers/{quote(slug, safe='')}", {"plans": plans})

    return router
