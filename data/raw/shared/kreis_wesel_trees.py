"""Kreis Wesel's road trees, staged once for every town they stand in.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Source: `gis:kwes_baum` on the KRZN tree WFS (`shared/krzn_trees.py`), the
Kreis Wesel's register of the trees along the district's own roads
(`ZUSTAENDIGKEIT` `Straßenwesen 65-1-4`, the district's roads office), not any
town's.  The layer has no catalogue record of its own; the service states its
terms in its capabilities (`Fees: Datenlizenz Deutschland – Zero – Version
2.0`), the arrangement every KRZN town's layer is published on.  **6,945
points** on 2026-12-27, over a dozen towns from Neukirchen-Vluyn to
Schermbeck (Wesel 1,271, Xanten 852, Rheinberg 846, Hamminkeln 749, ...).

**Read once, by the `register-kreiswesel` job** (`register_staging/`,
`docs/LANDMARKS.md` "Shared registers"), which stages the layer whole as
`staging/kreiswesel_register_staging.parquet`.  Every town in `TOWNS` reads
its own box of that copy and keeps what stands inside its line; no town asks
the WFS for these trees.

**Freshness is the week it was read.**  The layer has no date column and the
server no Last-Modified, so the staged copy is stamped with the Monday of the
week the register job read it (`read_week`): the Saturday job re-reads the
layer once a week, and a town rebuilds the week an edit is staged, as it does
for its OSM extract.

**Keyed on position** (`coordinate_tree_id`), as every KRZN layer is: the
feature id is the server's row number, and `BAUMNUMMER` is `N.N` on 6,503
rows.  The data source is `KREIS_WESEL_ROADS` in every town, as Pinellas
County's label is in its.  There is no felled flag on this layer.

**Species is `BAUMART`, a German common name**, the layer's only name: 6,503
rows (94%) are `unbekannt` and publish as `Unknown`; the other 46 values map
through `GERMAN_NAMES` below, to the genus where the German word names only a
genus (`Ahorn`, `Eiche`, `Linde`) and to a cultivar where it names a form
(`Säuleneiche`, a fastigiate oak).  `Kastanie` alone (horse or sweet
chestnut) is `Unknown`.  An unmapped name raises, so a new one is read before
it publishes.

**Measurements are free text in metres** (`9,00`, `3,90 m`, `N.N.`, a range
`0,45 - 0,80`), on some 170 rows: `BAUMHOEHE` is the height,
`KRONENDURCHMESSER` the crown and `UMFANG` the girth (the trunk diameter is
girth over pi).  A range, a blank or `N.N.`/`o.A.` (not given) is unrecorded.
`PFLANZJAHR` (21 rows) is the planting year.
"""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone

import pyarrow as pa

from shared.ingest import (
    CITY_BOUNDS,
    cm_to_inches,
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    in_city_territory,
    parse_plant_date_year,
    validate_coordinates,
)
from shared.krzn_trees import point
from shared.registers import register_updated_at, staged_features

REGISTER = "kreiswesel"
TYPE_NAME = "gis:kwes_baum"
DATA_SOURCE = "KREIS_WESEL_ROADS"
ID_PREFIX = "kreiswesel"
LABEL = "Kreis Wesel roads"

# Every town on the map that reads the layer.  Hünxe, Voerde and Dinslaken
# hold a few hundred of its points between them; Moers and Kamp-Lintfort
# fewer than their own registers would suggest, because the district's roads
# stop at the larger towns' edges.
TOWNS = {
    "DEALP": "Alpen",
    "DEDIN": "Dinslaken",
    "DEHMK": "Hamminkeln",
    "DEHUX": "Hünxe",
    "DEKLF": "Kamp-Lintfort",
    "DEMOE": "Moers",
    "DENKV": "Neukirchen-Vluyn",
    "DERHB": "Rheinberg",
    "DESCB": "Schermbeck",
    "DESOB": "Sonsbeck",
    "DEVOE": "Voerde",
    "DEWES": "Wesel",
    "DEXAN": "Xanten",
}

