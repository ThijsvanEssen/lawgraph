"""The warm-up of the API on a real PostgreSQL: it computes its parts, and says for which
data version it is done (``/api/health`` ``warm``)."""

from __future__ import annotations

import datetime as dt
from functools import partial
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import Response

from lawgraph.api import law_networks, response_cache, warm
from lawgraph.api.params import Tier
from lawgraph.api.routes import decisions, documents, instruments, judgments
from lawgraph.core.time import dutch_today
from lawgraph.db import GraphStore, request_context, version_cache, whole_answers
from lawgraph.db.queries import _bm25, warm_nodes
from lawgraph.db.queries.articles import get_article_cited_by
from tests.fakes import ManualClock, until
from tests.pg.plans import recorded


def test_the_warm_up_is_done_for_the_data_as_it_was(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(warm, "_warmed", None)
    assert not warm.is_warm(store.data_version())

    warm.warm_up(store)
    assert warm.is_warm(store.data_version())
    assert warm.warmed_version() == store.data_version()

    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": "x", "type": "instrument", "labels": [], "props": {"title": "x"}}],
    )
    assert not warm.is_warm(store.data_version())  # the data changed: warm again


def test_a_warm_up_stops_when_newer_data_arrives(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Between its parts the warm-up asks whether the data changed; it stops then, and is
    not done for the old version. Not the first of a process, which goes on."""
    monkeypatch.setattr(warm, "_warmed", "earlier")
    asked: list[str] = []

    def stats_while_a_pipeline_writes(store_: GraphStore) -> None:
        asked.append("stats")
        store_.bulk_insert_or_update_nodes(
            "instruments",
            [{"key": "y", "type": "instrument", "labels": [], "props": {}}],
        )

    monkeypatch.setattr(
        warm,
        "PARTS",
        (
            warm.Part("stats", stats_while_a_pipeline_writes),
            warm.Part("coverage", lambda s: asked.append("coverage")),
        ),
    )
    warm.warm_up(store)
    assert asked == ["stats"]  # stopped before the next part
    assert not warm.is_warm(store.data_version())


def test_the_tail_is_warmed_after_the_rest_and_warm_waits_for_it(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``TAIL`` runs after ``PARTS``, each in its order, not beside them: the disk is what
    the warm-up waits for. The warm-up is done (``warm``) only when the last part of the
    tail is, and not when newer data arrives during it."""
    monkeypatch.setattr(warm, "_warmed", None)
    ran: list[str] = []
    warm_then: list[bool] = []

    def part(name: str):
        def run(store_: GraphStore) -> None:
            ran.append(name)
            warm_then.append(warm.is_warm(store_.data_version()))

        return run

    monkeypatch.setattr(
        warm, "PARTS", (warm.Part("a", part("a")), warm.Part("b", part("b")))
    )
    monkeypatch.setattr(
        warm, "TAIL", (warm.Part("t1", part("t1")), warm.Part("t2", part("t2")))
    )
    monkeypatch.setattr(warm, "_warm_articles", lambda *args: None)
    monkeypatch.setattr(warm, "_warm_search_terms", lambda store_: None)
    warm.warm_up(store)
    assert ran == ["a", "b", "t1", "t2"]
    assert warm_then == [False] * 4
    assert warm.is_warm(store.data_version())

    def writes(store_: GraphStore) -> None:
        store_.bulk_insert_or_update_nodes(
            "instruments",
            [{"key": "t", "type": "instrument", "labels": [], "props": {}}],
        )

    monkeypatch.setattr(
        warm, "TAIL", (warm.Part("t1", writes), warm.Part("t2", part("t2")))
    )
    monkeypatch.setattr(warm, "PARTS", ())
    monkeypatch.setattr(warm, "_warmed", "earlier")
    ran.clear()
    warm.warm_up(store)
    assert "t2" not in ran  # the tail stopped: the data changed
    assert warm.warmed_version() == "earlier"


def _seed_lists(store: GraphStore) -> None:
    store.bulk_insert_or_update_nodes(
        "judgments",
        [
            {"key": f"j{n}", "type": "judgment", "labels": [],
             "props": {"ecli": f"ECLI:NL:HR:2020:{n}", "source": "rechtspraak",
                       "date_eff": "2020-03-01", "tier": "hoge_raad",
                       "subjects": ["Strafrecht"]}}
            for n in range(3)
        ],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": "wet", "type": "instrument", "labels": [],
          "props": {"jurisdiction": "nl", "kind": "wet", "article_count": 2}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "documents",
        [{"key": "d1", "type": "document", "labels": ["TK"],
          "props": {"kind": "Motie", "date": "2024-01-01"}}],
    )  # fmt: skip
    store.bulk_insert_or_update_nodes(
        "decisions",
        [{"key": "s1", "type": "decision", "labels": ["TK"],
          "props": {"kind": "Motie", "passed": True, "date": "2024-01-01",
                    "dossier_numbers": []}}],
    )  # fmt: skip


def test_the_common_filters_are_kept_as_the_explorer_asks_them(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After a warm-up each route, asked with the query the explorer sends, finds its total
    and facets kept: an answer is kept per filter, so another form of a filter counts anew."""
    _seed_lists(store)
    warm.forget()
    version_cache.clear()
    with request_context.in_background():
        warm.warm_up(store)
    calls = recorded(store, monkeypatch)
    answers: list[Any] = [
        judgments.list_judgments(
            store=store, response=Response(), limit=1, tier=[Tier("hoge_raad")]
        ),
        judgments.list_judgments(
            store=store, response=Response(), limit=1, subject_area="Strafrecht"
        ),
        judgments.list_judgments(
            store=store,
            response=Response(),
            limit=1,
            date_from=dt.date(2020, 1, 1),
            date_to=dt.date(2020, 12, 31),
        ),
        instruments.list_instruments(
            store=store,
            response=Response(),
            limit=1,
            article_count_min=1,
            jurisdiction="nl",
        ),
        instruments.list_instruments(
            store=store,
            response=Response(),
            limit=1,
            article_count_min=1,
            kind="verdrag",
        ),
        documents.list_chamber_documents(
            store=store, response=Response(), limit=1, chamber="EK"
        ),
        documents.list_chamber_documents(
            store=store, response=Response(), limit=1, chamber="TK", kind="Motie"
        ),
        decisions.list_decisions(
            store=store, response=Response(), limit=1, chamber="TK", kind="Motie"
        ),
        decisions.list_decisions(
            store=store, response=Response(), limit=1, chamber="EK", passed=True
        ),
    ]
    assert [answer.partial for answer in answers] == [False] * len(answers)
    counted = [
        c.text for c in calls if "count(*)" in c.text or "count(DISTINCT" in c.text
    ]
    assert not counted, counted


def test_newer_data_stops_the_common_filters_and_what_follows(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The warm-up of the newer data cannot begin before this one ends (B31): it stops
    between two filters, and the hourly parts are not spent on data out of date."""
    asked: list[str] = []

    def writes() -> None:
        asked.append("first")
        store.bulk_insert_or_update_nodes(
            "instruments",
            [{"key": "new", "type": "instrument", "labels": [], "props": {}}],
        )

    monkeypatch.setattr(warm, "PARTS", ())
    monkeypatch.setattr(warm, "TAIL", ())
    monkeypatch.setattr(
        warm,
        "_common_filter_parts",
        lambda store_: iter(
            [
                warm.Part("first", lambda s: writes()),
                warm.Part("second", lambda s: asked.append("second")),
            ]
        ),
    )
    monkeypatch.setattr(warm, "_warm_articles", lambda *a: asked.append("articles"))
    monkeypatch.setattr(warm, "_warm_search_terms", lambda *a: asked.append("terms"))
    warm.forget()
    version = store.data_version()
    warm.warm_up(store)
    assert asked == ["first"]
    assert warm.warmed_version() == version  # warm before the lists began
    assert warm._due("most cited articles", store.name, warm.ARTICLES_EVERY)
    # a warm-up that was stopped goes on with the next one, not after its hours
    assert warm._due("common filters", store.name, warm.COMMON_FILTERS_EVERY)


def test_the_common_filters_are_counted_once_in_their_hours(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []
    monkeypatch.setattr(warm, "PARTS", ())
    monkeypatch.setattr(warm, "TAIL", ())
    monkeypatch.setattr(
        warm,
        "_common_filter_parts",
        lambda store_: iter([warm.Part("a", lambda s: asked.append("a"))]),
    )
    monkeypatch.setattr(warm, "_warm_articles", lambda *a: None)
    monkeypatch.setattr(warm, "_warm_neighborhoods", lambda *a: None)
    monkeypatch.setattr(warm, "_warm_chains", lambda *a: None)
    monkeypatch.setattr(warm, "_warm_search_terms", lambda *a: None)
    warm.forget()
    warm.warm_up(store)
    warm.warm_up(store)
    assert asked == ["a"]


def test_a_filter_that_fails_leaves_the_others(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[str] = []

    def fails() -> None:
        raise RuntimeError("no")

    monkeypatch.setattr(
        warm,
        "_common_filter_parts",
        lambda store_: iter(
            [
                warm.Part("a", lambda s: fails()),
                warm.Part("b", lambda s: asked.append("b")),
            ]
        ),
    )
    warm._warm_common_filters(store, store.data_version())
    assert asked == ["b"]


def test_the_warm_up_searches_the_terms_searched_most(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """At most ``WARM_SEARCH_TERMS``, each asked ``MIN_COUNT`` times or more; none without
    counts."""
    from collections import Counter

    from lawgraph.core import search_stats

    searched: list[str] = []
    monkeypatch.setattr(warm, "search_all", lambda store_, q, **k: searched.append(q))
    monkeypatch.setattr(warm, "SEARCH_STATS_DIR", tmp_path / "none")
    warm._warm_search_terms(store)
    assert searched == []  # no counts: nothing searched

    monkeypatch.setattr(warm, "SEARCH_STATS_DIR", tmp_path)
    counts = Counter({f"term {n}": 20 - n for n in range(8)})
    counts["rechtszaak jansen"] = 2  # asked too rarely: never searched by the warm-up
    search_stats.merge_day(tmp_path, dutch_today().isoformat(), counts)
    warm._warm_search_terms(store)
    assert searched == [f"term {n}" for n in range(warm.WARM_SEARCH_TERMS)]


def test_the_warm_up_leaves_a_word_most_judgments_hold(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch, tmp_path
) -> None:
    """Its search would rank every judgment that holds it: not searched by the warm-up."""
    from collections import Counter

    from lawgraph.core import search_stats
    from tests.pg.search_graph import judgments_with_words

    judgments_with_words(store, 2000)
    searched: list[str] = []
    monkeypatch.setattr(warm, "search_all", lambda store_, q, **k: searched.append(q))
    monkeypatch.setattr(warm, "SEARCH_STATS_DIR", tmp_path)
    search_stats.merge_day(
        tmp_path,
        dutch_today().isoformat(),
        Counter({"beroep": 30, "zeldzaamheid": 20, "beroep zeldzaamheid": 10}),
    )
    share = partial(_bm25.common_share, store, "judgments", "summary")
    assert share(["beroep"]) > warm.COMMON_SHARE
    assert share(["zeldzaamheid"]) <= warm.COMMON_SHARE
    warm._warm_search_terms(store)
    # every word of the last must be held, so it is as rare as its rarest word
    assert searched == ["zeldzaamheid", "beroep zeldzaamheid"]


def test_a_write_waits_for_the_least_time_between_two_warm_ups(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """On a real database: a write raises the data version, and the warm-up of the new
    data waits until ``LAWGRAPH_WARM_UP_MIN_INTERVAL`` has gone by since the last began."""
    from lawgraph.db import version_cache

    clock = ManualClock()
    interval = 1.0
    done: list[tuple[float, str]] = []
    monkeypatch.setattr(version_cache, "_clock", clock)
    monkeypatch.setattr(version_cache, "VERSION_TTL", 0)
    monkeypatch.setattr(version_cache, "WARM_UP_SETTLE", 0.05)
    monkeypatch.setattr(version_cache, "WARM_UP_MIN_INTERVAL", interval)
    monkeypatch.setattr(
        version_cache,
        "_warmers",
        [lambda s: done.append((clock.now(), s.data_version()))],
    )

    version_cache._version(store)  # the version this process knows
    version_cache.warm(store, settle=0)
    assert until(lambda: len(done) == 1)
    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": "z", "type": "instrument", "labels": [], "props": {"title": "z"}}],
    )
    version_cache._version(store)  # a request sees the new version: a warm-up is wanted
    assert version_cache.computing(store)  # it waits, and health says so
    clock.move_to_wait(interval)  # not the settle: it is held back
    assert until(lambda: len(done) == 2)
    assert done[1][0] - done[0][0] == pytest.approx(interval)
    assert done[1][1] == store.data_version()  # of the new data


def test_the_terms_searched_most_are_searched_at_most_once_an_hour(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Their search reads pages into the memory of the database and keeps their document
    frequencies per data version: a warm-up after a poll that wrote leaves them when they
    were searched less than an hour ago."""
    searched: list[int] = []
    monkeypatch.setattr(warm, "_warm_search_terms", lambda s: searched.append(1))
    warm.warm_up(store)
    assert searched == [1]  # the first warm-up of the process

    store.bulk_insert_or_update_nodes(
        "judgments",
        [{"key": "poll", "type": "judgment", "labels": [], "props": {"title": "p"}}],
    )
    warm.warm_up(store)  # a poll wrote: everything else is warmed again
    assert warm.is_warm(store.data_version())
    assert searched == [1]

    monkeypatch.setattr(warm, "SEARCH_TERMS_EVERY", 0.0)  # an hour later
    warm.warm_up(store)
    assert searched == [1, 1]


def test_a_part_is_left_out_while_its_tables_stand_still(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A poll of judgments warms what reads judgments again, and leaves the list of the
    instruments: a part is left out while the tables its answers name stand still. One
    that asks an answer naming none (the feed, the data stand) runs every time."""
    ran: list[str] = []
    run = warm._run

    def recorded(name: str, part) -> bool:
        ran.append(name)
        return run(name, part)

    monkeypatch.setattr(warm, "_run", recorded)
    warm.warm_up(store)
    assert {"coverage", "instruments"} <= set(ran)

    ran.clear()
    store.bulk_insert_or_update_nodes(
        "judgments",
        [{"key": "poll", "type": "judgment", "labels": [], "props": {"title": "p"}}],
    )
    warm.warm_up(store)
    assert {"coverage", "judgments", "home summary", "data as of"} <= set(ran)
    assert not {"instruments", "search instruments"} & set(ran)
    assert warm.is_warm(store.data_version())

    ran.clear()
    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": "x", "type": "instrument", "labels": [], "props": {"title": "x"}}],
    )
    warm.warm_up(store)
    assert "instruments" in ran
    assert not {"coverage", "judgments"} & set(ran)

    # the next day: an answer that names today is gone at midnight (``get_delegated_by_law``)
    ran.clear()
    monkeypatch.setattr(warm, "dutch_today", lambda: dt.date(2099, 1, 1))
    warm.warm_up(store)
    assert "regulations under a law" in ran


def test_the_most_cited_articles_are_warmed_in_full_then_until_newer_data(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The articles cited ``WARM_ARTICLE_CITATIONS`` times or more, the most cited first:
    the ``WARM_ARTICLES_FIRST`` also when a pipeline writes meanwhile, the others only
    until it does, so the warm-up of the newer data can begin."""
    at_least = warm_nodes.WARM_ARTICLE_CITATIONS
    store.bulk_insert_or_update_nodes(
        "articles",
        [{"key": key, "type": "article", "labels": [],
          "props": {"inbound_citation_count": n}}
         for key, n in (("low", at_least - 1), ("top", at_least * 9),
                        ("next", at_least * 2), ("last", at_least))],
    )  # fmt: skip
    version = store.data_version()
    opened: list[str] = []

    def node(store_: GraphStore, collection: str, key: str) -> None:
        opened.append(key)
        if key == "top":  # a pipeline writes while it is warmed
            store_.bulk_insert_or_update_nodes(
                "instruments",
                [{"key": "z", "type": "instrument", "labels": [], "props": {}}],
            )

    monkeypatch.setattr(warm, "WARM_ARTICLES_FIRST", 2)
    monkeypatch.setattr(warm_nodes, "get_node_with_neighbors", node)
    monkeypatch.setattr(warm_nodes, "get_article_cited_by", lambda *a, **k: None)
    warm._warm_articles(store, version)
    assert opened == ["top", "next"]


def test_the_articles_are_warmed_at_most_once_an_hour(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A poll every half hour does not start the part of up to half an hour again: a
    warm-up after one leaves the articles when it began them less than
    ``ARTICLES_EVERY`` ago."""
    warmed: list[int] = []
    monkeypatch.setattr(warm, "_warm_articles", lambda *a: warmed.append(1))
    monkeypatch.setattr(warm, "_warm_search_terms", lambda store_: None)
    warm.warm_up(store)
    assert warmed == [1]

    store.bulk_insert_or_update_nodes(
        "judgments",
        [{"key": "poll", "type": "judgment", "labels": [], "props": {"title": "p"}}],
    )
    warm.warm_up(store)  # a poll wrote: everything else is warmed again
    assert warm.is_warm(store.data_version())
    assert warmed == [1]

    monkeypatch.setattr(warm, "ARTICLES_EVERY", 0.0)  # an hour later
    warm.warm_up(store)
    assert warmed == [1, 1]


def test_the_articles_are_warmed_after_the_warm_up_is_done(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A deploy waits for ``warm`` (``/api/health``); the most cited articles take minutes
    and are not waited for: the warm-up is done for the data before they are warmed."""
    monkeypatch.setattr(warm, "_warmed", None)
    warm_while_warming: list[bool] = []
    monkeypatch.setattr(
        warm,
        "_warm_articles",
        lambda store_, version: warm_while_warming.append(warm.is_warm(version)),
    )
    warm.warm_up(store)
    assert warm_while_warming == [True]


def test_the_list_of_every_judgment_is_warmed(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The judgments of every source (the list once its source is cleared) have their
    total and facets kept by the warm-up: a request reads its page alone (its counts over
    every judgment took 20 s cold on prod on 10 Oct)."""
    from lawgraph.db.queries.judgments import JudgmentFilters, get_judgments_list

    store.bulk_insert_or_update_nodes(
        "judgments",
        [
            {"key": f"j{n}", "type": "judgment", "labels": [],
             "props": {"ecli": f"ECLI:NL:HR:2020:{n}", "source": "rechtspraak",
                       "date_eff": "2020-01-01", "tier": "hoogste"}}
            for n in range(5)
        ],
    )  # fmt: skip
    warm.warm_up(store)
    calls = recorded(store, monkeypatch)
    found = get_judgments_list(store, JudgmentFilters(), limit=20)
    seen = [c.text for c in calls]
    assert found["total"] == 5 and found["facets"]
    assert not [s for s in seen if "GROUP BY" in s or "count(*)" in s]


def test_the_summary_of_the_homepage_is_warmed(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The homepage asks the summary of the last two weeks first (its Actueel): after a
    poll the warm-up computes it, and a visitor reads none of it (15 Oct on prod: a 503
    after 30 s while the warm-up read)."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store
    from lawgraph.core import time

    warm.warm_up(store)
    calls = recorded(store, monkeypatch)
    app.dependency_overrides[get_store] = lambda: store
    try:
        response = TestClient(app).get(
            "/api/feed/summary",
            params={
                "until": time.dutch_today().isoformat(),
                "days": warm.HOME_SUMMARY["days"],
                "limit": warm.HOME_SUMMARY["limit"],
            },
        )
    finally:
        app.dependency_overrides.pop(get_store, None)
    assert response.status_code == 200, response.text
    assert not [c for c in calls if "day_kinds" in c.text]


def test_the_lower_courts_of_actueel_are_warmed(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Actueel asks ``lower_courts=true`` over the last month: after a poll the warm-up
    counts them (0.9 s cold on prod, 29 Oct), and a visitor reads none of it."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    warm.warm_up(store)
    calls = recorded(store, monkeypatch)
    app.dependency_overrides[get_store] = lambda: store
    try:
        response = TestClient(app).get(
            "/api/feed/summary",
            params={
                "until": dutch_today().isoformat(),
                "days": warm.LOWER_COURTS_DAYS,
                "limit": 1,
                "lower_courts": "true",
            },
        )
    finally:
        app.dependency_overrides.pop(get_store, None)
    assert response.status_code == 200, response.text
    assert not [c for c in calls if "per_area" in c.text]


def test_the_lower_courts_are_warmed_before_the_parts_after_warm() -> None:
    names = [part.name for part in warm.PARTS]
    assert "lower courts" in names


def test_the_homepage_summary_is_of_the_dutch_day(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """At 22:30 UTC in summer it is the next day for a Dutch visitor: the summary the
    homepage asks then (its ``until`` that day, or none) is the one the warm-up kept."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store
    from lawgraph.core import time

    late = dt.datetime(2026, 10, 15, 22, 30, tzinfo=dt.UTC)
    monkeypatch.setattr(time, "_now", lambda: late)
    warm.warm_up(store)
    calls = recorded(store, monkeypatch)
    params = {"days": warm.HOME_SUMMARY["days"], "limit": warm.HOME_SUMMARY["limit"]}
    app.dependency_overrides[get_store] = lambda: store
    try:
        client = TestClient(app)
        default = client.get("/api/feed/summary", params=params)
        asked = client.get(
            "/api/feed/summary", params={**params, "until": "2026-10-16"}
        )
    finally:
        app.dependency_overrides.pop(get_store, None)
    assert default.json()["until"] == asked.json()["until"] == "2026-10-16"
    assert not [c for c in calls if "day_kinds" in c.text]


def test_the_warm_up_asks_the_first_pages_of_the_explorer(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Every page the warm-up asks is one ``first-pages.json`` names (the explorer's file):
    an answer is kept per page, so a page of another size is never read from it."""
    import json

    from lawgraph.config.constants import DATA_DIR

    first = json.loads((DATA_DIR / "first-pages.json").read_text("utf-8"))
    asked: list[tuple[str, str | None, int]] = []

    def spy(name: str, real, module=warm):
        def asking(*args, **kwargs):
            asked.append((name, kwargs.get("sort"), kwargs["limit"]))
            return real(*args, **kwargs)

        monkeypatch.setattr(module, name, asking)

    spy("get_article_cited_by", get_article_cited_by, warm_nodes)
    for name in (
        "get_citing_judgments",
        "get_instruments_list",
        "list_documents",
        "get_judgments_list",
        "get_feed",
        "get_feed_summary",
    ):
        spy(name, getattr(warm, name))
    # one article and one law that are cited most, whose pages are warmed too
    for module in (warm, warm_nodes):
        monkeypatch.setattr(
            module,
            "most_cited_articles",
            lambda s, n: [{"key": "a", "id": "articles/a"}],
        )
    monkeypatch.setattr(warm, "most_cited_laws", lambda s, n: ["BWBR0001"])
    monkeypatch.setattr(warm_nodes, "get_node_with_neighbors", lambda *args: None)
    monkeypatch.setattr(warm, "get_node_neighborhood", lambda *a, **k: None)
    monkeypatch.setattr(warm, "_warm_search_terms", lambda store_: None)
    warm.warm_up(store)

    lists = first["lists"]
    names = first["instrument_names"]
    assert sorted(set(asked), key=str) == sorted(
        {
            *(("get_article_cited_by", p["sort"], p["limit"])
              for p in first["article_citations"]),
            ("get_citing_judgments", None, first["law_judgments"]),
            ("get_citing_judgments", "citation_count", first["law_judgments"]),
            ("get_instruments_list", None, lists["instruments"]),
            ("get_instruments_list", names["sort"], names["limit"]),
            ("get_instruments_list", None, 1),  # the facets of Bladeren
            ("list_documents", None, lists["documents"]),
            ("list_documents", None, 1),  # the common filters
            ("get_judgments_list", None, lists["judgments"]),
            ("get_judgments_list", None, 1),  # the common filters
            ("get_feed", None, lists["feed"]),
            ("get_feed_summary", None, first["home_summary"]["limit"]),
            ("get_feed", None, first["home_ek_votes"]),
            ("get_feed_summary", None, first["actueel_summary"]["limit"]),
        },
        key=str,
    )  # fmt: skip


def _seed_cited(store: GraphStore, counts: dict[str, int]) -> None:
    store.bulk_insert_or_update_nodes(
        "articles",
        [{"key": key, "type": "article", "labels": [],
          "props": {"inbound_citation_count": n}} for key, n in counts.items()],
    )  # fmt: skip


def test_the_neighborhoods_of_the_articles_cited_most_are_walked_as_the_canvas_asks(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The neighbourhood of each article cited ``WARM_ARTICLE_CITATIONS`` times or more,
    the most cited first, as the canvas of the explorer asks it (``article_neighborhood``
    of ``first-pages.json``): 6:162 BW took 7.5 s cold on prod (27 Oct), 0.3 s warm. The
    same request is one the route takes."""
    from fastapi.testclient import TestClient

    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    at_least = warm_nodes.WARM_ARTICLE_CITATIONS
    _seed_cited(store, {"low": at_least - 1, "top": at_least * 9, "next": at_least})
    page = warm_nodes.FIRST_PAGES["article_neighborhood"]
    walked: list[tuple[str, dict]] = []
    from lawgraph.db.queries.nodes import get_node_neighborhood as real

    def walk(store_: GraphStore, collection: str, key: str, **kwargs):
        walked.append((key, kwargs))
        return real(store_, collection, key, **kwargs)

    monkeypatch.setattr(warm, "get_node_neighborhood", walk)
    warm._warm_neighborhoods(store)
    assert [key for key, _ in walked] == ["top", "next"]
    asked = walked[0][1]
    assert (asked["depth"], asked["cap"], asked["canvas"]) == (
        page["depth"], page["cap"], page["props"] == "canvas"
    )  # fmt: skip
    assert asked["filters"].node_types == tuple(page["node_types"])
    assert tuple(asked["stop_at"]) == tuple(page["stop_at"])

    app.dependency_overrides[get_store] = lambda: store
    try:
        answer = TestClient(app).get(
            "/api/nodes/articles/top/neighborhood",
            params={**page, "node_types": ",".join(page["node_types"]),
                    "stop_at": ",".join(page["stop_at"])},
        )  # fmt: skip
    finally:
        app.dependency_overrides.pop(get_store, None)
    assert answer.status_code == 200, answer.text


def test_the_neighborhoods_are_walked_for_a_bounded_time(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The neighbourhoods stop once ``NEIGHBORHOODS_FOR`` has passed, the most cited
    walked first: what they read stays in the memory of the database only while it has
    room, and the hour is shared with the rest."""
    at_least = warm_nodes.WARM_ARTICLE_CITATIONS
    _seed_cited(store, {"top": at_least * 9, "next": at_least * 2, "last": at_least})
    clock = ManualClock()
    monkeypatch.setattr(warm, "time", SimpleNamespace(monotonic=clock.now))
    walked: list[str] = []

    def walk(store_: GraphStore, collection: str, key: str, **kwargs) -> None:
        walked.append(key)
        clock.advance(warm.NEIGHBORHOODS_FOR / 2 + 1)

    monkeypatch.setattr(warm, "get_node_neighborhood", walk)
    warm._warm_neighborhoods(store)
    assert walked == ["top", "next"]


def test_the_neighborhoods_are_warmed_after_the_articles_once_an_hour(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the passages of the most cited articles, at most once per
    ``ARTICLES_EVERY``, as they are."""
    ran: list[str] = []
    monkeypatch.setattr(warm, "_warm_articles", lambda *a: ran.append("articles"))
    monkeypatch.setattr(
        warm, "_warm_neighborhoods", lambda store_: ran.append("neighborhoods")
    )
    monkeypatch.setattr(warm, "_warm_search_terms", lambda store_: None)
    warm.warm_up(store)
    warm.warm_up(store)
    assert ran == ["articles", "neighborhoods"]


def _site(store: GraphStore, monkeypatch: pytest.MonkeyPatch) -> Any:
    """The whole app on *store*, keeping whole answers."""
    from lawgraph.api.app import app
    from lawgraph.api.dependencies import get_store

    monkeypatch.setattr(whole_answers, "RESPONSE_BYTES", 16 * 2**20)
    monkeypatch.setitem(app.dependency_overrides, get_store, lambda: store)
    return app


def _seed_laws(store: GraphStore, counts: dict[str, int]) -> None:
    store.bulk_insert_or_update_nodes(
        "instruments",
        [{"key": key, "type": "instrument", "labels": [],
          "props": {"bwb_id": key.upper(), "inbound_citation_count": n}}
         for key, n in counts.items()],
    )  # fmt: skip


def test_the_networks_of_the_laws_cited_most_are_kept_as_the_explorer_asks(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """After the warm-up the first request of the explorer for Netwerk of a law
    (``law_network`` of ``first-pages.json``: ``/api/nodes/instruments/{key}?limit=…
    &props=canvas``) gets a kept answer (``cache;desc=hit``), the same as without the
    cache; the most cited law is asked first."""
    from fastapi.testclient import TestClient

    site = _site(store, monkeypatch)
    _seed_laws(store, {"bwbr0000001": 3, "bwbr0000002": 9})
    asked: list[str] = []
    real = response_cache.keep_ahead

    def keeping(site_: Any, path: str, query: str) -> bool:
        asked.append(path)
        return real(site_, path, query)

    monkeypatch.setattr(law_networks, "keep_ahead", keeping)
    warm._warm_law_networks(store, store.data_version(), site)
    page = warm_nodes.FIRST_PAGES["law_network"]
    paths = [f"/api/nodes/instruments/{key}" for key in ("bwbr0000002", "bwbr0000001")]
    assert asked == [path for path in paths for _ in page["limits"]]

    client = TestClient(site)
    for path in paths:
        for limit in page["limits"]:
            params = {"limit": limit, "props": page["props"]}
            answer = client.get(path, params=params)
            assert answer.status_code == 200, answer.text
            assert "cache;desc=hit" in answer.headers["server-timing"]
            with monkeypatch.context() as off:
                off.setattr(whole_answers, "RESPONSE_BYTES", 0)
                assert client.get(path, params=params).json() == answer.json()


def test_the_networks_of_laws_are_kept_once_per_data_version_and_day(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Right after "warm", before the filters and the parts of every hour; again for newer
    data and, while idle, after midnight (an answer is kept per day)."""
    ran: list[str] = []
    real = law_networks.keep_law_networks

    def keeping(laws: Any, site: Any) -> int:
        ran.append("laws")
        return real(laws, site)

    monkeypatch.setattr(warm, "keep_law_networks", keeping)
    monkeypatch.setattr(warm, "_warm_common_filters", lambda *a: ran.append("filters"))
    monkeypatch.setattr(warm, "_warm_hourly", lambda *a: None)
    site = _site(store, monkeypatch)
    warm.warm_while_idle(store, site)
    assert ran == []  # not warm yet
    warm.warm_up(store, site)
    warm.warm_up(store, site)
    warm.warm_while_idle(store, site)
    assert ran == ["laws", "filters"]

    _seed_laws(store, {"bwbr0000001": 3})
    warm.warm_up(store, site)
    assert ran == ["laws", "filters", "laws"]

    tomorrow = dutch_today() + dt.timedelta(days=1)
    monkeypatch.setattr(warm, "dutch_today", lambda: tomorrow)
    warm.warm_while_idle(store, site)
    warm.warm_while_idle(store, site)
    assert ran == ["laws", "filters", "laws", "laws"]


def test_the_networks_stop_at_newer_data_and_fail_when_not_kept(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_laws(store, {"bwbr0000001": 3, "bwbr0000002": 9})
    asked: list[str] = []

    def failing(site: Any, path: str, query: str) -> bool:
        asked.append(path)
        return False

    monkeypatch.setattr(law_networks, "keep_ahead", failing)
    version = store.data_version()
    warm._warm_networks(store, version, _site(store, monkeypatch))
    assert len(asked) == 4
    assert warm.last_runs()[0]["outcome"] == "failed"

    asked.clear()
    _seed_laws(store, {"bwbr0000003": 1})
    warm._warm_law_networks(store, version, _site(store, monkeypatch))
    assert asked == []


def test_the_parts_of_every_hour_run_in_their_order(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    ran: list[str] = []
    monkeypatch.setattr(warm, "_warm_articles", lambda *a: ran.append("articles"))
    monkeypatch.setattr(
        warm, "_warm_neighborhoods", lambda s: ran.append("neighbourhoods")
    )
    monkeypatch.setattr(warm, "_warm_chains", lambda s: ran.append("chains"))
    monkeypatch.setattr(warm, "_warm_search_terms", lambda s: None)
    warm.warm_up(store)
    warm.warm_up(store)
    assert ran == ["articles", "neighbourhoods", "chains"]


def test_the_hourly_parts_run_while_idle_without_new_data(
    store: GraphStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``warm_while_idle``: nothing before the warm-up is done for the data as it is; then
    the parts of every hour when due, also when no new data came."""
    ran: list[str] = []
    monkeypatch.setattr(warm, "_warm_articles", lambda *a: ran.append("articles"))
    monkeypatch.setattr(warm, "_warm_neighborhoods", lambda s: None)
    monkeypatch.setattr(warm, "_warm_chains", lambda s: None)
    monkeypatch.setattr(warm, "_warm_search_terms", lambda s: ran.append("terms"))
    warm.warm_while_idle(store)
    assert ran == []  # not warm yet

    warm.warm_up(store)
    assert ran == ["articles", "terms"]
    warm.warm_while_idle(store)  # within the hour
    assert ran == ["articles", "terms"]

    monkeypatch.setattr(warm, "ARTICLES_EVERY", 0.0)  # an hour later, the same data
    warm.warm_while_idle(store)
    assert ran == ["articles", "terms", "articles"]
