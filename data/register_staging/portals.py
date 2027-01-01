"""The portals behind the staged registers: how each is read, whole, once.

NOT a uv inline script.  `register_rows.py` serves this to the models
beside it, and **nothing else may import it**: a city reads the staged copy
(`raw/shared/registers.py`), never the portal.

Per register, `rows` reads every feature and `updated` answers when the
register last changed -- one or two small requests, so a tick that finds
nothing new costs the portal almost nothing.
"""

from __future__ import annotations

import csv
import io
import re
import sys
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import quote

import pyarrow as pa
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "raw"))
from shared import anf, county_layers, individual_trees, inpa, kreis_wesel_trees, krzn_trees, merimee, nrhp, onroerend_erfgoed, rce, vicmap  # noqa: E402
from shared.ingest import DEFAULT_HEADERS, UpstreamUnavailable, get_json_with_retry, get_with_retry, head_with_retry  # noqa: E402
from shared.platforms.arcgis import (  # noqa: E402
    FeatureLayer,
    coded_value_domain,
    esri_ms_to_datetime,
    field_max,
    iter_features,
    layer_last_edit,
)
from shared.platforms.wfs import WfsLayer, iter_wfs_features, parse_wfs_datetime, wfs_max_property  # noqa: E402
from shared.registers import register_table  # noqa: E402


def iso_utc(text: str | None) -> datetime | None:
    if not text:
        return None
    stamp = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return stamp.astimezone(timezone.utc) if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def flatten(pages) -> Iterator[dict]:
    for page in pages:
        yield from page


# --- US: the National Register of Historic Places (National Park Service) ----

NRHP = "https://mapservices.nps.gov/arcgis/rest/services/cultural_resources/nrhp_locations/MapServer"


def _nrhp_layer(layer) -> FeatureLayer:
    return FeatureLayer(f"{NRHP}/{layer.layer}", timeout=300)


def nrhp_rows() -> pa.Table:
    return register_table(
        (
            (
                layer.layer,
                flatten(
                    iter_features(
                        _nrhp_layer(layer), out_fields=nrhp.STAGED_FIELDS, return_geometry=True, out_sr=4326,
                        page_size=1000, keyset=True,
                    )
                ),
            )
            for layer in nrhp.NRHP_LAYERS
        ),
        lambda f: esri_ms_to_datetime((f.get("attributes") or {}).get("EDIT_DATE")),
    )


def nrhp_updated() -> datetime:
    return max(field_max(_nrhp_layer(layer), "EDIT_DATE") for layer in nrhp.NRHP_LAYERS)


# --- NL: the rijksmonumenten (RCE) and the municipalities (Kadaster), PDOK ---

RCE_WFS = "https://service.pdok.nl/rce/ps-ch/wfs/v1_0"
MUNICIPALITY_WFS = "https://service.pdok.nl/kadaster/bestuurlijkegebieden/wfs/v1_0"
# lat0, lon0, lat1, lon1: the European Netherlands.
NETHERLANDS = (50.0, 3.0, 54.0, 7.5)
# The service answers at most 1,000 features a request, whatever `count` asks
# for, refuses a `startIndex` past 50,000, and can return a page a feature or
# two short of `count` in the middle of a box.  So a box is read by
# `startIndex` until the `resultType=hits` total is covered, never until a
# short page, and one holding too many is split.
PAGE = 1000
MAX_START = 50_000


def _wfs(layer: str, **extra) -> dict:
    return {"service": "WFS", "version": "2.0.0", "request": "GetFeature", "typeNames": layer, **extra}


def _hits(url: str, layer: str, **extra) -> int:
    response = get_with_retry(url, params=_wfs(layer, resultType="hits", **extra), timeout=60)
    match = re.search(r'numberMatched="(\d+)"', response.text)
    if match is None:
        raise RuntimeError(f"PDOK {layer}: no numberMatched in the hits answer")
    return int(match.group(1))


def _pdok_page(url: str, layer: str, **extra) -> list[dict]:
    payload = get_json_with_retry(
        url, params=_wfs(layer, outputFormat="application/json", srsName="EPSG:4326", **extra), timeout=180
    )
    page = payload.get("features")
    if not isinstance(page, list):
        raise RuntimeError(f"PDOK {layer}: no features array")
    return page


