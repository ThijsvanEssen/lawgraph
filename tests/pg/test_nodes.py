"""A node with its neighbours, and its neighbourhood, on a real PostgreSQL."""

from __future__ import annotations

import json
import re
from typing import Any

import psycopg
import pytest

from lawgraph.db import GraphStore
from lawgraph.db.queries import nodes as node_queries
from lawgraph.db.queries.not_found import NotFound
from tests.asserts import assert_status, show_items
from tests.pg.plans import explain, plan_nodes, recorded


def _node(collection: str, key: str) -> tuple[str, dict[str, Any]]:
    node_type = {
        "dossiers": "dossier",
        "documents": "document",
        "members": "member",
        "cases": "case",
        "cabinets": "cabinet",
        "factions": "faction",
        "committees": "committee",
        "decisions": "decision",
        "instruments": "instrument",
        "articles": "article",
    }[collection]
    return collection, {
        "key": key,
        "type": node_type,
        "labels": [],
        "props": {"display_name": key},
    }


def _edge(
    key: str, source: str, target: str, relation: str, status: str = "canoniek"
) -> dict:
    return {
        "key": key,
        "from_id": source,
        "to_id": target,
        "relation": relation,
        "source": "tk",
        "status": status,
        "meta": {},
    }


@pytest.fixture()
def graph(store: GraphStore) -> GraphStore:
    for collection, doc in [
        _node("dossiers", "1"),
        _node("dossiers", "2"),
        _node("documents", "a"),
        _node("documents", "b"),
        _node("documents", "c"),
        _node("members", "m"),
    ]:
        store.bulk_insert_or_update_nodes(collection, [doc])
    store.bulk_insert_or_update_edges(
        [
            _edge("e1", "documents/a", "dossiers/1", "PART_OF"),
            _edge("e2", "documents/b", "dossiers/1", "PART_OF"),
            _edge("e3", "documents/c", "dossiers/1", "PART_OF", status="voorgesteld"),
            _edge("e4", "members/m", "documents/a", "AUTHORED"),
            _edge("e5", "documents/c", "dossiers/2", "PART_OF"),
            _edge(
                "e6", "dossiers/1", "dossiers/9", "RELATED_TO"
            ),  # to a node that is gone
        ]
    )
    return store


def test_a_node_with_its_neighbors_in_buckets(graph: GraphStore) -> None:
    data = node_queries.get_node_with_neighbors(graph, "dossiers", "1", limit=2)
    assert data.node["id"] == "dossiers/1"
    facets = [
        (b.facet.relation, b.facet.direction, b.facet.collection, b.facet.count)
        for b in data.buckets
    ]
    assert facets == [
        ("PART_OF", "inbound", "documents", 3),
        ("RELATED_TO", "outbound", "dossiers", 1),
    ]
    part_of = data.buckets[0]
    assert [e.doc["id"] for e in part_of.entries] == ["documents/a", "documents/b"]
    assert part_of.next_offset == 2
    assert (
        part_of.entries[0].edge["key"] == "e1"
        and part_of.entries[0].direction == "inbound"
    )
    assert data.buckets[1].entries == []  # its neighbour is gone
    second = node_queries.get_node_with_neighbors(
        graph, "dossiers", "1", limit=2, offset=2
    )
    assert [e.doc["id"] for e in second.buckets[0].entries] == ["documents/c"]


def test_filters_on_relation_status_and_type(graph: GraphStore) -> None:
    only = node_queries.NeighborFilter(status="voorgesteld")
    data = node_queries.get_node_with_neighbors(graph, "dossiers", "1", filters=only)
    assert [(b.facet.relation, b.facet.count) for b in data.buckets] == [("PART_OF", 1)]
    typed = node_queries.NeighborFilter(node_types=("dossier",))
    data = node_queries.get_node_with_neighbors(graph, "dossiers", "1", filters=typed)
    assert [b.facet.collection for b in data.buckets] == ["dossiers"]


def test_a_missing_node_and_an_unknown_collection(graph: GraphStore) -> None:
    with pytest.raises(NotFound):
        node_queries.get_node_with_neighbors(graph, "dossiers", "x")
    with pytest.raises(node_queries.UnsupportedCollectionError):
        node_queries.get_node_with_neighbors(graph, "raw_sources", "x")


def test_the_neighborhood_breadth_first(graph: GraphStore) -> None:
    hood = node_queries.get_node_neighborhood(graph, "dossiers", "1", depth=2)
    assert hood["focal"]["id"] == "dossiers/1"
    assert [n["id"] for n in hood["nodes"]] == [
        "documents/a",
        "documents/b",
        "documents/c",
        "dossiers/2",
        "members/m",
    ]
    assert [e["key"] for e in hood["edges"]] == ["e1", "e2", "e3", "e4", "e5"]


def test_a_capped_neighborhood_gives_the_next_level_a_place(graph: GraphStore) -> None:
    """The first level takes half of the cap, the next the rest; what is left over goes
    round again (``documents/c``), up to the cap."""
    hood = node_queries.get_node_neighborhood(graph, "dossiers", "1", depth=2, cap=4)
    assert [n["id"] for n in hood["nodes"]] == [
        "documents/a",
        "documents/b",
        "documents/c",
        "members/m",
    ]


def test_the_walk_goes_through_the_types_and_relations_asked_for(
    graph: GraphStore,
) -> None:
    only_documents = node_queries.NeighborFilter(node_types=("document",))
    hood = node_queries.get_node_neighborhood(
        graph, "dossiers", "1", depth=3, filters=only_documents
    )
    assert [n["id"] for n in hood["nodes"]] == [
        "documents/a",
        "documents/b",
        "documents/c",
    ]
    authored = node_queries.NeighborFilter(relations=("AUTHORED",), direction="inbound")
    hood = node_queries.get_node_neighborhood(graph, "documents", "a", filters=authored)
    assert [n["id"] for n in hood["nodes"]] == ["members/m"]
    assert [e["key"] for e in hood["edges"]] == ["e4"]


@pytest.fixture()
def hub(store: GraphStore) -> GraphStore:
    """An article cited by 2,000 papers (``d0000``..``d1999``, edges ``r…`` in that order),
    the first 100 of which amend it too (edges ``a…``); the first 40 papers are gone."""
    papers = [f"d{n:04}" for n in range(2000)]
    store.bulk_insert_or_update_nodes("articles", [_node("articles", "hub")[1]])
    store.bulk_insert_or_update_nodes(
        "documents", [_node("documents", key)[1] for key in papers[40:]]
    )
    store.bulk_insert_or_update_edges(
        [
            *(
                _edge(f"r{key}", f"documents/{key}", "articles/hub", "REFERS_TO")
                for key in papers
            ),
            *(
                _edge(f"a{key}", f"documents/{key}", "articles/hub", "AMENDS")
                for key in papers[:100]
            ),
        ]
    )
    return store


def test_a_hub_is_kept_in_the_key_order_of_its_edges(hub: GraphStore) -> None:
    """A paper along two relations takes one place, a paper that is gone none: the cap is
    still filled, with the first papers by the keys of their edges."""
    hood = node_queries.get_node_neighborhood(hub, "articles", "hub", depth=1, cap=50)
    assert _kept(hood) == {"documents": [f"d{n:04}" for n in range(40, 90)]}


