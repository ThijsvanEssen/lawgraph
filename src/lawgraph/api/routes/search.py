from __future__ import annotations

import datetime as dt
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Response

from lawgraph.api import search_terms
from lawgraph.api.active_dossier import active_dossier
from lawgraph.api.dependencies import get_store
from lawgraph.api.errors import Invalid
from lawgraph.api.middleware import no_store_if
from lawgraph.api.params import TopLimit, parse_choices
from lawgraph.api.routes.resolve import RESOLVE_MAX_LENGTH
from lawgraph.api.schemas.common import FacetCountDTO, judgment_cite_dto
from lawgraph.api.schemas.resolve import ResolveResponse
from lawgraph.api.schemas.search import (
    BestBlockDTO,
    SearchCountDTO,
    SearchedDTO,
    SearchResponse,
    SearchResultItem,
    SignedForDTO,
)
from lawgraph.config.constants import (
    COLLECTION_ARTICLES,
    COLLECTION_COMMITTEES,
    COLLECTION_DOCUMENTS,
    COLLECTION_JUDGMENTS,
    COLLECTION_MINISTRIES,
)
from lawgraph.core import concept_articles
from lawgraph.core.concepts import BLOCK, Concept, concept_named
from lawgraph.core.logging import get_logger
from lawgraph.core.motion_kinds import MOTION_KINDS
from lawgraph.core.names import article_cite
from lawgraph.core.time import dutch_today, iso_day
from lawgraph.db import GraphStore
from lawgraph.db.queries.dossiers import load_dossier_names
from lawgraph.db.queries.resolve import CONFIDENCE_NAME, NO_MATCH
from lawgraph.db.queries.resolve import resolve as resolve_query
from lawgraph.db.queries.search.clause import Period, query_words
from lawgraph.db.queries.search.counts import Counted
from lawgraph.db.queries.search.dispatch import (
    LIVE_STALE_WAIT,
    rarer_words,
    search_full,
    search_full_counted,
    search_live,
    signed_of,
)
from lawgraph.db.queries.search.parser import kept_notation_parser
from lawgraph.db.queries.search.ranking import SCORE_IDENTIFIER, exact_hit
from lawgraph.db.queries.search.searched import SEARCHED
from lawgraph.db.queries.search.signers import Signed
from lawgraph.db.queries.search.suggestions import suggested
from lawgraph.db.queries.search.types import SEARCH_TYPES, SEARCHES, hit_by_key
from lawgraph.db.version_cache import STALE_WAIT, stale_wait

router = APIRouter()
logger = get_logger(__name__)

_DEFAULT_SEARCH_TYPES = sorted(SEARCH_TYPES)

# The most hits of a type skipped by ``offset``: the full search ranks the first this many
# plus a page (deeper, the facets and the period narrow the search).
OFFSET_MAX = 500


