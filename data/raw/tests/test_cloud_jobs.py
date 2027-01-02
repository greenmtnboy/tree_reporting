"""`data/trilogy.toml`'s job table is the deploy, and nothing else checks it.

Since the per-city split, adding a city means three job entries rather than an
import line in a shared model, and the failure mode of forgetting one is
silence: the city's parquet simply never rebuilds, or its OSM extract never
runs and the staging object it reads goes stale for ever.  There is no error
anywhere, on any tick, because a job that does not exist cannot fail.

The old shape had one guard for this -- a city missing from
`raw/tree_cities.preql` never refreshed -- and it was an import list, so it
only ever caught the trees lane.  These tests are the replacement, and they
check the schedule for the two properties that are load-bearing rather than
cosmetic: that Overpass extract jobs never fire together (two concurrent
requests from one IP fail each other), and that every entrypoint names a file
that exists (a typo is a job that 404s on a provisioned VM twenty minutes into
its first run).
"""

from __future__ import annotations

import re
import sys
import tomllib
from collections import defaultdict
from functools import cache
from pathlib import Path

import pytest

RAW_DIR = Path(__file__).resolve().parents[1]
DATA_DIR = RAW_DIR.parent
CONFIG = DATA_DIR / "trilogy.toml"

sys.path.insert(0, str(RAW_DIR))

from shared.ingest import MUNICIPAL_DATA_SOURCES, OSM_DATA_SOURCES  # noqa: E402
from shared.osm import OSM_COUNTRY_EXTRACTS, osm_country  # noqa: E402


@cache
def jobs() -> list[dict]:
    parsed = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    return parsed["cloud"]["job"]


def statements(path: Path) -> str:
    """A preql file with its comments stripped.

    These models carry more prose than preql -- the reason a merge or an import
    is absent is often a paragraph explaining what went wrong when it was
    present -- so a bare substring search over the raw text finds the warning
    rather than the code.
    """
    return "\n".join(
        line.split("#", 1)[0]
        for line in path.read_text(encoding="utf-8").splitlines()
    )


@cache
def jobs_by_key() -> dict[str, dict]:
    return {job["key"]: job for job in jobs()}


CITY_CODES = sorted(MUNICIPAL_DATA_SOURCES)
# The cities with an OSM extract of their own, and who stages each city's trees.
OWN_OSM_EXTRACT = sorted(code for code in OSM_DATA_SOURCES if not osm_country(code))


def test_job_keys_are_unique():
    """Identity is `path::key`, so a duplicate silently deploys one job."""
    keys = [job["key"] for job in jobs()]
    assert len(keys) == len(set(keys)), "duplicate [[cloud.job]] key"


@pytest.mark.parametrize("code", CITY_CODES)
def test_every_city_has_a_refresh_job(code: str):
    job = jobs_by_key().get(f"city-{code.lower()}")
    assert job is not None, (
        f"{code} has no `city-{code.lower()}` [[cloud.job]]; its parquet would "
        "never rebuild on any schedule, with no error anywhere"
    )
    assert job["operation"] == "refresh"
    assert job.get("schedule"), f"{code}'s refresh job has no cron"


@pytest.mark.parametrize("code", sorted(OSM_DATA_SOURCES))
def test_every_osm_city_has_an_extract_job(code: str):
    """A staged OSM source with no extract job is a permanently stale partition.

    The staging parquet is the only thing the city model reads; nothing else
    writes it now that extraction is scheduled rather than hand-run.
    """
    extract = (osm_country(code) or code).lower()
    job = jobs_by_key().get(f"osm-{extract}")
    assert job is not None, (
        f"{code} is in OSM_DATA_SOURCES but has no `osm-{extract}` "
        "[[cloud.job]]; nothing would ever publish its staging parquet"
    )
    assert job["operation"] == "refresh"
    assert job.get("schedule"), f"{code}'s OSM extract job has no cron"


@pytest.mark.parametrize("job", jobs(), ids=lambda job: job["key"])
def test_entrypoint_exists(job: dict):
    """A typo here fails on a provisioned VM, minutes into the job's first run."""
    entrypoint = DATA_DIR / job["entrypoint"]
    assert entrypoint.is_file(), f"{job['key']} names a missing entrypoint"


@pytest.mark.parametrize("job", jobs(), ids=lambda job: job["key"])
def test_schedules_are_six_field(job: dict):
    """The platform's cron parser is seconds-first.

    A five-field expression is not rejected -- it is misread, fires once and
    then sticks with "Failed to advance", so the job stops silently after one
    tick.
    """
    cron = job.get("schedule")
    if cron is None:
        return  # ad-hoc job, fired by hand
    assert len(cron.split()) == 6, (
        f"{job['key']}'s cron {cron!r} has {len(cron.split())} fields; the "
        "platform wants six (seconds first)"
    )