def rce_box(layer: str, box: tuple[float, float, float, float]) -> dict[str, dict]:
    """Every feature of *layer* in (lat0, lon0, lat1, lon1), by feature id."""
    lat0, lon0, lat1, lon1 = box
    bbox = f"{lat0},{lon0},{lat1},{lon1},urn:ogc:def:crs:EPSG::4326"
    total = _hits(RCE_WFS, layer, bbox=bbox)
    if total > MAX_START:
        middle = (lat0 + lat1) / 2
        return rce_box(layer, (lat0, lon0, middle, lon1)) | rce_box(layer, (middle, lon0, lat1, lon1))
    found: dict[str, dict] = {}
    for start in range(0, total, PAGE):
        for feature in _pdok_page(RCE_WFS, layer, count=PAGE, startIndex=start, sortBy="localId", bbox=bbox):
            found[str(feature.get("id"))] = feature
    return found


def _rce_layer(layer: str) -> list[dict]:
    found = rce_box(layer, NETHERLANDS)
    total = _hits(RCE_WFS, layer)
    if len(found) < 0.99 * total:
        raise RuntimeError(f"PDOK RCE {layer}: {len(found)} of {total} features read")
    # The order one unsplit read has.
    return sorted(found.values(), key=lambda f: str((f.get("properties") or {}).get("localId")))


def _municipalities() -> list[dict]:
    total = _hits(MUNICIPALITY_WFS, rce.MUNICIPALITIES)
    found = {
        str(f.get("id")): f
        for start in range(0, total, 100)
        for f in _pdok_page(MUNICIPALITY_WFS, rce.MUNICIPALITIES, count=100, startIndex=start, sortBy="identificatie")
    }
    if len(found) < total:
        raise RuntimeError(f"PDOK bestuurlijkegebieden: {len(found)} of {total} municipalities read")
    return list(found.values())


def rce_rows() -> pa.Table:
    return register_table(
        [*((layer, _rce_layer(layer)) for layer in rce.RCE_LAYERS), (rce.MUNICIPALITIES, _municipalities())],
        # A municipality carries no stamp: a border is redrawn on 1 January,
        # and a city's watermark is its monuments'.
        lambda f: iso_utc((f.get("properties") or {}).get("versionid")),
    )


def rce_updated() -> datetime:
    stamps = []
    for layer in rce.RCE_LAYERS:
        page = _pdok_page(RCE_WFS, layer, count=1, sortBy="versionid DESC", propertyName="versionid")
        stamp = iso_utc((page[0].get("properties") or {}).get("versionid")) if page else None
        if stamp is None:
            raise RuntimeError(f"PDOK RCE {layer}: no newest versionid")
        stamps.append(stamp)
    return max(stamps)


# --- LU: the national catalogue's files (the ANF's trees, the addresses) -----

UDATA = "https://data.public.lu/api/1/datasets"


def udata_geojson(dataset: str) -> tuple[str, datetime]:
    """(address, when it was uploaded) of the catalogue entry's newest GeoJSON file.

    Each upload has an address of its own, so it is looked up on every read.
    The entry's `last_update` is not the file's date: it moves whenever any of
    its links is touched."""
    payload = get_json_with_retry(f"{UDATA}/{dataset}/", timeout=60)
    files = [
        (stamp, resource["url"])
        for resource in payload.get("resources") or []
        if (resource.get("format") or "").lower() == "geojson" and (stamp := iso_utc(resource.get("last_modified")))
    ]
    if not files:
        raise RuntimeError(f"data.public.lu {dataset}: no dated GeoJSON file")
    stamp, url = max(files)
    return url, stamp


def udata_features(dataset: str) -> tuple[list[dict], datetime]:
    """Every feature of the catalogue entry's newest GeoJSON file, and its date."""
    url, stamp = udata_geojson(dataset)
    found = get_json_with_retry(url, timeout=300).get("features")
    if not isinstance(found, list):
        raise RuntimeError(f"{url}: no features array")
    return found, stamp


def anf_rows() -> pa.Table:
    tables = []
    for dataset in anf.LAYERS:
        found, stamp = udata_features(dataset)
        tables.append(register_table([(dataset, found)], lambda _, at=stamp: at))
    return pa.concat_tables(tables)


def anf_updated() -> datetime:
    return max(udata_geojson(dataset)[1] for dataset in anf.LAYERS)


# --- LU: the protected buildings (INPA), with the addresses that name them ---
#
# The buildings have no file to read instead: the catalogue's Shapefiles are
# links to another of the geoportal's servers, and its INSPIRE export held 634
# of the 2,132 properties published in December 2026.

