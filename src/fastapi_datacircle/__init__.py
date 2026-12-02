"""Datacircle's open API in a FastAPI app: find the best GTM APIs. No key. https://datacircle.dev"""

from ._client import BASE_URL, USER_AGENT, VERSION, DatacircleClient, DatacircleError
from ._fastapi import Datacircle, datacircle_router, get_datacircle

__version__ = VERSION
__all__ = ["BASE_URL", "USER_AGENT", "VERSION", "Datacircle", "DatacircleClient", "DatacircleError", "datacircle_router",
           "get_datacircle"]