DAY_NAMES = ("SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT")


@pytest.mark.parametrize("job", jobs(), ids=lambda job: job["key"])
def test_day_of_week_is_written_as_a_name(job: dict):
    """The platform's cron dialect is Quartz's, not crontab's.

    It parses with the Rust `cron` crate, where day-of-week is 1-7 with
    **1 = Sunday** -- so a numeric day means one day earlier than a reader
    coming from a unix crontab assumes.  Only `0` is caught by the platform,
    and it is caught late: the sync rejects the whole POST with `Days of Week
    must be greater than or equal to 1`, after it has already created the
    jobs.  `1` through `6` are accepted and quietly fire a day early -- an
    `osm-grmlo` commented "Mondays" as `* * 1` reported a Sunday next-run.

    Names mean the same thing in both dialects, so requiring them removes the
    ambiguity rather than encoding the off-by-one somewhere a reader has to
    remember it.
    """
    cron = job.get("schedule")
    if cron is None:
        return  # ad-hoc job, fired by hand
    dow = cron.split()[5]
    if dow == "*":
        return
    bad = [part for part in dow.split(",") if part not in DAY_NAMES]
    assert not bad, (
        f"{job['key']}'s cron {cron!r} uses {bad} for the day of week; write "
        f"names ({'/'.join(DAY_NAMES)}) -- the platform numbers days 1-7 from "
        "Sunday, so a numeric day fires one day off"
    )


def test_osm_extract_jobs_never_fire_together():
    """Overpass allows two concurrent slots per client IP.

    Worse, it answers an over-budget request with HTTP 200 carrying an error
    remark rather than a 4xx, so a collision does not look like a failure --
    it looks like a city with no trees in OSM.  Distinct (weekday, hour,
    minute) is the cheap way to guarantee it, and it is checked rather than
    left to the reviewer because these entries are copy-pasted by definition.
    """
    slots: dict[tuple[str, ...], list[str]] = defaultdict(list)
    for job in jobs():
        if not job["key"].startswith("osm-") or not job.get("schedule"):
            continue
        if job["key"].removeprefix("osm-").upper() in OSM_COUNTRY_EXTRACTS:
            continue  # Geofabrik's file, not Overpass
        _sec, minute, hour, _dom, _month, dow = job["schedule"].split()
        slots[(dow, hour, minute)].append(job["key"])
    clashes = {slot: keys for slot, keys in slots.items() if len(keys) > 1}
    assert not clashes, f"OSM extract jobs share a firing slot: {clashes}"


def test_landmark_staging_jobs_have_no_cron():
    """These republish unconditionally; a cron would rebuild for nothing.

    `copy into` under `run` copies on every execution, and the copy moves the
    staging object's Last-Modified, which is exactly the watermark the city's
    landmark probe reads.  On a cron the city's landmark parquet would rebuild
    every firing whether or not the CSV changed.
    """
    scheduled = [
        job["key"]
        for job in jobs()
        if job["key"].startswith("landmarks-") and job.get("schedule")
    ]
    assert not scheduled, (
        f"{scheduled} have a cron; a landmark staging publish is unconditional "
        "and belongs on manual firing only"
    )


def test_city_refresh_entrypoints_are_the_city_models():
    """One city per job, and never an umbrella.

    A city model imports `tree_common` and `community_tree_info` and nothing
    else, so its bundle is exactly one city.  Pointing a refresh at a file that
    also brings the cross-city `data_source` merge into scope makes pytrilogy
    plan the city's parquet from sources other than its own partition union and
    publish it incomplete, silently -- Athens shipped OSM-only that way.

    Only *that* merge is forbidden.  A city is free to merge its own concepts
    (Berlin merges a derived `processed_dbh` into the canonical diameter); what
    must not happen is the seventeen per-city `{code}_source` enums collapsing
    into one key, which is what destroys the partition-completeness proof.
    """
    for code in CITY_CODES:
        # The city's own sources; its city- job reads the world tiles back
        # (test_world_tiles.py).
        entrypoint = jobs_by_key()[f"source-{code.lower()}"]["entrypoint"]
        assert entrypoint.startswith(f"raw/{code.lower()}/"), (
            f"source-{code.lower()} does not point at {code}'s own directory"
        )
        assert entrypoint.endswith("_tree_info.preql")
        text = statements(DATA_DIR / entrypoint)
        assert "into data_source" not in text, (
            f"{entrypoint} merges a source enum into data_source; the city's "
            "parquet stores its source enum *as* data_source, so no model needs "
            "the merge, and in a city model it makes the city's parquet plan "
            "from the wrong sources"
        )
        for other in CITY_CODES:
            if other == code:
                continue
            assert f"import ..{other.lower()}." not in text, (
                f"{entrypoint} imports {other}'s model; a city refresh job "
                "would then adopt another city's parquet"
            )