GEOPORTAL = "https://features.geoportail.lu/collections"
# The OGC API carries no edit date, so a collection's stamp is its catalogue
# entry's.  The buildings are published under two: the INPA's own and the
# INSPIRE Protected Sites export the geoportal regenerates from it.
INPA_DATASETS = (
    f"{UDATA}/geometries-des-immeubles-proteges-par-letat-luxembourgeois/",
    f"{UDATA}/inspire-annex-i-theme-protected-sites-protected-sites-cultural-monuments/",
)


def udata_updated(datasets: tuple[str, ...]) -> datetime:
    """The newest `last_update` over the catalogue entries."""
    stamps = []
    for url in datasets:
        payload = get_json_with_retry(url, timeout=60)
        stamp = iso_utc(payload.get("last_update") or payload.get("last_modified"))
        if stamp is None:
            raise RuntimeError(f"data.public.lu {url}: no last_update")
        stamps.append(stamp)
    return max(stamps)


def geoportal_features(collection: str) -> list[dict]:
    """Every feature of *collection*; the service answers 1,000 a page and links the next."""
    url: str | None = f"{GEOPORTAL}/{collection}/items"
    params: dict | None = {"f": "json", "limit": 1000}
    found: list[dict] = []
    matched = None
    while url:
        payload = get_json_with_retry(url, params=params, timeout=120)
        page = payload.get("features")
        if not isinstance(page, list):
            raise RuntimeError(f"geoportail {collection}: no features array")
        found.extend(page)
        matched = payload.get("numberMatched", matched)
        nexts = [link["href"] for link in payload.get("links") or [] if link.get("rel") == "next"]
        url, params = (nexts[0] if page and nexts else None), None
    if isinstance(matched, int) and len(found) < matched:
        raise RuntimeError(f"geoportail {collection}: {len(found)} of {matched} features read")
    return found


def geoportail_rows() -> pa.Table:
    stamp = udata_updated(INPA_DATASETS)
    # The buildings first: when their server is down nothing else is fetched.
    buildings = register_table(
        [(collection, geoportal_features(collection)) for collection, _ in inpa.REGISTERS], lambda _: stamp
    )
    # In the order the geoportal serves them: where a footprint holds one address
    # on each of several streets, the first names it (`inpa.footprint_address`).
    houses = sorted(
        udata_features(inpa.ADDRESSES)[0], key=lambda f: str((f.get("properties") or {}).get("id_geoportail"))
    )
    # Undated: a new house is no reason to rebuild a commune's landmarks.
    addresses = register_table([(inpa.ADDRESSES, houses)], lambda _: None)
    return pa.concat_tables([buildings, addresses])


def geoportail_updated() -> datetime:
    return udata_updated(INPA_DATASETS)


# --- BE: the Flemish heritage designations (Onroerend Erfgoed, Mercator) -----

MERCATOR_WFS = "https://www.mercator.vlaanderen.be/raadpleegdienstenmercatorpubliek/wfs"
ERFGOED_PROPERTIES = ["aanduid_id", "naam", "locatie", "geld_start", "geld_einde", "geom"]


def erfgoed_rows() -> pa.Table:
    return register_table(
        (
            (
                type_name,
                flatten(
                    iter_wfs_features(
                        WfsLayer(MERCATOR_WFS, type_name, timeout=300),
                        sort_by="aanduid_id", properties=ERFGOED_PROPERTIES, page_size=5000,
                    )
                ),
            )
            for type_name, _ in onroerend_erfgoed.LAYERS
        ),
        lambda f: parse_wfs_datetime((f.get("properties") or {}).get("geld_start")),
    )


def erfgoed_updated() -> datetime:
    return max(
        wfs_max_property(WfsLayer(MERCATOR_WFS, type_name, timeout=120), "geld_start")
        for type_name, _ in onroerend_erfgoed.LAYERS
    )


# --- AU: the Victorian Heritage Register and the council areas (Vicmap) ------

VICMAP_WFS = "https://opendata.maps.vic.gov.au/geoserver/wfs"


def vicmap_rows() -> pa.Table:
    properties = {
        vicmap.REGISTER: ["ufi", "vhr_num", "site_name", "ufi_created", "geom"],
        vicmap.COUNCILS: ["ufi", "official_name", "geom"],
    }
    return register_table(
        (
            (name, flatten(iter_wfs_features(WfsLayer(VICMAP_WFS, name, timeout=300), sort_by="ufi",
                                             properties=columns, page_size=1000)))
            for name, columns in properties.items()
        ),
        lambda f: parse_wfs_datetime((f.get("properties") or {}).get("ufi_created")),
    )


