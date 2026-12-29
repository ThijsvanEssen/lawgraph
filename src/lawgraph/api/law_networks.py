"""The network of a law as the explorer opens it (Netwerk of a law, one step), kept before a
visitor asks it: its node with every bucket, a page of each as the canvas asks it
(``law_network`` of first-pages.json: ``CANVAS_BUCKET`` and then ``NODE_BUCKET`` neighbours,
``props=canvas``). Cold it takes 1.6 to 2.6 s on prod, and the memory of the database does not
hold what it reads (28 Dec), so the whole answers are kept (``response_cache``): some 9 MB for
50 laws."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import urlencode

from starlette.types import ASGIApp

from lawgraph.api.response_cache import keep_ahead
from lawgraph.config.constants import COLLECTION_INSTRUMENTS
from lawgraph.db.queries.warm_nodes import FIRST_PAGES

LAW_NETWORK: dict[str, Any] = FIRST_PAGES["law_network"]


def keep_law_networks(laws: Iterable[str], site: ASGIApp) -> int:
    """Keep the answers of *site* to what the explorer asks for each of *laws* (their bwb
    ids); how many could not be kept."""
    missed = 0
    for bwb_id in laws:
        for limit in LAW_NETWORK["limits"]:
            path = f"/api/nodes/{COLLECTION_INSTRUMENTS}/{bwb_id.lower()}"
            query = urlencode({"limit": limit, "props": LAW_NETWORK["props"]})
            missed += not keep_ahead(site, path, query)
    return missed
