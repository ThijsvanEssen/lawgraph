# Operations

## Environment

All configuration is read in `src/lawgraph/config/settings.py`. Importing it loads `.env`
(searched from the working directory upwards), so every command, the API and any script sees
the same values; a variable already set in the process environment wins over `.env`. Copy
`.env.example` to `.env`. A variable `LAWGRAPH_<SETTING>` sets `settings.<SETTING>`. Unset or
empty is the default; a flag takes `true`/`false` (or `1`/`0`, `yes`/`no`, `on`/`off`), a count
or a ceiling a positive whole number, and any value a setting cannot read stops the start with
the name of the variable. `BWB_IDS` and `EK_ATTRIBUTION` still set under those names stop it
too: they are `LAWGRAPH_BWB_IDS` and `LAWGRAPH_EK_ATTRIBUTION`.

### Database

| Variable | Default | Purpose |
|----------|---------|---------|
| `LAWGRAPH_DB_URL` | `postgresql://lawgraph:<LAWGRAPH_DB_PASSWORD>@localhost:5432` | PostgreSQL server (`postgresql://user:password@host:port`); without it, the server of `docker-compose.yml` with `LAWGRAPH_DB_PASSWORD` |
| `LAWGRAPH_DB_PASSWORD` | none | password of the user `lawgraph`; `docker-compose.yml` gives the server this password |
| `LAWGRAPH_DB_NAME` | `lawgraph` | database; created on first use when it is missing and the user may, together with its tables, indexes and functions (`db/schema.py`). A database whose tables lack a column of the schema is refused at the start ("schema outdated, build the database again"); the API answers 503 until it restarts on a rebuilt one: build it again; but a column the schema adds itself (`ALTER TABLE … ADD COLUMN IF NOT EXISTS`, not generated), which the start adds. A column the schema does not know refuses the database only when it is required (NOT NULL without a default); else it is logged and left alone, so an older version starts on a database the step 0 of the next one prepared, and on a rollback. So is a database that does not sort strings by the ICU collation `und-u-kf-upper` lawgraph makes its databases with (`create_database_sql`): the feed, the dossier and paper kinds and every sort by a name rely on it. The postgres image of `docker-compose.yml` makes its first database with it (`POSTGRES_INITDB_ARGS`); one made otherwise is moved into a database lawgraph makes, by a dump and a restore |
| `LAWGRAPH_ALLOW_COLLATION` | none | the collation of a database let through anyway, as the refusal names it (`libc en_US.utf8`): for the dump and restore that replaces it, never for a running API |
| `LAWGRAPH_DB_POOL_SIZE` | `8` | connections per process, all opened at the start; a query borrows one only while it reads. N API processes open at most N × this many connections. Every connection runs without JIT compilation (`jit = off`): for the statements of the API it costs more than it gains; set it on the server too. And plans a server-side cursor for all its rows (`cursor_tuple_fraction = 1.0`): every read goes through one, and planned for its first tenth (the default) a statement with `ORDER BY … LIMIT` may walk a whole table in the order of an index |
| `LAWGRAPH_DB_BACKGROUND_POOL_SIZE` | `4` | connections per API process for what it computes in the background (the warm-up, the answers it keeps per data version such as the facets of a filtered list, the statistics of the search), apart from the ones above and opened when first needed: a slow computation never keeps a request waiting for a connection. One for each of the three computations at a time and one for the warm-up |
| `LAWGRAPH_WRITE_TIMEOUT_MS` | `600000` | the longest a statement that writes may run (`statement_timeout`), in milliseconds; a ceiling, never off (0 is refused). A build setting: a full build on a slow disk raises it (the server: `14400000`, four hours). The writes that find their rows across a whole table (`graph-list-stats`, the removals of edges and nodes a step no longer derives) read those rows first and write them 5,000 at a time, so they stay well below it |
| `LAWGRAPH_READ_TIMEOUT_MS` | `10800000` | the longest one statement that reads may run (`statement_timeout`), in milliseconds; a ceiling, never off (0 is refused). A streamed read is a statement per batch of rows, so only a plan that never ends hits it: the step fails with `ReadTimedOut`, naming the setting and the statement, instead of hanging. In the API a request has `LAWGRAPH_API_REQUEST_TIMEOUT_MS` in all as well |
| `LAWGRAPH_API_REQUEST_TIMEOUT_MS` | `30000` | the longest one request to the API may read the database, in milliseconds, in all: every statement of it gets what is left, and past it the request answers 503 with `Retry-After` instead of computing on after its client gave up; never off (0 is refused) |
| `LAWGRAPH_LAW_CITATIONS_ROWS` | `2000000` | how many (law, judgment) rows the API keeps in memory of the judgments citing a law (`db/queries/law_citations.py`, about 130 bytes a row: the Awb is 300,000), over all laws: a page, sort, year, tier or area of law is read from it, counted once per law and kept an hour (refreshed ahead of time). Past it the law used longest ago is dropped and counted again when asked. One process, so one copy (the API runs one uvicorn worker) |
| `LAWGRAPH_API_WARM_UP` | `true` | the API computes the answers every visitor asks (the summary of the homepage, `/api/feed/summary` of the last 14 days, the changed articles of the bills its network tries (`/api/dossiers/{number}/changed-articles`, the passed bills of the summary and then of the votes of the Eerste Kamer, until one changes an article, at most 4), its `lower_courts=true` over the last 31 days, the facets and totals of the unfiltered lists, `/api/stats`, coverage, the statistics of the search, the names of the laws a dossier title is matched against, the open proposed changes per node (`/api/nodes/in-flux`, kept while the edges and dossiers stand still), the 200 largest laws whose names the explorer asks once per visit (`/api/instruments?sort=article_count&limit=200`), the facets of the list of laws without a filter (`/api/instruments?limit=1`), the names of the dossiers next to their numbers, the pages of the newest cabinets, the first 100 dossiers of each faction of the Tweede Kamer that is active (kept while the tables they read stand still), for each of the 15 laws with the most citations the judgments citing it (the law is counted once; then the first and second page and the first page of the most cited), the laws related to it, its European and international links, and the dossiers of the homepage, then, once it is warm, the network of each of the 50 laws with the most citations as the explorer opens it (`law_network` of `data/first-pages.json`, most cited first, for at most 5 minutes, once per data version and again after midnight; the whole answers are kept, some 9 MB of `LAWGRAPH_RESPONSE_CACHE_MB`), then the total and facets of the lists under the filters visitors choose most (`_common_filter_parts` of `api/warm.py`: each tier, the largest values of a facet from the list itself, the newest 5 years, one at a time, at most once every 6 hours; newer data stops them and what follows, and the next warm-up goes on from what is kept), once an hour the node and the citing passages of every article cited 1,500 times or more (most cited first, to the last also when the data changes), then for at most 5 minutes the neighbourhood the canvas of the explorer asks of each of them (`article_neighborhood` of `data/first-pages.json`, most cited first, read into the memory of the database, not kept), and last the search of the terms searched most in the last 7 days, each asked 5 times or more, at most once an hour; the networks after midnight and these hourly parts run also without new data, while the warm-up waits and no run of the pipelines writes) at its start and, after a change of the data, once the data version has stood still for 90 s (a run of the pipelines raises it with every write; the API notices a new version when a request reads a kept answer, and else within 30 s, as the warm-up reads it itself while it waits for nothing, so a warm-up starts at the latest about two minutes after a poll ends), in the background: one warm-up at a time, of the newest data, and one that sees newer data between its parts stops and starts again later (the first of a process goes on: during a run the data never stands still), and keeps them until the next change (`db/version_cache.py`); a request waits for one no longer than its deadline (then 503) while it is computed on, and after a change of the data no longer than 2 s before it takes the answer of the version before (2 s for the whole request, shared by the answers it reads side by side: a list waits once for its total and facets, not once per count); during a run of the pipelines (the data has moved for a minute, until it stood still for 5) it takes that answer at once, and nothing is computed for an answer under an hour old (a search while typing, `mode=live`, and the `resolve` with it, 50 ms: the parser of citations of a new version of the laws reads every law; with no parser kept yet, after a start, a search waits for it that long too and then searches the words, and `resolve` finds no citation) (what a search counts of its own words, the frequencies it ranks by, it counts itself, not behind these computations) (the statistics of the search come from a fixed sample of a large table and are kept 6 hours whatever the data does); `false` leaves the first visitor to ask ; `/api/health` says `warm` true once it is done for the current data, so a deploy waits for that |
| `LAWGRAPH_WARM_UP_MIN_INTERVAL` | `0` | minutes from the start of one warm-up to the start of the next at the least (`0`: none): with polls that write often, the next warm-up waits, for the newest data, and the API answers from what it kept of the data before; `/api/health` says `computing` while one waits. The first warm-up of a process never waits |
| `LAWGRAPH_WATCHDOG_MINUTES` | `10` | every this many minutes a running step logs which steps run and for how long, and every statement of its process that has run for over a minute: its state, what it waits on, and its text (for a streamed read the `FETCH` and the read behind it) |
| `LAWGRAPH_PG_MEMORY` | `4g` | memory limit of the server's container (`mem_limit`); `8g` on a 16 GB machine |
| `LAWGRAPH_PG_SHARED_BUFFERS` | `1GB` | `shared_buffers`, the server's own cache; `4GB` on 16 GB |
| `LAWGRAPH_PG_CACHE` | `3GB` | `effective_cache_size`, what the planner may count on the operating system to cache; `6GB` on 16 GB |
| `LAWGRAPH_PG_WORK_MEM` | `32MB` | `work_mem`, per sort or hash of a statement; `64MB` on 16 GB |
| `LAWGRAPH_PG_MAINTENANCE_WORK_MEM` | `512MB` | `maintenance_work_mem`, for an index build and `VACUUM`; `1GB` on 16 GB |
| `LAWGRAPH_DB_SIZE_ALERT_GIB` | `70` | `lawgraph check` fails from this database size on (see Database size) |

### Payload store

The XML and HTML of raw records are kept outside the database (`docs/data-model.md`,
raw_sources): in a directory on this machine, or in an S3 bucket. On the server that is a
bucket of LeafCloud's object storage (Amsterdam, S3-compatible).

| Variable | Default | Purpose |
|----------|---------|---------|
| `LAWGRAPH_PAYLOAD_STORE` | `file://~/.local/share/lawgraph/payloads` | `file:///path` or `s3://bucket[/prefix]` |
| `LAWGRAPH_S3_ENDPOINT` | none (AWS) | `https://leafcloud.store` for LeafCloud |
| `LAWGRAPH_S3_REGION` | none | `europe-nl-ams1` for LeafCloud |
| `LAWGRAPH_S3_ACCESS_KEY`, `LAWGRAPH_S3_SECRET_KEY` | none | the EC2 credentials of the project (`openstack ec2 credentials create`) |

### External sources

The hosts of the sources are constants (`config/sources.py`); no key is required.

| Variable | Default |
|----------|---------|
| `LAWGRAPH_EK_ATTRIBUTION` | `Eerste Kamer der Staten-Generaal, www.eerstekamer.nl`: how the API names the source of what it takes over from eerstekamer.nl (`ek_outcome.attribution`), next to the page and the day |

### Pipelines

| Variable | Default | Purpose |
|----------|---------|---------|
| `LAWGRAPH_BWB_IDS` | empty | comma-separated BWB ids for `retrieve bwb` in incremental mode |
| `LAWGRAPH_CONFIDENCE_<PATTERN_UPPER>` | code default | confidence of one `bwb-relation-types` pattern, for example `LAWGRAPH_CONFIDENCE_SCOPE_LIMITATION_WINDOW=0.7` |
| `LAWGRAPH_<PHASE>_SKIP_<PIPELINE>` | `false` | `true` leaves that pipeline out of `<phase> all`: `LAWGRAPH_NORMALIZE_SKIP_TK_DOSSIERS` (see below) |
| `LAWGRAPH_SOURCES_OFF` | empty | comma-separated sources (`echr`) no scheduled run asks anything: `retrieve all`, `expand-graph` and a poll leave out their retrieves without a warning, and it is no hole for `--since last` (unlike a skip variable); `check` notes the source and does not check its records; the API shows it `paused` (`completeness.source`). What is stored of it is normalized and linked as before. A value that is no source fails every command. Turned on again, `retrieve echr` reads from its latest stored judgment |

### API