def vicmap_updated() -> datetime:
    return wfs_max_property(WfsLayer(VICMAP_WFS, vicmap.REGISTER, timeout=180), "ufi_created")


# --- FR: the protected buildings (Ministry of Culture, POP "Merimee") --------

MERIMEE_CSV = "https://ministere-culture.s3.sbg.io.cloud.ovh.net/POP/merimee.csv"


def _last_modified(response) -> datetime:
    header = response.headers.get("Last-Modified")
    if not header:
        raise RuntimeError(f"no Last-Modified header on {MERIMEE_CSV}")
    return parsedate_to_datetime(header).astimezone(timezone.utc)


def merimee_rows() -> pa.Table:
    response = get_with_retry(MERIMEE_CSV, timeout=600)
    published = _last_modified(response)
    reader = csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"), newline=""), delimiter="|")
    if missing := set(merimee.COLUMNS) - set(reader.fieldnames or ()):
        raise RuntimeError(f"{MERIMEE_CSV} lost its columns {sorted(missing)}")
    features = ({"properties": {c: record.get(c) for c in merimee.COLUMNS}} for record in reader)
    return register_table([(merimee.LAYER, features)], lambda _: published)


def merimee_updated() -> datetime:
    return _last_modified(head_with_retry(MERIMEE_CSV, timeout=60))


# --- DE: the Kreis Wesel's road trees (KRZN tree WFS) -----------------------


def kreiswesel_rows() -> pa.Table:
    """The layer whole, stamped with the week it was read: it has no date column."""
    stamp = kreis_wesel_trees.read_week()
    features = krzn_trees.town_features(kreis_wesel_trees.TYPE_NAME)
    return register_table([(kreis_wesel_trees.TYPE_NAME, features)], lambda _: stamp)


def kreiswesel_updated() -> datetime:
    return kreis_wesel_trees.read_week()


# --- US: the county tree inventories several cities share (ArcGIS) ---------
#
# Each stamped with its layer's `dataLastEditDate`: the layers date no rows.

COUNTY_LAYER_URLS = {
    "pinellas": "https://services.arcgis.com/f5HgUpxURgEzTccH/arcgis/rest/services/"
    "Pinellas_County_Tree_Inventory/FeatureServer/23",
    "batonrouge": "https://services.arcgis.com/KYvXadMcgf0K1EzK/arcgis/rest/services/"
    "Tree_Inventory_Map1/FeatureServer/7",
    "sarasota": "https://ags3.scgov.net/server/rest/services/Hosted/TreeInventory/FeatureServer/0",
}


def _county_layer(register: str) -> FeatureLayer:
    return FeatureLayer(COUNTY_LAYER_URLS[register], timeout=180)


def county_rows(register: str) -> pa.Table:
    county = county_layers.COUNTY_LAYERS[register]
    layer = _county_layer(register)
    stamp = layer_last_edit(layer)
    trees = flatten(
        iter_features(
            layer, out_fields=county.out_fields, return_geometry=True, out_sr=4326, order_by=county.order_by,
        )
    )
    domains = [
        (
            county_layers.domain_layer(field),
            [{"attributes": {"code": code, "name": name}} for code, name in coded_value_domain(layer, field).items()],
        )
        for field in county.domains
    ]
    return register_table([(county_layers.TREES, trees), *domains], lambda _: stamp)


def county_updated(register: str) -> datetime:
    return layer_last_edit(_county_layer(register))


# --- Everywhere: the individual trees Wikipedia lists, from Wikidata ----------

WIKIPEDIA = "https://en.wikipedia.org"
WIKIDATA_API = "https://www.wikidata.org/w/api.php"
# What one request may name, on both wikis.
WIKI_BATCH = 50
WIKI_TRIES = 8


def _wiki(url: str, **params) -> dict:
    """One API answer. Wikimedia limits an address by the minute and says when
    the next one opens; a blind backoff lands in the middle of each."""
    params = {"format": "json", "formatversion": 2, **params}
    for _ in range(WIKI_TRIES):
        response = requests.get(url, params=params, headers=DEFAULT_HEADERS, timeout=60)
        if response.status_code != 429:
            break
        after = response.headers.get("Retry-After", "")
        time.sleep(min(int(after) if after.isdigit() else 30, 60) + 1)
    if response.status_code == 429 or response.status_code >= 500:
        raise UpstreamUnavailable(f"{url} returned HTTP {response.status_code}")
    response.raise_for_status()
    payload = response.json()
    if "error" in payload:
        raise RuntimeError(f"{url}: {payload['error']}")
    return payload