@pytest.mark.parametrize("depth", [1, 3])
def test_a_walk_reads_a_page_of_a_hub_not_all_of_it(
    hub: GraphStore, conn: psycopg.Connection, depth: int
) -> None:
    """Of each bucket of a node the walk reads no more than the room left, past what is gone
    or seen: not the 2,100 edges of the hub."""
    params = node_queries._walk_params(
        "articles/hub", depth, 50, node_queries.NO_FILTER
    )
    with conn.transaction():
        conn.execute(
            "SELECT lg_neighborhood(%(focal)s, %(depth)s, %(cap)s, %(relations)s,"
            " %(status)s, %(outbound)s, %(inbound)s, %(collections)s, %(tables)s,"
            " %(stop)s, %(seats)s)",
            params,
        )
        row = conn.execute(
            "SELECT pg_stat_get_xact_tuples_returned('edges_to_cover'::regclass)"
            " + pg_stat_get_xact_tuples_returned('edges_from_cover'::regclass)"
        ).fetchone()
    assert row is not None and 0 < row[0] < 1000


@pytest.fixture()
def cited_law(store: GraphStore) -> GraphStore:
    """A law of 60 articles (``a00``..``a59``), each cited by 300 papers of its own
    (``d<n>_<article>``, edges ``r…`` in that order)."""
    articles = [f"a{a:02}" for a in range(60)]
    store.bulk_insert_or_update_nodes("instruments", [_node("instruments", "law")[1]])
    store.bulk_insert_or_update_nodes(
        "articles", [_node("articles", key)[1] for key in articles]
    )
    store.bulk_insert_or_update_nodes(
        "documents", [_node("documents", key)[1] for key in CITING_PAPERS]
    )
    store.bulk_insert_or_update_edges(
        [
            *(
                _edge(f"p{key}", f"articles/{key}", "instruments/law", "PART_OF")
                for key in articles
            ),
            *(
                _edge(
                    f"r{key}", f"documents/{key}", f"articles/a{key[-2:]}", "REFERS_TO"
                )
                for key in CITING_PAPERS
            ),
        ]
    )
    return store


CITING_PAPERS = [f"d{n:03}_{a:02}" for n in range(300) for a in range(60)]


def test_a_level_of_many_hubs_is_not_read_a_page_of_each(
    cited_law: GraphStore, conn: psycopg.Connection
) -> None:
    """The papers citing the 60 articles share the 140 places left in one turn: the walk
    keeps the first 140 by the keys of their edges over all articles (two or three of
    each), and reads of each
    article a few beyond its share, not a page of 141 (8,460 edges)."""
    params = node_queries._walk_params(
        "instruments/law", 2, 200, node_queries.NO_FILTER
    )
    with conn.transaction():
        found = conn.execute(
            "SELECT lg_neighborhood(%(focal)s, %(depth)s, %(cap)s, %(relations)s,"
            " %(status)s, %(outbound)s, %(inbound)s, %(collections)s, %(tables)s,"
            " %(stop)s, %(seats)s)",
            params,
        ).fetchone()
        read = conn.execute(
            "SELECT pg_stat_get_xact_tuples_returned('edges_to_cover'::regclass)"
            " + pg_stat_get_xact_tuples_returned('edges_from_cover'::regclass)"
        ).fetchone()
    assert found is not None and read is not None
    papers = sorted(x for x in found[0] if x.startswith("documents/"))
    assert papers == [f"documents/{key}" for key in CITING_PAPERS[:140]]
    assert read[0] < 2000


def _walk_plans(conn: psycopg.Connection, params: dict[str, Any]) -> list[Any]:
    """The plans of the statements ``lg_neighborhood`` runs for *params*, as run (from
    ``auto_explain``), with the generic plans a function keeps after a few calls."""
    plans: list[Any] = []

    def logged(notice: psycopg.errors.Diagnostic) -> None:
        _, plan, found = (notice.message_primary or "").partition("plan:\n")
        if plan:
            plans.append(json.loads(found))

    conn.add_notice_handler(logged)
    conn.execute("LOAD 'auto_explain'")
    for setting, value in (
        ("auto_explain.log_min_duration", "0"),
        ("auto_explain.log_nested_statements", "on"),
        ("auto_explain.log_analyze", "on"),
        ("auto_explain.log_buffers", "on"),
        ("auto_explain.log_format", "json"),
        ("auto_explain.log_level", "notice"),
        ("plan_cache_mode", "force_generic_plan"),
    ):
        conn.execute(f"SET {setting} = '{value}'")
    conn.execute(
        "SELECT lg_neighborhood(%(focal)s, %(depth)s, %(cap)s, %(relations)s,"
        " %(status)s, %(outbound)s, %(inbound)s, %(collections)s, %(tables)s,"
        " %(stop)s, %(seats)s)",
        params,
    )
    return plans


def test_a_walk_reads_its_edges_from_the_covering_indexes_alone(
    cited_law: GraphStore, conn: psycopg.Connection
) -> None:
    """Every read of the edges in a walk without a status, in its generic plans too, is
    one of the covering indexes alone: once the edges are vacuumed, no row of the table."""
    cited_law.vacuum_analyze()
    params = node_queries._walk_params(
        "instruments/law", 2, 200, node_queries.NO_FILTER
    )
    scans = [
        (n["Node Type"], n.get("Index Name"), n.get("Heap Fetches", 0))
        for plan in _walk_plans(conn, params)
        for n in plan_nodes(plan["Plan"])
        if n.get("Relation Name") == "edges" and n["Actual Loops"] > 0
    ]
    assert {s[1] for s in scans} == {"edges_from_cover", "edges_to_cover"}, scans
    assert {(s[0], s[2]) for s in scans} == {("Index Only Scan", 0)}, scans


