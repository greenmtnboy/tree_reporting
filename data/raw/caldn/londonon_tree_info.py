#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""London, Ontario's city tree inventory, from the City of London's open data.

Source: "Forestry" (hub item 005a0ce264154ff884c34eaf5472cd90 on
opendata.london.ca), layer 0 of the City's `OpenData/OpenData_Environment`
MapServer: "Trees which are located within the City's public road allowance
or within public parks".  197,075 rows on 2026-12-09.  Published under the
City of London Open Data Terms of Use
(https://london.maps.arcgis.com/sharing/rest/content/items/e31458fd0c7e41dd9f93144a9550781d/data),
a world-wide, royalty-free licence to use, modify and distribute for any
lawful purpose, provided a redistributor links the terms and implies no
endorsement.  The hub's other "Tree Inventory" item (`MapServer/12`, 868k
points traced from aerial imagery with no species) is not an inventory and is
not read.

**The id is `GlobalID`** (`londonon-{guid}`, braces dropped, lower case):
non-null and distinct over all 197,075 rows.  `GIS_ID` ("Unique Tree ID") is
null on 15,154 rows, 0 on 5,012 and repeats 322 values, so it cannot be the
grain; `OBJECTID` starts near 1.1M and is a row number.

**Species is `Botanical`**, a 205-value coded domain of scientific names with
the cultivar usually unquoted (`Acer platanoides Crimson King`,
`Tilia cordata Greenspire`) and some misspelt (`Gleditsia triancanthos`,
`Liriiodendron tulipifera`, `Gymnoocladis dioicus`).  `BOTANICAL_FIXES`
rewrites those values to a name and a cultivar; the rest go to the shared
rules as written.  **19,313 rows have no `Botanical` and 5,154 say
`Unknown`, but nearly all of them carry `CommonName`** (a 219-value domain,
`Maple, Autumn Blaze`).  `COMMON_NAMES` names the taxon each of those common
names stands for: built from the rows that carry both columns (each entry's
`Botanical` is the one at least 90% of that common name's named rows carry),
with the nine the pairs do not settle (`Red Sunset`, `Brandon Elm`,
`Linden, Harvest Gold`, ...) and two the pairs get wrong (`Poplar, Largetooth
aspen`, `Larch, Tamarack`) named by hand.  A row named by neither stays
Unknown.

**Rows that are not a tree are dropped**: `Botanical` `STUMP` (41), `Vacant
Site` / `Vacant` (30) and `HEDGE` (30, a hedge row, not a tree point), and a
`WarrantyState` of `... Failed - No Tree Present` (190, a warranty planting
that died and is gone).  `Status` is 1 or 2 with no domain; the 766 Status-2
rows look like any other tree and are kept.

**DBH is `Diameter`, whole centimetres** (median 20).  Zero is "not
measured" and 999 a sentinel; both, and anything from `MAX_DIAMETER_CM` up,
publish as null.  No planting date or crown spread is published; geometry is
requested in WGS84 (the layer is stored in UTM 17N).
"""

import sys
from collections import Counter
from pathlib import Path

import pyarrow as pa
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.platforms.arcgis import FeatureLayer, esri_point, iter_features
from shared.ingest import (
    UNKNOWN_SPECIES,
    cm_to_inches,
    enforce_tree_schema,
    stream_to_table,
    validate_coordinates,
)

LAYER = FeatureLayer(
    "https://maps.london.ca/server/rest/services/OpenData/"
    "OpenData_Environment/MapServer/0",
    timeout=300,
)
OUT_FIELDS = "OBJECTID,GlobalID,Botanical,CommonName,Diameter,WarrantyState"
ID_PREFIX = "londonon-"
MAX_DIAMETER_CM = 300

# `Botanical` values that are not a tree.
NOT_A_TREE = frozenset({"stump", "vacant site", "vacant", "hedge"})
# `Botanical` values that record no identification; `CommonName` is read.
UNNAMED = frozenset({"", "unknown", "---", "unknown/unknown"})

# Source `Botanical` values -> (name, cultivar): an unquoted cultivar, a
# misspelt genus or epithet, or a cultivar written as a hybrid epithet
# (`Ulmus x Homestead`).
BOTANICAL_FIXES: dict[str, tuple[str, str | None]] = {
    "Acer platanoides Crimson King": ("Acer platanoides", "Crimson King"),
    "Acer platanoides Emerald Queen": ("Acer platanoides", "Emerald Queen"),
    "Acer platanoides columnar": ("Acer platanoides", "Columnare"),
    "Acer platanoides globosum": ("Acer platanoides", "Globosum"),
    "Acer platanoides schwedleri": ("Acer platanoides", "Schwedleri"),
    "Acer pseudoplatanoides": ("Acer pseudoplatanus", None),
    "Acer rubrum (Fairview)": ("Acer rubrum", "Fairview"),
    "Acer rubrum X saccharinum (fantasy)": ("Acer x freemanii", "Fantasy"),
    "Acer rubrum x saccharinum Autumn Blaze": ("Acer x freemanii", "Autumn Blaze"),
    "Aesculus hippocastnum": ("Aesculus hippocastanum", None),
    "Caragana arborescent": ("Caragana arborescens", None),
    "Fagus sylvatica cuprea": ("Fagus sylvatica", "Cuprea"),
    "Fraxinus americana Autumn Purple": ("Fraxinus americana", "Autumn Purple"),
    "Fraxinus pennsylvanica Marshalls Seedless": ("Fraxinus pennsylvanica", "Marshall's Seedless"),
    "Gleditsia triacanthos var inermis ShadeMaster": ("Gleditsia triacanthos", "Shademaster"),
    "Gleditsia triancanthos var. inermis ShadeMaster": ("Gleditsia triacanthos", "Shademaster"),
    "Gymnoocladis dioicus": ("Gymnocladus dioicus", None),
    "Liriiodendron tulipifera": ("Liriodendron tulipifera", None),
    "Malus profusion": ("Malus", "Profusion"),
    "Morus alba pendula": ("Morus alba", "Pendula"),
    "Philadelphis spp": ("Philadelphus", None),
    "Populus deltiodes": ("Populus deltoides", None),
    "Populus nnigra": ("Populus nigra", None),
    "Pyrus calleryana 'Glen's Form'": ("Pyrus calleryana", "Glen's Form"),
    "Pyrus calleryana bradford": ("Pyrus calleryana", "Bradford"),
    "Pyrus calleryana Chanticleer": ("Pyrus calleryana", "Chanticleer"),
    "Robinia pseudoacatia": ("Robinia pseudoacacia", None),
    "Salix alba x S. fragilis": ("Salix x rubens", None),
    "Syringa reticulata Ivory Silk": ("Syringa reticulata", "Ivory Silk"),
    "Taxis cuspidata": ("Taxus cuspidata", None),
    "Taxis spp": ("Taxus", None),
    "Tilia cordata Greenspire": ("Tilia cordata", "Greenspire"),
    "Ulmus x Homestead": ("Ulmus", "Homestead"),
    "Ulmus x Pioneer": ("Ulmus", "Pioneer"),
    "Viburnam": ("Viburnum", None),
}

# `CommonName` -> the `Botanical` value it stands for, for the rows with no
# usable `Botanical`.  Generated 2026-12-09 from the rows carrying both (the
# value >= 90% of a common name's named rows carry); the entries marked
# "by hand" are names the pairs do not settle or settle wrongly.
COMMON_NAMES: dict[str, str] = {
    "Alder, European": "Alnus glutinosa",
    "Amur Maackia": "Maackia amurensis",
    "Apple, Crab profusion": "Malus profusion",
    "Ash, Mountain- Oakleaf": "Sorbus thuringiaca",
    "Beech, American": "Fagus grandifolia",
    "Beech, Blue (Hornbeam)": "Carpinus caroliniana",
    "Beech, European": "Fagus sylvatica",
    "Birch, European": "Betula pendula",
    "Birch, Gray": "Betula populifolia",  # by hand
    "Birch, White": "Betula papyrifera",
    "Brandon Elm": "Ulmus americana 'Brandon'",  # by hand
    "Catalpa, Northern": "Catalpa speciosa",
    "Cedar, Eastern white": "Thuja occidentalis",
    "Cedar, Miscellaneous": "Thuja spp",
    "Cherry, Black": "Prunus serotina",
    "Cherry, Choke": "Prunus virginiana",
    "Cherry, Flowering": "Prunus serrulata",
    "Coffee tree, Kentucky": "Gymnoocladis dioicus",
    "Corktree, Amur": "Phellodendron amurense",
    "Cranberry, Miscellaneous": "Viburnum spp",
    "Dogwood, Kousa": "Cornus kousa",  # by hand
    "Dogwood, Red osler": "Cornus sericea",
    "Elm, Homestead": "Ulmus x Homestead",
    "Elm, Pioneer": "Ulmus x Pioneer",
    "Elm, Princeton": "Ulmus americana 'Princeton'",
    "Elm, Siberian": "Ulmus pumila",
    "Elm, White": "Ulmus americana",
    "Ginkgo": "Ginkgo biloba",
    "Gum, Black": "Nyssa sylvatica",
    "Gum, Sweet": "Liquidambar styraciflua",
    "Hackberry, Native": "Celtis occidentalis",
    "Hackberry, Sugar": "Celtis laevigata",
    "Hawthorn, Miscellaneous": "Crataegus spp",
    "Hazel, Turkish": "Corylus colurna",
    "Hickory, Shagbark": "Carya ovata",
    "Hornbeam, European": "Carpinus betulus",
    "Ironwood": "Ostrya virginiana",
    "Katsura, Japanese": "Cercidiphyllum japonicum",
    "Larch, Tamarack": "Larix laricina",  # by hand: the pairs say only "Larix spp"
    "Lilac (syringa), Miscellaneous": "Syringa spp",
    "Lilac, Ivory Silk Tree": "Syringa reticulata Ivory Silk",
    "Linden, Basswood": "Tilia americana",
    "Linden, Glenleven": "tilia flavescens 'Glenleven'",  # by hand
    "Linden, Greenspire": "Tilia cordata Greenspire",
    "Linden, Harvest Gold": "tilia mongolica 'harvest gold'",  # by hand
    "Linden, Littleleaf": "Tilia cordata",
    "Linden, Redmond": "tilia Americana 'Redmond'",  # by hand
    "Linden, Silver": "Tilia tomentosa",
    "Locust, Black": "Robinia pseudoacatia",
    "Locust, Honey": "Gleditsia triancanthos",
    "Locust, Honey ShadeMaster": "Gleditsia triacanthos var inermis ShadeMaster",
    "Locust, Honey Skyline": "gleditsia triacanthos 'Skyline'",  # by hand
    "Magnolia, Miscellaneous": "Magnolia spp",
    "Maple, Amure": "Acer ginnala",
    "Maple, Autumn Blaze": "Acer rubrum x saccharinum Autumn Blaze",
    "Maple, Black": "Acer nigrum",
    "Maple, Hedge": "Acer campestre",
    "Maple, Japanese": "Acer palmatum",
    "Maple, Manitoba": "Acer negundo",
    "Maple, Miscellaneous": "Acer spp",
    "Maple, Norway": "Acer platanoides",
    "Maple, Norway Crimson King": "Acer platanoides Crimson King",
    "Maple, Norway schwendler": "Acer platanoides schwedleri",
    "Maple, October Glory": "Acer rubrum 'October Glory'",  # by hand
    "Maple, Paperbark": "Acer griseum",
    "Maple, Red": "Acer rubrum",
    "Maple, Redpointe": "Acer rubrum 'Frank Jr.'",
    "Maple, Silver": "Acer saccharinum",
    "Maple, Sugar": "Acer saccharum",
    "Maple, Sycamore": "Acer pseudoplatanoides",
    "Maple, Tartarian": "Acer tartaricum",
    "Mulberry, Miscellaneous": "Morus spp",
    "Nannyberry": "Viburnum lentago",
    "Oak, Bur": "Quercus macrocarpa",
    "Oak, English": "Quercus robor",
    "Oak, Pin": "Quercus palustris",
    "Oak, Pyramidal English": "Quercus robur 'fastigiata'",
    "Oak, Red": "Quercus rubra",
    "Oak, Shumard": "Quercus shumardii",
    "Oak, Swamp white": "Quercus bicolor",
    "Oak, White": "Quercus alba",
    "Paw paw": "Asimina triloba",
    "Pear, Chanticleer": "Pyrus calleryana Chanticleer",
    "Pear, Miscellaneous": "Pyrus spp",
    "Pine, Austrian": "Pinus nigra",
    "Pine, Scotch": "Pinus sylvestris",
    "Pine, White": "Pinus strobus",
    "Plane, London": "Platanus x acerifolia",
    "Plane, Sycamore": "Platanus occidentalis",
    "Plum, Miscellaneous": "Prunus spp",
    "Poplar, Cottonwood": "Populus deltoides",
    "Poplar, Largetooth aspen": "Populus grandidentata",  # by hand: the pairs say P. deltoides
    "Poplar, Miscellaneous": "Populus spp",
    "Poplar, Trembling": "Populus tremuloides",
    "Red Sunset": "Acer rubrum 'Red Sunset'",  # by hand
    "Red bud": "Cercis canadensis",
    "Serviceberry": "Amelanchier arborea",
    "Spruce, Colorado": "Picea pungens",
    "Spruce, Colorado blue": "Picea pungens 'glauca'",
    "Spruce, Norway": "Picea abies",
    "Spruce, White": "Picea glauca",
    "Tulip tree": "Liriiodendron tulipifera",
    "Viburnam, Miscellaneous": "Viburnam",
    "Walnut, Black": "Juglans nigra",
    "Willow, Miscellaneous": "Salix spp",
    "Yellowood": "Cladastris lutea",
    "Zelkova": "Zelkova serrata",
}

dropped: Counter[str] = Counter()
named_by_common_name = 0


def clean(value) -> str:
    return " ".join(str(value or "").split())


def parse_name(botanical, common) -> tuple[str | None, str | None]:
    """`(species text, cultivar)` for one row; the cultivar may also be quoted
    in the species text, which the shared rules split off."""
    global named_by_common_name
    value = clean(botanical)
    if value.lower() in UNNAMED:
        value = COMMON_NAMES.get(clean(common), "")
        if not value:
            return UNKNOWN_SPECIES, None
        named_by_common_name += 1
    if value in BOTANICAL_FIXES:
        return BOTANICAL_FIXES[value]
    return value, None


def diameter_inches(value) -> float | None:
    if value is None:
        return None
    number = float(value)
    return cm_to_inches(number) if 0 < number < MAX_DIAMETER_CM else None


def keep(feature: dict) -> bool:
    rec = feature.get("attributes") or {}
    if not clean(rec.get("GlobalID")):
        dropped["no GlobalID"] += 1
        return False
    if clean(rec.get("Botanical")).lower() in NOT_A_TREE:
        dropped["stump, vacant site or hedge"] += 1
        return False
    if clean(rec.get("WarrantyState")).endswith("No Tree Present"):
        dropped["warranty planting with no tree present"] += 1
        return False
    return True


def transform(features: list[dict]) -> pa.Table:
    tree_id, species, cultivar, latitude, longitude, dbh = [], [], [], [], [], []
    for feature in features:
        rec = feature.get("attributes") or {}
        lat, lon = esri_point(feature.get("geometry"))
        name, selection = parse_name(rec.get("Botanical"), rec.get("CommonName"))
        tree_id.append(ID_PREFIX + clean(rec.get("GlobalID")).strip("{}").lower())
        species.append(name)
        cultivar.append(selection)
        latitude.append(lat)
        longitude.append(lon)
        dbh.append(diameter_inches(rec.get("Diameter")))
    n = len(tree_id)
    return pa.table({
        "tree_id": pa.array(tree_id, type=pa.string()),
        "city": pa.array(["CALDN"] * n, type=pa.string()),
        "species": pa.array(species, type=pa.string()),
        "cultivar": pa.array(cultivar, type=pa.string()),
        "plant_date": pa.array([None] * n, type=pa.date32()),
        "latitude": pa.array(latitude, type=pa.float64()),
        "longitude": pa.array(longitude, type=pa.float64()),
        "diameter_at_breast_height": pa.array(dbh, type=pa.float64()),
    })


def tree_info() -> pa.Table:
    pages = iter_features(
        LAYER,
        out_fields=OUT_FIELDS,
        return_geometry=True,
        out_sr=4326,
        extra_params={"geometryPrecision": "7"},
    )
    table = stream_to_table(pages, transform, keep=keep, label="London, ON Forestry")
    print(
        f"London, ON: {named_by_common_name:,} rows named from CommonName; dropped "
        + (", ".join(f"{n:,} ({why})" for why, n in dropped.items()) or "nothing"),
        file=sys.stderr,
    )
    table = validate_coordinates(table, city="London, ON", city_code="CALDN")
    table = enforce_tree_schema(table, city="London, ON", data_source="LONDON_ON_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