UNNAMED = frozenset({"unbekannt", "kastanie"})
# German common name -> (Latin name, cultivar).  Misspellings as the layer
# writes them (`Wildkrische`, `Trometenbaum`, `Traubenkirche`, `Ambeerbaum`).
GERMAN_NAMES: dict[str, tuple[str, str | None]] = {
    "ahorn": ("Acer", None),
    "silberahorn": ("Acer saccharinum", None),
    "eiche": ("Quercus", None),
    "roteiche": ("Quercus rubra", None),
    "säuleneiche": ("Quercus robur", "Fastigiata"),
    "scheinakazie": ("Robinia pseudoacacia", None),
    "akazie": ("Robinia pseudoacacia", None),
    "baumhasel": ("Corylus colurna", None),
    "esche": ("Fraxinus", None),
    "säulenkirsche": ("Prunus", None),
    "wildkirsche": ("Prunus avium", None),
    "wildkrische": ("Prunus avium", None),
    "waldkirsche": ("Prunus avium", None),
    "traubenkirsche": ("Prunus padus", None),
    "traubenkirche": ("Prunus padus", None),
    "kopfweide": ("Salix", None),
    "weide": ("Salix", None),
    "hainbuche": ("Carpinus betulus", None),
    "hainbaum": ("Carpinus betulus", None),
    "säulenhainbuche": ("Carpinus betulus", "Fastigiata"),
    "birke": ("Betula", None),
    "buche": ("Fagus sylvatica", None),
    "blutbuche": ("Fagus sylvatica", "Atropunicea"),
    "säulenbuche": ("Fagus sylvatica", "Dawyck"),
    "säulebuche": ("Fagus sylvatica", "Dawyck"),
    "linde": ("Tilia", None),
    "lederhülsenbaum": ("Gleditsia triacanthos", None),
    "eberesche": ("Sorbus aucuparia", None),
    "mehlbeere": ("Sorbus aria", None),
    "sorbus": ("Sorbus", None),
    "amberbaum": ("Liquidambar styraciflua", None),
    "ambeerbaum": ("Liquidambar styraciflua", None),
    "kiefer": ("Pinus", None),
    "trompetenbaum": ("Catalpa bignonioides", None),
    "trometenbaum": ("Catalpa bignonioides", None),
    "gingko": ("Ginkgo biloba", None),
    "ginko": ("Ginkgo biloba", None),
    "küstentanne": ("Abies grandis", None),
    "tulpenbaum": ("Liriodendron tulipifera", None),
    "apfelbaum": ("Malus", None),
    "wildapfel": ("Malus sylvestris", None),
    "roßkastanie": ("Aesculus hippocastanum", None),
    "rosskastanie": ("Aesculus hippocastanum", None),
    "douglasie": ("Pseudotsuga menziesii", None),
    "walnuß": ("Juglans regia", None),
    "walnuss": ("Juglans regia", None),
    "pappel": ("Populus", None),
    "zeder": ("Cedrus", None),
    "götterbaum": ("Ailanthus altissima", None),
}

_NUMBER = re.compile(r"^(\d+(?:[.,]\d+)?)\s*m?$")


def read_week(now: datetime | None = None) -> datetime:
    """Monday 00:00 UTC of the week *now* falls in: the staged copy's stamp."""
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    monday = now - timedelta(days=now.weekday())
    return monday.replace(hour=0, minute=0, second=0, microsecond=0)


def parse_name(value) -> tuple[str | None, str | None]:
    """The Latin name and cultivar for a `BAUMART`; (None, None) for unknown."""
    text = " ".join(str(value or "").split()).lower()
    if not text or text in UNNAMED:
        return None, None
    if text not in GERMAN_NAMES:
        raise RuntimeError(f"{LABEL}: BAUMART {value!r} has no Latin name in GERMAN_NAMES")
    return GERMAN_NAMES[text]


def metres(value) -> float | None:
    """A free-text measurement in metres; a range, a note or a blank is None."""
    if isinstance(value, (int, float)):
        return float(value) if value > 0 else None
    match = _NUMBER.match(" ".join(str(value or "").split()).lower())
    if not match:
        return None
    number = float(match.group(1).replace(",", "."))
    return number if number > 0 else None


def town_table(city_code: str, features: list[dict] | None = None) -> pa.Table:
    """The town's share of the layer: the staged features inside its line."""
    if city_code not in TOWNS:
        raise ValueError(f"{city_code} does not read {LABEL}; add it to TOWNS")
    if features is None:
        features = staged_features(REGISTER, TYPE_NAME, CITY_BOUNDS[city_code])
    rows: dict[str, list] = {
        k: [] for k in ("tree_id", "species", "cultivar", "plant_date", "latitude", "longitude",
                        "diameter_at_breast_height", "height_m", "crown_width_m")
    }
    for feature in features:
        props = feature.get("properties") or {}
        position = point(feature)
        if position is None or not in_city_territory(city_code, position[1], position[0]):
            continue
        lon, lat = position
        species, cultivar = parse_name(props.get("BAUMART"))
        girth = metres(props.get("UMFANG"))
        rows["tree_id"].append(coordinate_tree_id(ID_PREFIX, lon, lat))
        rows["species"].append(species)
        rows["cultivar"].append(cultivar)
        rows["plant_date"].append(parse_plant_date_year(props.get("PFLANZJAHR")))
        rows["latitude"].append(lat)
        rows["longitude"].append(lon)
        rows["diameter_at_breast_height"].append(cm_to_inches(girth * 100 / math.pi) if girth else None)
        rows["height_m"].append(metres(props.get("BAUMHOEHE")))
        rows["crown_width_m"].append(metres(props.get("KRONENDURCHMESSER")))
    table = pa.table(
        {
            "tree_id": pa.array(rows["tree_id"], type=pa.string()),
            "city": pa.array([city_code] * len(rows["tree_id"]), type=pa.string()),
            "species": pa.array(rows["species"], type=pa.string()),
            "cultivar": pa.array(rows["cultivar"], type=pa.string()),
            "plant_date": pa.array(rows["plant_date"], type=pa.date32()),
            "latitude": pa.array(rows["latitude"], type=pa.float64()),
            "longitude": pa.array(rows["longitude"], type=pa.float64()),
            "diameter_at_breast_height": pa.array(rows["diameter_at_breast_height"], type=pa.float64()),
            "height_m": pa.array(rows["height_m"], type=pa.float64()),
            "crown_width_m": pa.array(rows["crown_width_m"], type=pa.float64()),
        }
    )
    table = drop_stacked_coordinates(table, label=f"{LABEL} {city_code}", identical=("species",))
    table = validate_coordinates(table, city=TOWNS[city_code], city_code=city_code)
    return enforce_tree_schema(table, city=TOWNS[city_code], data_source=DATA_SOURCE)


def modified_at() -> datetime:
    """The staged copy's stamp: the week the register job last read the layer."""
    return register_updated_at(REGISTER)
