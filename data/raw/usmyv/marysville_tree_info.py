#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Marysville, Ohio's public tree inventory.

Licence: none stated; displayed with attribution only, not licensed for
reuse.  The item's `licenseInfo` is empty; its `accessInformation` (credit)
is "City of Marysville Parks and Recreation Department, Division of Urban
Forestry", and its description calls it "the official City of Marysville,
Urban Forestry public dataset. It is intended for apps and maps shared for
public access, as well as data downloads, exports, or consumption through
external applications." (https://www.arcgis.com/home/item.html?id=064a909d01044913982be789fabe2cb5).
Nothing in it forbids redistribution.

Source: "Forestry Tree Sites (Public)" (ArcGIS item
064a909d01044913982be789fabe2cb5, owner
`aevans@marysvilleohio.org_Marysville`, the City's Urban Forestry division),
a hosted read-only view of the division's production tree-site layer
(`Tree_Sites_Public/FeatureServer/0`), edited as the City's arborists work:
18,019 rows on 2026-12-18, `lastEditDate` 2026-12-18.  The same org also
publishes "Tree Sites Public - City Viewer" and "Forestry Tree Sites (Public
Oakdale View)", views of the same production layer; only this one is read.
Stored in Web Mercator and read as WGS84 (`outSR=4326`); every row has a
point, all of them between -83.410 and -83.306 and 40.201 and 40.274.

**Which rows are trees.**  The layer is of tree *sites*, and `status` (a
coded domain: `active`, `vacant`, `archived`) says which sites hold a tree.
`active` (11,015 in Dec 2026) is kept; `vacant` (5,753 empty planting sites,
311 of them `plant_pending`; most carry the genus planned or last planted
there) and `archived` (1,251 retired sites, 1,190 with a `date_removed`) are
dropped with a logged count.  An active site whose `maintenance_status` is
`stump_grinding` or `stump_restoration` (141, all with a `date_removed`) is a
stump awaiting grinding or restoration, and is dropped too.  Trees in
`removal_indicated` (295) are standing and kept, as are `tree_condition`
`Dead` trees (a dead tree is a tree).  Eleven active rows carry a
`date_removed` with an ordinary maintenance status, most of them a
replanted site (the planting date is later); the City's `active` is taken at
its word.  10,874 active rows remain after the stumps.

**The id is the GlobalID** (`marysville-{guid}`), non-null and distinct on all
18,019 rows; a repeated GlobalID refuses the build.  `site_id`, the City's
site number, is null on 33 rows and repeated on 32 active ones, so it is not
the id.  Two active pairs share a point exactly; both members are kept (the
id is not positional).

**Species is `latin_genus` + `latin_specific_epithet` + `variety`.**  The
genus of an oak names its section (`Quercus sect. Lobatae`, `Quercus sect.
Quercus`), which is stripped; the epithet is `sp` for a genus-only record and
`x` for a hybrid of no named parentage, which the shared hygiene reduces to
the genus; `x freemanii`, `pungens var. glauca`, `tataricum subsp. ginnala`
are handled there too.  `variety` is the cultivar (`Green Vase`, `Frontier`,
`Bloodgood`), quoted onto the name so the shared hygiene splits it; its
`unknown` (2,372) is no cultivar.  One genus `Hardwood` (`Generic Hardwood`)
publishes Unknown.  `common_name` is not read.