@router.get(
    "",
    response_model=SearchResponse,
    summary="Search across several entity types",
    description=(
        "Searches articles, judgments, dossiers and documents. Use `types` to "
        "restrict the search to specific collections and `kind` to facet on "
        "document or dossier kinds. Every hit has a `score` between 0 and 1, its rank "
        "tier for the query: the query is an identifier of the hit (1), its whole "
        "name (0.75), the start of its name (0.5), part of its name (0.25) or the hit "
        "matched on words only (0.1 to 0.2, by its rank). Hits of a type come best "
        "score first. With "
        "`resolve=true` the answer also holds `resolved`, what `/api/resolve` answers "
        "for `q`: one request for a search box that goes to the node a citation names "
        "and lists the hits otherwise."
        "\n\n"
        "text search over `types` (`articles`, `cabinets`, `commitments`, "
        "`committees`, `decisions`, `documents`, `dossiers`, `factions`, "
        "`instruments`, `judgments`, `members`, `ministries`; all by default), `kind`, "
        "`limit`, and "
        "a period `from`, `to` (YYYY-MM-DD, both days in it, either open; 422 for "
        "`from` after `to`): each hit by a date of its own, in full and live search "
        "alike: a judgment the day of its decision (`date_eff`), a paper its date, a "
        "dossier the day it was opened, a vote its date, a commitment the day it was "
        "made, a law the day it came into force (`date_in_force`), an article the day "
        "its law came into force; a type without a date of its own (a member, a "
        "faction, a committee, a cabinet, a ministry) finds nothing within a period. "
        "A ministry is found by the start of a word of its name or its abbreviation "
        "for every word (TOOI: `BZK`, `JenV`; `&` read as `en`, so `J&V` is `JenV`; "
        "loose letters, groups of one or two with at least one of one, are the one "
        "abbreviation they write, in every type: `J en V`, `j & v`, `B Z K`, `BZ K`), "
        "`ministerie` and `ministeries` left out; one `q` names whole (`BZK`, "
        "`Financiën`, `ministerie van Justitie en Veiligheid`) first and `exact` (its "
        "abbreviation 1, its name "
        "0.75), then the current ones, then the former ones newest first; `extra` has "
        "its `abbreviation`, `tooi`, `to_date` (its last day) and `successor`. An article "
        "only a citation names, with no text of its own, is no hit. A citation in "
        "`q` (`art. 6:162 BW`, `artikel 287 Sr`, `Sr 287`, a full ECLI) puts its "
        "article or judgment first, and so does the whole name of a judgment "
        "(`Urgenda`, `Lindenbaum/Cohen`: one of its `names`, any case). Every hit has "
        "a `score`, its rank tier for `q`: an identifier of the hit (1), its whole "
        "name (0.75), the start of its name (0.5), every word of `q` in its name "
        "(0.25), a match on words only (0.1 to 0.2: from 0.1 up by its rank in its "
        "type, half way at a rank of 10, the order of the hits as it was; 0.1 while "
        "typing), compared in lower case and without "
        "accents (`yesilgoz` is part of `Yeşilgöz-Zegerius`); a type lists its hits "
        "best first, ties in database order, a law or an article that no longer holds "
        "after every one that does, whatever its score, unless `q` names it exactly "
        "(`exact`). The names of a hit are its "
        "`display_name`, citation title, the `heading` of an article and the `aliases` "
        "of an instrument (`BW`, `Boek 6 BW`, `6 BW`: 0.75, before the words); `q` "
        "inside the title of a division an article stands in counts as part of its "
        "name (0.25). Scores compare across types: a heading or alias that is `q` "
        "(0.75) outranks a judgment that only holds its words (0.1 to 0.2); the ranks "
        "of the words of two types do not compare. A word of `q` "
        "also finds its plural or singular where the last consonant changes between "
        "them, which stem apart (`huurprijs` and `huurprijzen`, `brief` and "
        "`brieven`). Within a type the database orders by BM25 before the `limit` (on "
        "a large table its statistics, the number of rows and the mean length of a "
        "field, are an estimate from a fixed sample, at most 6 hours old; the number "
        "of rows that hold a common word is the planner's estimate from its "
        "statistics, a rare word is counted, and a count that takes over 5 s weighs "
        "its terms as held by every row; a word matches the start of a value or a part "
        "of it from three characters, the start in any case and, in a name or title, "
        "without accents), with a word in a heading (x4), a division title (x1.5), a "
        "display name (x2), an alias or short title (x3) weighing more than one in a "
        "text; an instrument whose alias or short title is the whole of `q` is always "
        "fetched, and so is every book of a code `q` is the name of (`BW`, `Burgerlijk "
        "Wetboek`: the citation title of its books without the book), in the order of "
        "their number (1, 2, ..., 10). Of the articles the database orders by their "
        "tier before BM25, as far as the article says it (named by its terms, a heading "
        "or display name that "
        "starts with `q`, every word of `q` in its heading or the title of a division it "
        "stands in), so that the best tiers are among the hits however few are asked, "
        "while typing too (`onrechtmatige daad`: art. 6:162 BW, in the title "
        "Onrechtmatige daad, before the articles of the Wet conflictenrecht onrechtmatige "
        "daad). An article is also found by its terms, what the judgments that cite "
        "it call it (`noodweer`: art. 41 Sr, whose words do not hold it; "
        "`lg_article_terms`), as a match on words (0.1 to 0.2), ranked above those that only "
        "hold the word; such a hit has `extra.terms`, the words of `q` it was found "
        "by, which come from the case law, not from the law. An article of which every "
        "word of `q` is a strong term (a good share of the judgments that use the word "
        "cite it, and few judgments cite it at all: `verjaring`, art. 3:310 BW) scores "
        "as a whole name (0.75), the best by its words first; a word in more than one in "
        "50 summaries names no article and is left out of that (`ontslag op staande "
        "voet`: art. 7:677 BW, named by its other words). A word of `q` that is the "
        "short title or an alias of a law (as the instrument has it, whole, any case "
        "and without accents: `Cbw`, `Sr`, `BW` of every book) also matches each of "
        "its articles, as the name of the law in its `display_name` does (`zorgplicht "
        "cbw`: art. 21 of the Cyberbeveiligingswet), and each dossier the law is "
        "`LEGISLATED_IN` (`cbw`: dossier 36764, the bill that became it; ranked above "
        "a dossier that only holds the word), in full and live search alike. `dossier` "
        "and `dossiers` name the type and are left out of a search of dossiers unless "
        "they are all of `q` (`cbw dossier` asks for the dossier of the Cbw). `extra` "
        "of an article carries `instrument_title` (its law), `instrument_abbreviation`, "
        "`heading` and `division_titles` (its `display_name` the article as it is "
        "cited: `Art. 6:162 BW`), of an instrument `short_title`, `aliases`, `kind` and the "
        "dates `date_published`, `date_in_force` and `version_date_in_force` (as "
        "`/api/instruments/{identifier}` gives them; regulations of one title told "
        "apart by them); an article and an instrument `expired_on`, the first day it no "
        "longer holds (of an article the earlier of its law's and its own end, docs/api.md "
        '"Validity"): one expired by today comes after every hit of its score that '
        "holds, not left out; of a judgment `ecli`, `appno`, `names` and `cite` (as "
        "`/api/judgments` gives it; and `person` when it was found by one), of a "
        "document `dossier_number`, of a dossier `number`, "
        "`kind`, `current_phase`, `closed`, `outcome`, `last_activity` and `short_title` "
        "(the name it goes by, as `/api/dossiers` gives it: `Wet betaalbare huur`; null "
        "without one). A judgment is also found by a person it names (`lg_judgment_persons`: a "
        "party not anonymised, whoever acts for a party) when every word of `q` is a "
        "word of that one name, whole (while typing, `mode=live`, the last word by its "
        "start): `R. van Gelder`, `Van Gelder` and `mr. drs. R. van Gelder` find `mr. "
        "drs. R. van Gelder`, `Vermeulen` finds `mr. I.T.F. Vermeulen`, `college van "
        "gedeputeerde staten van Zuid-Holland` finds that party; at least one word of "
        "three characters or more that is no title, article or particle (`van`, `mr`); "
        "the newest first of the first 2,000 names found. Such a hit has "
        "`extra.person` (`name` as written, `role`: the party's role, or `advocaat`, "
        "`gemachtigde`, `raadsman` of who acts for one, and `party`: the alias or name "
        "of the party they act for, null for a party) and scores 0.25 when `q` is all "
        "of the name but its titles, initials, articles and particles, else 0.1 after "
        "the judgments found by their words. A member is found by every word of its "
        "names (its name, party and the factions of its timeline), a faction by its "
        "name, abbreviation and aliases; a word without accents or in capitals finds a "
        "name with them (`yesilgoz`: Yeşilgöz; of a member in its own name only; a "
        "member without a role, `extra.has_role` false, after every member with one, "
        "whatever its score). A cabinet is found by every word of its name (`Rutte`, "
        "`kabinet Schoof`), newest first, with `from_date` and `to_date` in `extra`; a "
        "commitment by every word of its text or its number (`TZ202609-011`), newest "
        "first, with `number`, `made_on`, `status`, `minister_name`, `cabinet` and "
        "`ministry` in `extra`. A vote (`decisions`) by every word of what was voted "
        "on (`subject`) or its `kind` (`Motie`, `Wetgeving`), newest first, with "
        "`date`, `kind`, `passed`, `chamber` and `dossier_numbers` in `extra`; "
        "`stemming`, `stemmingen`, `besluit` and `besluiten` name the type and are "
        "left out (`stemming abortus` asks for the votes on abortion). Words of `q` that "
        "are the abbreviation, name or alias of a faction (of either chamber, past ones "
        "too; not when they are part of the name of a member, nor all of `q`) are no words "
        "of the search of the papers and the votes: their hits are signed for it (a paper "
        "by one of its Kamerleden for it, a vote on such a paper), and "
        "`searched.<type>.signed_for` names it (`motie stikstof VVD`). A document hit "
        "has in `extra` its `kind`, `external_id`, `dossier_number`, `sequence` (its "
        "number in the dossier: nr. 12), `number` (as above: `12`, the letter `A` of "
        "an Eerste Kamer paper), `date` (as the source gives it; null when it has "
        "none), `chamber` (`TK`, `EK`, null for Staatsblad and Staatscourant, as in "
        "`/api/documents`) and `dossier_short_title` (the name its dossier goes by, as "
        "`/api/dossiers` gives it; null without one); with `resolve=true` also "
        "`resolved`, what `/api/resolve` "
        "answers for `q` (kind `none` for a query over 200 characters), null without "
        "it: a search box resolves and searches in one request. `mode=live` (while "
        "typing; `full` is the default) answers all types within 250 ms together (a "
        "type that waited for a thread has what is left): a type not done by then is "
        'empty and named in `partial` (`{"judgments": true}`; a type not cut off is '
        "not in it); nothing is ranked by its words (no BM25): each word of `q` is a "
        "word of a field (every word it holds: `20/325` both 20 and 325), a whole "
        "value (a number, an identifier) or, from three characters, the start of a "
        "word of a name or title (`stik`: Stikstofwet; not `tikst`, which the full "
        "search finds), and of the first 2,000 rows found those whose name or title "
        "starts with `q` come first, then the most cited articles, the laws with the "
        "most articles, the dossiers with the latest activity and the newest papers; "
        "the judgments are found without ranking their summaries: by ECLI, by a part "
        "of a name (`Urgenda`), or by every word of three characters or more in the "
        "display name (court, date, case number), the most cited first, and when none "
        "does (a subject, `onrechtmatige daad`) the newest that hold the words "
        "(summary, name, display name; of the first 2,000 found, without a rank); a "
        "query of fewer than three characters finds no judgment. The full search ranks "
        "each type within 2 s, all together within 2.5 s: a type that takes longer "
        "answers what its live search "
        "finds (within 0.5 s more; for judgments that no name or display name holds: the "
        "newest that hold the words, of the first 2,000 found, without a rank) and is "
        "named in `partial` too, instead of the request answering 503 at its deadline; "
        "the next search of the same terms finds what it counted meanwhile. "
        "`searched` says per type of `types` what its search reads: `fields` (`title`, "
        "`name`, `number`, `summary`, `text`, `kind`) and `completeness.text`, `none` "
        "for a type whose text it does not read (judgments, documents)."
        "\n\n"
        "The stop words of `q` (the Dutch stop words of PostgreSQL's Snowball dictionary: "
        "`wat`, `is`, `de`, `van`, `mijn`) are no words of the search, unless they are all of "
        "it: `words` are those searched, `left_out` the others (`wat is de opzegtermijn van "
        "mijn huurcontract` searches `opzegtermijn huurcontract`). Words in double quotes "
        '(`"belangen van de staat"`, also `„…”` and `“…”`; an open quote to the end) are '
        "a phrase, one of `words`: a hit holds them one after the other, stop words "
        "included, by their stems as any word (any case, without accents; "
        '`"belang van de staat"` finds `belangen van de Staat` too); no article is '
        "found by its case law for a phrase. Of the 200 best ranked hits of a type, those "
        "that hold two words of `q` one after the other in a field (the stop words between "
        "them too: `belangen van de staat`) rank higher, and higher still with all of its "
        "words in a row (`gewichtige belangen van de staat`), an article that does by "
        "the case law that cites it the more (art. 8 Wiv 2017, seven judgments, above "
        "shorter articles that no judgment cites). When no hit of any type "
        "holds every word of two or more, the full search (not `mode=live`) is asked again, "
        "first for the hits that hold every word but those common in the case law (`uitspraak "
        "meta bril`: `meta bril`), then for "
        "the hits that hold one at least (of a ranked type those with more first; not of a "
        "citation, `Kamerstuk 35925 VI nr. 5`) and `matched` is `any`, else `all`. `toezegging`"
        " and `toezeggingen` name the type of a commitment and are left out of its search "
        "(`toezeggingen pensioenen`); a word of a commitment, a vote or a cabinet also finds "
        "the forms of its stem of four characters or more (`pensioenen`: nabestaandenpensioen)."
        " A word of the name of a kind of motion (`wantrouwen` of motie van wantrouwen, "
        "`afkeuring` of motie van afkeuring; `motion_kind`, `semantic tk-motion-kinds`) also "
        "finds the motions of that kind and the votes on them, whose subject does not hold it "
        "(`het opzeggen van het vertrouwen`), a motion above those that only hold the word; "
        "`motion_kind` keeps the papers and the votes to those motions. An LJN (`LJN AU3313`, "
        "`AU3313`: the number of the ECLI of a decision before 2013) is the judgment whose ECLI"
        " ends in it, as an ECLI is. A member is named whole by the name without the names or "
        "initials before it (`Rutte`: Mark Rutte, 0.75, before the Besluit archief Rutten that "
        "holds it), and by each part of a double surname (`Yeşilgöz`: Dilan "
        "Yeşilgöz-Zegerius, 0.75). A paper is no identifier of its dossier: it scores 1 "
        "by its own number, not by that of its dossier. `exact` per hit says whether `q` "
        "names it as the one thing it is (its "
        "citation, ECLI, LJN, number, the abbreviation or whole title of a law, the name of a "
        "judgment, the whole name of a member, faction, committee, cabinet or ministry), never "
        "by a heading or words; `best` is the id of what a search box opens on Enter: the "
        "match of `resolved` of confidence 0.9 or more, else the hit of a concept, else the "
        "one `exact` hit (an `exact` ministry before the committees: `BZK`), else null "
        "(`huurverhoging`: no hit it names, however its words match)."
        "\n\n"
        "A query that is a term of the curated list of concepts (`wanprestatie`, `ontslag "
        "op staande voet`, `GDPR`, `minimum wage`; the whole query or its words without its "
        'stop words, any case, without accents and punctuation; docs/api.md "Concepts") '
        "has the article or law the term is about first among the hits of its type, score "
        "1, `exact`, with `concept` the term (not with a period, nor when its type is not "
        "in `types`); it is `best` unless `resolved` names something with confidence 0.9 "
        "or more."
        "\n\n"
        "Recent work (`mode=full`): a hit of the last 12 months by a day of its own (a "
        "judgment the day of its decision, a paper its date, a dossier the day it was "
        "opened, a law the day it came into force; not an article) ranks 1.5 times as high "
        "by its words: of the hits whose words weigh about the same this year's come first, "
        "never above a better tier nor above what `q` names exactly. `sort=newest` orders "
        "the hits of those types newest first instead (unranked; what `q` names exactly "
        "first)."
        "\n\n"
        "What plays now (`mode=full`, the first page): when a hit of `dossiers` had "
        "activity in the last 30 days, `active_dossier` is that dossier (of several the "
        "best `score`, then the newest activity) with its newest papers, the votes on its "
        "motions of those 30 days, its open commitments and the law it makes or changes, "
        "as the pages of the dossier, the votes and the commitments give them; null when "
        "none had, with `matched` `any`, or without `dossiers` in `types`."
        "\n\n"
        "Suggestions (`mode=full`, the first page): a search that found nothing and names "
        "nothing (`best` null) has in `suggestions` at most 3 queries to try instead, each "
        "of which finds a law, a dossier or what a concept is about: the names most like "
        "its words by their trigrams (`pg_trgm` similarity 0.4 or more): a term of the "
        "list of concepts, a name of an act of `eu-core` (`aiact`: `AI Act`) or a word of "
        "the titles of the laws and dossiers (`wanprestatei`: `wanprestatie`)."
        "\n\n"
        "Pages and facets (`mode=full`): `offset` skips that many hits of each type (a "
        "page of `limit`, `offset` at most 500). `facets=true` adds `counts`, per type "
        "how many hits it has (`total`; `capped`: at least that many, the count stops "
        "after 5,000 rows), and `facets`, the hits divided by instance (`tier`) and "
        "decision year (`year`) for `judgments`, by `kind` for `documents`, by "
        "`validity` (in force, expired, not in force yet) for `instruments`; the rows "
        "that hold the words, unranked, so a count may be more than the hits a citation "
        "or a name puts first. A type without a count of its own (`members`, ...) has "
        "the hits it found, `capped` when it found as many as asked for. A count that "
        "takes over a second is null. `mode=live` has neither."
    ),
    tags=["search"],
)
def search(
    q: Annotated[
        str,
        Query(min_length=1, max_length=RESOLVE_MAX_LENGTH, description="Search term"),
    ],
    store: Annotated[GraphStore, Depends(get_store)],
    response: Response,
    types: Annotated[
        list[str],
        Query(description="Entity types to search"),
    ] = _DEFAULT_SEARCH_TYPES,
    kind: Annotated[
        str | None,
        Query(description="Comma-separated kind filter (documents and dossiers)"),
    ] = None,
    limit: TopLimit = 20,
    resolve: Annotated[
        bool, Query(description="Also resolve `q`, as `/api/resolve` does")
    ] = False,
    mode: Annotated[
        Literal["full", "live"],
        Query(
            description=(
                "`live` while typing: all types within 250 ms, cut off types in `partial`, "
                "nothing ranked by its words (a word, or the start of a word of a name or "
                "title), the judgments by ECLI, name and display name (court, date, case number), "
                "the most cited first, and only from three characters; `full` (the "
                "default) ranks everything, a type within 2 s (all within 2.5 s): past "
                "it, its `live` hits "
                "and the type in `partial`"
            )
        ),
    ] = "full",
    date_from: Annotated[
        dt.date | None,
        Query(
            alias="from",
            description="Hits dated on or after this day, YYYY-MM-DD: each by a date of its "
            "own; a type without one finds nothing with a period.",
        ),
    ] = None,
    date_to: Annotated[
        dt.date | None,
        Query(alias="to", description="Hits dated on or before this day, YYYY-MM-DD."),
    ] = None,
    motion_kind: Annotated[
        str | None,
        Query(
            description="Comma-separated kinds of motion: `censure` (motie van "
            "afkeuring), `no_confidence` (motie van wantrouwen). Of the papers and the "
            "votes only those motions and the votes on them."
        ),
    ] = None,
    offset: Annotated[
        int,
        Query(
            ge=0,
            le=OFFSET_MAX,
            description="Hits of each type to skip (a page of `limit`); only with "
            "`mode=full`. At most 500: a type ranks no more.",
        ),
    ] = 0,
    facets: Annotated[
        bool,
        Query(
            description="Also count the hits per type (`counts`) and divide them by "
            "property (`facets`); only with `mode=full`."
        ),
    ] = False,
    sort: Annotated[
        Literal["relevance", "newest"],
        Query(
            description="`relevance` (the default): best first, of the hits whose words "
            "weigh about the same those of the last 12 months first; `newest`: the hits "
            "of a type with a day of its own (a judgment, a paper, a dossier, a law, a "
            "vote, a commitment) newest first, those without a day last, what `q` names "
            "exactly (`exact`, a concept) still first, a match on words only scoring 0.1; "
            "the other types best first. Only with `mode=full`."
        ),
    ] = "relevance",
) -> SearchResponse:
    unknown = [t for t in types if t not in SEARCH_TYPES]
    if unknown:
        raise Invalid(
            "types",
            f"unknown {', '.join(sorted(set(unknown)))}. "
            f"Allowed: {', '.join(sorted(SEARCH_TYPES))}.",
        )
    requested_types = types or list(SEARCH_TYPES)
    if resolve and mode == "live":
        # once per query: of its lanes only the first resolves, and "Meer …" asks it again
        search_terms.COUNTER.add(q)  # the term alone: who asked is not kept

    if mode == "live" and (offset or facets or sort != "relevance"):
        raise Invalid("mode", "`live` has no `offset`, `facets` or `sort`: use `full`.")
    kind_list = [s.strip() for s in kind.split(",")] if kind else None

    if date_from and date_to and date_from > date_to:
        raise Invalid("from", "after `to`.")
    period = Period(
        iso_day(date_from),
        iso_day(date_to),
    )
    motion_kinds = parse_choices(motion_kind, MOTION_KINDS, "motion_kind")
    words = query_words(store, q)
    signed = signed_of(store, q, requested_types, words)
    asked: dict[str, Any] = {
        "q": q,
        "types": requested_types,
        "kinds": kind_list,
        "limit": offset + limit,
        "period": period,
        "signed": signed,
        "words": words,
        "motion_kinds": list(motion_kinds) if motion_kinds else None,
    }
    if sort == "newest":
        asked["newest"] = True
    raw, partial, counted, any_word = _found(store, mode, facets, asked)

    no_store_if(response, bool(partial))
    names = load_dossier_names(store) if "documents" in raw else {}
    grouped = {t: [_item(q, hit, names) for hit in hits] for t, hits in raw.items()}
    named = None if period else concept_named(q, words.words)
    concept = _concept_item(store, q, named, requested_types) if named else None
    if concept is not None:
        others = [
            i for i in grouped.get(concept.collection, []) if i.key != concept.key
        ]
        grouped[concept.collection] = [concept, *others]
    fetched = {t: len(items) for t, items in grouped.items()}
    grouped = {t: items[offset : offset + limit] for t, items in grouped.items()}
    total = sum(len(items) for items in grouped.values())

    logger.debug("Search '%s' → %d hits across %s", q, total, requested_types)
    resolved = _resolved(store, q, mode) if resolve else None
    playing = (
        active_dossier(store, raw.get("dossiers") or [], dutch_today())
        if mode == "full" and not offset and not any_word
        else None
    )
    best_block = _best_block(named, resolved)
    best = None if best_block else _best(grouped, resolved, concept)
    found_nothing = mode == "full" and not offset and not total and not partial

    return SearchResponse(
        q=q,
        types=requested_types,
        total=total,
        results=grouped,
        partial=dict.fromkeys(sorted(partial), True),
        searched={
            t: SearchedDTO(**SEARCHED[t], signed_for=_signed_for(t, signed))
            for t in requested_types
        },
        resolved=resolved,
        words=words.words,
        left_out=words.left_out,
        matched="any" if any_word else "all",
        best=best,
        best_block=best_block,
        offset=offset,
        counts=_counts(counted, fetched, offset + limit) if facets else None,
        facets=_facets(counted) if facets else None,
        active_dossier=playing,
        suggestions=(
            suggested(store, " ".join(words.words) or q)
            if found_nothing and best is None and best_block is None
            else []
        ),
    )