| Variable | Default | Purpose |
|----------|---------|---------|
| `LAWGRAPH_API_HOST` / `LAWGRAPH_API_PORT` | `127.0.0.1` / `8000` | listen address of `lawgraph-api`; `0.0.0.0` serves other machines |
| `LAWGRAPH_ALLOWED_ORIGINS` | `http://localhost:5173`, `http://127.0.0.1:5173`, `http://localhost:5174`, `http://127.0.0.1:5174` | CORS allow-list (no credentials); a request from these origins counts toward the rate limit like any other |
| `LAWGRAPH_RATE_LIMIT_CALLS` / `LAWGRAPH_RATE_LIMIT_PERIOD` | `200` / `60` | requests per window (seconds) per IP |
| `LAWGRAPH_RATE_LIMIT_EXEMPT` | empty | comma-separated addresses or networks (`203.0.113.7`, `2001:db8::/48`) the rate limit does not count: our own measurements |
| `LAWGRAPH_TRUSTED_PROXIES` | loopback | proxies whose `X-Forwarded-For` is honoured: the rate limit counts the right-most address in it that is no trusted proxy, the one the proxy itself appended (what a client writes into the header at the left does not count) |
| `LAWGRAPH_SEARCH_STATS_DIR` | `~/.local/share/lawgraph/search-stats` | where the API keeps the counts of the terms searched on `/api/search`: per day, term → n, without who asked or when in the day (`core/search_stats.py`); the server: `/srv/lawgraph/stats`. The request log holds the network of a visitor (IPv4 /24, IPv6 /48) and the path without its query string; the full address (of IPv6 its /64) is only in the memory of the rate limiter |
| `LAWGRAPH_RESPONSE_CACHE_MB` | `256` | megabytes of whole answers of `/render` and `/api` the API keeps (gzip; the one used longest ago goes first; `0`: none). On web-1 (7.9 GB, Postgres 1 GB `shared_buffers`, the rest page cache) 256 MB is some 8,000 pages of 30 KB and 5 % of the page cache; the API stays under 1 GB. Lower it when `MemoryCurrent` of the API climbs past that. See *Whole answers* |
| `LAWGRAPH_SITE_URL` | `http://localhost:5173` | Concordans, the front end the Atom feed links its pages and events to, and the base of the canonical address of a page (`/render`): `https://concordans.nl` on the server |
| `LAWGRAPH_SITEMAP_DIR` | `~/.local/share/lawgraph/sitemaps` | where `lawgraph sitemaps` writes `sitemap.xml` and its parts, which Caddy serves at `/sitemap*`; the server: `/srv/lawgraph/concordans/sitemaps` |
| `LAWGRAPH_SPA_INDEX` | `/srv/lawgraph/concordans/current/index.html` | the built shell of the front end that `/render` makes the HTML of a page from (read again when it changes); `spa-routes.json` beside it lists the pages of the app, `start.json` holds the text of the start page (one that is missing or does not read is logged as an error with its path), `moved.json` the addresses that moved (a 301; none without it), `spa-texts.json` the HTML of the prose pages (`/over`, `/bronnen`, `/privacy`, `/voorwaarden`, `/docs/methode`, `/docs/sneltoetsen`) that goes in their `<main id="seo">` (none without it, and no error), `first-paint-<kind>.js` the script that paints the page of a law, an article, a judgment or a Kamerstuk before the app has come, `first-paint.js` the one for every kind (no first paint without either) |

### Logging and tests

| Variable | Default | Purpose |
|----------|---------|---------|
| `LAWGRAPH_LOG_LEVEL` | `INFO` | root log level: `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` (any case) |
| `LAWGRAPH_LOG_FORMAT` | `text` | `json` for one JSON object per line |
| `LAWGRAPH_LOG_FILE` | unset | every log line is also written to this file (plain lines; the terminal keeps its live progress) |
| `LAWGRAPH_OUTCOME_FILE` | unset | `lawgraph` writes here why the command ended as it did, in one line of at most 300 characters (its errors, what was unavailable, or its counts); the scheduled scripts put it in `runs.log` and the alert |
| `NO_COLOR` | unset | disables ANSI colours |
| `ALLOW_NETWORK_TESTS` | unset | `1` runs the tests that call the real APIs; shell only, the test suite ignores it in `.env` |
| `ALLOW_DB_TESTS` | unset | `1` runs everything under `tests/pg/` (among it `test_sql_validity.py`: every static SQL statement planned by a real PostgreSQL in a scratch database) and `tests/integration/`, and fails the run when the test server does not answer; shell only |
| `ALLOW_S3_TESTS` | unset | `1` runs the tests of the payload store in an S3 bucket (`tests/integration/test_payloads.py`), and fails them when the S3 test server does not answer; shell only |
| `LAWGRAPH_TEST_DB_URL` | `postgresql://lawgraph:lawgraph-test@localhost:5433/lawgraph` | server `tests/pg/` and `tests/integration/` talk to (`docker-compose.test.yml`); each test makes a database `lawgraph_it_<checkout>_<pid>_<n>` there and drops it; shell only |

## CLI

`lawgraph` or `python -m lawgraph`; `lawgraph <phase> <source> --help` shows the options of
a command. `--since` is the date option: ISO 8601 (`2024-01-01`) or relative in days (`7d`),
hours (`2h`) or minutes (`90m`). A value in days reaches six hours further back than it says, so
that runs that follow each other overlap: a run that starts late or a source that indexes a
change late leaves no hole, and everything is an upsert. A value in hours or minutes is taken as
it is: a poll chooses it wider than the time between its runs. `retrieve tk` and `retrieve tk-dossiers`
take `--until` as the upper bound of that window (`ApiGewijzigdOp` below it), `retrieve tk-content` the
day the papers are dated before; `retrieve tk-content` and `retrieve rechtspraak --mode withdrawn` take
`--minutes N` to stop after N minutes and let go of the lock, the same command going on.
Every command exits with code 1 when it raised or its result has errors; a composite command
(`<phase> all`, `bootstrap`, `expand-graph`) continues after a failing pipeline unless `--strict`
and exits 1 when any of them failed.

### retrieve