**DBH is in inches.**  `dbh_calculated` ("Calculated Exact DBH") is the
measured diameter where the arborist took one (about 600 trees, values like
3.5 or 11.25) and otherwise the midpoint of `dbh_class`, the coded class the
inventory records (`00 - 03 in` = 1.5, `03 - 06 in` = 4.5, `06 - 12 in` = 9,
... `48+ in` = 52.8, the domain's own codes); on 10,974 of the 11,010 rows
that have both it sits inside the class, which is how the unit was checked.
Median 4.5 in on 2026-12-18 (most of the inventory is young plantings); 5
active rows have neither and publish null.  `height_class` is a 10-ft band
and no height is measured, so there is no `height_m`; no crown spread is
recorded.

**A multi-stem tree lists its stems** in `dbh_stem_1`..`dbh_stem_4` (inches;
118 trees with two or more on 2026-12-21), and `dbh_calculated` then
follows no one rule (half sit near the combined diameter, half nowhere
near).  Such a tree is published as the combined diameter of the listed
stems (shared/diameters.py), with their number as `stem_count`.
`MultiStemmed` (`yes`/`no`) gives the count where no stems are listed: one,
or at least two with the diameter as recorded.

**Planting date is `date_planted` where `planting_date_status` vouches for
it**: `observed` (at planting, 4,459 trees) or `estimated` (by ring count,
32).  Three `unknown_date` rows that carry a date are nulled.  Dates are
stored at local midnight (05:00 UTC) or 00:00 UTC, so the UTC date is the
day.  98 observed trees are dated 2002-01-01, a planting recorded by its
year; they are kept.
"""

import re
import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_ms_to_date, esri_point, iter_features
from shared.diameters import combined_diameter, stem_count
from shared.ingest import (
    enforce_tree_schema,
    normalize_species_parts,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://services3.arcgis.com/ccRMrVzOSHBUG6X2/arcgis/rest/services/"
    "Tree_Sites_Public/FeatureServer/0",
    timeout=180,
)
OUT_FIELDS = (
    "OBJECTID,GlobalID,status,maintenance_status,latin_genus,latin_specific_epithet,"
    "variety,dbh_calculated,dbh_class,date_planted,planting_date_status,MultiStemmed,"
    + ",".join(f"dbh_stem_{i}" for i in range(1, 5))
)
ID_PREFIX = "marysville"

# `status` codes: the one that holds a tree, and the empty or retired sites.
# Any other code raises: the domain has changed.
TREE_STATUS = "active"
SITE_STATUSES = frozenset({"vacant", "archived"})
# `maintenance_status` codes that say an active site is a stump.
STUMP_MAINTENANCE = frozenset({"stump_grinding", "stump_restoration"})
# `planting_date_status` codes under which `date_planted` is a real date.
DATED = frozenset({"observed", "estimated"})
# Genus values that name no taxon: the tree publishes Unknown.
NO_TAXON = frozenset({"hardwood"})
# `variety` values that name no cultivar.
NO_CULTIVAR = frozenset({"unknown", "none"})
# `Quercus sect. Lobatae` -> `Quercus`.
SECTION = re.compile(r"\s+sect\.\s+\S+$", re.IGNORECASE)


def clean(value) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).replace("‘", "'").replace("’", "'").split())
    return text or None


class Counts:
    no_geometry = 0
    no_id = 0
    sites: Counter = Counter()
    stumps = 0
    rows = 0
    undated = 0


COUNTS = Counts()
SEEN_IDS: set[str] = set()


def keep(feature: dict) -> bool:
    attrs = feature.get("attributes") or {}
    status = clean(attrs.get("status"))
    if status in SITE_STATUSES:
        COUNTS.sites[status] += 1
        return False
    if status != TREE_STATUS:
        raise RuntimeError(f"Marysville ingest: unseen status {status!r}")
    if clean(attrs.get("maintenance_status")) in STUMP_MAINTENANCE:
        COUNTS.stumps += 1
        return False
    guid = str(attrs.get("GlobalID") or "").strip().strip("{}").lower()
    if not guid:
        COUNTS.no_id += 1
        return False
    if guid in SEEN_IDS:
        raise RuntimeError(f"Marysville ingest: GlobalID {guid} is repeated")
    SEEN_IDS.add(guid)
    lat, lon = esri_point(feature.get("geometry"))
    if lat is None or lon is None:
        COUNTS.no_geometry += 1
        return False
    return True


def species_of(attrs: dict) -> str | None:
    """The species value of a kept row, before the shared hygiene.

    Examples:
        ("Acer", "rubrum", "Franksred")              -> "Acer rubrum 'Franksred'"
        ("Quercus sect. Lobatae", "rubra", None)     -> "Quercus rubra"
        ("Malus", "sp", "unknown")                   -> "Malus sp"
        ("Hardwood", "sp", None)                     -> None
    """
    genus = clean(attrs.get("latin_genus"))
    if genus is None or genus.lower() in NO_TAXON:
        return None
    name = normalize_species_parts(SECTION.sub("", genus), clean(attrs.get("latin_specific_epithet")))
    if name is None:
        return None
    cultivar = clean(attrs.get("variety"))
    if cultivar and cultivar.lower() not in NO_CULTIVAR:
        name = f"{name} '{cultivar.strip(chr(39))}'"
    return name


def dbh_inches(attrs: dict) -> float | None:
    """`dbh_calculated` (measured, else the class midpoint), else `dbh_class`.

    Examples:
        dbh_calculated 11.25, dbh_class 9   -> 11.25
        dbh_calculated None,  dbh_class 15  -> 15.0
        dbh_calculated None,  dbh_class None -> None
    """
    for field in ("dbh_calculated", "dbh_class"):
        value = attrs.get(field)
        if isinstance(value, (int, float)) and value > 0:
            return float(value)
    return None


def diameter_and_stems(attrs: dict) -> tuple[float | None, int | None]:
    """The combined diameter of the listed stems, else `dbh_inches`; the count."""
    listed = [v for v in (attrs.get(f"dbh_stem_{i}") for i in range(1, 5))
              if isinstance(v, (int, float)) and v > 0]
    if len(listed) >= 2:
        return combined_diameter(listed), len(listed)
    return dbh_inches(attrs), stem_count(attrs.get("MultiStemmed"))


def plant_date_of(attrs: dict):
    if clean(attrs.get("planting_date_status")) not in DATED:
        if attrs.get("date_planted") is not None:
            COUNTS.undated += 1
        return None
    return esri_ms_to_date(attrs.get("date_planted"))


def iter_chunks():
    yield from iter_features(
        LAYER,
        out_fields=OUT_FIELDS,
        return_geometry=True,
        out_sr=4326,
        order_by="OBJECTID",
    )


def transform(features: list[dict]) -> pa.Table:
    tree_id: list[str] = []
    species: list[str | None] = []
    plant_date: list = []
    latitude: list[float] = []
    longitude: list[float] = []
    dbh: list[float | None] = []
    stems: list[int | None] = []

    for feature in features:
        attrs = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        guid = str(attrs["GlobalID"]).strip().strip("{}").lower()
        COUNTS.rows += 1
        tree_id.append(f"{ID_PREFIX}-{guid}")
        species.append(species_of(attrs))
        plant_date.append(plant_date_of(attrs))
        latitude.append(lat)
        longitude.append(lon)
        diameter, count = diameter_and_stems(attrs)
        dbh.append(diameter)
        stems.append(count)

    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["USMYV"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "plant_date": pa.array(plant_date, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
        "stem_count": pa.array(stems, type=pa.int32()),
    })


def tree_info() -> pa.Table:
    table = stream_to_table(iter_chunks(), transform, keep=keep, label="Marysville OpenData")
    print(
        f"Marysville ingest: dropped sites {dict(COUNTS.sites)}, {COUNTS.stumps} active "
        f"sites that are stumps, {COUNTS.no_id} with no GlobalID, "
        f"{COUNTS.no_geometry} with no geometry; {COUNTS.undated} dates under "
        "`unknown_date` nulled",
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="Marysville", city_code="USMYV")
    table = enforce_tree_schema(
        table, city="Marysville", data_source="MARYSVILLE_OPENDATA"
    )
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