def _counts(
    counted: dict[str, Counted | None], fetched: dict[str, int], asked: int
) -> dict[str, SearchCountDTO | None]:
    """The count of each type of *fetched* (the hits it found of the *asked* up to the end
    of its page): the one counted (never fewer than the hits found, which a citation or a
    name may find beyond the words), else, for a type that is not counted, the hits found;
    at least that many when it found all *asked*."""
    found: dict[str, SearchCountDTO | None] = {}
    for table, n in fetched.items():
        if table not in counted:
            found[table] = SearchCountDTO(total=n, capped=n >= asked)
        elif (count := counted[table]) is None:
            found[table] = None
        else:
            found[table] = SearchCountDTO(
                total=max(count.total, n), capped=count.capped
            )
    return found


def _facets(
    counted: dict[str, Counted | None],
) -> dict[str, dict[str, list[FacetCountDTO]]]:
    """The facets of each type counted, in a type's order."""
    return {
        table: {
            name: [FacetCountDTO(value=value, count=n) for value, n in values]
            for name, values in count.facets.items()
        }
        for table, count in counted.items()
        if count is not None and count.facets
    }


def _found(
    store: GraphStore, mode: str, facets: bool, asked: dict[str, Any]
) -> tuple[dict[str, list[dict[str, Any]]], set[str], dict[str, Counted | None], bool]:
    """``_searched``, and whether its hits hold only some of the words (``matched``). When no
    hit holds every word, the full search is asked again: for the hits that hold every word
    but the common ones (``rarer_words``), then for those that hold one at least. Also when
    a type was cut off: it stays in the types that fell back, and keeps the hits of the
    others from no one. Not while typing, where a word not yet typed whole holds nothing."""
    raw, partial, counted = _searched(store, mode, facets, asked)
    words = asked["words"]
    if mode != "full" or any(raw.values()) or len(words.words) < 2:
        return raw, partial, counted, False
    cut = partial
    rarer = rarer_words(store, asked["q"], words)
    if rarer:
        signed = signed_of(store, asked["q"], asked["types"], rarer)
        fewer = {**asked, "words": rarer, "signed": signed}
        raw, partial, counted = _searched(store, mode, facets, fewer)
        cut = cut | partial
    if not any(raw.values()):
        raw, partial, counted = _searched(store, mode, facets, asked, any_word=True)
        cut = cut | partial
    return raw, cut, counted, any(raw.values())