STAGING_DIR = DATA_DIR / "osm_staging"


def staging_model(code: str) -> Path:
    """The staging model for a city, from the upper-case code the tests use.

    Lower-casing here rather than at each call site is not tidiness: the codes
    in `OSM_DATA_SOURCES` are upper-case and the filenames are lower-case, so
    an f-string built straight from the code resolves on a case-insensitive
    filesystem (Windows, macOS) and raises `FileNotFoundError` on Linux CI.
    That is exactly how this shipped the first time.
    """
    return STAGING_DIR / f"{code.lower()}_osm_staging.preql"


@pytest.mark.parametrize("country", sorted(OSM_COUNTRY_EXTRACTS))
def test_a_country_staged_whole_has_no_city_extracts(country: str):
    """One job and one object for all of it: a city model left beside them
    would go on asking Overpass for trees nothing reads."""
    lc = country.lower()
    assert sorted(p.name for p in STAGING_DIR.glob(f"{lc}*_osm_staging.preql")) == [f"{lc}_osm_staging.preql"]
    assert [key for key in jobs_by_key() if key.startswith(f"osm-{lc}")] == [f"osm-{lc}"]
    assert jobs_by_key()[f"osm-{lc}"]["entrypoint"] == f"osm_staging/{lc}_osm_staging.preql"
    # Not `statements`: it would cut `#rows` off as a comment.
    text = (STAGING_DIR / f"{lc}_osm_staging.preql").read_text(encoding="utf-8")
    assert f"file `./osm_country_rows.py#rows`('{country}')" in text
    assert f"file `./osm_country_rows.py#updated`('{country}')" in text
    # staging_common brings Overpass's clock, which would keep it stale.
    assert "import staging_common;" not in text


@pytest.mark.parametrize("code", OWN_OSM_EXTRACT)
def test_every_staging_model_pushes_down_its_city(code: str):
    """The `where` is what tells the shared extract script which city to fetch.

    One `osm_staging/osm_rows.py` serves all seventeen, and it learns the city
    from the `--filter 'city=<CODE>'` Trilogy compiles out of the datasource's
    `where` clause.  Elsewhere a pushdown filter is an optimisation -- the SQL
    predicate applies the same restriction if the argument never arrives -- but
    here it decides what leaves the network, so a model without one would ask
    Overpass for every city's bounding box on every firing.

    The script refuses to run without a filter rather than defaulting to all
    cities, so the real failure is loud; this keeps it from happening at all.
    """
    model = staging_model(code)
    text = statements(model)
    assert "file `./osm_rows.py`" in text, (
        f"{model.name} should read the shared extract script, not a per-city shim"
    )
    assert f"where city = '{code}';" in text, (
        f"{model.name} does not push its city down; the shared extract script "
        "has no way to know which city it is fetching"
    )


def test_a_country_staged_whole_has_no_extra_columns():
    """Its one object has one set of columns."""
    from shared.osm import OSM_EXTRA_NULL_COLUMNS

    assert not [code for code in OSM_EXTRA_NULL_COLUMNS if osm_country(code)]


@pytest.mark.parametrize("code", OWN_OSM_EXTRACT)
def test_extra_osm_columns_are_declared_in_the_model(code: str):
    """A column added to the OSM rows must also be declared on the partition.

    `OSM_EXTRA_NULL_COLUMNS` makes the *script* emit the column; the model has
    to declare it too, or the source cannot supply what the datasource asks for,
    drops out of the union, and the remaining partitions stop covering the
    source enum.  Trilogy reports that as `complete where` clauses "not provably
    exhaustive over that type", which is a long way from "you forgot a column".
    """
    sys.path.insert(0, str(RAW_DIR))
    from shared.osm import OSM_CITY_NAMES, OSM_EXTRA_NULL_COLUMNS

    assert code in OSM_CITY_NAMES, (
        f"{code} has no OSM_CITY_NAMES entry, so the shared extract script "
        "would refuse to fetch it"
    )
    text = statements(staging_model(code))
    for column in OSM_EXTRA_NULL_COLUMNS.get(code, {}):
        assert f"property tree_id.{column} " in text, (
            f"{code} emits {column} but its staging model does not declare it"
        )
        assert f"{column}: ?{column}," in text
        assert f"?{column}," in text