def _batches(values: list[str]) -> Iterator[str]:
    for start in range(0, len(values), WIKI_BATCH):
        yield "|".join(values[start:start + WIKI_BATCH])


def _articles(titles: list[str]) -> dict[str, tuple[str, str]]:
    """Each title's article, through redirects, and its Wikidata item. A
    redirect to a section is left out: the item is the whole article's."""
    found: dict[str, tuple[str, str]] = {}
    for batch in _batches(titles):
        query = _wiki(f"{WIKIPEDIA}/w/api.php", action="query", titles=batch, prop="pageprops",
                      ppprop="wikibase_item", redirects=1)["query"]
        items = {p["title"]: p["pageprops"]["wikibase_item"] for p in query["pages"] if p.get("pageprops")}
        normal = {n["from"]: n["to"] for n in query.get("normalized", [])}
        redirects = {r["from"]: None if r.get("tofragment") else r["to"] for r in query.get("redirects", [])}
        for title in batch.split("|"):
            article = normal.get(title, title)
            article = redirects.get(article, article)
            if article in items:
                found[title] = article, items[article]
    return found


def individualtrees_features() -> list[dict]:
    page = _wiki(f"{WIKIPEDIA}/w/api.php", action="query", titles=individual_trees.PAGE, prop="revisions",
                 rvprop="content", rvslots="main")["query"]["pages"][0]
    listed = individual_trees.parse_list(page["revisions"][0]["slots"]["main"]["content"])
    articles = _articles([row.article for row in listed])
    entities: dict[str, dict] = {}
    for batch in _batches(sorted({item for _, item in articles.values()})):
        entities |= _wiki(WIKIDATA_API, action="wbgetentities", ids=batch, languages="en",
                          props="info|labels|descriptions|claims")["entities"]
    trees = individual_trees.features(
        (row, f"{WIKIPEDIA}/wiki/{quote(article.replace(' ', '_'))}", entities[item])
        for row in listed if row.article in articles
        for article, item in [articles[row.article]]
    )
    print(f"individual trees: {len(trees)} of {len(listed)} listed are standing trees Wikidata places", file=sys.stderr)
    return trees


def _wikidata_edit(tree: dict) -> datetime | None:
    return iso_utc(tree["properties"]["modified"])


def individualtrees_rows() -> pa.Table:
    return register_table([(individual_trees.LAYER, individualtrees_features())], _wikidata_edit)


def individualtrees_updated() -> datetime:
    """The newest edit to the page or to a listed tree's item. Reads what the
    rows do, a dozen requests: nothing smaller says that an item changed."""
    page = _wiki(f"{WIKIPEDIA}/w/api.php", action="query", titles=individual_trees.PAGE, prop="revisions",
                 rvprop="timestamp")["query"]["pages"][0]
    edits = [_wikidata_edit(tree) for tree in individualtrees_features()]
    return max(t for t in (iso_utc(page["revisions"][0]["timestamp"]), *edits) if t)


@dataclass(frozen=True)
class Portal:
    rows: Callable[[], pa.Table]
    updated: Callable[[], datetime]


PORTALS = {
    "nrhp": Portal(nrhp_rows, nrhp_updated),
    "rce": Portal(rce_rows, rce_updated),
    "anf": Portal(anf_rows, anf_updated),
    "geoportail": Portal(geoportail_rows, geoportail_updated),
    "erfgoed": Portal(erfgoed_rows, erfgoed_updated),
    "vicmap": Portal(vicmap_rows, vicmap_updated),
    "merimee": Portal(merimee_rows, merimee_updated),
    "kreiswesel": Portal(kreiswesel_rows, kreiswesel_updated),
    "pinellas": Portal(lambda: county_rows("pinellas"), lambda: county_updated("pinellas")),
    "batonrouge": Portal(lambda: county_rows("batonrouge"), lambda: county_updated("batonrouge")),
    "sarasota": Portal(lambda: county_rows("sarasota"), lambda: county_updated("sarasota")),
    "individualtrees": Portal(individualtrees_rows, individualtrees_updated),
}