def _searched(
    store: GraphStore,
    mode: str,
    facets: bool,
    asked: dict[str, Any],
    any_word: bool = False,
) -> tuple[dict[str, list[dict[str, Any]]], set[str], dict[str, Counted | None]]:
    """The hits per type of the search *asked*, the types that fell back, and with *facets*
    the count of each type (``search_full_counted``)."""
    more: dict[str, Any] = {"any_word": True} if any_word else {}
    if mode == "live":
        return (*search_live(store, **asked, **more), {})
    if facets:
        return search_full_counted(store, **asked, **more)
    return (*search_full(store, **asked, **more), {})


def _concept_item(
    store: GraphStore, q: str, named: Concept, types: list[str]
) -> SearchResultItem | None:
    """The article or law of the concept *q* names (``core.concepts``) as a hit of score 1,
    ``exact``, with ``concept`` its term and ``concept_why`` its source; None when its type
    is not searched or the graph does not have it."""
    if named.collection not in types:
        return None
    hit = hit_by_key(store, named.collection, named.key)
    if hit is None:
        return None
    item = _item(q, {**hit, "score": SCORE_IDENTIFIER, "exact": True}, {})
    return item.model_copy(update={"concept": named.term, "concept_why": named.why})


# A match of ``/api/resolve`` this sure is what the query names (``resolve.CONFIDENCE_NAME``:
# a law, faction or member by its whole name or abbreviation; a citation, an identifier).
BEST_CONFIDENCE = CONFIDENCE_NAME