def test_rollup_reads_every_city():
    """A city missing from the publisher never appears on the cross-city map.

    Its own pipeline can be perfectly healthy -- portal probed, parquet built,
    job green -- and it is simply absent from `full_tree_info`, with nothing
    anywhere reporting it.  That was true when the publisher held seventeen stub
    datasources and it is still true now that it holds one list; the list is
    just a great deal easier to leave a city out of.
    """
    text = statements(DATA_DIR / "raw/full_tree_publish.preql")
    listed = set(re.findall(r"trees/([a-z]{5})_tree_info_v", text))
    expected = {code.lower() for code in MUNICIPAL_DATA_SOURCES}
    assert listed == expected, (
        f"the publisher reads {sorted(listed)} but the cities are "
        f"{sorted(expected)}; missing: {sorted(expected - listed)}"
    )
    assert "{data_version}" in text, (
        "the publisher's paths must interpolate data_version, not hardcode a "
        "version; the list form takes f-strings"
    )


def test_the_rollup_producer_and_consumer_share_a_datasource_name():
    """The core's ordering is a derived edge, and a rename would delete it.

    trilogy-cloud reads a job's outputs from its managed datasources and its
    inputs from its root ones, keyed by physical address -- except that an
    address built from an f-string is not a join key, so a templated address
    keys on the datasource's *name*.  Both of ours are templated (the parquet
    carries `_v{data_version}`), so the edge exists purely because
    `full_tree_publish.preql` and `full_tree_info_source.preql` happen to call
    the rollup the same thing.

    Rename either and nothing errors: the jobs simply stop being ordered,
    land in the same tick unordered, and predictions and validation read the
    rollup while it is being rewritten.  That is the failure this asserts
    against.
    """
    producer = statements(DATA_DIR / "raw/full_tree_publish.preql")
    consumer = statements(DATA_DIR / "raw/full_tree_info_source.preql")

    # Managed (no `root`) in the producer, root in the consumer.
    assert re.search(r"^datasource full_tree_info \(", producer, re.M), (
        "full_tree_publish.preql must declare `full_tree_info` as a managed "
        "datasource; a `copy into` or a renamed target is not a derivable "
        "output and the core loses its ordering"
    )
    assert re.search(r"^root datasource full_tree_info \(", consumer, re.M), (
        "full_tree_info_source.preql must declare `full_tree_info` as a *root* "
        "datasource; managed would make every consumer try to rebuild it"
    )
    # It must stay OUT of the model the app resolves against: a second tree
    # source in the planner's scope changed a chart's answer (2 where the
    # fixtures say 3), which `pnpm test:queries` caught and the smoke tests did
    # not.
    assert "import full_tree_info_source;" not in statements(
        DATA_DIR / "raw/tree_enrichment.preql"
    ), (
        "tree_enrichment.preql must not import the rollup source; it is in the "
        "frontend's model bundle, and a second way to answer a tree question "
        "changes what the dashboard charts return"
    )


def test_enrichment_is_declared_after_the_rollup():
    """Enrichment reads the rollup by URL, so no derived edge orders it.

    The job refreshes `raw/tree_enrichment.preql`, the file that declares the
    enrichment parquet, and that model must not import the rollup (above), so
    the platform sees no input to order on.  The `[dependencies]` entry is the
    edge; without it enrichment would run beside `publish-full` in the same
    tick and read the rollup mid-rewrite.
    """
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    enrichment = jobs_by_key()["refresh-enrichment"]["entrypoint"]
    rollup = jobs_by_key()["publish-full"]["entrypoint"]
    after = config.get("dependencies", {}).get(enrichment, {}).get("after", [])
    assert rollup in after, (
        f"[dependencies] must declare {enrichment!r} after {rollup!r}; it is "
        "the only thing ordering enrichment after the rollup it reads"
    )


@pytest.mark.parametrize('key', ['publish-website', 'publish-website-species'])
def test_the_homepage_feed_waits_for_its_inputs_on_always_edges(key):
    """The feed reads the enrichment table and the ecoregions, so it is ordered
    after their producers in the core's tick -- on `always`. A default edge
    skips the feed whenever the rollup was up to date and enrichment skipped
    behind it, and a city that republished since yesterday would then never
    reach the homepage."""
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    feed = jobs_by_key()[key]["entrypoint"]
    edge = config.get("dependencies", {}).get(feed, {})
    producers = {jobs_by_key()[k]["entrypoint"] for k in ("publish-full", "refresh-enrichment", "refresh-ecoregions")}
    assert producers <= set(edge.get("after", [])), f"[dependencies] must order {feed!r} after {sorted(producers)}"
    assert edge.get("when") == "always", f"{feed!r}'s edge must be `when = \"always\"`"


