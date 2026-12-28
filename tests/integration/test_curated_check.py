"""The curated seating plan against the database: a faction with seats the plan does not
place, or with another number of seats than on the plan, is a problem of ``lawgraph check``
(in the small database: NSC, whose seats were of before the plan), and a faction whose
number of seats differs from the plan's."""

from __future__ import annotations

import datetime as dt

import pytest

from lawgraph.commands import curated
from lawgraph.commands.curated import database_notes, database_problems
from lawgraph.config.constants import COLLECTION_FACTIONS, COLLECTION_INSTRUMENTS
from lawgraph.core.curated import LISTS, CuratedList
from lawgraph.core.models import Node
from lawgraph.db import GraphStore, NodeWriter
from tests.asserts import show_items


def _faction(
    key: str, abbreviation: str, seats: int, changed: str | None = None
) -> Node:
    return Node(
        collection=COLLECTION_FACTIONS,
        key=key,
        labels=["TK"],
        props={
            "name": abbreviation,
            "abbreviation": abbreviation,
            "seats": seats,
            "active": seats > 0,
            "seats_changed_on": changed,
        },
    )


def test_a_seated_faction_without_a_place_is_a_problem(database: str) -> None:
    store = GraphStore()
    with NodeWriter(store) as writer:
        writer.add_all(
            [
                _faction("sp", "SP", 3),
                _faction("nieuw_sociaal_contract", "NSC", 19),
                _faction("kvp", "KVP", 0),  # not seated: needs no place
            ]
        )
    problems = [p for p in database_problems(store) if p.startswith("seating:")]
    assert len(problems) == 1
    assert problems[0].startswith("seating: nieuw_sociaal_contract (NSC) has seats")
    # the listed keys no faction here has are notes, not problems: a partial database
    notes = database_notes(store)
    assert "seating: vvd: no faction in the database has this key" in notes
    found = [n for n in notes if ":sp:" in n.replace(" ", "")]
    assert not found, show_items(found)


def test_a_number_of_seats_other_than_the_plans_is_a_problem_a_new_member_a_note(
    database: str,
) -> None:
    store = GraphStore()
    with NodeWriter(store) as writer:
        writer.add_all(
            [
                # as on the plan; a seat changed after it (a new member): only a note
                _faction("vvd", "VVD", 22, "2026-09-02"),
                # one seat more than on the plan: the seating has changed
                _faction("pvv", "PVV", 20, "2026-07-15"),
            ]
        )
    assert [p for p in database_problems(store) if p.startswith("seating:")] == [
        "seating: pvv (PVV) has 20 seats, the plan 19: take the new plan of the Tweede "
        "Kamer (wie zit waar)"
    ]
    assert (
        "seating: a seat changed on 2026-09-02, after the plan of 2026-06-01 (the seating "
        "changes only when the numbers of seats do)"
    ) in database_notes(store)


@pytest.mark.parametrize(
    ("today", "seats", "wrong"),
    [
        (dt.date(2027, 1, 31), 3, False),
        # the seats changed again, or the plan stays away too long: someone has to look
        (dt.date(2027, 1, 31), 4, True),
        (dt.date(2027, 2, 1), 3, True),
    ],
)
def test_seats_known_to_wait_for_a_new_plan_are_a_note_until_their_day(
    database: str,
    monkeypatch: pytest.MonkeyPatch,
    today: dt.date,
    seats: int,
    wrong: bool,
) -> None:
    document = {
        **LISTS["seating"].document(),
        "awaiting": {"seats": {"groep_nieuw": 3}, "until": "2027-01-31"},
    }
    monkeypatch.setattr(CuratedList, "document", lambda self: document)
    monkeypatch.setattr(curated, "dutch_today", lambda: today)
    store = GraphStore()
    with NodeWriter(store) as writer:
        writer.add(_faction("groep_nieuw", "Groep Nieuw", seats))
    assert bool(curated._seating_problems(store)) is wrong


def test_an_abbreviation_of_an_instrument_the_graph_lacks_is_a_problem(
    database: str,
) -> None:
    store = GraphStore()
    # the First Protocol to the ECHR is in the graph: only the AVG's law is missing
    with NodeWriter(store) as writer:
        writer.add(
            Node(
                collection=COLLECTION_INSTRUMENTS,
                key="bwbv0001001",
                props={"bwb_id": "BWBV0001001", "title": "Protocol bij het EVRM"},
            )
        )
    assert database_problems(store) == [
        "instrument-abbreviations: 32016R0679 (AVG): no instrument in the graph has "
        "this id"
    ]
    with NodeWriter(store) as writer:
        writer.add(
            Node(
                collection=COLLECTION_INSTRUMENTS,
                key="32016r0679",
                props={"celex": "32016R0679", "title": "Verordening (EU) 2016/679"},
            )
        )
    assert database_problems(store) == []