def _best(
    grouped: dict[str, list[SearchResultItem]],
    resolved: ResolveResponse | None,
    concept: SearchResultItem | None = None,
) -> str | None:
    """The id of what the query names exactly: the match of *resolved* of
    ``BEST_CONFIDENCE`` or more (what the sources name: a citation, a law by its
    abbreviation), else the hit of the *concept* it names (``_concept_item``), else the one
    hit that is ``exact``, a ministry before the committees (``BZK``: the ministry, not the
    committee for it); None when there is none or more than one (``BW``: every book),
    however well the words match."""
    if sure := _sure(resolved):
        return sure
    if concept is not None:
        return concept.id
    ministry = any(hit.exact for hit in grouped.get(COLLECTION_MINISTRIES, []))
    exact = {
        hit.id
        for table, hits in grouped.items()
        if not (ministry and table == COLLECTION_COMMITTEES)
        for hit in hits
        if hit.exact
    }
    return exact.pop() if len(exact) == 1 else None


def _sure(resolved: ResolveResponse | None) -> str | None:
    """The id of the match of *resolved* of ``BEST_CONFIDENCE`` or more; None without."""
    if resolved and resolved.match and resolved.confidence >= BEST_CONFIDENCE:
        return resolved.match.id
    return None


def _best_block(
    named: Concept | None, resolved: ResolveResponse | None
) -> BestBlockDTO | None:
    """The concept block *named* names (``core.concepts.BLOCK``), unless *resolved* names
    something sure (``_sure``): what the sources name goes before the list."""
    if named is None or named.collection != BLOCK or _sure(resolved):
        return None
    block = concept_articles.concepts().get(named.key)
    if block is None:
        return None
    return BestBlockDTO(
        key=block.key, name=block.name, concept=named.term, concept_why=named.why
    )