def test_the_atlas_follows_the_feeds_it_takes_its_cities_and_species_from():
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    edge = config["dependencies"][jobs_by_key()["publish-website-atlas"]["entrypoint"]]
    assert set(edge["after"]) == {
        jobs_by_key()[key]["entrypoint"] for key in ("publish-website", "publish-website-species")}
    assert edge["when"] == "always"


def test_call_entrypoints_sit_at_the_data_root():
    """pytrilogy resolves a `call` target against the entry file's directory
    and then also runs it from that directory, so with the relative entrypoint
    trilogy-cloud passes, a call from raw/ looks for raw/raw/... and the job
    fails on its first tick. From the root the two agree."""
    misplaced = [
        job["entrypoint"]
        for job in jobs()
        if job["entrypoint"].endswith(".preql")
        and re.search(r"^\s*call\b", statements(DATA_DIR / job["entrypoint"]), re.M | re.I)
        and "/" in job["entrypoint"]
    ]
    assert not misplaced, f"these entrypoints `call` a script from a subdirectory: {misplaced}"


def test_every_refresh_entrypoint_declares_what_it_builds():
    """A file refresh builds only the datasources that file declares.

    pytrilogy >= 0.3.368 probes what a file imports and builds none of it, so a
    refresh job pointed at an umbrella that only imports -- the old
    `landmark_info.preql` and `enrichment_refresh.preql` -- builds nothing,
    exits 2, and the platform records "up to date" and skips everything
    downstream.  Nothing fails; the data just stops moving.
    """
    managed = re.compile(r"^\s*(?:partial\s+)?datasource\s+\w+", re.M)
    hubs = [
        f"{job['key']} -> {job['entrypoint']}"
        for job in jobs()
        if job["operation"] == "refresh"
        and job["entrypoint"].endswith(".preql")
        and not managed.search(statements(DATA_DIR / job["entrypoint"]))
    ]
    assert not hubs, (
        f"these refresh jobs point at a file that declares no managed "
        f"datasource, so they would build nothing: {hubs}"
    )


def test_every_landmark_model_has_its_own_refresh_job():
    """One job per city's landmark parquet, all landing before the union.

    Each `raw/{code}/{slug}_landmarks.preql` declares its city's published
    parquet, so it is the refresh entrypoint for that city; a model with no job
    never republishes.  The jobs that read a live portal are staggered, so no
    two share a schedule row; a city that reads only a staged register asks no
    server anything, and those of a country share one tick.
    """
    models = {
        path.relative_to(DATA_DIR).as_posix()
        for path in (DATA_DIR / "raw").glob("*/*_landmarks.preql")
    }
    landmark_jobs = [
        job for job in jobs() if job["key"].startswith("refresh-landmarks-")
    ]
    refreshed = {job["entrypoint"] for job in landmark_jobs}
    assert refreshed == models, (
        f"landmark models with no refresh job: {sorted(models - refreshed)}; "
        f"jobs with no model: {sorted(refreshed - models)}"
    )
    staged = re.compile(r"landmarks_probe\.py#(rce|inpa)`")
    slots = [
        job["schedule"] for job in landmark_jobs
        if not staged.search((DATA_DIR / job["entrypoint"]).read_text(encoding="utf-8"))
    ]
    assert len(set(slots)) == len(slots), "two landmark jobs that read a portal share a slot"


@pytest.mark.parametrize("country", sorted(OSM_COUNTRY_EXTRACTS))
def test_the_cities_with_no_portal_share_a_tick_after_their_osm_extract(country: str):
    """Nothing they read has a slot to keep, so they are one schedule row, on
    the day their country's extract publishes and after it."""
    lone = re.compile(r"file `\./")
    crons = {
        job["schedule"] for key, job in jobs_by_key().items()
        if key.startswith(f"source-{country.lower()}")
        and not lone.search((DATA_DIR / job["entrypoint"]).read_text(encoding="utf-8"))
    }
    assert len(crons) == 1, crons
    _, minute, hour, _, _, days = crons.pop().split()
    extract = jobs_by_key()[f"osm-{country.lower()}"]["schedule"].split()
    assert extract[5] in days.split(",")
    assert (int(hour), int(minute)) > (int(extract[2]), int(extract[1]))