def test_the_edges_between_the_nodes_kept_are_read_from_their_own_edges_out(
    cited_law: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The edges between the nodes a walk keeps: the keys of the edges out of each, to
    another one kept, from the covering index alone, and only those edges themselves; not
    the 18,000 edges into the articles, nor every edge out of a node read whole."""
    cited_law.vacuum_analyze()
    calls = recorded(cited_law, monkeypatch)
    hood = node_queries.get_node_neighborhood(cited_law, "instruments", "law", depth=2)
    assert len(hood["nodes"]) == 200 and len(hood["edges"]) == 200
    ((statement, params, *_),) = [c for c in calls if "lg_neighborhood(" in c.text]
    plan = explain(cited_law, statement, params, analyze=True)
    edges = [
        (n["Node Type"], n.get("Index Name"), n["Actual Rows"] * n["Actual Loops"])
        for n in plan_nodes(plan)
        if n.get("Relation Name") == "edges" and n["Actual Loops"] > 0
    ]
    assert edges == [
        ("Index Only Scan", "edges_from_cover", 201),
        ("Index Scan", "edges_pkey", 200),
    ], edges


@pytest.fixture()
def voters(store: GraphStore) -> GraphStore:
    """Two factions (``x`` continues ``y``) and a member ``m`` of ``x`` that each vote on
    every one of 3,000 decisions, each about a case: ``v0000`` and ``v0001`` about ``c``,
    the others about one that is gone."""
    decisions = [f"v{n:04}" for n in range(3000)]
    for collection, keys in (
        ("factions", ["x", "y"]),
        ("members", ["m"]),
        ("cases", ["c"]),
        ("decisions", decisions),
    ):
        store.bulk_insert_or_update_nodes(
            collection, [_node(collection, key)[1] for key in keys]
        )
    store.bulk_insert_or_update_edges(
        [
            *(
                _edge(
                    f"about{n}",
                    f"decisions/{key}",
                    "cases/c" if n < 2 else f"cases/gone{n}",
                    "ABOUT",
                )
                for n, key in enumerate(decisions)
            ),
            _edge("seat", "members/m", "factions/x", "MEMBER_OF"),
            _edge("continues", "factions/x", "factions/y", "CONTINUES"),
            *(
                _edge(f"{voter[-1]}{key}", voter, f"decisions/{key}", "VOTED")
                for voter in ("factions/x", "factions/y", "members/m")
                for key in decisions
            ),
        ]
    )
    store.vacuum_analyze()
    return store


def test_the_edges_of_a_faction_are_read_from_the_decisions_kept(
    voters: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The votes of the factions on the decisions kept and the faction continued are there,
    each once, and the 3,000 votes of each faction are not read for them. Without the scans
    a planner takes for a table this small, or one whose pages a vacuum could not mark."""
    calls = recorded(voters, monkeypatch)
    kinds = node_queries.NeighborFilter(node_types=("decision", "faction"))
    hood = node_queries.get_node_neighborhood(
        voters, "cases", "c", depth=2, filters=kinds
    )
    votes = [f"{voter}{key}" for voter in "xy" for key in ("v0000", "v0001")]
    assert sorted(e["key"] for e in hood["edges"]) == sorted(
        ["about0", "about1", "continues", *votes]
    )
    ((statement, params, *_),) = [c for c in calls if "lg_neighborhood(" in c.text]
    plan = explain(
        voters, statement, params, disable=("seqscan", "bitmapscan"), analyze=True
    )
    scans = [
        (n.get("Index Name"), n["Actual Rows"] + n.get("Rows Removed by Filter", 0))
        for n in plan_nodes(plan)
        if n.get("Relation Name") == "edges" and n["Actual Loops"] > 0
    ]
    indexes = {"edges_from_cover", "edges_to_cover", "edges_pkey"}
    assert {name for name, _ in scans} == indexes, scans
    assert all(rows < 50 for _, rows in scans), scans


def test_the_neighborhood_of_a_faction_has_its_votes_and_its_members(
    voters: GraphStore,
) -> None:
    hood = node_queries.get_node_neighborhood(voters, "factions", "x", depth=1, cap=5)
    kept = {n["id"] for n in hood["nodes"]}
    assert len(kept) == 5 and {"members/m", "factions/y"} < kept
    touching = {
        e["to_id"] if e["from_id"] == "factions/x" else e["from_id"]
        for e in hood["edges"]
        if "factions/x" in (e["from_id"], e["to_id"])
    }
    assert touching == kept


def test_the_edges_of_a_faction_follow_the_relation_and_status(
    voters: GraphStore,
) -> None:
    only = node_queries.NeighborFilter(relations=("CONTINUES",))
    hood = node_queries.get_node_neighborhood(voters, "factions", "x", filters=only)
    assert [e["key"] for e in hood["edges"]] == ["continues"]
    other = node_queries.NeighborFilter(status="voorgesteld")
    hood = node_queries.get_node_neighborhood(voters, "factions", "x", filters=other)
    assert hood["edges"] == []


def test_no_relation_asked_for_walks_nowhere(graph: GraphStore) -> None:
    nothing = node_queries.NeighborFilter(relations=())
    hood = node_queries.get_node_neighborhood(graph, "dossiers", "1", filters=nothing)
    assert hood["nodes"] == [] and hood["edges"] == []


@pytest.fixture()
def paper(store: GraphStore) -> GraphStore:
    """A paper of a dossier of ten papers (``x01``..``x10``), signed by two members who
    signed twenty papers more each (``a…``, ``b…``, before the dossier's in id order); the
    one member sits in a faction, a cabinet and a committee."""
    store.bulk_insert_or_update_nodes(
        "documents",
        [
            _node("documents", key)[1]
            for key in [
                "p53",
                *(f"x{n:02}" for n in range(1, 11)),
                *(f"{m}{n:03}" for m in "ab" for n in range(1, 21)),
            ]
        ],
    )
    for collection, key in [
        ("dossiers", "37020_x"),
        ("members", "m1"),
        ("members", "m2"),
        ("factions", "f1"),
        ("cabinets", "c1"),
        ("committees", "k1"),
    ]:
        store.bulk_insert_or_update_nodes(collection, [_node(collection, key)[1]])
    store.bulk_insert_or_update_edges(
        [
            _edge("d53", "documents/p53", "dossiers/37020_x", "PART_OF"),
            *(
                _edge(f"dx{n}", f"documents/x{n:02}", "dossiers/37020_x", "PART_OF")
                for n in range(1, 11)
            ),
            _edge("s1", "members/m1", "documents/p53", "AUTHORED"),
            _edge("s2", "members/m2", "documents/p53", "AUTHORED"),
            *(
                _edge(f"s{m}{n}", f"members/m{i}", f"documents/{m}{n:03}", "AUTHORED")
                for i, m in ((1, "a"), (2, "b"))
                for n in range(1, 21)
            ),
            _edge("f", "members/m1", "factions/f1", "MEMBER_OF"),
            _edge("c", "members/m1", "cabinets/c1", "SERVED_IN"),
            _edge("k", "members/m1", "committees/k1", "MEMBER_OF"),
        ]
    )
    return store


_ACTORS = ("members", "factions", "committees", "cabinets")


def test_a_walk_that_stops_at_the_actors_keeps_the_papers_of_the_dossier(
    paper: GraphStore,
) -> None:
    """Without ``stop_at`` the papers the signers signed elsewhere take part of the cap from
    the dossier's; with it a member is reached but not walked through, but for the step to
    the faction and the cabinet it sits in."""

    def hood(**kwargs: Any) -> dict[str, list[str]]:
        return _kept(
            node_queries.get_node_neighborhood(
                paper, "documents", "p53", depth=2, cap=20, **kwargs
            )
        )

    every = hood()
    assert len([k for k in every["documents"] if k.startswith("x")]) == 7
    assert hood(stop_at=_ACTORS) == {
        "cabinets": ["c1"],
        "documents": [f"x{n:02}" for n in range(1, 11)],
        "dossiers": ["37020_x"],
        "factions": ["f1"],
        "members": ["m1", "m2"],
    }


def test_the_focal_node_is_walked_through_whatever_it_stops_at(
    paper: GraphStore,
) -> None:
    hood = node_queries.get_node_neighborhood(
        paper, "members", "m1", depth=2, stop_at=_ACTORS
    )
    found = _kept(hood)
    assert len(found["documents"]) == 21  # its own papers
    assert found["dossiers"] == ["37020_x"]  # through p53, a paper of it


def test_stop_at_on_the_route(paper: GraphStore) -> None:
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    app.dependency_overrides[get_store] = lambda: paper
    try:
        client = TestClient(app)
        path = "/api/nodes/documents/p53/neighborhood?depth=2&cap=20"
        stopped = client.get(f"{path}&stop_at={','.join(_ACTORS)}").json()
        assert sum(n["id"].startswith("documents/x") for n in stopped["nodes"]) == 10
        unknown = client.get(f"{path}&stop_at=members,raw_sources")
        assert_status(unknown, 422)
    finally:
        app.dependency_overrides.pop(get_store, None)


def test_a_neighbor_carries_no_text_and_the_node_itself_does(
    store: GraphStore,
) -> None:
    """The sections and footnotes of a paper are its text: a neighbour, a node of a
    neighbourhood or of a path is light; the node itself keeps them."""
    from lawgraph.db.queries.paths import get_paths

    paper = {
        "key": "a",
        "type": "document",
        "labels": [],
        "props": {
            "title": "Memorie",
            "sections": [{"heading": "1", "text": "lang"}],
            "summary": "kort",
            "footnotes": [{"n": 1, "text": "voetnoot"}],
        },
    }
    store.bulk_insert_or_update_nodes("documents", [paper])
    store.bulk_insert_or_update_nodes("dossiers", [_node("dossiers", "1")[1]])
    store.bulk_insert_or_update_edges(
        [_edge("e1", "documents/a", "dossiers/1", "PART_OF")]
    )
    light = {"title": "Memorie", "summary": "kort"}

    data = node_queries.get_node_with_neighbors(store, "dossiers", "1")
    (entry,) = [e for bucket in data.buckets for e in bucket.entries]
    assert entry.doc["props"] == light  # in their order, without the text
    assert list(entry.doc["props"]) == ["title", "summary"]

    around = node_queries.get_node_neighborhood(store, "dossiers", "1", depth=1)
    assert [n["props"] for n in around["nodes"]] == [light]

    paths = get_paths(store, ["dossiers/1", "documents/a"], max_depth=2)
    assert "documents/a" in [n["id"] for n in paths["nodes"]]
    failing = [
        n
        for n in paths["nodes"]
        if not ("sections" not in n["props"] and "footnotes" not in n["props"])
    ]
    assert not failing, show_items(failing)

    own = node_queries.get_node_with_neighbors(store, "documents", "a")
    assert own.node["props"] == paper["props"]


def test_an_article_as_a_neighbor_carries_no_structure(store: GraphStore) -> None:
    """Its parts, references and breadcrumb (and its text) are for the reader of the article:
    three quarters of what the articles of a law weigh as neighbours of the law."""
    article = {
        "key": "w_1",
        "type": "article",
        "labels": [],
        "props": {
            "article_number": "1",
            "text": "Lid 1.",
            "parts": [{"kind": "lid", "number": "1"}],
            "heading": "Begrippen",
            "references": [{"target": "w_2"}],
            "breadcrumb": [{"label": "Hoofdstuk 1"}],
        },
    }
    law = {"key": "w", "type": "instrument", "labels": [], "props": {"title": "Wet"}}
    store.bulk_insert_or_update_nodes("articles", [article])
    store.bulk_insert_or_update_nodes("instruments", [law])
    store.bulk_insert_or_update_edges(
        [_edge("p1", "articles/w_1", "instruments/w", "PART_OF")]
    )

    data = node_queries.get_node_with_neighbors(store, "instruments", "w")
    (entry,) = [e for bucket in data.buckets for e in bucket.entries]
    assert entry.doc["props"] == {"article_number": "1", "heading": "Begrippen"}


def test_a_citing_judgment_as_a_neighbor_is_light(store: GraphStore) -> None:
    """A judgment that cites an article, as a neighbour of it, a node of a neighbourhood or
    of a path: its summary cut for a preview, and its edge without the places it cites the
    article (the judgment's own route has them); what else the edge says stays."""
    from lawgraph.db._rows import NEIGHBOR_SUMMARY_CHARS
    from lawgraph.db.queries.paths import get_paths

    summary = "Huur. " * 200
    judgment = {
        "key": "ecli_nl_hr_2020_1",
        "type": "judgment",
        "labels": [],
        "props": {"ecli": "ECLI:NL:HR:2020:1", "summary": summary},
    }
    article = {"key": "w_1", "type": "article", "labels": [], "props": {}}
    store.bulk_insert_or_update_nodes("judgments", [judgment])
    store.bulk_insert_or_update_nodes("articles", [article])
    cites = _edge("r1", "judgments/ecli_nl_hr_2020_1", "articles/w_1", "REFERS_TO")
    cites["meta"] = {
        "snippet": "art. 1",
        "mentions": [{"paragraph_id": "p1", "start": 0}],
        "mention_count": 1,
    }
    store.bulk_insert_or_update_edges([cites])
    cut = summary[:NEIGHBOR_SUMMARY_CHARS].rstrip() + "…"

    data = node_queries.get_node_with_neighbors(store, "articles", "w_1")
    (entry,) = [e for bucket in data.buckets for e in bucket.entries]
    assert entry.doc["props"]["summary"] == cut
    assert entry.edge["meta"] == {"snippet": "art. 1", "mention_count": 1}

    around = node_queries.get_node_neighborhood(store, "articles", "w_1", depth=1)
    assert [n["props"]["summary"] for n in around["nodes"]] == [cut]
    assert [e["meta"] for e in around["edges"]] == [entry.edge["meta"]]

    path = get_paths(store, ["articles/w_1", "judgments/ecli_nl_hr_2020_1"], 1)
    assert [e["meta"] for e in path["edges"]] == [entry.edge["meta"]]

    own = node_queries.get_node_with_neighbors(store, "judgments", "ecli_nl_hr_2020_1")
    assert own.node["props"]["summary"] == summary


def test_the_buckets_of_an_article_count_the_lids_their_edges_cite(
    store: GraphStore,
) -> None:
    """``lid_counts``: per lid the edges of the whole bucket cite, how many do (a page of
    one shows the counts of all); a judgment cites lids in its mentions, a paper in its
    ``leden``; "" for an edge that cites none; null for a bucket that cites no lid."""
    from collections import Counter

    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    def node(collection: str, key: str) -> None:
        store.bulk_insert_or_update_nodes(
            collection,
            [{"key": key, "type": collection[:-1], "labels": [], "props": {}}],
        )

    node("articles", "w_1")
    node("instruments", "w")
    cited: dict[str, dict[str, Any]] = {
        "judgments/j1": {"mentions": [{"leden": ["1"]}, {"leden": ["2", "1"]}]},
        "judgments/j2": {"mentions": [{"leden": ["2"]}]},
        "judgments/j3": {"mentions": [{"leden": []}]},
        "documents/d1": {"leden": ["1"], "qualifier": "eerste lid"},
        "documents/d2": {},
    }
    edges = []
    for n, (source, meta) in enumerate(cited.items()):
        collection, key = source.split("/")
        node(collection, key)
        edges.append(
            {**_edge(f"r{n}", source, "articles/w_1", "REFERS_TO"), "meta": meta}
        )
    edges.append(_edge("p1", "articles/w_1", "instruments/w", "PART_OF"))
    store.bulk_insert_or_update_edges(edges)

    def counted(collection: str) -> dict[str, int]:
        """Every edge of the bucket read, its lids counted."""
        lids: Counter[str] = Counter()
        for source, meta in cited.items():
            if source.startswith(collection):
                cites = set(meta.get("leden", [])) | {
                    lid for m in meta.get("mentions", []) for lid in m["leden"]
                }
                lids.update(cites or {""})
        return dict(lids)

    app.dependency_overrides[get_store] = lambda: store
    try:
        body = (
            TestClient(app).get("/api/nodes/articles/w_1", params={"limit": 1}).json()
        )
    finally:
        app.dependency_overrides.pop(get_store, None)
    buckets = {
        (b["relation"], b["direction"], b["collection"]): b
        for b in body["neighbors"]["buckets"]
    }
    judgments = buckets[("REFERS_TO", "inbound", "judgments")]
    assert len(judgments["items"]) == 1 and judgments["total"] == 3
    assert judgments["lid_counts"] == counted("judgments") == {"1": 1, "2": 2, "": 1}
    documents = buckets[("REFERS_TO", "inbound", "documents")]
    assert documents["lid_counts"] == counted("documents") == {"1": 1, "": 1}
    assert buckets[("PART_OF", "outbound", "instruments")]["lid_counts"] is None


def test_an_article_counts_only_the_leden_it_has(store: GraphStore) -> None:
    """A citation can give an article the lid of another article it names: of an article
    with leden 1 and 2, a cited lid 3 or 4 is not counted (an edge that cites only those
    counts as citing none)."""
    from lawgraph.db.queries import nodes as node_queries

    store.bulk_insert_or_update_nodes(
        "articles",
        [
            {
                "key": "w_1",
                "type": "article",
                "labels": [],
                "props": {
                    "parts": [
                        {"id": "lid-1", "kind": "lid", "number": "1"},
                        {"id": "lid-2", "kind": "lid", "number": "2"},
                    ]
                },
            }
        ],
    )
    cited = {
        "judgments/j1": {"mentions": [{"leden": ["1", "3"]}]},
        "judgments/j2": {"mentions": [{"leden": ["4"]}]},
        "judgments/j3": {"mentions": [{"leden": ["2"]}]},
    }
    for n, (source, meta) in enumerate(cited.items()):
        store.bulk_insert_or_update_nodes(
            "judgments",
            [
                {
                    "key": source.split("/")[1],
                    "type": "judgment",
                    "labels": [],
                    "props": {},
                }
            ],
        )
        store.bulk_insert_or_update_edges(
            [{**_edge(f"r{n}", source, "articles/w_1", "REFERS_TO"), "meta": meta}]
        )
    data = node_queries.get_node_with_neighbors(store, "articles", "w_1")
    (bucket,) = data.buckets
    assert bucket.lid_counts == {"1": 1, "2": 1, "": 1}


def test_a_neighbor_for_the_canvas_has_only_what_it_draws(store: GraphStore) -> None:
    """``props=canvas``: of a neighbour only the props the canvas reads of its collection,
    in their order (of an actor its role, name and faction), and of its edge only the meta
    it reads, null when none; without it all as before."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    def node(collection: str, node_key: str, /, **props: Any) -> None:
        store.bulk_insert_or_update_nodes(
            collection,
            [{"key": node_key, "type": collection[:-1], "labels": [], "props": props}],
        )

    node("dossiers", "36547", number="36547", title="Wet", phases=[1, 2, 3])
    node(
        "documents",
        "d1",
        title="Memorie",
        sections=[{"text": "lang"}],
        kind="Memorie van toelichting",
        case_ids=["c1"],
        actors=[{"role": "minister", "name": "A", "faction": None, "person": "p1"}],
        date="2024-01-01",
    )
    node("members", "m1", name="A. Lid", party="VVD", birth_date="1970-01-01")
    node("instruments", "w", **{"title": "Wet x", "bwb_id": "BWBR0000001"})
    store.bulk_insert_or_update_edges(
        [
            {
                **_edge("e1", "documents/d1", "dossiers/36547", "PART_OF"),
                "meta": {
                    "snippet": "s",
                    "record_ids": ["r"],
                    "leden": ["1"],
                    "lid": "1",
                },
            },
            {
                **_edge("e2", "members/m1", "dossiers/36547", "AUTHORED"),
                "meta": {"record_ids": ["r"]},
            },
            _edge("e3", "instruments/w", "dossiers/36547", "LEGISLATED_IN"),
        ]
    )
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        canvas = client.get("/api/nodes/dossiers/36547", params={"props": "canvas"})
        full = client.get("/api/nodes/dossiers/36547")
        paper = client.get("/api/nodes/documents/d1")
    finally:
        app.dependency_overrides.pop(get_store, None)
    items = {
        item["key"]: item
        for bucket in canvas.json()["neighbors"]["buckets"]
        for item in bucket["items"]
    }
    assert items["d1"]["props"] == {
        "title": "Memorie",
        "kind": "Memorie van toelichting",
        "actors": [{"role": "minister", "name": "A", "faction": None}],
        "date": "2024-01-01",
        # the name of its first dossier: it has none in its props
        "dossier_short_title": None,
        # what it is, by its kind
        "kind_group": "overig",
    }
    assert items["d1"]["meta"] == {"snippet": "s", "leden": ["1"]}
    assert items["m1"]["props"] == {"name": "A. Lid", "party": "VVD"}
    assert items["m1"]["meta"] is None  # nothing the canvas reads: null, not {}
    assert items["w"]["props"] == {"title": "Wet x", "bwb_id": "BWBR0000001"}
    assert items["w"]["display_name"] is None or isinstance(
        items["w"]["display_name"], str
    )
    # the node itself, and the neighbours without the parameter, as before
    assert canvas.json()["node"] == full.json()["node"]
    whole = {
        item["key"]: item
        for bucket in full.json()["neighbors"]["buckets"]
        for item in bucket["items"]
    }
    assert whole["d1"]["props"]["kind"] == "Memorie van toelichting"
    # the cases of a paper stay on a neighbour: the timetable of a dossier finds the vote on
    # each amendment by them
    assert whole["d1"]["props"]["case_ids"] == ["c1"]
    assert paper.json()["node"]["props"]["case_ids"] == ["c1"]
    assert whole["m1"]["meta"] == {"record_ids": ["r"]}


def test_a_page_of_a_hub_reads_its_limit_in_key_order(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A page of the neighbours of a hub (6:162 BW: 2,000 citing judgments a bucket) reads
    its limit of edges in key order from the index, not the whole bucket to sort it (cold
    seconds on the full graph: 1,809 edges of 7:658 BW read from disk for 45 a bucket)."""
    hub = "articles/hub"
    store.bulk_insert_or_update_nodes(
        "articles", [{"key": "hub", "type": "article", "labels": [], "props": {}}]
    )
    store.bulk_insert_or_update_nodes(
        "judgments",
        [
            {"key": f"j{n}", "type": "judgment", "labels": [], "props": {}}
            for n in range(3000)
        ],
    )
    store.bulk_insert_or_update_edges(
        [_edge(f"r{n:05d}", f"judgments/j{n}", hub, "REFERS_TO") for n in range(3000)]
    )
    store.bulk_insert_or_update_edges(
        [
            _edge(f"o{n}", f"judgments/k{n}", f"articles/a{n % 3000}", "REFERS_TO")
            for n in range(30_000)
        ]
    )
    store.vacuum_analyze()
    calls = recorded(store, monkeypatch)
    node_queries.get_node_with_neighbors(store, "articles", "hub", limit=20)
    pages = [
        c for c in calls if c.params and "limit" in c.params and "offset" in c.params
    ]
    for page in pages:
        # read in index order, never a node's edges whole and sorted
        assert page.options.get("index_order"), page.options
    ((statement, params, *_),) = pages
    # as ``index_order``
    plan = explain(store, statement, params, disable=("bitmapscan",), analyze=True)
    read = 0.0
    for n in plan_nodes(plan):
        if n.get("Relation Name") == "edges":
            read += (n["Actual Rows"] + n.get("Rows Removed by Filter", 0)) * n[
                "Actual Loops"
            ]
    assert read <= 40, read
    # the page's keys from the index alone, in key order, and only its edges by their key
    # (a bucket read whole and sorted does not depend on how the planner estimates it)
    edges = [
        (n["Node Type"], n.get("Index Name"), n["Actual Rows"] * n["Actual Loops"])
        for n in plan_nodes(plan)
        if n.get("Relation Name") == "edges"
    ]
    assert edges == [
        ("Index Only Scan", "edges_to_cover", 20),
        ("Index Scan", "edges_pkey", 20),
    ], edges


def test_a_bucket_without_a_relation_has_its_page(store: GraphStore) -> None:
    """An edge without a relation is a bucket of its own (a relation is matched as equal,
    for the index; the bucket without one apart)."""
    store.bulk_insert_or_update_nodes("dossiers", [_node("dossiers", "1")[1]])
    store.bulk_insert_or_update_nodes("documents", [_node("documents", "a")[1]])
    store.bulk_insert_or_update_nodes("documents", [_node("documents", "b")[1]])
    store.bulk_insert_or_update_edges(
        [
            {**_edge("e1", "documents/a", "dossiers/1", "PART_OF")},
            {**_edge("e2", "documents/b", "dossiers/1", "PART_OF"), "relation": None},
        ]
    )
    data = node_queries.get_node_with_neighbors(store, "dossiers", "1")
    pages = {
        (b.facet.relation, b.facet.collection): [e.doc["key"] for e in b.entries]
        for b in data.buckets
    }
    assert pages == {("PART_OF", "documents"): ["a"], (None, "documents"): ["b"]}


def test_the_lids_of_an_article_are_counted_once_an_hour(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``lid_counts`` reads the meta of every edge of the article: kept ``LIDS_MAX_AGE``,
    also when an edge is written (every poll writes edges), then counted again."""
    from lawgraph.db import version_cache

    version_cache.clear()
    monkeypatch.setattr(version_cache, "VERSION_TTL", 0.0)
    store.bulk_insert_or_update_nodes(
        "articles", [{"key": "w_1", "type": "article", "labels": [], "props": {}}]
    )
    store.bulk_insert_or_update_edges(
        [
            {
                **_edge("r1", "judgments/j1", "articles/w_1", "REFERS_TO"),
                "meta": {"mentions": [{"leden": ["1"]}]},
            }
        ]
    )
    counted: list[str] = []
    count = node_queries._count_lids

    def counting(*args: Any) -> Any:
        counted.append("x")
        return count(*args)

    monkeypatch.setattr(node_queries, "_count_lids", counting)

    def lids() -> dict[str, int] | None:
        (bucket,) = node_queries.get_node_with_neighbors(
            store, "articles", "w_1"
        ).buckets
        return bucket.lid_counts

    assert lids() == {"1": 1} and lids() == {"1": 1}
    assert len(counted) == 1
    store.bulk_insert_or_update_edges(
        [
            {
                **_edge("r2", "judgments/j2", "articles/w_1", "REFERS_TO"),
                "meta": {"mentions": [{"leden": ["2"]}]},
            }
        ]
    )
    # kept, though an edge was written
    assert lids() == {"1": 1}
    assert len(counted) == 1
    monkeypatch.setattr(node_queries, "LIDS_MAX_AGE", 0.0)
    assert lids() == {"1": 1, "2": 1}
    assert len(counted) == 2


def test_the_neighborhood_leaves_out_the_rollups_of_an_activity(
    store: GraphStore,
) -> None:
    """A budget debate is about hundreds of cases: its ``case_ids`` and
    ``case_kinds_by_dossier`` (what ``normalize tk-dossiers`` rolls up, which the canvas does
    not read) are not in a neighbourhood; its other props are. A paper keeps its cases: the
    explorer's timetable of a dossier finds the vote on each amendment by them."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    store.bulk_insert_or_update_nodes(
        "dossiers",
        [{"key": "36800_vii", "type": "dossier", "labels": [], "props": {}}],
    )
    store.bulk_insert_or_update_nodes(
        "activities",
        [{"key": "a1", "type": "activity", "labels": [], "props": {
            "kind": "Plenair debat", "agenda_title": "Begroting",
            "case_ids": [f"cases/c{n}" for n in range(300)],
            "case_kinds_by_dossier": {"36800-VII": ["Begroting"]}}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "documents",
        [{"key": "am1", "type": "document", "labels": [], "props": {
            "kind": "Amendement", "case_ids": ["cases/c7"]}}],
    )  # fmt: skip
    store.bulk_insert_or_update_edges(
        [
            _edge("e1", "activities/a1", "dossiers/36800_vii", "ABOUT"),
            _edge("e2", "documents/am1", "dossiers/36800_vii", "PART_OF"),
        ]
    )
    app.dependency_overrides[get_store] = lambda: store
    try:
        found = TestClient(app).get("/api/nodes/dossiers/36800_vii/neighborhood").json()
    finally:
        app.dependency_overrides.pop(get_store, None)
    (activity,) = [n for n in found["nodes"] if n["id"] == "activities/a1"]
    assert activity["props"]["kind"] == "Plenair debat"
    assert "case_ids" not in activity["props"]
    assert "case_kinds_by_dossier" not in activity["props"]
    (amendment,) = [n for n in found["nodes"] if n["id"] == "documents/am1"]
    assert amendment["props"]["case_ids"] == ["cases/c7"]


def test_a_neighborhood_for_the_canvas_has_only_what_it_draws(
    store: GraphStore,
) -> None:
    """``props=canvas``: a node of the neighbourhood carries the props the canvas reads of
    its collection (of an actor its role, name and faction), as a neighbour of
    ``props=canvas`` does; the focal node and the edges as without it."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    store.bulk_insert_or_update_nodes(
        "dossiers",
        [{"key": "36547", "type": "dossier", "labels": [], "props": {"title": "Wet"}}],
    )
    store.bulk_insert_or_update_nodes(
        "documents",
        [{"key": "d1", "type": "document", "labels": [], "props": {
            "title": "Memorie", "kind": "Memorie van toelichting", "date": "2024-01-01",
            "sections": [{"text": "lang"}], "external_id": "x", "url": "https://x",
            "actors": [{"role": "minister", "name": "A", "faction": None, "person": "p1"}]}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "decisions",
        [{"key": "v1", "type": "decision", "labels": [], "props": {
            "kind": "Motie", "tally": {"voor": 80}, "dossier_numbers": ["36547"]}}],
    )  # fmt: skip
    store.bulk_insert_or_update_edges(
        [
            _edge("e1", "documents/d1", "dossiers/36547", "PART_OF"),
            _edge("e2", "decisions/v1", "dossiers/36547", "ABOUT"),
        ]
    )
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        path = "/api/nodes/dossiers/36547/neighborhood"
        canvas = client.get(path, params={"props": "canvas"}).json()
        full = client.get(path).json()
    finally:
        app.dependency_overrides.pop(get_store, None)
    paper = next(n for n in canvas["nodes"] if n["id"] == "documents/d1")
    assert paper["props"] == {
        "title": "Memorie",
        "kind": "Memorie van toelichting",
        "date": "2024-01-01",
        "actors": [{"role": "minister", "name": "A", "faction": None}],
        # the name of its first dossier, as a neighbour of ``props=canvas`` has it
        "dossier_short_title": None,
        "kind_group": "overig",
    }
    vote = next(n for n in canvas["nodes"] if n["id"] == "decisions/v1")
    assert vote["props"]["kind"] == "Motie" and "tally" not in vote["props"]
    whole = next(n for n in full["nodes"] if n["id"] == "documents/d1")
    assert whole["props"]["url"] == "https://x"
    assert canvas["nodes"][0] == full["nodes"][0]  # the focal node
    assert canvas["edges"] == full["edges"]


def test_the_neighbors_of_a_bucket_are_looked_up_in_their_table_alone(
    graph: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The view ``nodes`` is every table of the graph: each neighbour was looked up in all
    of them, 17 index probes for one (a budget dossier of 200 papers, 1.5 s cold)."""
    ran = recorded(graph, monkeypatch, "_stream")
    node_queries.get_node_with_neighbors(graph, "dossiers", "1", limit=2)
    (statement, params) = next(
        (c.statement, c.params) for c in ran if "AS direction, b.collection" in c.text
    )
    plan = str(explain(graph, statement, params))
    read = set(re.findall(r"'Relation Name': '(\w+)'", plan))
    # the edges, and of the nodes: the papers of the PART_OF bucket, the dossier of the other
    assert read <= {"edges", "documents", "dossiers", "lg_judgment_light"}, read


def test_the_canvas_names_an_annex_and_a_version_of_a_law(store: GraphStore) -> None:
    """``props=canvas``: an annex has its label and title, a version of a law the
    citation title of its law (``instrument_citation_title``, which its props lack),
    in the neighbourhood and as a neighbour alike."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": "bwbr0001941", "type": "instrument", "labels": [], "props": {
            "bwb_id": "BWBR0001941", "citation_title": "Opiumwet", "kind": "wet"}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "annexes",
        [{"key": "bwbr0001941_annex_ii", "type": "annex", "labels": [], "props": {
            "bwb_id": "BWBR0001941", "label": "II", "title": "Lijst II",
            "description": "Middelen", "entries": [{"index": 1, "name": "Cannabis"}],
            "source": "bwb"}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "instrument_versions",
        [{"key": "bwbr0001941_2025_01_01", "type": "instrument_version", "labels": [],
          "props": {"bwb_id": "BWBR0001941", "valid_from": "2025-01-01",
                    "current": True, "state_url": "https://x"}}],
    )  # fmt: skip
    store.bulk_insert_or_update_edges(
        [
            _edge("e1", "annexes/bwbr0001941_annex_ii", "instruments/bwbr0001941",
                  "PART_OF"),
            _edge("e2", "instrument_versions/bwbr0001941_2025_01_01",
                  "instruments/bwbr0001941", "VERSION_OF"),
        ]
    )  # fmt: skip
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        path = "/api/nodes/instruments/bwbr0001941"
        around = client.get(f"{path}/neighborhood", params={"props": "canvas"}).json()
        neighbors = client.get(path, params={"props": "canvas"}).json()
    finally:
        app.dependency_overrides.pop(get_store, None)
    by_id = {n["id"]: n["props"] for n in around["nodes"]}
    assert by_id["annexes/bwbr0001941_annex_ii"] == {
        "source": "bwb",
        "bwb_id": "BWBR0001941",
        "label": "II",
        "title": "Lijst II",
    }
    assert by_id["instrument_versions/bwbr0001941_2025_01_01"] == {
        "bwb_id": "BWBR0001941",
        "valid_from": "2025-01-01",
        "current": True,
        "instrument_citation_title": "Opiumwet",
        # its ``valid_from`` as its date (``node_date``)
        "date": "2025-01-01",
    }
    items = {
        item["key"]: item["props"]
        for bucket in neighbors["neighbors"]["buckets"]
        for item in bucket["items"]
    }
    assert items["bwbr0001941_annex_ii"]["label"] == "II"
    assert items["bwbr0001941_2025_01_01"]["instrument_citation_title"] == "Opiumwet"


@pytest.fixture()
def minister(store: GraphStore) -> GraphStore:
    """A member who signed 6 cases and 6 papers and served in a cabinet; one case's edge
    reaches a case that is gone."""
    nodes = [_node("members", "m"), _node("cabinets", "c1")]
    nodes += [_node("cases", f"k{n}") for n in range(1, 7)]
    nodes += [_node("documents", f"d{n}") for n in range(1, 7)]
    for collection, doc in nodes:
        store.bulk_insert_or_update_nodes(collection, [doc])
    edges = [_edge("s", "members/m", "cabinets/c1", "SERVED_IN")]
    edges += [
        _edge(f"k{n}", "members/m", f"cases/k{n}", "AUTHORED") for n in range(1, 7)
    ]
    edges += [_edge("k9", "members/m", "cases/k9", "AUTHORED")]  # gone
    edges += [
        _edge(f"d{n}", "members/m", f"documents/d{n}", "AUTHORED") for n in range(1, 7)
    ]
    store.bulk_insert_or_update_edges(edges)
    return store


def _kept(hood: dict[str, Any]) -> dict[str, list[str]]:
    found: dict[str, list[str]] = {}
    for n in hood["nodes"]:
        collection, _, key = n["id"].partition("/")
        found.setdefault(collection, []).append(key)
    return found


def test_a_capped_neighborhood_shares_the_cap_among_its_collections(
    minister: GraphStore,
) -> None:
    """A level is not kept in one order until the cap (every case before any paper: a
    minister's 148 cases and none of his 1,483 papers): a collection with fewer neighbours
    than its share is kept whole, the rest of the cap goes in equal shares to the others,
    each in the key order of its edges; what a collection cannot fill goes to the others."""
    hood = node_queries.get_node_neighborhood(minister, "members", "m", depth=1, cap=7)
    assert _kept(hood) == {
        "cabinets": ["c1"],
        "cases": ["k1", "k2", "k3"],
        "documents": ["d1", "d2", "d3"],
    }
    # of the first level per collection: its neighbours there (from the edges: the gone
    # case among them) and those kept
    assert hood["buckets"] == [
        {"collection": "cabinets", "total": 1, "kept": 1},
        {"collection": "cases", "total": 7, "kept": 3},
        {"collection": "documents", "total": 6, "kept": 3},
    ]
    # the same walk gives the same nodes, call after call
    again = node_queries.get_node_neighborhood(minister, "members", "m", depth=1, cap=7)
    assert again == hood
    # a cap one short of a fair split: the earlier collection takes the odd one
    odd = node_queries.get_node_neighborhood(minister, "members", "m", depth=1, cap=6)
    assert {c: len(keys) for c, keys in _kept(odd).items()} == {
        "cabinets": 1,
        "cases": 3,
        "documents": 2,
    }
    # without a cap that binds, every neighbour
    whole = node_queries.get_node_neighborhood(minister, "members", "m", depth=1)
    assert {c: len(keys) for c, keys in _kept(whole).items()} == {
        "cabinets": 1,
        "cases": 6,
        "documents": 6,
    }


@pytest.fixture()
def law(store: GraphStore) -> GraphStore:
    """A law with 12 articles, 12 papers citing it (``a…``, first in id order among the
    documents), 2 papers amending it, one of which cites it too, and a law it refers to.
    Each article is cited by 3 papers (``c…``), and each of those amended by a dossier."""
    documents = [f"a{n:02}" for n in range(1, 13)] + ["m1"]
    citing = [f"c{n:02}{m}" for n in range(1, 13) for m in range(3)]
    for collection, keys in [
        ("instruments", ["wet", "ander"]),
        ("articles", [f"w{n:02}" for n in range(1, 13)]),
        ("documents", documents + citing),
        ("dossiers", [f"d{key}" for key in citing]),
    ]:
        store.bulk_insert_or_update_nodes(
            collection, [_node(collection, key)[1] for key in keys]
        )
    store.bulk_insert_or_update_edges(
        [
            *(
                _edge(f"p{n}", f"articles/w{n:02}", "instruments/wet", "PART_OF")
                for n in range(1, 13)
            ),
            *(
                _edge(f"r{n}", f"documents/a{n:02}", "instruments/wet", "REFERS_TO")
                for n in range(1, 13)
            ),
            _edge("am1", "documents/m1", "instruments/wet", "AMENDS"),
            _edge("am2", "documents/a01", "instruments/wet", "AMENDS"),
            _edge("out", "instruments/wet", "instruments/ander", "REFERS_TO"),
            *(
                _edge(
                    f"c{key}", f"documents/{key}", f"articles/w{key[1:3]}", "REFERS_TO"
                )
                for key in citing
            ),
            *(
                _edge(f"d{key}", f"documents/{key}", f"dossiers/d{key}", "PART_OF")
                for key in citing
            ),
        ]
    )
    return store


def test_the_cap_is_shared_per_relation_direction_and_collection(
    law: GraphStore,
) -> None:
    """Papers citing the law do not push out the articles, the amendments or the law it
    refers to; a paper that both amends and cites has one place. Within each the first by
    the keys of their edges (``p1``, ``p10``, ``p11``, ``p12``, ``p2``)."""
    hood = node_queries.get_node_neighborhood(law, "instruments", "wet", depth=1, cap=9)
    assert _kept(hood) == {
        "articles": ["w01", "w10", "w11", "w12"],
        "documents": ["a01", "a10", "a11", "m1"],
        "instruments": ["ander"],
    }
    assert {b["collection"]: b["kept"] for b in hood["buckets"]} == {
        "articles": 4,
        "documents": 4,
        "instruments": 1,
    }


def test_a_step_further_changes_what_a_large_law_shows(law: GraphStore) -> None:
    """A step further holds the cap and adds a level, from the level before, of which it
    keeps what the step before kept."""

    def hood(depth: int) -> dict[str, list[str]]:
        return _kept(
            node_queries.get_node_neighborhood(
                law, "instruments", "wet", depth=depth, cap=16
            )
        )

    one, two, three = hood(1), hood(2), hood(3)
    assert "dossiers" not in two
    assert "dossiers" in three

    def citing(found: dict[str, list[str]]) -> list[str]:
        return [k for k in found["documents"] if k.startswith("c")]

    assert citing(one) == []
    assert len(citing(two)) > len(citing(three)) > 0
    assert two["articles"] == three["articles"]
    assert set(two["articles"]) < set(one["articles"])
    assert [sum(len(keys) for keys in f.values()) for f in (one, two, three)] == [
        16
    ] * 3


def test_a_cap_that_binds_is_filled_also_when_the_levels_below_are_small(
    store: GraphStore,
) -> None:
    """What a deeper level leaves goes round again and is walked on from: 10 of 12 are kept
    though the first pass found only 5 and 1 below."""
    keys = [f"n{n:02}" for n in range(1, 11)]
    store.bulk_insert_or_update_nodes(
        "documents",
        [_node("documents", key)[1] for key in ["f", "x1", "x2", *keys]],
    )
    store.bulk_insert_or_update_edges(
        [
            *(_edge(key, "documents/f", f"documents/{key}", "CITES") for key in keys),
            _edge("x1", "documents/n01", "documents/x1", "CITES"),
            _edge("x2", "documents/n10", "documents/x2", "CITES"),
        ]
    )
    hood = node_queries.get_node_neighborhood(store, "documents", "f", depth=2, cap=11)
    assert len(hood["nodes"]) == 11
    assert "documents/x1" in {n["id"] for n in hood["nodes"]}


def test_a_walk_that_fits_the_cap_keeps_every_node_within_its_steps(
    store: GraphStore,
) -> None:
    """The first level is larger than its half of the cap, the walk fits it: every node, as
    breadth first, also the one (``far``) that only a path through a late neighbour reaches
    in time."""
    keys = [f"n{n:02}" for n in range(1, 11)]
    store.bulk_insert_or_update_nodes(
        "documents",
        [_node("documents", key)[1] for key in ["f", "a", "b", "far", *keys]],
    )
    store.bulk_insert_or_update_edges(
        [
            *(_edge(key, "documents/f", f"documents/{key}", "CITES") for key in keys),
            _edge("n01a", "documents/n01", "documents/a", "CITES"),
            _edge("ab", "documents/a", "documents/b", "CITES"),
            _edge("n10b", "documents/n10", "documents/b", "CITES"),
            _edge("bfar", "documents/b", "documents/far", "CITES"),
        ]
    )
    hood = node_queries.get_node_neighborhood(store, "documents", "f", depth=3, cap=14)
    assert {n["id"] for n in hood["nodes"]} == {
        *(f"documents/{key}" for key in keys),
        "documents/a",
        "documents/b",
        "documents/far",
    }


def test_the_first_level_alone_keeps_up_to_2000(store: GraphStore) -> None:
    """Every direct neighbour of a node (``depth=1``, "alles laden"): past the cap of a
    deeper walk (1,000), up to 2,000; a deeper walk keeps 1,000 at most."""
    store.bulk_insert_or_update_nodes("dossiers", [_node("dossiers", "1")[1]])
    store.execute(
        "INSERT INTO documents (id, type, props)"
        " SELECT 'documents/d' || n, 'document', '{}'::json"
        " FROM generate_series(1, 1200) n"
    )
    store.execute(
        "INSERT INTO edges (key, from_id, to_id, doc)"
        " SELECT 'p' || n, 'documents/d' || n, 'dossiers/1',"
        " json_build_object('relation', 'PART_OF', 'status', 'canoniek')"
        " FROM generate_series(1, 1200) n"
    )
    first = node_queries.get_node_neighborhood(
        store, "dossiers", "1", depth=1, cap=1500
    )
    assert len(first["nodes"]) == 1200
    assert first["buckets"] == [
        {"collection": "documents", "total": 1200, "kept": 1200}
    ]
    deeper = node_queries.get_node_neighborhood(
        store, "dossiers", "1", depth=2, cap=1500
    )
    assert len(deeper["nodes"]) == node_queries.NEIGHBORHOOD_CAP == 1000
    # the buckets are counted in the database: no neighbour's id comes back
    rows = list(
        store.query(
            node_queries._buckets_sql(node_queries.NO_FILTER),
            {
                **node_queries._walk_params("dossiers/1", 1, 1, node_queries.NO_FILTER),
                "kept": [f"documents/d{n}" for n in range(1, 11)],
            },
        )
    )
    assert rows == [{"collection": "documents", "total": 1200, "kept": 10}]


def test_a_dossier_has_its_short_title_and_a_law_its_kind(store: GraphStore) -> None:
    """A dossier carries the name it goes by (``short_title``, from its title) as the node
    itself, as a neighbour and in a neighbourhood, with every prop and on the canvas; a law
    on the canvas its ``kind``, as its own page has it."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    title = (
        "Regels ter bevordering van een hoog niveau van cyberbeveiliging in de Unie "
    )
    store.bulk_insert_or_update_nodes(
        "dossiers",
        [{"key": "36764", "type": "dossier", "labels": [], "props": {
            "label": "36764", "number": "36764",
            "title": f"{title}(Cyberbeveiligingswet)"}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": "bwbr0051234", "type": "instrument", "labels": [], "props": {
            "bwb_id": "BWBR0051234", "citation_title": "Cyberbeveiligingswet",
            "kind": "wet", "article_count": 70}}],
    )  # fmt: skip
    store.bulk_insert_or_update_edges(
        [_edge("e1", "instruments/bwbr0051234", "dossiers/36764", "LEGISLATED_IN")]
    )
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        dossier = "/api/nodes/dossiers/36764"
        law = "/api/nodes/instruments/bwbr0051234"
        answers = {
            (path, props): client.get(path, params={"props": props}).json()
            for path in (dossier, f"{dossier}/neighborhood", law, f"{law}/neighborhood")
            for props in ("full", "canvas")
        }
    finally:
        app.dependency_overrides.pop(get_store, None)

    def found(answer: dict[str, Any], node_id: str) -> dict[str, Any]:
        nodes = answer.get("nodes") or [answer["node"]] + [
            item for b in answer["neighbors"]["buckets"] for item in b["items"]
        ]
        return next(n["props"] for n in nodes if n["id"] == node_id)

    for answer in answers.values():
        assert found(answer, "dossiers/36764")["short_title"] == "Cyberbeveiligingswet"
        assert found(answer, "instruments/bwbr0051234")["kind"] == "wet"
    canvas = found(answers[(dossier, "canvas")], "instruments/bwbr0051234")
    assert canvas == {
        "bwb_id": "BWBR0051234",
        "citation_title": "Cyberbeveiligingswet",
        "kind": "wet",
    }