def _signed_for(table: str, signed: Signed | None) -> list[SignedForDTO]:
    """The factions the query names, of a type kept to the hits signed for them."""
    if not signed or not SEARCHES[table].signatures:
        return []
    return [
        SignedForDTO(words=s.words, name=s.name, factions=s.factions) for s in signed.by
    ]


def _resolved(store: GraphStore, q: str, mode: str = "full") -> ResolveResponse:
    """``/api/resolve`` for *q*. While typing (``live``) it takes the parser of citations of
    the version before at once, as the search does (``LIVE_STALE_WAIT``); without one yet
    (after a start) no citation."""
    wait = LIVE_STALE_WAIT if mode == "live" else STALE_WAIT
    if kept_notation_parser(store, wait) is None:
        # not there yet (after a start): no citation for now, the search has the words
        return ResolveResponse(q=q, **NO_MATCH)
    with stale_wait(wait):
        return ResolveResponse(q=q, **resolve_query(store, q))


def _item(
    q: str, hit: dict[str, Any], names: dict[str, dict[str, Any]]
) -> SearchResultItem:
    """A hit of *q* as the answer gives it, after its rank, ``exact`` when *q* names it
    (``ranking.exact_hit``): an article named as it is cited
    (``core.names.article_cite``), a judgment with its ``cite`` in ``extra``, a paper
    with the name its first dossier goes by (``dossier_short_title``, by *names*:
    ``load_dossier_names``)."""
    extra = dict(hit.get("extra") or {})
    display_name = hit.get("display_name")
    if hit.get("collection") == COLLECTION_JUDGMENTS:
        cite = judgment_cite_dto(
            {**(hit.get("cite_props") or {}), "ecli": extra.get("ecli")}
        )
        extra["cite"] = cite.model_dump() if cite else None
    if hit.get("collection") == COLLECTION_DOCUMENTS:
        dossier = names.get(str(extra.get("dossier_number") or "")) or {}
        extra["dossier_short_title"] = dossier.get("short_title")
    if hit.get("collection") == COLLECTION_ARTICLES:
        display_name = (
            article_cite(
                {
                    "bwb_id": extra.get("bwb_id"),
                    "article_number": extra.get("article_number"),
                    "display_name": display_name,
                    "instrument_abbreviation": extra.get("instrument_abbreviation"),
                    "instrument_citation_title": extra.get("citation_title"),
                }
            )
            or display_name
        )
    return SearchResultItem(
        id=hit.get("id", ""),
        key=hit.get("key", ""),
        collection=hit.get("collection", ""),
        type=hit.get("type", ""),
        display_name=display_name,
        snippet=hit.get("snippet"),
        score=hit["score"],
        exact=exact_hit(q, hit),
        extra=extra,
        path_props=hit.get("path_props"),
    )