| Command | Options |
|---------|---------|
| `retrieve all` | `--mode incremental` (default) or `full`, `--since` (default `1d`; `last` for since the last complete run, also on `normalize all` and `semantic all`), `--window DATE` (full mode; default `730d`, `all` for the whole history), `--jobs N` (default: one per server, 8). Incremental passes the mode and `--since` to `tk`, `tk-document-links`, `tk-case-actors`, `rechtspraak`, `staatscourant`, `eerstekamer`, `echr`; `--since --skip-members` to `tk-dossiers`; the mode to `bwb`; the mode and `--since` to `bwb-history`. Full passes the mode to `bwb` and `bwb-history` and, for the sources that keep producing (`tk`, `tk-dossiers`, `rechtspraak`, `staatscourant`, `eerstekamer`, `echr`), reads only what changed inside `--window` (as an incremental run since then); `--window all` reads their whole history. `tk-document-links` and `tk-case-actors` are two of them. The reference sources (`bwb`, `verdragenbank`, `rijksoverheid`, `tooi`, `rechtspraak-instanties`) are always read in full. `tk-content`, `tk-transposition-tables`, `eurlex`, `staatsblad`, `verdragenbank`, `rijksoverheid`, `tooi`, `rechtspraak-instanties` and `staatscourant-posts` take nothing (`eurlex` fetches the acts already in the graph, `tk-content` the papers without stored XML, `staatscourant-posts` the posts of the stored cabinet pages whose function names no ministry). `--jobs` retrieves that many sources at once; sources on one server (`tk`, `tk-dossiers`, `tk-document-links` and `tk-case-actors`; `rechtspraak` and `rechtspraak-instanties`; `bwb` and then `bwb-history`; `tk-content`, `tk-transposition-tables`, `staatsblad`, `staatscourant`, `eerstekamer`, `verdragenbank` and `staatscourant-posts`) run one after the other, and `--jobs 1` runs every source in turn. A source that reads what another stored starts when that one has ended, last on its own server so the others do not wait with it: `tk-content` after `tk-dossiers`, `staatsblad` after `bwb` (it reads the stored toestanden), `staatscourant-posts` after `rijksoverheid` (it reads the stored cabinet pages). When that one fails, it is not run (`skipped`, with `not run: retrieve bwb did not end ok` in the table at the end), nor what waits for it in turn; also with `--jobs 1`. Three sources choose their work from what a normalize step wrote, which `retrieve all` does not run: `tk-content` the TK documents of `normalize tk-dossiers`, `eerstekamer-bills` the bills named by the EK decisions of `normalize eerstekamer-votes`, and `eurlex` (incremental and `com`) the EU instruments of `normalize eurlex`. On a graph without them the command warns before it runs, and the table at the end notes `no TK documents yet: run normalize tk-dossiers first`; run it again after that normalize. A gaps list longer than 50,000 (15,000 for `tk-content`) is cut, and the table notes `15,000 of 93,818 Kamerstukken without XML, again for the rest` |
| `retrieve tk` | `--mode`, `--since` (default `1d`), `--limit N` |
| `retrieve tk-dossiers` | `--since`, `--decisions-since`, `--documents-since`, `--commitments-since` (each overrides `--since` for one record kind), `--skip-members`, `--skip-decisions`, `--skip-documents`, `--dossier-number N` (only that dossier and its documents, whatever their date: the backfill of an old dossier); `--mode gaps`: every dossier the graph names and lacks (the dossiers of the publications that amended or brought into force a version of an article or a regulation, the first reading a change in the Grondwet in its second reading refers to, and the dossiers the Tweede Kamer papers and cases are part of) or lacks papers of (a number below the highest it has), each fetched with all its documents; a number the Tweede Kamer has no dossier of (`tk-dossier-missing`), or not all papers of (`tk-document-missing`), is remembered for 30 days |
| `retrieve tk-content` | `--mode gaps` (the only mode: the papers numbered in a dossier of which no XML is stored, less those the repository answered HTTP 404 for not long ago), `--kind` (repeatable; only the papers whose kind contains it), `--limit N` (at most N papers, default 15,000; the rest in the next run), `--until DAY`, `--minutes N`, `--dry-run` |
| `retrieve rechtspraak` | `--court` (repeatable; default `all`, every court of the index; an ECLI court code such as `HR` or a tier such as `gerechtshof` narrows it), `--mode`, `--since` (default `1d`), `--ecli` (repeatable) |
| `retrieve eurlex` | `--mode incremental\|full\|gaps\|nim\|cjeu\|com`, `--celex` (repeatable), `--type directive\|regulation\|decision` (full mode, repeatable), `--lang NL`, `--country NLD` |
| `retrieve eurlex-nim` | `--mode incremental\|full` (full: every measure), `--since` (default `30d`: the measures CELLAR changed since then), `--country NLD` |
| `retrieve bwb` | `--mode incremental\|full\|gaps`, `--bwb-id` (repeatable; default `LAWGRAPH_BWB_IDS`), `--min-stubs N` (gaps mode: a law with at least that many referred articles, default 3) |
| `retrieve cbs`, `normalize cbs` | nothing; weekly (`weekly.sh`, `retrieve all --mode full` and a run over all; not the incremental `retrieve all` or `normalize all --since`): the court map per municipality changes once a year |
| `retrieve bwb-history` | optional BWB ids (default: every regulation of which the current toestand is stored), `--since` (without ids: only the toestanden the SRU changed since then, `dcterms.modified`, and every toestand of a regulation without any in the history; the daily run through `retrieve all`, `weekly.sh` without it), `--mode incremental` (default: the toestanden not stored yet) or `full` (every one again) |
| `retrieve staatsblad` | `--mode from-graph\|full` |
| `retrieve staatscourant` | `--mode`, `--since`, `--identifiers ...` |
| `retrieve echr` | `--mode`, `--since`, `--respondent`, `--limit` |
| `retrieve eerstekamer` | `--mode`, `--since`, `--limit` |
| `retrieve eerstekamer-composition` | none: every run reads the whole composition (about 40 pages) and stores a page only when it changed |
| `retrieve eerstekamer-composition-observed` | none: stores the composition the graph holds once, and nothing after that or on a graph without one |
| `retrieve eerstekamer-motions` | `--limit` (at most this many pages, the rest in the next run); the page of every motion of the Eerste Kamer voted on not stored yet (the first run, every motion voted on since June 2015, some 700 pages at the site's interval, over half an hour) |
| `retrieve eerstekamer-persons` | `--sitting`: the page of every sitting member again (`weekly.sh`); without it each page not stored, and one a change fetched after it links |
| `retrieve eerstekamer-votes` | `--mode` (`full`: the whole list of votes, on bills and motions), `--since` (the days of votes from then on; the list of rejected bills is read whole every run) |
| `retrieve verdragenbank` | `--mode full\|gaps`, `--limit`, `--only-stored` (only the treaties stored already) |

### normalize

`normalize all [--since DATE]` runs every source in registry order (`tk`, `tk-dossiers`,
`tk-content`, `rechtspraak`, `eurlex`, `bwb`, `bwb-history`, `staatsblad`, `staatscourant`,
`eerstekamer`, `echr`, `verdragenbank`). A step that reads what an earlier one wrote is not run
when that one failed (`skipped`, as in `retrieve all`). Every `normalize <source>` accepts `--since DATE`: only raw records
whose content changed since then (`changed_at`, `data-model.md`); a record fetched again as it
was is not read again.
`normalize rechtspraak` and `normalize bwb` also read every stored record in slices: `--after KEY` starts past that
record key, `--limit N` stops after N (the log names the last one read; `ops/renormalize-judgments.sh` and
`ops/renormalize-bwb.sh` run them at night, each under the lock on its own). A `normalize bwb` slice that stops at
its limit leaves the WTI pass and the series to the slice that reaches the end (the log says "the end, nothing to
go on"). `normalize bwb-history` takes the same two, past a BWB id: a slice reads at least N toestanden and every
toestand of each regulation it starts on, so it is the run over all for those regulations.

### semantic

`semantic all [--since DATE] [--only-since] [--strict]` runs the pipelines below in this order; `--since` is
passed to the pipelines that accept it and the others run in full, but `graph-light`, which a
run `--since` leaves out (its triggers keep its tables). `--only-since` also leaves out the
others; such a run does not move the mark of `last`.

| Command | Options |
|---------|---------|
| `tk`, `rechtspraak`, `eurlex`, `rechtspraak-citations` | `--since`: sources whose raw record was fetched since then. `tk`, `rechtspraak` and `rechtspraak-citations` without it read every paper or judgment, also in slices: `--after KEY` starts past that key (of the paper or judgment; of its record for `rechtspraak-citations`), `--limit N` stops after N (the log names the last one read; `ops/relink-judgments.sh` runs those of `rechtspraak` at night) |
| `bwb` | `--since` (as above) |
| `bwb-definitions` | `--since`: the toestanden fetched since then (the daily run); without it every one, in slices: `--after BWB-ID` starts past that regulation, `--limit N` stops after N (the log names the last one read). Keeps the definitions each regulation gives itself in `lg_instrument_definitions`, and of each law of the Staatsblad in a run that reaches the end of the toestanden; without `--since` a regulation of the range read whose toestand is no longer stored loses its row |
| `bwb-amounts` | `--since`: the regulations whose toestand was fetched since then (the daily run, after `normalize bwb`); without it every one, also in slices: `--after BWB-ID` starts past that regulation, `--limit N` stops after N (the log names the last one read). Keeps the numbers in the text of every article version in `lg_amounts`, writing only a row that changed |
| `bwb-captions` | `--since`: the regulations whose toestand was fetched since then (the daily run); without it every one, also in slices: `--after BWB-ID` starts past that regulation, `--limit N` stops after N (the log names the last one read). Keeps per article its `caption`, what its title says it is about |
| `bwb-amendments` | `--since`: the regulations whose toestand was fetched since then, all their article versions (the daily run): their articles get the edges a run over all gives them, a publication they name keeps its dossiers and gains theirs, a commencement keeps its earliest date. A dossier or a commencement no version names any longer goes only in a run without it (`weekly.sh`, or by hand) |
| `bwb-grondslagen`, `bwb-annexes`, `bwb-publications` | none |
| `staatsblad`, `eerstekamer`, `echr` | none |
| `staatscourant` | `--since`: publications dated since then, their edges derived again; without it every publication, and the edges no longer derived go (weekly) |
| `rechtspraak-appeal` | `--since`: only the judgments whose raw record was fetched since then (the `rechtspraak` poll and the daily run): their edges, and those from the later instances they name, are added, none removed. Three things wait for a run without it (`weekly.sh`): an older judgment that names a judgment fetched since as an earlier or later instance, an older appeal whose text names a decision fetched since, and the removal of edges and `unresolved_appeal_targets` no longer derived |
| `rechtspraak-conclusions` | `--touched-since` (a poll; `semantic all` never passes it): only the conclusions the judgments retrieved since then can change, their edges derived again and those no longer derived removed; without it every conclusion |
| `rechtspraak-referrals` | `--since`: only the preliminary rulings whose raw record was fetched since then (the `rechtspraak` poll and the daily run), and those that answer no decision yet: their edges are derived again, as a run without it does. A second referring decision of a ruling that answers one already waits for a run without it (`weekly.sh`) |
| `rechtspraak-related` | `--since`: only the judgments whose raw record was fetched since then (the `rechtspraak` poll and the daily run): their edges are derived again, as a run without it does. An older judgment that names a judgment fetched since waits for a run without it (`weekly.sh`) |
| `tk-amends` | `--since`: documents dated since then (the `tk` poll and the daily run) |
| `bwb-implements` | none (every regulation that names or implements an EU act, and every retrieved national implementing measure, on every run) |
| `tk-amendment-articles`, `tk-mvt`, `tk-mvt-articles`, `bwb-relation-types` | none |
| `tk-dossier-titles` | none; every dossier without a title, the source of its title or an opening date (a stub the Eerste Kamer or a reference made, which `normalize tk-dossiers` does not run over) takes them from its papers and activities as `normalize tk-dossiers` gives them; writes only what changes |
| `tk-dossier-eu` | none; every dossier: `eu_ref` (the COM numbers of its title, with the CELEX of the document when the graph holds it) and `implements` (the EU acts its title says it implements and those the laws it legislated implement); writes only what changes |
| `tk-dossier-outcomes` | `--touched-since` (a poll; `semantic all` never passes it): only the dossiers touched since then; without it every dossier |
| `tk-government` | `--touched-since` (as above): only the commitments and dossiers touched since then; without it all of them |
| `tk-coalition-votes` | `--since`: the decisions dated since then (the `tk` poll and the daily run); without it every decision, and the rows of decisions without a coalition vote go (weekly). What the coalition of the cabinet in office did on each vote of the Tweede Kamer, kept in `lg_decision_coalition` |
| `tk-faction-succession` | none (every seat on every run; the edges no longer derived go) |
| `tk-dossier-relations` | `--touched-since` (as above): only `REVISES` `vervanging` (an amended amendment or motion and the paper it replaces) of the cases touched since then, added and none removed; without it every dossier and every related case, and the edges no longer derived go |
| `tk-cited-papers` | `--since`: the papers of the Tweede Kamer fetched since then (the poll and the daily run), their edges derived again; without it every paper, and the edges no longer derived go (weekly) |
| `tk-dictum` | `--all` (every motion and amendment with text again, after a rule changed); keeps the dictum of every motion (`core/motion_dictum.py`) and the explanation of every amendment (the opening of its Toelichting, `core/amendment_explanation.py`) with text whose text was read before `normalize tk-content` kept them, 2,000 papers a statement, writing `dictum` or `explanation` alone; after that it reads only the few papers with text and neither (a text without the closing formula or without a Toelichting) |
| `tk-paper-outcomes` | `--touched-since` (as above): only the papers whose outcome what was touched since then can change; without it every paper. How each motion and amendment ended (`core/votes.py`): from every decision on a motion or an amendment (some 60,000), the status the page of a motion of the Eerste Kamer states, and the papers a newer one replaces, `outcome`, `decided_on`, `tally` and `decision` on each paper; writes only the papers whose outcome changed, compared with `lg_document_light` |
| `tk-motion-kinds` | `--since`: the motions and the decisions on one dated since then (the `tk` poll and the daily run); without it every one. `motion_kind` (`censure`, `no_confidence`) from the fixed wording of the subject (`core/motion_kinds.py`), written only where it changed |
| `graph-derive` | `TABLE`, `--after ID`, `--limit N`: writes every row of the node table again, 1,000 a transaction, which its trigger derives the columns of from `props` again (`db/queries/derive.py`); in slices, each under the lock on its own: `--after` starts past that id, `--limit` stops after N rows (the log names the last one read). A release that changes how a table derives its columns (an expression, a column, an `lg_` function the trigger calls) leaves the rows written before with what the old one derived; `pipeline_state` keeps per table the digest of the derivation its rows were derived by (`derive <table>`, set when the schema creates the table), the API logs each table whose digest is not this version's at its start, and a series of slices from the start that reaches the end records it. Without `TABLE` it rewrites nothing and names those tables (as `semantic all` runs it). On `judgments` and `documents` it is hours of writing: at night, in slices |
| `graph-light` | `--all` (every row again, after the props it keeps changed), `--papers` (every paper's row again, after what is kept of a paper changed; the other tables only where a row is missing), `--only` (the tables named, comma-separated: `judgment-light`, `document-light`, `instrument-names`, `faction-votes`, `authored`, `led`, `judgment-persons`, `cited-by`; `--all --only authored,led` after a release that changed the date they derive); keeps every judgment as a neighbour (`lg_judgment_light`), every paper as the signals of its dossier read it (`lg_document_light`), the title and short title of every instrument (`lg_instrument_names`), every vote of a faction with its decision's date and kind (`lg_faction_votes`), every activity and case a committee leads with its date and dossiers (`lg_led`), every paper a member signed with its dossiers, date and capacity (`lg_authored`), the persons every judgment names (`lg_judgment_persons`) and every citation of an article by a judgment with its mentions and the judgment's date, court and citations (`lg_cited_by`), without their text, for those written before the triggers (a judgment that names no one is read again on every run); the triggers on `judgments`, `documents`, `cases`, `activities`, `instruments`, `edges` and `decisions` keep them with every write, so on a database built with them it adds nothing: `semantic all --since` (the daily run) leaves it out, `weekly.sh` and a run over all run it, and after a deploy that brings a light table it is run once by hand (`--only` that table). The API reads these tables only; a build runs this step with the rest of `semantic` |
| `graph-article-terms` | `--since` (`semantic all --since` passes it on, as `daily.sh` runs it): only the articles a judgment cited since then, weighed against the counts of the last whole run; without it (once by hand after the deploy that brings it, and every week in `weekly.sh`, which keeps the counts fresh) it counts the stems of every light summary once (`lg_summary_stems`) and keeps the terms of every article cited 3 or more times (`lg_article_terms`), 500 articles a statement, each batch written on its own (a run stopped halfway keeps what it wrote; a run again writes only what changed). Reads the light summaries and the citing edges, never a judgment's text; after `graph-light` |
| `graph-heat` | none; counts the heat of the whole graph per window in one pass over the edges and keeps it (`lg_heat`), in place of what it held, in one transaction, so the API reads no edges for it |
| `graph-steps` | none; builds the steps between laws and articles again, whole, from the edges (`source_steps`, `source_step_nodes`: `db/queries/source_steps.py`), beside the tables and then in their place in one short transaction, so `/api/chains` reads the old steps or the new; until its first run `/api/chains` is 503. Afterwards it searches the chains between the most cited articles and opens the node and first citing pages of each article cited 1,500 times or more (at most 5 min, `db/queries/warm_nodes.py`), reading their edges into the memory of the database; nothing is kept. One statement may run 30 min (prod, 27 Oct, estimated: 26 M pair contributions, 13 M rows, about 3.5 GB with indexes; the old and new tables side by side during the build) |
| `graph-list-stats` | `--dry-run`, `--instruments-only`, `--judgments-only`, `--committees-only`, `--articles-only`; backfills the sort and filter fields of the list endpoints. `--since` (the daily run; the moment itself is not read): every count again, from the edges, but what only the props of a node give (`date_eff` of a judgment, `amending` of a regulation from the texts of its articles) only of the rows written since the last complete run began (`xmin`, the transaction that wrote a row; that run's oldest open transaction is kept in `pipeline_state` under `graph-list-stats`, by a run of all four without `--dry-run`); a regulation one of whose articles was written or went is read too. The first run, one after a billion transactions and one without `--since` (`weekly.sh`, or by hand: `lawgraph semantic graph-list-stats`) read every row; after a release that changes how a key is derived from the props, run it without `--since` |

The order is `tk`, `rechtspraak`, `eurlex`, `bwb`, `bwb-definitions`, `bwb-amounts`, `bwb-captions`, `bwb-grondslagen`,
`bwb-amendments`,
`bwb-annexes`, `staatsblad`, `staatscourant`, `eerstekamer`, `echr`, `rechtspraak-appeal`,
`rechtspraak-conclusions`, `rechtspraak-referrals`, `eurlex-cjeu`, `rechtspraak-duplicates`,
`rechtspraak-citations`, `rechtspraak-series`,
`tk-amends`, `bwb-implements`, `tk-amendment-articles`, `tk-dossier-relations`,
`tk-cited-papers`, `tk-mvt`,
`tk-mvt-articles`, `bwb-relation-types`, `tk-dossier-titles`, `tk-dossier-eu`, `tk-dossier-outcomes`,
`tk-government`,
`tk-coalition-votes`, `tk-faction-succession`, `tk-dictum`, `tk-paper-outcomes`, `tk-motion-kinds`,
`graph-derive`, `graph-light`, `graph-article-terms`, `graph-heat`, `graph-steps`, `graph-list-stats`.

### Other commands

| Command | Behaviour |
|---------|-----------|
| `lawgraph bootstrap [--window DATE] [--jobs N] [--max-expand N] [--redo STEP] [--skip-expand] [--skip-retrieve] [--strict] [--plan]` | every step of a build: the retrieves of a full load in `--window` (default `730d`; `all` loads the whole history of the producing sources) in a lane per server, at most `--jobs` at once; every normalize and semantic step one at a time in the write lane, each as soon as what it reads is there; then `expand-graph` (up to `--max-expand` rounds, default 5), `feed-events`, `search-candidates` and `check`. A step that ends ok is marked (`pipeline_state`, `bootstrap <step>`, with the code it ran on); a run started again skips the marked steps, `--redo STEP` runs one again (repeatable). A failed step leaves out the steps that wait for it, the others go on (`--strict`: nothing starts after it). `--skip-retrieve` and `--skip-expand` count those steps as done. When every step of a phase is marked, the phase is on record for `--since last` from its first start. `--plan` runs nothing and prints the plan of a build: the window, every step in its lane (one per server for the retrieves, one write lane for the rest), what each waits for, which are done (`pipeline_state`, `bootstrap <step>`), and those done on other code than the checkout's (`version (git describe)`) |
| `lawgraph expand-graph [--max-iterations N] [--light]` | rounds of `retrieve all --mode gaps`, `normalize all --since <round>` and `semantic all --since <round>` while a round retrieves records (default 10); then one full `semantic all`, for the texts loaded earlier that name a law loaded now. `--light`: one round, whose `semantic all` has `--only-since`, and no full `semantic all` |
| `lawgraph poll CHAIN --since WINDOW` | a light chain for one source, between the nightly runs: its retrieves, the normalize of what they fetched and the semantic steps the feed needs of it, each step that takes `--since` from the start of the window, as `--touched-since` to `tk-dossier-outcomes`, `tk-government`, `tk-dossier-relations`, `tk-paper-outcomes` and `rechtspraak-conclusions`; a normalize or semantic step from where the last complete `<phase> all` of its phase began when that is later (what the nightly run already did; a nightly phase that failed leaves its mark, and the poll reads the whole window). `tk`: `tk`, `tk-dossiers` (without members), `tk-document-links` and `tk-case-actors`, then `tk-amends`, `tk-dossier-relations` (only the replacements), `tk-cited-papers`, `tk-dossier-outcomes`, `tk-government`, `tk-coalition-votes`, `tk-paper-outcomes`, `tk-motion-kinds` (not `tk-dictum` or `tk-amendment-articles`: they read the text of a paper, which only `retrieve tk-content` fetches, at night); `ek`: `eerstekamer-votes`, `tk-dossier-outcomes`, `tk-paper-outcomes`; `rechtspraak`: the courts of the feed tiers, then `rechtspraak-appeal`, `rechtspraak-conclusions`, `rechtspraak-referrals`, `rechtspraak-related`, `rechtspraak-citations`; `echr`. No mark of its own: choose the window wider than the time between two polls, so they overlap; `--since` is required |
| `lawgraph gaps [--min-stubs N]` | reads only: what `retrieve all --mode gaps` would fetch (laws by number of referred articles, cited judgments, referrals of preliminary rulings, EU acts, treaties, memoranda without text) |
| `lawgraph succession-gaps [--table ID]` | reads only: what the transposition and concordance tables do not place (as `semantic tk-transposition-tables` reads them): per old and new law the rows of each table that do not hold (a place that does not read, an article the old law lacks, an article or lid the new law lacks, a law not found) and the articles of the old law in force without a place in the new law in any of them, each with its page or row and what the table writes; the outcomes the tables give instead of a place (`vervallen`, `niet_overgenomen`, `blijft_in:<law>`, `naar:<law>`: no gaps), counted; then why a table places nothing. `--table` the tables of one source (`blg-1081574`, `kst-34986-3`, `32017R1001`) and the laws they are between |
| `lawgraph verify cabinets` | reads only: one row per cabinet (posts, seats, gaps, overlaps, stand-ins, phases) and every rule a cabinet breaks; a broken rule fails it |
| `lawgraph built-beforehand` | reads nothing: the SQL that builds the indexes of the large tables a release adds before its deploy (see Deploy) |
| `lawgraph search-stats [--days N] [--top N]` | the terms searched most in the last `--days` (default 7), from the files of `LAWGRAPH_SEARCH_STATS_DIR`. `search-stats prune [--keep-days 7] [--min-count 5]` moves the days older than `--keep-days` into the file of their month, keeping only the terms asked at least `--min-count` times in that day and the days kept after it; `daily.sh` runs it |
| `lawgraph prewarm [--heaps TABLE ...] [--budget-mb N]` | what the search reads, into the cache of the operating system after the nightly run and each poll (`pg_prewarm` `read`; a cold search reads its pages from disk, seconds), so `shared_buffers` keeps what the rest of the API reads: the search indexes of the articles, dossiers and judgments, then the heap and TOAST of `--heaps` (none by default), at most `--budget-mb` (default 2560) in all. A relation that does not fit in what is left is skipped. Each relation's size and time in the log; `daily.sh` and `poll.sh` run it last: what the day reads pushes the search out of that cache within hours, and a relation still there is read again in a moment. `ops/prewarm-effect.sql` measures how often the search's pages came from the buffers; the I/O Timings of `ops/search-full-plan.sql` show whether a read came from disk |
| `lawgraph search-candidates [--all]` | the hits of the words searched most into `lg_search_candidates`, so that a search of one of them reads neither its hits nor their large columns (a common word cold: seconds): the one-word terms asked at least 5 times in the last 7 days, the 50 asked most, in the judgments, articles and papers. A word again where its table changed since it was read (or the search changed), `--all` every word; a word no longer asked goes. `poll.sh` runs it after each poll, `daily.sh` and `weekly.sh` at the end; a search between a write and the next run finds its hits itself, the same hits. A word costs about one search of it |
| `lawgraph feed-events [--days N]` | the events of the feed into `lg_feed_events`, which `GET /api/feed/periods` counts, and `GET /api/feed` its total and facets (a judgment of every tier, with its tier and main areas of law): every event into a new table that takes the place of the old one in one transaction (`daily.sh`, after the semantic phase; about the time of one cold count of the feed's facets), or with `--days` those of the last N days again, in place (`poll.sh`, after each poll, 14 days). `lg_feed_events_state` keeps when it was written, the table's comment in what shape (columns and query): a table of another shape, written by a release before, is read as never written, and the next `--days` writes every event |
| `lawgraph sitemaps [--output DIR] [--base URL]` | the sitemaps of Concordans into `--output` (default `LAWGRAPH_SITEMAP_DIR`), each address on `--base` (default `LAWGRAPH_SITE_URL`): `sitemap.xml`, the index, and plain XML parts (`sitemap-<kind>.xml`, `-<n>` from the second; Caddy compresses them on the way, `encode zstd gzip`; a part of before, `.xml.gz`, is removed) of at most 50,000 addresses per kind: `wetten` (every law with a BWB id that is no stub, `lastmod` the day its version in force began, and every EU act with an article, without `lastmod`), `artikelen` (the articles in force with a text of the 150 laws whose articles are cited most, without `lastmod`: the day of the law is not the article's), `uitspraken` (the judgments, no stub, that the page of one of those articles lists: the 20 most cited that cite it; without `lastmod`), `bijlagen` (the annexes of the laws listed with a label and a description or entries, `lastmod` that of their law), `moties` and `amendementen` (with a decision since 2018 and a text or a dictum, `lastmod` the last day one was taken), `zaken` (the zaken but motions and amendments with a decision since 2018: a bill, a treaty, a budget; `lastmod` the last day one was taken), `dossiers` (with a paper, `lastmod` their last activity), `leden` (the members with a slug and a role: who sat in a chamber or held a post in a cabinet, [data model](data-model.md)), `fracties` (with a name or an abbreviation, both chambers, `lastmod` the day one of its seats last changed), `kabinetten` (`lastmod` its end, else the start of its last phase, else its beëdiging), `ministeries` (every ministry name, `lastmod` the last day of a former one), `commissies` (with a slug and a name, both chambers), `publicaties` (the Staatsblad and the Tractatenblad since 2018, whose page is indexed: a title of their own or a regulation they change by name, `lastmod` the day they were published), `toezeggingen` (made since 2018, with a text, `lastmod` the day they were made), `activiteiten` (held since 2018 with a paper or a commitment made in them: a debate with its stenogram, verslag, motions or commitments; `lastmod` their day) and `paginas` (the pages of the app, `spa-routes.json`, but those whose route says `"index": false` and a pattern, `/bundels/[id]`). Each by its readable address; a node without one is left out, and so is a page that is not indexed (`noindex`) or has nothing to read. A `lastmod` after today is today, one before 1970 is left out (a search engine refuses it), and so is 1970-01-01, the placeholder of a source that knows no day. A file is written beside its place and renamed, the index last, then the parts it no longer names are removed; `daily.sh` runs it |
| `lawgraph ministries build\|check [--output FILE]` | builds `src/lawgraph/data/ministries.json` from the stored TOOI list and Rijksoverheid pages with the curated keys, order and successions (`data/curated/ministries.json`) and prints what changed and every curated name no source names (`build` writes it, `check` fails on a change); run after `retrieve tooi` and commit the file |
| `lawgraph code-families build\|check [--output FILE]` | builds `src/lawgraph/data/code_families.json` (the codes whose books are regulations of their own: `BW`) from the stored WTI records and prints what changed (`build` writes it, `check` fails on a change); run after `retrieve bwb` and commit the file |
| `lawgraph courts build\|check [--output FILE]` | builds `src/lawgraph/data/courts.json` from the stored Instanties list of the Rechtspraak and prints what changed (`build` writes it, `check` fails on a change); run after `retrieve rechtspraak-instanties`, commit the file, and run `semantic graph-list-stats` when a tier or kind changed |
| `lawgraph retrieve <source> --mode gaps` | fetch the gaps of one source (`bwb`, `rechtspraak`, `eurlex`, `echr`, `verdragenbank`, `tk-dossiers`, `tk-content`); `retrieve all --mode gaps` runs them side by side per host |
| `lawgraph curated list [LIST]`, `check [LIST] [--db]`, `set LIST KEY [JSON] [--after KEY \| --first]`, `remove LIST KEY` | the lists kept by hand in `src/lawgraph/data/curated/` (`core/curated.py`): party colours (the house colour and the colours each Kamer draws a party in, `chambers`), the seating plan of the plenary hall (after the plan of the Tweede Kamer, with its url and date), the phases of a bill (the one order the Kamer does not give, each phase with the exact values of the Kamer that mark it), the names of landmark judgments, the kinds of decision, the courts outside the value list, the ministry keys, order, successions and aliases, the abbreviations of instruments whose source gives none (`instrument-abbreviations`, keyed by BWB id or CELEX number), the BWB treaty of each Protocol to the ECHR that HUDOC names by number (`echr-protocols`, `P1` → `BWBV0001001`), the EU core legislation retrieved whether or not a Dutch regulation names it (`eu-core`, keyed by CELEX number with name, theme, CELLAR title and source url; `retrieve eurlex --mode gaps` fetches what the graph lacks), the article or law a search for a term of the law, its practice or English names (`concepts`, `wanprestatie` → art. 6:74 BW, docs/api.md "Concepts"). `set` writes a change only when the list stays in order; commit what it changes |
| `lawgraph check [--skip-edges]` | asks the database what no step asks (and checks the curated lists, `lawgraph curated check --db`: also a seated faction the seating plan does not place, and a faction whose number of seats differs from the plan's, and an abbreviated instrument no node of the graph is; a seat that changed after the plan, a number of seats listed under `awaiting` in `seating.json` while the Kamer has not published a new plan (until its day `until`), a value of a phase no record in the database has, and a concept whose article or law no node is, are notes): does every raw kind of the registry hold records, (`kst-sru-json` is a note while empty: the nightly asks only what changed, so it stays empty until the first full `retrieve kst-sru`), does every source with raw records have nodes (at least 90% of the records that make one: a judgment HUDOC holds in two languages is one, a zaak the Tweede Kamer deleted none), does every edge have both its nodes, does every BWB regulation carry its `basis` and `celex_refs`, how many BWB treaties have a Verdragenbank record by their `treaty_number` (none carrying one is a problem), do cases name their dossier, how many articles of a Protocol to the ECHR Convention ECHR judgments apply that are not linked (a note), is the retrieved XML of Tweede Kamer papers read into their documents, are the text payloads of a few records of every kind in the payload store, is the database below `LAWGRAPH_DB_SIZE_ALERT_GIB`, which props of a sample of some 10,000 rows per table their props model does not name (a note: written past the model, or by an older release). Read-only, one query each; exits 1 on a problem. Run it after a load: a step can end successfully and leave nothing behind (a source that answers no records for a parameter it does not understand, a normalize step that never ran) |
| `lawgraph-api` | starts the API |

### Skip variables

`LAWGRAPH_<PHASE>_SKIP_<PIPELINE>=true` (a flag like every other; a value no flag takes fails
the step) skips one pipeline of `retrieve all`, `normalize all` or `semantic all`. `<PIPELINE>` is the
pipeline name in upper case with underscores (`tk-dossiers` is `TK_DOSSIERS`).

| Phase | Pipelines |
|-------|-----------|
| `RETRIEVE` | `TK`, `TK_DOSSIERS`, `TK_DOCUMENT_LINKS`, `TK_CASE_ACTORS`, `TK_CONTENT`, `TK_TRANSPOSITION_TABLES`, `RECHTSPRAAK`, `RECHTSPRAAK_INSTANTIES`, `EURLEX`, `EURLEX_NIM`, `BWB`, `BWB_HISTORY`, `STAATSBLAD`, `STAATSCOURANT`, `EERSTEKAMER`, `KST_SRU`, `EERSTEKAMER_VOTES`, `EERSTEKAMER_COMPOSITION_OBSERVED`, `EERSTEKAMER_COMPOSITION`, `EERSTEKAMER_MUTATIONS`, `EERSTEKAMER_PERSONS`, `EERSTEKAMER_MOTIONS`, `EERSTEKAMER_COMMITMENTS`, `KIESRAAD`, `EERSTEKAMER_AGENDA`, `EERSTEKAMER_BILLS`, `ECHR`, `VERDRAGENBANK`, `TOOI`, `RIJKSOVERHEID`, `STAATSCOURANT_POSTS`, `CBS` |
| `NORMALIZE` | the same without `TOOI`, `RECHTSPRAAK_INSTANTIES`, `EURLEX_NIM`, `STAATSCOURANT_POSTS`, `KIESRAAD`, `EERSTEKAMER_COMPOSITION_OBSERVED` and `TK_TRANSPOSITION_TABLES` (`lawgraph ministries build`, `lawgraph courts build`, `semantic bwb-implements`, `normalize rijksoverheid`, `normalize eerstekamer-mutations`, `normalize eerstekamer-composition` and `semantic tk-transposition-tables` read them), and with `STAATSBLAD_LAWS` (the laws `retrieve staatsblad` stores) |
| `SEMANTIC` | `TK`, `RECHTSPRAAK`, `EURLEX`, `BWB`, `BWB_DEFINITIONS`, `BWB_AMOUNTS`, `BWB_CAPTIONS`, `BWB_GRONDSLAGEN`, `BWB_AMENDMENTS`, `BWB_ANNEXES`, `STAATSBLAD`, `STAATSBLAD_LAW_REFERENCES`, `TK_TRANSPOSITION_TABLES`, `STAATSCOURANT`, `BWB_PUBLICATIONS`, `EERSTEKAMER`, `KST_SRU`, `ECHR`, `ECHR_VERSIONS`, `RECHTSPRAAK_CITATIONS`, `RECHTSPRAAK_APPEAL`, `RECHTSPRAAK_CONCLUSIONS`, `RECHTSPRAAK_REFERRALS`, `EURLEX_CJEU`, `RECHTSPRAAK_RELATED`, `RECHTSPRAAK_DUPLICATES`, `RECHTSPRAAK_SERIES`, `TK_AMENDS`, `BWB_IMPLEMENTS`, `VERDRAGENBANK`, `TK_AMENDMENT_ARTICLES`, `TK_MVT`, `TK_MVT_ARTICLES`, `BWB_RELATION_TYPES`, `TK_DOSSIER_TITLES`, `TK_DOSSIER_EU`, `TK_DOSSIER_OUTCOMES`, `TK_GOVERNMENT`, `EERSTEKAMER_GOVERNMENT`, `TOOI_MINISTRIES`, `TK_COALITION_VOTES`, `TK_PERSON_DUPLICATES`, `TK_FACTION_SUCCESSION`, `TK_DOSSIER_RELATIONS`, `TK_CITED_PAPERS`, `TK_DICTUM`, `TK_PAPER_OUTCOMES`, `TK_MOTION_KINDS`, `GRAPH_DERIVE`, `GRAPH_LIGHT`, `GRAPH_ARTICLE_TERMS`, `GRAPH_HEAT`, `GRAPH_STEPS`, `GRAPH_LIST_STATS` |

## Runs

**Full load.**

```bash
lawgraph retrieve all --mode full --window 730d
lawgraph retrieve bwb-history            # optional: every BWB toestand
lawgraph retrieve tk-content             # optional: the XML of every Kamerstuk; normalize tk-content reads it
lawgraph retrieve rechtspraak --ecli ECLI:NL:HR:2023:1234 ...   # judgment content
lawgraph normalize all
lawgraph semantic all
```

`lawgraph bootstrap` runs the same steps, side by side where they can, and then
`expand-graph`, `feed-events`, `search-candidates` and `check`; `lawgraph bootstrap --plan` shows how. In full mode `retrieve all`
enumerates every BWB regulation and fetches every toestand of each (`bwb-history`), the XML
of the Kamerstukken (`tk-content`) and the judgments of every court; EU acts come
from `expand-graph`, which fetches the ones the loaded records refer to. The sources that keep producing (Tweede Kamer,
Rechtspraak, Staatscourant, Eerste Kamer, ECHR) load only the last two years, and
`expand-graph` later adds what the loaded records refer to. The whole history for research is
one option away: `--window all` (the Tweede Kamer alone is over 400K documents and hours), or
a date such as `--window 2015-01-01`. A rebuild that has to equal a running database (the
check that a temporary correction of `ops/` is one a rebuild makes too) takes the window that
database was built with: what an `ops/` script corrected before the window is not loaded.

**A code fix during a build.** A running process keeps the code it started with only as long
as nobody changes it: the install is editable and a module is imported when a step first needs
it, so a checkout changed under a running build mixes two versions. A fix goes into a second
checkout, and the build moves to it between steps:

1. The fix is merged and tagged (`build-<version>`).
2. A second checkout beside the running one, with its own venv and the same `.env`:

   ```bash
   git -C /srv/lawgraph/app fetch --tags
   git -C /srv/lawgraph/app worktree add /srv/lawgraph/app-<tag> <tag>
   cd /srv/lawgraph/app-<tag> && uv sync --frozen && cp ../app/.env .
   ```

3. Switch between steps, never inside one: the next step starts from the new checkout once the
   running one has ended. A step the fix is about waits for it; one it is not about may end on
   the old code. Ctrl-C stops a step safely: a retrieve stores what it has and its next run
   fetches only what is missing; a normalize or semantic step is run again whole. A build
   with `lawgraph bootstrap` moves by stopping it (Ctrl-C) and starting it again from the new
   checkout: it skips the steps that are marked done, `--plan` shows which ran on which code,
   and `--redo STEP` runs one again on the new code.
4. Never two lawgraph processes that write at once, from either checkout. Every process makes
   sure of the schema when it starts; that takes locks on the tables (it replaces their
   triggers), which wait behind a long write, and every other statement on that table then
   waits behind them.
5. When the build is done, `/srv/lawgraph/app` itself goes to the tag (`git checkout <tag> &&
   uv sync --frozen`), the API and the timers run from there, and the second checkout goes
   (`git -C /srv/lawgraph/app worktree remove /srv/lawgraph/app-<tag>`).

Two more rules for scripts around a build: a script that is running is never changed in place
(`sh` reads it as it goes), a new one is written beside it and moved over it with `mv`; and
`.env` is read by lawgraph itself, not by a shell script that runs it, so a variable a script
needs is set in that script's own environment.

**Incremental.**

```bash
lawgraph retrieve all --since last
lawgraph normalize all --since last
lawgraph semantic all --since last
```

`--since last` goes on where the last complete run of that command began (less the six hours
of overlap every relative `--since` gets), so a day on which nothing ran is caught up by the
next run. A `<phase> all` that ends without a failed or skipped step records when it began,
in `pipeline_state`; a run whose own `--since` lies after that mark leaves a hole and does
not move it (it says so). Before the first complete run `--since last` is refused (exit 2):
`bootstrap`, or a run with a date such as `--since 7d`, puts one on record.

Incremental `retrieve bwb` needs `LAWGRAPH_BWB_IDS` or `--bwb-id`, otherwise it fetches nothing.
Incremental `retrieve bwb-history` reads which toestanden exist (the SRU listing, about 150
pages, once there are 150 regulations or more; else one query per regulation) and downloads
those it has no record of: a new toestand of a known regulation, and every toestand of a
regulation `bwb` stored since. With `--since` it reads only the toestanden the SRU changed
since then (one query over all types, a few pages) and asks the SRU per regulation for those
without any history; `weekly.sh` runs it without `--since`, so a toestand the SRU lists without
changing its date comes within a week. Incremental `retrieve tk-content` fetches the papers of which
no XML is stored; a paper the repository has no XML for yet is asked for again the next
night when it is 14 days old or younger (the XML follows the PDF within about two working days,
now and then a week or more later), else after 30 days.
Law abbreviations (`instruments.props.short_title` and `aliases`, used by the citation
detectors) come from the WTI records that `retrieve bwb` stores and are written by `normalize
bwb`, so run both before `semantic`. A law is only cited once it is loaded: `retrieve bwb
--mode full` enumerates every regulation and treaty of the BWB; an incremental build needs
its ids in `LAWGRAPH_BWB_IDS` (the Wetboek van Strafvordering `BWBR0001903`, Rv `BWBR0001827`, Wet RO
`BWBR0001830`, AWR `BWBR0002320`, Vw 2000 `BWBR0011823`, the EVRM `BWBV0001000`). The laws
judgments cite that are not loaded are in `judgments.props.unresolved_citations`. `normalize bwb --since` re-evaluates the short title of every
regulation, because an abbreviation claimed by a newly loaded regulation stops being unique,
unless nothing it decides on changed: no WTI record fetched since, no node created from a
toestand, and the curated abbreviations and TOOI thesauri those of its last pass.
Incremental `retrieve eurlex` fetches the acts of the instruments in the graph that are not
stored or that CELLAR changed since (`meta.modified`, pipelines.md). `verdragenbank` has no date filter and reads all treaties; `staatsblad` reads the stored BWB XML.

**Slow steps.**

| Step | Why |
|------|-----|
| `retrieve tk-content` | one XML per paper (up to several MB), paced at 0.5 s; at most 15,000 papers a run (about two hours; `--limit` sets another) |
| `retrieve rechtspraak` full | every court: 160,718 judgments decided in the two years of the default `--window` (the Hoge Raad, Raad van State and hoven are about 33,000 of them, the rechtbanken most of the rest), one download each at 8 a second: about 5.5 hours. `--window all` is 928,955 judgments, about 32 hours. An incremental run with `--since 1d` reads the index of the last 30 days by decision date (about 3,600 entries) and of the last day by modified date (about 500) and downloads what is new or changed: minutes. A `--since` up to 60 days back also lists by modified date (every court, 60 days: 20,481), which re-downloads what the Rechtspraak republished since it was stored; further back only the decision date is read |
| `retrieve tk-dossiers` full | about 400K documents, fetched 250 at a time |
| `retrieve bwb --mode full`, `retrieve bwb-history` | `bwb`: the SRU listing, then one XML download and one short WTI request (about 1 KB read) per regulation whose current toestand is not the stored one, or whose validity period the SRU now ends otherwise or has ended since it was stored (an unchanged regulation costs nothing; its WTI file is read again after 30 days). `bwb-history`: the SRU listing (or one query per regulation for fewer than 150) and one download per toestand not stored yet; the first run downloads all of them (about 148,000 toestanden in the SRU), side by side at the pace of the repository (0.1 s): at least 4 hours |
| `normalize bwb-history` | streams every stored toestand XML (large documents) in batches of 20 |
| `normalize tk-dossiers` | the largest normalize step (documents, decisions, edges, dossier backfill). `--persons`: only every stored Persoon record again into its member (after a prop of the record was added: `ops/member-death-dates.sh`). `--seats`: only every stored FractieZetelPersoon record linked again to its member and faction (the `MEMBER_OF` edges and `faction_memberships`; after the reading of seat periods changed, since a run over a window links only the members whose seats it holds). `--committees`: only every stored Commissie record again into its committee and the `MEMBER_OF` edges of its seats (after the reading of a seat changed: the role in one spelling). `--factions`: only every stored Fractie record again into its faction (after the reading of its names changed: the aliases and the abbreviation come from the names its own vote rows give it, `NSC` for `Nieuw Sociaal Contract`). `--activities`: only every stored Activiteit record again into its activity (after a prop of the record was added: `precision`). `--mixed-votes [--limit N]`: only the decisions taken for a roll call that were a faction vote with members voting apart (fewer than 100 votes, `vote_kind` `member`), normalized again from their stored votes; a slice of N, the next run takes the next |
| `semantic bwb` | scans every article text |

Every retrieve and normalize step is idempotent and safe to interrupt and re-run.

**Pacing.** Every client waits between requests to one host (its `min_interval` in
`config/sources.py`, 0.1 to 2 s, 0.2 s for an unlisted host), and names Concordans in its
`User-Agent`. A host that answers HTTP
429 or 503 makes the interval double, up to 10 s, or follow its `Retry-After`; it shrinks
back while requests succeed (halved after 35 of them), to the base interval or to 15% above
the pace the host last pushed back at (forgotten slowly: halved after 1,400 requests). HTTP 429, 502, 503, 504 and connection errors are retried five
times with a growing pause. `repository.overheid.nl` was measured to throttle from about five
requests per second sustained, so the base interval there is 0.5 s. A `throttling` warning in
the log means the pacer is slowing down; it is not an error. It appears at most once a minute
per host, with the number of HTTP 429/503 answers since the last one; the retries themselves
are logged at `DEBUG`. The pacer is shared inside one process. The first process that reaches a
host holds a lock file for it (in `~/.cache/lawgraph`); a second `lawgraph` process finds
it taken, says so once and paces that host at half speed, so two commands started side by
side stay under the limit together. The lock goes with the use: a process gives it back after
five minutes without a request to that host (a `retrieve all` whose sources on that host are
done), and a process at half speed tries to take it every minute and goes back to full speed
when it can.

**Database volumes.** The data is in a Docker volume that `docker-compose.yml` declares
`external`: compose uses it and cannot remove it. Create it once
(`docker volume create lawgraph_pgdata`), then `docker compose up -d`. The server
(service `postgres`, container `lawgraph-postgres`, `127.0.0.1:5432`, user `lawgraph`)
keeps its data in it under `/var/lib/postgresql/18/docker`. `docker compose down -v` removes every volume a project owns,
and that is how this database was lost once; the test database is a
compose project of its own for the same reason.

**Database memory.** PostgreSQL takes what it is told: `docker-compose.yml` sets the
container's limit (`LAWGRAPH_PG_MEMORY`) and the server's caches and work memory from the
`LAWGRAPH_PG_*` variables (see Database; the defaults are for a machine of 8 GB, the values
for 16 GB are given next to them), and `shm_size` 1 GB for parallel workers. It runs with
`jit = off` (for these statements a compilation costs more than it gains; the store turns it
off on its own connections too), `random_page_cost` 1.1 and `effective_io_concurrency` 200
(an SSD), `max_wal_size` 4 GB and `wal_compression` zstd (a load writes a lot at once),
`default_toast_compression` lz4 (the large props), and at most 100 connections. The container
restarts when the server stops and reports itself healthy when `pg_isready` answers. A bulk
write is sent again (after 2, 10 and 30 seconds) while the database is unreachable, so a
restart costs a run nothing; when it stays away the step ends there instead of fetching on.

**Interruptions.** A retrieve stores its records while it fetches, a buffer at a time
(`RawSourceWriter`: 500 records, 8 MB of text or 5 seconds, whichever comes first). An
interrupt and a failing source write the buffer before the step ends, so they keep everything
fetched, and a failure in the middle is an error of the step, not a silent stop. A crash of
the process or the machine loses at most that last buffer. A step that downloads one document per record (`staatscourant`, `bwb`, `eurlex` outside
incremental) skips the records stored in the last 24 hours, so a re-run only does the rest. A refresh
later downloads what the source lists as new or changed: a Staatscourant or Staatsblad
publication stored after its `modified` date, a BWB toestand that is still the stored one and
a judgment not updated since are left alone; a document that answered HTTP 404, or a
redirect that leads nowhere, is asked for again after 30 days (3 when the source listed it
itself, as the SRU does a BWB toestand; a Staatsblad publication after 30 to 59 days, the same
for the same publication, so the thousands without XML found in one run come due on many days). The Tweede Kamer pages are read again from the start on a
re-run (upserts, so only time is repeated). A Staatsblad publication the source could not serve (an HTTP 500) is stored
as nothing and asked for again next run; the step still succeeds, unless more than 25 of
them failed (a source that is down stops it after 25 failures in a row).

**Scheduled.** `scripts/daily.sh`, `scripts/weekly.sh` and `scripts/poll.sh` are what a
scheduler runs; nothing is installed for you.

| Script | Runs | Why |
|--------|------|-----|
| `daily.sh` | `retrieve all`, `normalize all`, `semantic all` (without `graph-light`), each `--since last`; `feed-events`; `check --skip-edges`; `search-stats prune`; `search-candidates`; `sitemaps` and then `prewarm`, under the lock too: a deploy waits for their long reads | what the sources changed; a day without a run is caught up by the next |
| `weekly.sh` | `retrieve tk-dossiers --since 1d --skip-decisions --skip-documents` and `normalize tk-dossiers --since 1d` (the members, factions, seats and vacant seats, which `daily.sh` skips with `--skip-members`), `retrieve eerstekamer-persons --sitting` and `normalize eerstekamer-persons` (the pages of the sitting members of the Eerste Kamer and their periods), `retrieve bwb-history` (the SRU listing of every toestand, which the daily run skips with `--since`), then the steps of `semantic all` in its order (`semantic all --list`, the order of the registry: what a step reads comes before it, the linkers before `graph-light`, `bwb` before `bwb-amendments`) in full, but those it leaves to the daily run, `expand-graph --light` (the steps ran in full just before and the daily run does those without `--since` within a day; a link from an older text to what it fetches, and what that newly names, come the next week), `check`, and last `rechtspraak-series` (about two hours; the daily run groups the days of the new judgments, so it is the one that can wait a week). Step by step, each under the lock on its own (`scripts/step.sh`, which waits up to an hour, `LAWGRAPH_LOCK_WAIT`, for a running poll), so the polls run in between. `rechtspraak`, `bwb-definitions` and `bwb-amounts` go in slices (`RECHTSPRAAK_SLICE`, default 100000 judgments; `DEFINITIONS_SLICE` and `AMOUNTS_SLICE`, default 5000 regulations each); a slice that does not go on (the same key again) or more than `MAX_SLICES` (200) of them stops the step as a failure. `rechtspraak-citations` is left to the daily run: a judgment cited by an ECLI that is not loaded yet is a stub the edge already reaches, and fills when it comes. So are 26 steps with no `--since`, named in the script: the daily run ran them with the same arguments that day and runs them again at 00:00 UTC, which is when what this run changes reaches them. A failing step does not stop the others; the failures are told at the end. From `LAWGRAPH_WEEKLY_UNTIL` (HHMM UTC, default 2330) on the day it began no step starts, so the nightly run of 00:00 gets the lock: what is left waits for next week and is told too | a new seat or vacancy shows within a week; a text loaded long ago can name a law loaded this week; what is named and missing is then fetched |
| `poll.sh CHAIN [WINDOW]` | `poll CHAIN --since WINDOW`, then `feed-events --days 14`, `search-candidates` and `prewarm`; the window by default `4h` (`tk`, `ek`), `6h` (`rechtspraak`), `1d` (`echr`) | between the nightly runs, what one source published, up to the feed; the window reaches back past the poll before it, and the first poll of a day past the nightly run |

One run at a time (a lock directory in `$TMPDIR`; a second run exits 75 and says so, after
waiting `LAWGRAPH_LOCK_WAIT` seconds for the lock when that is set: the nightly run sets it so a
poll that hangs does not cost it the night, a poll does not), a
failing command fails the run and the next command still runs, one log per run in
`~/Library/Logs/lawgraph/` (`LAWGRAPH_LOG_DIR`) and one line per run in `runs.log` there. A command that did
not end well has a line of its own there, with its reason (`LAWGRAPH_OUTCOME_FILE`; `exit code N` when it gave
none): `lawgraph check failed: DatabaseUnavailable: Cannot connect to PostgreSQL …`.
A failed run runs `LAWGRAPH_ALERT_COMMAND` (with `sh -c`, the message in
`LAWGRAPH_ALERT_MESSAGE`) when it is set in the environment of the scheduler, for example
`curl -s -d "$LAWGRAPH_ALERT_MESSAGE" https://ntfy.sh/<topic>`; a failing alert command is
noted in `runs.log` and changes nothing else. A run given up three times in a row (per script, and per
chain for `poll.sh`) runs the alert too, once, and `daily.sh` every time it is given up; the count
(`skipped-<script>[-<chain>]` in the log directory) goes back to nothing when the run starts. A command that exits 3 (a source refused us, the rest went on) does not
fail the run, but is alerted. `weekly.sh` alerts once, at its end: its failed steps, those it skipped because a
poll held the lock past `LAWGRAPH_LOCK_WAIT`, and those left for next week because its time was over.

The alert is one line of fixed form ("Alerts" below). With cron:

```
30 5 * * *        /path/to/lawgraph/scripts/daily.sh
0  7 * * 0        /path/to/lawgraph/scripts/weekly.sh
0,30 8-19 * * 1-5 /path/to/lawgraph/scripts/poll.sh tk
10 15,18 * * 2    /path/to/lawgraph/scripts/poll.sh ek
15 9-18 * * 1-5   /path/to/lawgraph/scripts/poll.sh rechtspraak
20 11 * * 2,4     /path/to/lawgraph/scripts/poll.sh echr
```

These times follow the sources: the votes of a Tuesday in the Tweede Kamer come out on
Wednesday morning in one batch, and papers all working day; the Eerste Kamer votes on Tuesday;
the Hoge Raad and the Raad van State publish on the day of the decision, on working days; the
ECHR gives its judgments on Tuesday and Thursday mornings. A poll that finds another run holding
the lock exits 75 and leaves it to the next, so the polls start at different minutes; a missed
poll is not caught up, the nightly run covers it. Each chain logs to
`poll-<chain>-<date>.log`.

A poll that finds nothing new writes nothing, and the data version stays as it was. One that
writes a row raises it: the API then computes again what reads the tables it wrote (a poll of
judgments leaves the instruments and the papers) and warms up again once the data has stood
still for 90 seconds (`/api/health` says `computing` meanwhile). Its `warm_up` lists per part its last run in the process (when it began, how long it
took, `done`, `failed` or `stopped: its time`); `ops status` shows it. It leaves out each part whose
answers name tables (`cached` or `lasting` with `tables=`) that did not change since it ran;
one that asks an answer naming none (the feed, the counts of the decisions, which read
`lg_decision_coalition`, a table without a counter) runs every time. What is kept for a time
whatever the data does (the facets and totals of a filter, an hour) is computed again from three
quarters of that time on: a visitor gets the kept answer at once while the new one computes, and
a warm-up that runs its part waits for it. So a poll can
come no more often than the warm-up takes on the server, or `LAWGRAPH_WARM_UP_MIN_INTERVAL`
spaces the warm-ups out.

On macOS the scripts run under `caffeinate -i`, which keeps the machine from idle sleep. A
closed lid on battery still sleeps: the run pauses until the next wake and its log shows
gaps of minutes. Keep it on power, or the lid open.

Before the first scheduled run one complete run has to be on record (`bootstrap`, or each
`<phase> all` once with a date), or `--since last` is refused.

**Database size.** `lawgraph check` (daily, in `daily.sh`) logs the size of the database on
disk (`pg_database_size`), the three largest tables (rows, TOAST and indexes together), and
fails from `LAWGRAPH_DB_SIZE_ALERT_GIB` (70 GiB) on. With the alert command set, that failure
reaches you the same morning.

**Backups.** None: what is lost is built again from the sources (`lawgraph bootstrap`), which
takes a day or more.

### Alerts

An alert is one line of fixed form, so it reads the same every time; the command lines, exceptions and log paths stay
in `runs.log` and the log of the run:

```
<run> <step>: <outcome>, <cause> [<follow-up>]

Dag check: mislukt, db-weg [herhaalt]
Dag semantic tk-government: mislukt, onverwacht KeyError 'ministry' [actie]
Poll tk: 3x overgeslagen, lock-bezet [actie]
Dag retrieve tk +2: mislukt, db-weg [herhaalt]; Dag sitemaps: mislukt, exit-1 [actie]
Dag retrieve tk-content: mislukt, download geen-pdf [herhaalt]
```

The step is the address of the pipeline or command without its options (`check`, `semantic tk-government`); of a
parent (`semantic all`, `poll tk`) the step it names as failed. Steps with the same outcome and cause are one item,
the first named and the others counted (`+2`); items are separated by `; `. A run keeps a record, a line per step that
did not end well with its command line and reason (`LAWGRAPH_OUTCOME_FILE`), and `python -m lawgraph.alert <script>
[chain]` (`tell` of `scripts/_alert.sh`) makes the line; when it cannot, the alert is the record as it is. The codes
are those of `lawgraph/alert.py` (`RUNS`, `OUTCOMES`, `CAUSES`, `FOLLOW_UPS`) and of `KNOWN_FAILURES`
(`pipelines/command.py`); a test holds them to these tables.

Runs:

| code | meaning |
|---|---|
| `Dag` | `daily.sh` |
| `Week` | `weekly.sh` (and its steps, `step.sh`) |
| `Poll <bron>` | `poll.sh <chain>`: `Poll tk`, `Poll echr` |
| `Nacht <script>` | a night backfill of `ops/` (`_night.sh`) |
| `Ops <script>` | the steps of an ops script (`_steps.sh`) |
| `Deploy <versie>` | the rollback of a deploy |
| `API health` | the watch of the API (`deploy/server/bin/api-watch.sh`) |

Outcomes:

| code | meaning |
|---|---|
| `mislukt` | the step failed |
| `bron-weg` | a source refused us; the rest went on |
| `overgeslagen` | not run, another run held the lock (`3x`: the run, so often in a row) |
| `vast` | a step in slices went no further |
| `blijft-liggen` | not run, the time of the weekly run was over; next week it runs |
| `herstart` | the API was restarted and answers again |

Causes:

| code | meaning |
|---|---|
| `db-weg` | the database could not be reached (`DatabaseUnavailable`) |
| `db-weigert` | the database did not take a write after the retries (`StoreUnavailable`) |
| `schema` | the tables are not those of this release (`SchemaOutdated`) |
| `collatie` | the database sorts by another collation (`CollationMismatch`) |
| `bron-down` | a source failed too many requests in a row (`SourceDown`) |
| `geen-vorige-run` | `--since last` before a complete run (`NothingOnRecord`) |
| `lock-bezet` | another held a lock: the run's (`overgeslagen`), or a table's past `lock_timeout` (`LockNotGranted`) |
| `http-<N>` | the source answered with this status (401, 403) |
| `challenge` | the source answered with a challenge page |
| `geweigerd` | the source refused us otherwise |
| `geen-voortgang` | a slice named the same key again, or there were too many |
| `te-laat` | past `LAWGRAPH_WEEKLY_UNTIL`, so the nightly run gets the lock |
| `download <oorzaak>` | downloads failed; the cause of the first in fixed words (`download http-500`, `download time-out`, `download geen-pdf`) |
| `exit-<N>` | the command ended with this exit code without saying why |
| `onverwacht <Type> <tekst>` | any other failure: its exception and its first 60 characters |
| `server-ongewijzigd` | the deploy failed before it changed the server |
| `teruggezet` | the deploy failed; the previous version runs again |
| `terugzetten-faalt` | the deploy failed and the previous version does not answer |
| `geen-antwoord` | `/api/health` failed 3 times in a row |

Follow-ups:

| code | meaning |
|---|---|
| `herhaalt` | the next run tries again by itself |
| `actie` | someone has to look |

## Deploy

The version has one place: `__version__` in `src/lawgraph/__init__.py`. The package
(`pyproject.toml`), the API (`/api/health`, the `ETag`s) and a bootstrap's record of its code
read it there. A release:

1. a pull request into develop that changes only that line to `X.Y.Z`;
2. a pull request from develop into `main`;
3. the tag `build-X.Y.Z` on the merge commit on `main`;
4. `release` moved forward to that commit, which starts the deploy:
   `gh api -X PATCH repos/ThijsvanEssen/lawgraph/git/refs/heads/release -f sha=<commit> -F force=false`.

The deploy (`.github/workflows/deploy.yml`) first waits for the run of `tests.yaml` on that
commit to be green (`.github/scripts/green-on.sh`; red, cancelled or no run stops it), then checks out exactly that
commit on the server over SSH, fetching the tags, installs the versions of its `uv.lock` into
its venv (`uv sync --frozen`: without the dev extra, and a package not in the lock is removed),
and restarts the API, which has to answer `/api/health` within 30 seconds. It then waits, up to 20 minutes, until `/api/health` has `"warm": true` (the warm-up of the current data
done; the most cited articles it warms after that are not waited for), or a `warm_version` and
`"computing": false` (under constant writes `warm` itself can stay false while requests are answered from the
last version; `"warm": null` is warm-up off; an older API is followed by its journal line
`Warm-up done`; not warm in time fails nothing, the smoke test decides). Then it runs `scripts/smoke.sh` against the public
address (the variable `PUBLIC_URL`, default `https://concordans.nl`): health, a page of
judgments without facets, a search, the feed and an article (Sr art. 287), each within its time budget (a route that misses it gets one more try 30 s later, as the caches
are cold right after the restart), and
the version that `/api/health` reports, which has to be the `__version__` of the deployed
commit. When the deploy or the smoke test fails, the job puts the
previous commit back (`/srv/lawgraph/deploy/previous` holds it for that run), installs the
`uv.lock` of that commit (a commit without one: `uv pip install -e .`), restarts
and checks `/api/health`, sends an alert through `LAWGRAPH_ALERT_COMMAND` of
`/srv/lawgraph/scheduler.env` (or `/srv/lawgraph/bin/alert.sh`), and stays red.

The deploy takes the lock of the scheduled runs, so it never swaps the code under a running
load; when a run holds it, the deploy waits for it, up to `LAWGRAPH_LOCK_WAIT` seconds (30
minutes, set in the workflow) and says so every minute, and fails before it changes anything
when the lock is still held after that (then it is run again later). The rollback waits for the
lock the same way. Data
migrations that a release needs (a `normalize` or `semantic` step) are not part of it: run them
on the server after the deploy. An index a release adds to a large table (`ensure_schema` creates
what is missing at the first start of a release, in one transaction that blocks the table; the deploy and its rollback
forget the digest of the schema before the restart, so each release applies its own once) is built
beforehand by hand with the same name; the start then finds it. `lawgraph built-beforehand`
prints the SQL of every such index of `schema.py` (`built_beforehand`): its `CREATE INDEX
CONCURRENTLY IF NOT EXISTS`, the query that says whether each is valid, and the `ANALYZE` of
each table with an index on an expression. A CONCURRENTLY that failed leaves an invalid index
of that name, which `IF NOT EXISTS` then skips: drop it with `DROP INDEX CONCURRENTLY` and
build it again. A column a release adds to a table a running database already has (`ALTER TABLE … ADD COLUMN IF NOT EXISTS` in `schema.py`, nullable) the start adds itself, and a nullable column of a later release stops no start: an older release starts on a database the step 0 of the next one prepared, and a rollback starts. What a release stops reading (a column, a function, a table) stays in the database for one release, so that the release before it still starts on a rollback; the next release drops it in its step 0, an ops script under the lock (`DROP … IF EXISTS`, with a `lock_timeout` so the reads of the API do not queue behind the lock of a table), and a rollback after that goes back no further than the release that stopped reading it.

In front of both, Caddy serves a file of the front end's build that exists (`/_app/*`, `/og/*`, `robots.txt`), sends `/api/*` to the API, and rewrites every other path to `/render{uri}` of the API: the HTML of the page, a 301 or a real 404 (`docs/api.md`). When the API does not answer within 2 s or answers 502, 503 or 504, Caddy serves the build's `index.html` itself, so the site stays up without the API. The exception is a page the API answered late (503 with `X-Render-Late: 1` and `Retry-After`, its title as body): Caddy passes that as it is, so a crawler asks again instead of reading an empty 200.

The server it expects:

| Path | What |
|------|------|
| `/srv/lawgraph/app` | a clone of this repository with `.venv` (made with `uv`) and `.env` |
| `/srv/lawgraph/tmp` | `TMPDIR` of the scheduled runs, where their lock lives |
| `/srv/lawgraph/deploy` | `previous`: the commit before the last deploy, for its rollback |
| systemd unit `lawgraph-api` | `.venv/bin/lawgraph-api` in `/srv/lawgraph/app`, on 127.0.0.1:8000 behind a reverse proxy |

The user of `DEPLOY_USER` owns `/srv/lawgraph`, has `uv` in `~/.local/bin`, may read the journal of `lawgraph-api` (group `adm` or
`systemd-journal`) and may run
`sudo -n systemctl restart lawgraph-api`. Secrets of the repository: `DEPLOY_SSH_KEY` (a private
key whose public half is in that user's `~/.ssh/authorized_keys`), `DEPLOY_HOST`,
`DEPLOY_USER` and `DEPLOY_KNOWN_HOSTS`. That last one is the known_hosts line of the server's
host key, taken on the server itself and not over the network:
`echo "<DEPLOY_HOST> $(cut -d' ' -f1,2 /etc/ssh/ssh_host_ed25519_key.pub)"`. The deploy connects
with `StrictHostKeyChecking=yes`, so a host that answers with another key gets no deploy key and
no code.

## Operations without a personal key

`.github/workflows/ops.yml` reaches the server with the deploy key, started by hand: `status` (health, timers, the
last runs, long statements, the memory of the API, disk), `log` (an ops job or `runs.log`), `sql` (a read-only query from `ops/`) and `run`
(a script from `ops/`, in the background). Only files merged under `ops/` can be sent; `ops/README.md` has the
commands and the lock a writing script takes.

The server's own config is kept in `deploy/server/`: the systemd units and timers, the `concordans.nl` block of
Caddy, and `alert.sh`. The ops actions `config-check` (read only: the diff against the live files,
`systemd-analyze verify`, `caddy validate`) and `config-apply` (the same, then only what changed, installed and
reloaded) keep the server and the repo the same; `deploy/server/README.md` has the details.

## Freshness watch

`lawgraph-freshness-watch.timer` (daily 09:30, after the nightly) runs `deploy/server/bin/freshness-watch.sh`: it
reads `/api/stats` (`data_as_of`) and, once the API has warmed up, `/api/stats/coverage`, and
`python -m lawgraph.freshness` compares them with the limits of `deploy/server/freshness.json` (installed as
`/srv/lawgraph/freshness.json` by `config-apply`). Nothing is read from the database or a source, nothing is written
but `tmp/freshness/`. It says how far a source is behind what is expected, not that the source is empty.

A rule is named by its `id`, else its source. A limit is a `warn` and an `alert` in `days`, `workdays` (Monday to Friday only: no lag at a weekend for a source that
publishes on workdays) or `hours`; the lag has to be past it. Past `warn` is `waarschuwing`, past `alert`
`achterstand`:

| subject | measure | unit | warn | alert | why |
|---|---|---|---|---|---|
| `tk` | `newest` | workdays | 4 | 7 | stukken keep coming in recess; the poll runs every half hour |
| `tk toezeggingen` | `commitments_registered` (newest `registered_on`) | workdays | 10 | 25 | commitments are fetched apart from the papers; 2023–2026 the Kamer registered none for at most 9 workdays outside recess, 11–16 in recess, 21 around the elections of 2025 |
| `eerstekamer` | `newest` | days | 10 | 21 | recess; votes on Tuesdays |
| `hoge_raad` | last judgment of the tier | workdays | 4 | 7 | judgments on workdays |
| `raad_van_state`, `college_van_beroep_bedrijfsleven` | last judgment of the tier | workdays | 6 | 10 | a batch once a week (RvS Wednesday, CBb Tuesday), often after the watch of that day |
| `centrale_raad_van_beroep` | last judgment | days | 18 | 30 | published about two weeks after the judgment |
| `parket` | last conclusion | days | 14 | 30 | the source thins out in recess; 43 days (since 15 September 2026) is past that |
| `gerechten` | courts of `gerechtshof`/`rechtbank` with ≥ 1,000 judgments, a last judgment 14–365 days old | count | 1 | 3 | small courts lag; older than a year is a court that ended in 2013 |
| `staatsblad` | `newest` | workdays | 5 | 10 | |
| `staatscourant` | `newest` (its newest ministeriële regeling in `documents`, not a Staatscourant a BWB text names) | workdays | 4 | 10 | published on workdays |
| `bwb` | `retrieved_at` | days | 2 | 4 | `newest` (`valid_from`) is no measure of the fetch |
| `eurlex`, `rijksoverheid`, `tooi`, `verdragenbank`, `kiesraad` | `completeness.as_of` | hours | 36 | 72 | no date of their own: only that the run ended well |
| `<bron> status` | `completeness.state` | | not `done` | not `done` for 48 hours | `echr` may be `paused` (`LAWGRAPH_SOURCES_OFF`) |

A source without a date is an `achterstand`. The Parket and the Staatscourant above would alert the day this was
written. The lines are `Versheid <subject>: <waarschuwing|achterstand>, <lag> > <limit> [actie]` (`Versheid parket:
achterstand, 43 d > 30 d [actie]`) and `Versheid <subject>: hersteld`; a subject says it when it gets worse, again after
24 hours while it stays so, and when it is back (`tmp/freshness/state.json`). A watch that itself fails alerts
`Versheid watch: mislukt, onverwacht [actie]` once per 24 hours. The limits change through a pull request on
`freshness.json`; a new source needs a rule there, and a test holds each rule to its form.

## Uptime

Nothing that keeps the site up needs a Claude session or a personal key:

- `.github/workflows/uptime.yml` checks `/`, `/api/health` and `/sitemap.xml` from outside every 5 minutes. A failed
  run is red (GitHub mails it); with the secret `NTFY_TOPIC` (the topic of `/srv/lawgraph/ntfy-topic`) it also
  pushes once when the site goes down and once when it is back.
- The API watch on the server (`lawgraph-api-watch.timer`, `deploy/server/bin/api-watch.sh`) restarts a hung API
  itself, after keeping the evidence.
- By hand, when both fail: `gh workflow run ops -f action=status`, then
  `gh workflow run ops -f action=run -f name=restart-api`, then `status` again.

## Memory of the API

`lawgraph-api.service` has `MemoryHigh=3G`, `MemoryMax=4G`, `MemorySwapMax=0`, `OOMPolicy=stop` and
`OOMScoreAdjust=300`: past the ceiling the kernel kills the API alone (not the database or the host), systemd
restarts it, and the OOM killer takes the API before PostgreSQL. The values are a proposal: read what a normal day
needs first (`gh workflow run ops -f action=status`, or `systemctl show lawgraph-api -p MemoryCurrent -p MemoryPeak`)
and keep `MemoryHigh` above the peak of the warm-up. After `config-apply` (with Thijs's go), `systemctl show
lawgraph-api -p MemoryMax -p OOMPolicy` shows them. An OOM kill is in `journalctl -u lawgraph-api` as
`result 'oom-kill'`; the cause is a request: find it in the request log by the minute before the kill.

`/api/dossiers/{number}/mutations` is a page of at most `limit` edges (default 1000, at most 2000) with `has_more`
and `next_cursor`; a read that outlasts its request (`LAWGRAPH_API_REQUEST_TIMEOUT_MS`, 30 s) ends between two
batches and the request answers 503 with `Retry-After`. `/changed-articles` holds at most 5000 changes
(`truncated`).

## Whole answers

The API keeps whole answers of `/render` and `/api` (GET and HEAD) as the gzip they leave as,
per path, query (parameters in order of name), API version, shell of the front end and day, for
the data version they were computed for (`api/response_cache.py`, `db/whole_answers.py`):

- the answer of the data version now: given at once, 304 on its `ETag`;
- after a write: the old answer while the new one computes in the background (a request waits
  0.2 s for it), until it is 6 hours old, so never longer than that after the newer version
  came; while the pipelines write nothing is computed;
- equal requests at the same moment: one computation, which goes on when its client leaves;
- an answer that ran past a budget (a page late, 503 `X-Render-Late`, or one without its first
  paint): not kept, but computed again in the background without those budgets, on the
  background connections, two at a time, and kept for the next request;
- never kept: a search (it goes past the cache, so that a search the client leaves stops
  reading), a status other than 200, 301, 404 and 410, `no-store` (a partial answer,
  `/api/health`), a query over 1 KB, a request with `Authorization` or `Range`. No route
  answers per visitor; a client's `Cache-Control` is not followed.

The request log has a line for each: `cache=hit` (kept), `stale` (of the version before),
`shared` (computed for an equal request), `late` (the short answer while the whole one
computes); `Server-Timing` says the same (`cache;desc=hit`). A computation in the background
logs as `[fill:<id>]` and is not counted by `ops/usage-counts.py`.

## Observability

- Logging: `lawgraph.core.logging`; format `time [LEVEL] [step] logger: message`, JSON (with a
  `step` field) with `LAWGRAPH_LOG_FORMAT=json`, level from `LAWGRAPH_LOG_LEVEL`. The step is
  the command a line belongs to (`retrieve staatscourant`, `normalize tk-dossiers`), so lines of
  sources retrieved side by side (`--jobs`) can be told apart; the logger name is shown without
  `lawgraph.`. Lines of the orchestrators carry `retrieve all`, `bootstrap` and so on.
- A step opens with what it does and its options (`starting — Ministerial regulations from the
  Staatscourant. (--mode incremental --since 2024-09-20)`) and closes with how long it took.
  `lawgraph sources` prints what every source and phase does; retrieve commands that are not part
  of `retrieve all` are marked.
- Each pipeline logs `PipelineResult.summary()` (created, updated, skipped, errors) and its
  duration; errors are listed and set exit code 1. An exception that ends a step is logged as
  `Type: message (notes)`; one whose message says what to do (database unreachable, schema
  outdated, a source down: `KNOWN_FAILURES` in `pipelines/command.py`) in that one line, with its
  traceback at `DEBUG`, any other with its traceback. A parent names a failed step with its first
  reason (`retrieve tk failed: SourceDown: …`). An unknown command or pipeline is named above
  the usage, with the nearest one (`unknown command 'retreive'; did you mean 'retrieve'?`, exit 2). A source that refuses us (HTTP 401 or 403, or
  a challenge page) is no error: the step ends `unavailable` with a warning, the steps that read
  what it stores are not run, the others go on, the phase does not move its `--since last` mark,
  and the command exits 3. Orchestrators print a per-step summary table
  at the end, and as each step ends a line under their own label with how far the run is:
  `[retrieve all] 3 of 21 ended: retrieve tk-dossiers ok in 2h 03m, 1,234 created; running:
  retrieve rechtspraak, retrieve bwb.` A node or edge that a run would write as it already is, is not written: it is
  counted as `unchanged`, so `updated` is what really changed.
- Progress (`core/progress.py`, used by every pipeline of every phase; a test enforces it): no
  line per record. In a terminal every running step has one line at the bottom,
  `[retrieve rechtspraak] 12,400 / 34,593 (36%) judgments · 4.9/s · ~1h12m left · 3 skipped ·
  0 errors`, rewritten in place once a second while the other log lines scroll above it. A
  pipe, a file and the JSON mode get that line once a minute instead. The total is there when
  it is cheap to know (an index, a list of ids, the OData `$count`, a count from a database
  index); the speed is that of the last minute, and for records with a text payload also in
  MB/s (`· 4.9/s · 31.2 MB/s ·`), which compares across records of very different sizes. At
  the end of a step one summary gives the duration and the count per outcome and per reason. A reason to skip or fail is logged once,
  with the first record it happened to; a cause of failure is one error of the result
  (`25 x download failed (HTTP 500) (first: ...)`), a reason of a note one note of it (on
  the line of the step in the table of a run; the step stays `ok`).
- A log file next to the live terminal: `LAWGRAPH_LOG_FILE=run.log lawgraph bootstrap`. Piped
  into `tee`, stderr is no terminal and the live block is off.
- `is throttling` warnings come from the request pacer (see Pacing), not from an error.
- API: each request is logged with id, client, method, path, status, size and latency;
  `GET /api/health` checks the database connection, gives the `version` of the API (after a
  deploy it is the version of the tag that was put live) and shows, from memory, the use of both
  connection pools (`pools`) and what the threads shared by every request and those of the
  background (the cache, the warm-up) run now (`busy`);
  `GET /api/stats` gives counts per collection and relation.
- A request whose client goes away (a browser that aborts a search at the next keystroke)
  stops reading: its running reads are cancelled at once and it starts no other; the log
  says `the client went away` (info, not a warning). A computation of the cache it started
  goes on, for the next request, and so does a request whose whole answer is kept (*Whole
  answers*).
- A request that hangs: `systemctl kill -s USR1 lawgraph-api` writes the stack of every
  thread of the API to its stderr, the journal (`journalctl -u lawgraph-api`). Nothing is
  written without the signal.

## Tests and CI

```bash
pytest tests -q                       # several hundred tests, offline, a few seconds
ALLOW_NETWORK_TESTS=1 pytest tests    # also calls the real APIs
ruff check src tests
ruff format --check src tests
mypy                                  # src strict, tests checked too (pyproject.toml)
```

The suite uses real XML fixtures (`tests/fixtures/`) and replaces the database by patching the
functions of `db/queries/` the code calls, answered from one store in memory (`tests/fakes/`,
with the methods and signatures of `GraphStore`: `tests/test_fakes.py`);
no unit test runs or reads a query (`tests/conventions/`), what a query does is tested in
`tests/pg`; `tests/pg/test_sql_validity.py` has a real PostgreSQL plan every static SQL
statement (`ALLOW_DB_TESTS=1`, a scratch database of its own). The route tests (`tests/api`) get
a store that knows no node and stand-ins for every `load_*` a route imports (`tests/api/stubs.py`,
`stub_route` for the queries of one route). A guard on a convention of the whole code base is a
file of its own in `tests/conventions/`, reading the source through `tests/source_scan.py`: a new
guard is a new file. Where the repository, the source and the fixtures are: `tests/paths.py`.

What only a server shows under real load is in `tests/integration` and `tests/pg`: the real code and the real
CLI against a second, deliberately small PostgreSQL (`docker-compose.test.yml`, a compose project of its own:
port 5433, 1 GB of memory, a throw-away volume; never the database of `.env`), next to an
S3 server for the payload store in a bucket (versitygw, port 8531, `LAWGRAPH_TEST_S3_URL`;
those tests run with `ALLOW_S3_TESTS=1`). Each test has a payload directory of its own.

```bash
docker compose -f docker-compose.test.yml up -d
ALLOW_DB_TESTS=1 pytest tests/integration     # serially: CONTRIBUTING, "Checks"
docker compose -f docker-compose.test.yml down
```

It seeds raw records in the shapes of the sources at any scale (`seed.py`) and checks: a
result larger than the server may hold in memory streams; `normalize all` and `semantic all`
produce every part of the model and a second run changes nothing; `lawgraph check` finds a
source that was never normalized and an edge without its node; a database that restarts in
the middle of a run, and a run that is killed, cost a re-run at most; a stub that is loaded
stops being a stub; an incremental run links to what was loaded earlier; an API route answers
correctly and stays inside the server's memory limit against realistically large or
heavily-cited data. A problem found in a real run gets a test here first: small data on a
small server fails the way the corpus does on the real one.

A test module imports no other test module (`tests/conventions/test_test_module_imports.py`):
what tests share is a module of its own. `seed.py` writes raw records as the retrieve
pipelines store them (`write_tk`, `write_judgments`, `write_toestanden`) and builds judgment
XML; `tests/pg/plans.py` records the statements a store runs (`recorded`) and plans them
(`explain`, `plan_nodes`); fakes live in `tests/fakes/`.

Each test creates its own database (`lawgraph_it_<checkout>_<pid>_<n>`: the directory of the
checkout, the process of the run) on the test server and drops it afterwards, so tests stay
independent of each other and runs from several worktrees can share the server; a run starts
by dropping what killed runs of its own checkout left behind (their process is gone). The tests
of a module that only read share one such database, built once (a module-scoped `store` on
`module_store` of `tests/databases.py`; `xdist_group` keeps them on the worker that built it);
a test that writes keeps a database of its own. None of them touches the database of `.env`.
`conftest.py` skips the whole directory when `ALLOW_DB_TESTS` is unset, so `pytest tests` without it stays green; set, a test server that does not answer fails
the run before any test. CI (`.github/workflows/tests.yaml`) runs `tests/pg` and `tests/integration` in a job of
their own (`database`; on every run, as the unit suite: see CONTRIBUTING) against a
`postgres:18` with JIT off, as the test server (pulled from the ECR Public mirror of Docker Hub, `public.ecr.aws/docker/library/postgres:18`, the same image: Docker Hub limits pulls without login); it has
no S3 server, so it sets `ALLOW_S3_TESTS=0` and the tests of the payload store in a bucket are
skipped there.

The database tests run in seven shards of whole files, spread on the seconds per file that CI
measured (`tests/durations.json`, by `tests/shards.py`); a file not measured yet counts as the
median file. Each shard keeps its junit file as the artifact `junit-N`. A file's seconds vary
by some 15% from run to run, so they are the mean over a few runs; to spread them anew:

```sh
for run in RUN_ID ...; do gh run download "$run" -p 'junit-*' -D "junit/$run"; done
python -m tests.shards --record junit/*/*/junit.xml
```

Layout: a test in `tests/integration` runs the CLI or a pipeline; a test in `tests/pg` writes
the graph directly and reads a query or a route, also at a scale that would defeat an unindexed
plan. `test_chain`, `test_incremental`, `test_unchanged`, `test_faults`, `test_stubs`,
`test_large_results` and `test_command_line` exercise the pipeline chain itself and its failure
modes; `test_series_end_to_end` seeds one small, real chain (a law, an amendment, its
memorandum, two judgments) and walks every route it touches, dossier to judgment, once.

The unit suite outside `tests/integration/` is laid out as: `tests/api/` (routes, with the
query functions they call patched), `tests/normalize/` and `tests/semantic/` (one file per source or detector),
`tests/test_*.py` (clients, core helpers, bulk writers, registry, naming, conventions, relation
catalogue, props). CI (`.github/workflows/tests.yaml`) runs the pre-commit hooks, `mypy` and
`pytest` on Python 3.14, and the database shards. The hooks: ruff `--fix`,
ruff format, end-of-file, trailing whitespace, private-key detection, YAML and merge-conflict
checks, and shellcheck (settings in `.shellcheckrc`). `pre-commit install` also runs `mypy`
before a push.