def test_the_core_shares_one_cron():
    """One cron per toml is one schedule row, and a schedule row is one tick.

    `trilogy cloud sync` groups the jobs a toml declares on one cron into a
    single schedule, and the platform orders a tick's jobs by dependency.  Split
    the core across two crons and the derived edge above has nothing to act on:
    the two jobs are in different firings with nothing between them but wall
    clock, which is the arrangement this replaced.
    """
    crons = {
        key: jobs_by_key()[key]["schedule"]
        for key in (
            "publish-full", "refresh-enrichment", "refresh-ecoregions", "refresh-allometry-fits",
            "refresh-height-fits", "refresh-foliage-defaults", "validate-core",
            "publish-website", "publish-website-species", "publish-website-atlas", "refresh-rollups",
            "refresh-ranking-lookups", "refresh-rankings",
        )
    }
    assert len(set(crons.values())) == 1, (
        f"the core jobs are on different crons ({crons}); they must share one "
        "so the platform can order them as a single tick"
    )


def test_the_core_reads_only_published_parquets():
    """The core's whole reason for a single cadence.

    `publish-full`, `refresh-enrichment` and `refresh-ecoregions` run daily
    regardless of what any city is doing, which is only safe while none of
    them can reach a municipal portal, Overpass, or a staging object.  The
    rollup and enrichment both do it by declaring the published parquets as
    root datasources instead of importing the city models; this asserts they
    have not quietly re-acquired the import.
    """
    for key in ("publish-full", "refresh-enrichment", "refresh-allometry-fits", "refresh-height-fits",
                "refresh-foliage-defaults", "validate-core", "refresh-rollups",
                "refresh-ranking-lookups", "refresh-rankings"):
        entrypoint = jobs_by_key()[key]["entrypoint"]
        text = statements(DATA_DIR / entrypoint)
        for code in CITY_CODES:
            assert f"import {code.lower()}." not in text, (
                f"{entrypoint} imports {code}'s model; the core would then "
                "probe that city's portal daily and could rebuild its parquet "
                "in the core's container rather than the city's"
            )
        assert "import tree_info" not in text, (
            f"{entrypoint} imports tree_info, which imports every city model"
        )
        assert "import tree_enrichment;" not in text or key == "refresh-enrichment", (
            f"{entrypoint} imports the enrichment *model*, so it would adopt "
            "the enrichment parquet and run the LLM in its own container; a "
            "consumer reads it through tree_enrichment_source"
        )


def test_landmark_union_reads_every_city():
    """A city missing from the landmark publisher never reaches the map's
    cross-city landmark layer, with nothing anywhere reporting it.

    The tree rollup's twin, `test_rollup_reads_every_city`, and for the same
    reason: the list form is easy to leave a city out of.  Keyed on the set of
    city landmark models rather than on `MUNICIPAL_DATA_SOURCES`, because every
    city has landmarks including the community-only ones whose municipal tuple
    is empty.
    """
    text = statements(DATA_DIR / "raw/full_landmark_publish.preql")
    listed = set(re.findall(r"landmarks/([a-z]{5})_landmark_info_v", text))
    expected = {
        path.parent.name for path in (DATA_DIR / "raw").glob("*/*_landmarks.preql")
    }
    assert listed == expected, (
        f"the landmark publisher reads {sorted(listed)} but the cities with a "
        f"landmark model are {sorted(expected)}; missing: {sorted(expected - listed)}"
    )
    assert "{data_version}" in text, (
        "the publisher's paths must interpolate data_version, not hardcode a version"
    )


def test_the_landmark_union_reaches_no_portal():
    """The union must not import a city model, which is what broke it.

    While `landmark_info.preql` declared the union *and* imported all forty-one
    cities, building it executed ~15 landmark scripts against live portals in one
    query, and any one raising aborted it -- Paris's portal closing its API took
    the whole lane down on 2026-09-12.  The publisher now reads the published
    parquets, and this asserts it has not re-acquired an import.
    """
    text = statements(DATA_DIR / "raw/full_landmark_publish.preql")
    for code in {path.parent.name for path in (DATA_DIR / "raw").glob("*/*_landmarks.preql")}:
        assert f"import {code}." not in text, (
            f"full_landmark_publish.preql imports {code}'s model, so one city's "
            "portal outage can abort the whole union again"
        )
    assert "import landmark_common" not in text, (
        "importing landmark_common makes latitude/longitude `auto`s over "
        "geometry_raw, a column the published parquets do not carry -- the "
        "planner would have to read the city scripts to satisfy them"
    )
    assert "import landmark_info" not in text, (
        "landmark_info.preql imports every city model"
    )


def test_the_landmark_union_is_published_after_its_inputs():
    """The union must not run before any city's landmark refresh.

    There is no derived edge to rely on (forty-one parquet addresses in, forty-one
    differently-named producers), so the ordering is wall clock and this is what
    keeps it.  A union that ran before a city's refresh would publish that
    city's last-week rows every week.
    """
    by_key = jobs_by_key()
    union = by_key["publish-landmarks"]["schedule"].split()
    for key, job in by_key.items():
        if not key.startswith("refresh-landmarks-"):
            continue
        per_city = job["schedule"].split()
        assert per_city[5] == union[5], (
            f"{key} fires on {per_city[5]} and the union on {union[5]}; "
            "they must fire on the same day"
        )
        assert (int(union[2]), int(union[1])) > (int(per_city[2]), int(per_city[1])), (
            f"publish-landmarks fires at {union[2]}:{union[1]} and {key} at "
            f"{per_city[2]}:{per_city[1]}; the union must come after every city"
        )


# ---------------------------------------------------------------------------
# The workspace bundle
# ---------------------------------------------------------------------------
#
# `trilogy cloud sync` ships every *.py/*.preql/*.csv/*.json/*.toml under
# data/ (minus tests) in one request the CLI refuses past its own budget.  At
# 41 cities plus the Overture lookup the bundle is ~1.9 MB against that 8 MiB,
# so the cap is no longer the near thing it was when it was 2 MiB.  The [cloud]
# exclude list takes the workstation-only scripts out; these tests keep the list
# honest in both directions -- nothing excluded is reachable by a job, and
# nothing in the list is dead -- and fail before a city takes the sync over.
#
# raw/crown_width_coefficients.csv, 178 KB, was the largest data file in the
# bundle; it is now a build file (excluded), and allometry_model.preql reads
# its content-addressed parquet from GCS.

BUNDLE_INCLUDE = ("*.preql", "*.py", "*.sql", "*.toml", "*.json", "*.csv")
BUNDLE_DEFAULT_EXCLUDE = ("*/__pycache__/*", "*/.venv/*", "*/tests/*")
# Mirrors the CLI's own refusal in trilogy/scripts/cloud.py::check_bundle_size
# (pytrilogy 0.3.541+; .github/workflows/cloud-sync.yml installs 0.3.554+):
# the bundle is sent as JSON when that fits `PUBSUB_MAX_BYTES * SAFETY_MARGIN`
# = 10 MiB * 0.80, and otherwise gzipped, when the *compressed* bytes must fit
# that same budget and the JSON must stay under the platform's 24 MiB
# decompressed ceiling.  The bundle compresses about 4.4x (2026-11-25: 7.97 MB
# of JSON, 1.81 MB sent), so the decompressed ceiling is the one a growing
# bundle meets first.  The JSON already exceeds the uncompressed budget, so
# this needs the gzip-capable CLI.
# `bundle_payload` builds the JSON the way the CLI does (one {name, content}
# per file) but not the few hundred bytes of sync metadata around it; the 7%
# below absorbs those and leaves warning before main's sync is refused.
BUNDLE_LIMIT_BYTES = int(10 * 1024 * 1024 * 0.80)
BUNDLE_DECOMPRESSED_LIMIT_BYTES = 24 * 1024 * 1024
HEADROOM = 0.93
BUNDLE_BUDGET_BYTES = int(BUNDLE_LIMIT_BYTES * HEADROOM)
BUNDLE_DECOMPRESSED_BUDGET_BYTES = int(BUNDLE_DECOMPRESSED_LIMIT_BYTES * HEADROOM)


@cache
def cloud_exclude() -> tuple[str, ...]:
    parsed = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    return tuple(parsed["cloud"].get("exclude", ()))


def bundle_files() -> list[tuple[str, int]]:
    """(relative path, size) for every file the sync would ship, matched the
    way the CLI matches: fnmatch over the path relative to data/."""
    import fnmatch

    exclude = BUNDLE_DEFAULT_EXCLUDE + cloud_exclude()
    out = []
    for path in DATA_DIR.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(DATA_DIR).as_posix()
        if not any(fnmatch.fnmatch(rel, p) for p in BUNDLE_INCLUDE):
            continue
        if any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch("/" + rel, p) for p in exclude):
            continue
        out.append((rel, path.stat().st_size))
    return out


def test_every_exclude_pattern_matches_a_file():
    """A pattern that matches nothing is a renamed or deleted file, except for
    the gitignored working files: a clean clone (CI) never has those, so a
    literal pattern whose path is a .gitignore entry is live by definition."""
    import fnmatch

    files = [p.relative_to(DATA_DIR).as_posix() for p in DATA_DIR.rglob("*") if p.is_file()]
    ignored = {
        line.strip().removeprefix("data/")
        for line in (DATA_DIR.parent / ".gitignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    }
    dead = [
        pat for pat in cloud_exclude()
        if not any(fnmatch.fnmatch(f, pat) for f in files) and pat not in ignored
    ]
    assert not dead, f"[cloud] exclude patterns that match nothing (renamed or deleted?): {dead}"


def test_excluded_files_are_not_reachable():
    """No excluded file is named by a model's file clause or imported by a
    script a model runs.  A reference in a comment does not count, which is
    why preql is read through statements() and Python through its import
    lines rather than a substring search."""
    import fnmatch

    patterns = cloud_exclude()
    excluded = {
        p for p in DATA_DIR.rglob("*")
        if p.is_file() and any(
            fnmatch.fnmatch(p.relative_to(DATA_DIR).as_posix(), pat) for pat in patterns
        )
    }
    assert excluded, "the exclude list matched no files at all"
    stems = {p.stem for p in excluded}
    names = {p.name for p in excluded}

    offenders = []
    for preql in DATA_DIR.rglob("*.preql"):
        if preql in excluded:
            continue
        text = statements(preql)
        for name in names:
            if name in text:
                offenders.append(f"{preql.relative_to(DATA_DIR)} names {name}")
    for script in DATA_DIR.rglob("*.py"):
        if script in excluded or "tests" in script.parts:
            continue
        for line in script.read_text(encoding="utf-8").splitlines():
            m = re.match(r"\s*(?:from|import)\s+([\w.]+)", line)
            if m and m.group(1).split(".")[-1] in stems:
                offenders.append(f"{script.relative_to(DATA_DIR)} imports {m.group(1)}")
    assert not offenders, "excluded from the workspace bundle but still reachable:\n  " + "\n  ".join(offenders)


def bundle_payload() -> bytes:
    """The sync body's JSON, as the CLI encodes it: one {name, content} per file."""
    import json

    files = [
        {"name": rel, "content": (DATA_DIR / rel).read_text(encoding="utf-8")}
        for rel, _ in sorted(bundle_files())
    ]
    return json.dumps({"files": files}).encode("utf-8")


def test_workspace_bundle_fits_the_api_with_headroom():
    import gzip

    files = bundle_files()
    biggest = sorted(files, key=lambda f: -f[1])[:5]
    encoded = bundle_payload()
    sent = encoded
    if len(encoded) > BUNDLE_BUDGET_BYTES:
        sent = gzip.compress(encoded, compresslevel=6, mtime=0)
    advice = (
        "so the failure lands here and not on main's sync. Add workstation-only "
        f"files to [cloud] exclude, or raise the platform's limit. Largest: {biggest}"
    )
    assert len(encoded) <= BUNDLE_DECOMPRESSED_BUDGET_BYTES, (
        f"the workspace bundle is {len(encoded):,} bytes of JSON over {len(files)} files; "
        f"the platform refuses a body over {BUNDLE_DECOMPRESSED_LIMIT_BYTES:,} decompressed "
        f"and this budget stops at {BUNDLE_DECOMPRESSED_BUDGET_BYTES:,} " + advice
    )
    assert len(sent) <= BUNDLE_BUDGET_BYTES, (
        f"the workspace bundle sends {len(sent):,} bytes ({len(encoded):,} as JSON) over "
        f"{len(files)} files; the API caps a sync body at {BUNDLE_LIMIT_BYTES:,} as sent "
        f"and this budget stops at {BUNDLE_BUDGET_BYTES:,} " + advice
    )


def test_no_boundary_file_ships_in_the_bundle():
    """Every town's polygon is tens of kilobytes and the sync caps its body,
    so a worker reads the published parquets instead (shared/boundary.py,
    `test_the_published_boundaries_are_the_files`).  A file that shipped would
    also be read in place of the parquets: a worker with some files and not
    others would see only those towns."""
    from shared.boundary import boundary_files

    shipped = {rel for rel, _ in bundle_files()}
    assert boundary_files(), "no boundary files found"
    leaked = [p.name for p in boundary_files() if p.relative_to(DATA_DIR).as_posix() in shipped]
    assert not leaked, f"boundary files the cloud sync would ship: {leaked}; exclude raw/boundaries/*"
