"""What the Dutch municipal tree registers have in common.

NOT a uv inline script -- a regular importable module, like `shared.ingest`.

Dutch councils keep their trees in one of a few asset systems (GBI, Geovisia,
Obsurv) and export much the same columns: a scientific name with a quoted
cultivar, a planting year, a trunk-diameter class and a register number.  The
first dozen Dutch cities each read those in their own script.  This is the
reading the eleven wired in December 2026 share, so a city's script says only
where its layer is, what its columns are called and which rows are not trees.

    def read(attrs, register):
        if attrs["TYPE"] == "Stobbe":
            return register.drop("stump")
        name, cultivar = parse_name(attrs["SOORTNAAM"])
        return Tree(number=attrs["OBJECTNUMMER"], species=name, cultivar=cultivar,
                    dbh_cm=DIAMETER(attrs["STAMDIAMETERKLASSE"]))

    publish(read, city="Hilversum", city_code="NLHVS",
            data_source="HILVERSUM_OPENDATA", prefix="hilversum", layer=LAYER,
            fields="...", classes=(DIAMETER,))
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone

import pyarrow as pa
from trilogy.io import run

from shared.ingest import (
    UNKNOWN_SPECIES,
    cm_to_inches,
    coordinate_tree_id,
    drop_stacked_coordinates,
    enforce_tree_schema,
    parse_plant_date_year,
    validate_coordinates,
)
from shared.platforms.arcgis import (
    FeatureLayer,
    esri_point,
    feature_count,
    iter_features,
    layer_metadata,
)

# ---------------------------------------------------------------------------
# Names
# ---------------------------------------------------------------------------

# Values of a species column that name no taxon: "unknown", "to be
# determined", "not recorded", "cannot be judged", "do know, see remark",
# "mixed planting".
UNIDENTIFIED = frozenset({
    "-", "?", "onbekend", "nader te bepalen", "niet bepaald", "niet bekend",
    "niet opgenomen", "niet te beoordelen", "weet niet", "boom ntb",
    "weet wel, zie opmerking", "conifeer", "cypres", "diverse beplanting",
    "aaa onbekend bert", "bomengroep", "coniferae", "diversen", "fruitbomen",
    "fruitboom", "geen waarde", "kastanje", "kerstboom", "maylante",
    "niet aanwezig", "niet in lijst", "niet ingevuld", "nog te bepalen", "nvt",
    "onbekende boom", "overig cq onbekend", "pocacad",
})

QUOTES = "'\"‘’“”`´"
RANKS = frozenset({
    "var", "subsp", "subs", "sups", "ssp", "spp", "f", "subspecies", "spec", "sp",
    "species",
})
# Words that stand where an epithet would and name none: "hybrid", "cultivar",
# "eating (variety)", "fruit", "pollard", "espalier lime".
NOT_AN_EPITHET = frozenset({
    "consumptie", "cultivar", "fruit", "hybride", "hybriden", "knot", "leilinde",
})
PLACEHOLDER_CULTIVARS = frozenset({"cv", "cv.", "onbekend"})

# Epithets some registers type with a capital.  Any other capitalised word
# after the genus is a cultivar or trade name written without its quotes
# (`Ulmus Nanguen`, `Betula pendula Obelisk`), which lower-casing would turn
# into a species that does not exist.
CAPITALISED_EPITHETS = frozenset({
    "alba", "angustifolia", "betulus", "breweriana", "campestre", "euchlora",
    "kobus", "laevis", "orientalis", "palmatum", "platanoides", "sylvatica",
    "sylvestris", "xanthoxyloides",
})

# Species text as the registers write it -> what it means, for the slips that
# are theirs: a hybrid mark left out, an epithet of the wrong gender, a trade
# name in lower case where the epithet belongs.  A misspelling any city could
# make is in `SPECIES_MISSPELLINGS` instead.  (species, cultivar or None.)
REGISTER_NAMES: dict[str, tuple[str, str | None]] = {
    "Abies grandiflora": ("Abies", None),
    "Abies zilverspar": ("Abies", None),  # Dutch for "silver fir"
    "Acer freemanii autumn": ("Acer x freemanii", "Autumn Blaze"),
    "Acer fremanii": ("Acer x freemanii", None),
    "Acer warrenred": ("Acer", None),  # the trade name of 'Pacific Sunset'
    "Almelanchier lamarckii": ("Amelanchier lamarckii", None),
    "Aurocaria aurocana": ("Araucaria araucana", None),
    "Berk": ("Betula", None),
    "Cercidiphyllum canadensis": ("Cercidiphyllum", None),
    "Chamaecyparis squarosa": ("Chamaecyparis pisifera", "Squarrosa"),
    "Chamaecyparis x lawsonia": ("Chamaecyparis lawsoniana", None),
    "Chitalpa tasketensis": ("Chitalpa tashkentensis", None),
    "Craetaegus submollis": ("Crataegus submollis", None),
    "Crataegus crus galli": ("Crataegus crus-galli", None),
    "Crataegus oxycantha": ("Crataegus laevigata", None),
    "Crataegus x persimillis": ("Crataegus persimilis", None),
    "Esdoorn": ("Acer", None),
    "Fraxinus jaspidea": ("Fraxinus excelsior", "Jaspidea"),
    "Ilex altaclerensis": ("Ilex x altaclerensis", None),
    "Ilex koehneana": ("Ilex x koehneana", None),
    "Juglans ailanthifolia": ("Juglans ailantifolia", None),
    "Koelreuteria ammoreuse": ("Koelreuteria", None),
    "Koelreuteria integrifolia": ("Koelreuteria bipinnata", None),
    "Leibeuk": ("Fagus sylvatica", None),  # an espaliered beech
    "Leilinde": ("Tilia", None),
    "Magnolia galaxy": ("Magnolia", "Galaxy"),
    "Magnolia grandidentata": ("Magnolia", None),
    "Magnolia heaven scent": ("Magnolia", "Heaven Scent"),
    "Magnolia loebnerii": ("Magnolia x loebneri", None),
    "Magnolia spectrum": ("Magnolia", "Spectrum"),
    "Magnolia susan": ("Magnolia", "Susan"),
    "Malus adams": ("Malus", "Adams"),
    "Malus adirondack": ("Malus", "Adirondack"),
    "Malus micromalus": ("Malus x micromalus", None),
    "Malus royal raindrop": ("Malus", "Royal Raindrops"),
    "Malus slogan": ("Malus", "Slogan"),
    "Photinia villoosa": ("Photinia villosa", None),
    "Prunus accolade": ("Prunus", "Accolade"),
    "Prunus cordata": ("Prunus", None),
    "Prunus emines": ("Prunus x eminens", None),
    "Prunus hillerii": ("Prunus x hillieri", None),
    "Prunus kiku shidare zakura": ("Prunus", "Kiku-shidare-zakura"),
    "Prunus pandora": ("Prunus", "Pandora"),
    "Prunus the": ("Prunus", "The Bride"),
    "Prunus umineko": ("Prunus", "Umineko"),
    "Prunus thuringiata": ("Prunus", None),
    "Pyrus conference": ("Pyrus communis", "Conference"),
    "Quercus ludoviciana": ("Quercus x ludoviciana", None),
    "Quercus macon": ("Quercus", "Macon"),
    "Robinia slavinii": ("Robinia x slavinii", None),
    "Salix embryophyta": ("Salix", None),
    "Salix sepulcralis tristis": ("Salix x sepulcralis", "Tristis"),
    "Salix sepulcralis": ("Salix x sepulcralis", None),
    "Sorbus dodong": ("Sorbus", "Dodong"),
    "Sorbus x intermedia": ("Sorbus intermedia", None),
    "Tsuga menziesii": ("Pseudotsuga menziesii", None),
    "Sorbus incana": ("Sorbus", None),  # a trade name; no such species in Kew's list
    "Ulmus campestre": ("Ulmus", None),
    "Ulmus dodens": ("Ulmus", "Dodoens"),
    "Ulmus frontier": ("Ulmus", "Frontier"),
    "Ulmus lobel": ("Ulmus", "Lobel"),
    "Ulmus rebona": ("Ulmus", "Rebona"),
    "Ulmus resista": ("Ulmus", None),  # the trade name of a series of elms
    "Ulmus sapporo autumn gold": ("Ulmus", "Sapporo Autumn Gold"),
    "Ulmus vada": ("Ulmus", "Vada"),
}

_TRAILING_NOTE = re.compile(r"\s*\([^()]*\)?\s*$")
# `Tilia xeuropaea`: the hybrid mark run into the epithet.  `xanthoxyloides`
# and its kin are epithets that begin with an x.
_JOINED_MARK = re.compile(r"\bx(?!anth|ylo)(?=[a-z]{4,})")


def parse_name(raw: str | None, fixes: dict[str, str] | None = None) -> tuple[str, str | None]:
    """`(species text, cultivar)` from one register value.

    The text still goes through `enforce_tree_schema`, which reduces it to
    the accepted binomial.  *fixes* maps whole values (whitespace collapsed)
    that no rule reads: a fruit variety's bare name, a misspelt genus.

    The cultivar runs from the first quote to the last, so `'Westhof's
    Glorie'` survives its apostrophe.  `(sierappel)`, `(groep van 5)` and the
    like are notes, `cv.` says only that the cultivar is unrecorded, and a
    word in capitals (`RED SUNSET`) is a trade name.
    """
    text = " ".join((raw or "").split())
    text = (fixes or {}).get(text, text)
    if not text or text.lower() in UNIDENTIFIED:
        return UNKNOWN_SPECIES, None
    text = text.replace("(x)", "x").replace("×", "x ")

    cultivar = None
    head = text
    at = [i for i, ch in enumerate(text) if ch in QUOTES]
    if at:
        first, last = at[0], at[-1]
        head = text[:first]
        inner = text[first + 1 : last] if last > first else text[first + 1 :]
        inner = " ".join(_TRAILING_NOTE.sub("", inner).split()).strip(" -")
        if inner.lower() not in PLACEHOLDER_CULTIVARS and any(c.isalpha() for c in inner):
            cultivar = inner[:1].upper() + inner[1:]

    # `Platanus acerifolia / x hispanica`: two names for one tree; the first.
    head = head.split(" / ")[0]
    words = _JOINED_MARK.sub("x ", _TRAILING_NOTE.sub("", head)).replace(".", ". ").split()
    if not words:
        return UNKNOWN_SPECIES, cultivar
    name = [words[0].capitalize()]
    for i, word in enumerate(words[1:], start=1):
        if word.lower() == "x":
            name.append("x")
            continue
        if len(word) > 2 and word.isupper():
            continue
        bare = word.strip(".()").lower()
        if bare in RANKS or bare in NOT_AN_EPITHET or word.lower() in PLACEHOLDER_CULTIVARS:
            break
        if any(c.isdigit() for c in word):
            break
        if word[0].isupper() and not (len(name) == 1 and word.lower() in CAPITALISED_EPITHETS):
            cultivar = cultivar or " ".join(words[i:])
            break
        name.append(word.lower())
    text = " ".join(name)
    if text in REGISTER_NAMES:
        text, selection = REGISTER_NAMES[text]
        cultivar = cultivar or selection
    return text, cultivar


# ---------------------------------------------------------------------------
# Years and classes
# ---------------------------------------------------------------------------

EARLIEST_YEAR = 1500
_SEASON = re.compile(r"^(\d{4})\s*-\s*(\d{4})$")


def planting_date(value) -> date | None:
    """1 January of a planting year (`1980`, `'1980'`, `1980.0`, `0` for none).

    A planting season (`2013-2014`) runs from November to March, so it is its
    second year; a longer span is its middle.
    """
    text = str(value if value is not None else "").strip()
    if m := _SEASON.match(text):
        return parse_plant_date_year((int(m.group(1)) + int(m.group(2)) + 1) // 2)
    try:
        year = int(float(text))
    except ValueError:
        return None
    # Hollands Kroon writes 1 for an unknown year.
    return parse_plant_date_year(year) if year >= EARLIEST_YEAR else None


def planted_at_age(age, surveyed: int) -> date | None:
    """The planting year of a tree recorded by its age (`56`, `56 jaar`) in *surveyed*."""
    m = re.match(r"\s*(\d+)(?:\.0)?\s*(?:jaar)?\s*$", str(age if age is not None else ""))
    return planting_date(surveyed - int(m.group(1))) if m else None


_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")
_OPEN_BELOW = re.compile(r"^(?:<|tot\b)", re.IGNORECASE)
_OPEN_ABOVE = re.compile(r"^(?:>|≥)|\ben (?:hoger|groter)\b", re.IGNORECASE)

# "Not (fully) assessable", "not determined", "not applicable", "unknown".
NO_CLASS = frozenset({
    "", "-", "onbekend", "niet aanwezig", "niet bepaald", "niet opgenomen",
    "niet te beoordelen", "niet (volledig) te beoordelen", "n.v.t.",
    "niet ingevuld", "n.v.t. (boom niet aanwezig)",
})


class ClassReader:
    """A size-class column read as class midpoints, in centimetres (or as given).

    Reads the registers' spellings of one thing: `30 - 50`, `20 tot 30 cm.`,
    `0,25 - 0,50 m`, `< 20`, `tot 0,2 m.`, `> 100`, `1,5 m. en groter`.  A
    class open below is half its bound and one open above 1.1 times it, as
    in the other Dutch cities.  *scale* turns the column's unit into the
    published one (100 for a trunk class in metres).

    Text it cannot read is counted, and `check` refuses to publish when that
    is more than 1% of rows: the register has changed its classes.
    """

    MAX_UNREAD = 0.01

    def __init__(self, column: str, *, scale: float = 1.0) -> None:
        self.column = column
        self.scale = scale
        self.read = 0
        self.unread: Counter[str] = Counter()

    def __call__(self, value: str | None) -> float | None:
        self.read += 1
        text = " ".join((value or "").split())
        # Zwolle letters its crown classes: `c. 6 - 10 m`.
        text = re.sub(r"^[a-z]\.\s+", "", text)
        if text.lower() in NO_CLASS:
            return None
        bounds = [float(n.replace(",", ".")) for n in _NUMBER.findall(text)]
        if len(bounds) == 2 and bounds[0] < bounds[1]:
            return self.scale * (bounds[0] + bounds[1]) / 2
        if len(bounds) == 1 and _OPEN_BELOW.search(text):
            return self.scale * bounds[0] / 2
        if len(bounds) == 1 and _OPEN_ABOVE.search(text):
            return self.scale * bounds[0] * 1.1
        self.unread[text] += 1
        return None

    def check(self, city: str) -> None:
        count = sum(self.unread.values())
        if not count:
            return
        share = count / max(self.read, 1)
        detail = f"{city} `{self.column}`: {count} unreadable class(es), {share:.2%}: {self.unread.most_common(8)}"
        print(detail, file=sys.stderr)
        if share > self.MAX_UNREAD:
            raise RuntimeError(f"{detail}; the register has changed the column")


_IN_METRES = re.compile(r"\bm\b")


class TrunkReader(ClassReader):
    """A trunk class whose rows mix metres and centimetres, in centimetres.

    Two systems' classes in one column: `0,3 tot 0,5 m.` beside `31-50 cm`.
    """

    def __call__(self, value: str | None) -> float | None:
        got = super().__call__(value)
        return got * 100 if got is not None and _IN_METRES.search(value or "") else got


# Wider than any tree in the country: a year or a circumference in millimetres
# typed into the diameter column.
MAX_DIAMETER_CM = 300.0


def measured_cm(value) -> float | None:
    """A diameter typed as a number of centimetres; 0 and the absurd are none."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if 0 < number <= MAX_DIAMETER_CM else None


# ---------------------------------------------------------------------------
# The ingest
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Tree:
    """One register row, as a city's `read` hands it over."""

    number: str | int | None
    species: str | None
    cultivar: str | None = None
    planted: date | None = None
    dbh_cm: float | None = None
    crown_m: float | None = None
    height_m: float | None = None  # a recorded height in metres, never a band


@dataclass
class Register:
    """Counts the rows a city's `read` turns away, by reason."""

    dropped: Counter[str] = field(default_factory=Counter)

    def drop(self, reason: str) -> None:
        self.dropped[reason] += 1


def layer_rows(
    layer: FeatureLayer, fields: str, where: str = "1=1", order_by: str = "OBJECTID"
) -> Iterable[tuple[dict, float | None, float | None]]:
    """`(attributes, latitude, longitude)` for every feature of an ArcGIS layer."""
    for page in iter_features(
        layer, out_fields=fields, where=where, return_geometry=True, out_sr=4326, order_by=order_by
    ):
        for feature in page:
            latitude, longitude = esri_point(feature.get("geometry"))
            yield feature.get("attributes") or {}, latitude, longitude


def build_table(
    rows: Iterable[tuple[dict, float | None, float | None]],
    read: Callable[[dict, Register], Tree | None],
    *,
    city: str,
    city_code: str,
    prefix: str,
    placed_ids: bool = False,
) -> pa.Table:
    """The canonical columns for one register, before the schema is enforced.

    The id is `{prefix}-{number}`.  A row without a number is dropped with a
    count; with *placed_ids* a row whose number is missing **or repeated** is
    keyed on its position instead (`coordinate_tree_id`), and rows stacked on
    one point are resolved by `drop_stacked_coordinates`.  Either way a
    number two rows share never reaches the schema's grain check as a tree.
    """
    register = Register()
    trees: list[tuple[Tree, float | None, float | None]] = []
    seen = 0
    for attrs, latitude, longitude in rows:
        seen += 1
        tree = read(attrs, register)
        if tree is None:
            continue
        if placed_ids and (latitude is None or longitude is None):
            register.drop("no position to key on")
            continue
        trees.append((tree, latitude, longitude))
    if not trees:
        raise RuntimeError(f"{city}: the register produced no trees ({seen} rows read)")

    numbers = Counter(tree.number for tree, _, _ in trees)
    ids: list[str] = []
    kept: list[tuple[Tree, float | None, float | None]] = []
    placed = 0
    for row in trees:
        tree, latitude, longitude = row
        if placed_ids and (tree.number is None or numbers[tree.number] > 1):
            ids.append(coordinate_tree_id(prefix, longitude, latitude))
            placed += 1
        elif tree.number is None:
            register.drop("no register number")
            continue
        else:
            ids.append(f"{prefix}-{tree.number}")
        kept.append(row)

    print(
        f"{city}: {len(kept)} of {seen} rows"
        + (f", {placed} keyed on position" if placed else "")
        + "".join(f"; dropped {n} ({why})" for why, n in register.dropped.most_common()),
        file=sys.stderr,
    )
    n = len(kept)
    table = pa.table({
        "tree_id": pa.array(ids, type=pa.string()),
        "city": pa.array([city_code] * n, type=pa.string()),
        "species": pa.array([t.species or UNKNOWN_SPECIES for t, _, _ in kept], type=pa.string()),
        "cultivar": pa.array([t.cultivar for t, _, _ in kept], type=pa.string()),
        "plant_date": pa.array([t.planted for t, _, _ in kept], type=pa.date32()),
        "latitude": pa.array([lat for _, lat, _ in kept], type=pa.float64()),
        "longitude": pa.array([lon for _, _, lon in kept], type=pa.float64()),
        "diameter_at_breast_height": pa.array(
            [cm_to_inches(t.dbh_cm) if t.dbh_cm else None for t, _, _ in kept], type=pa.float64()
        ),
        "crown_width_m": pa.array([t.crown_m for t, _, _ in kept], type=pa.float64()),
        "recorded_height_m": pa.array([t.height_m for t, _, _ in kept], type=pa.float64()),
    })
    if placed_ids:
        table = drop_stacked_coordinates(
            table, label=city, identical=("species", "diameter_at_breast_height")
        )
    return table


def publish(read: Callable[[dict, Register], Tree | None], **kwargs) -> None:
    """Serve `register_table` as this script's `trilogy.io` source, and exit.

    Wrapped in a lambda, not a partial: `run` binds a source's parameters named
    for contract fields, and `register_table` has an `order_by`.
    """
    raise SystemExit(run(lambda: register_table(read, **kwargs)))


def register_table(
    read: Callable[[dict, Register], Tree | None],
    *,
    city: str,
    city_code: str,
    data_source: str,
    prefix: str,
    layer: FeatureLayer | None = None,
    fields: str = "*",
    where: str = "1=1",
    order_by: str = "OBJECTID",
    rows: Iterable[tuple[dict, float | None, float | None]] | None = None,
    classes: tuple[ClassReader, ...] = (),
    placed_ids: bool = False,
) -> pa.Table:
    """Read a register and map it with *read*: one city's published trees."""
    if rows is None:
        if layer is None:
            raise ValueError("publish needs a layer or rows")
        rows = layer_rows(layer, fields, where, order_by)
    table = build_table(
        rows, read, city=city, city_code=city_code, prefix=prefix, placed_ids=placed_ids
    )
    for reader in classes:
        reader.check(city)
    read_rows = table.num_rows
    table = validate_coordinates(table, city=city, city_code=city_code)
    if table.num_rows < read_rows / 2:
        raise RuntimeError(
            f"{city}: only {table.num_rows} of {read_rows} trees stand inside {city_code}; "
            "the coordinates or the layer have changed"
        )
    return enforce_tree_schema(table, city=city, data_source=data_source)


def start_of_week(layer: FeatureLayer, required_fields: frozenset[str]) -> datetime:
    """Monday 00:00 UTC, once *layer* has answered with the columns an ingest reads.

    The watermark for a server that stamps neither its layer nor its rows
    (Fareham's and Providence's rule).  Not a claim that the register moved:
    it bounds how old the published trees can be.  A layer that lost a column
    or its rows raises; a dead server degrades in `emit_freshness`.
    """
    names = {f.get("name") for f in layer_metadata(layer).get("fields") or []}
    if missing := required_fields - names:
        raise RuntimeError(f"{layer.base} lacks {sorted(missing)} (has {sorted(names)})")
    if feature_count(layer) <= 0:
        raise RuntimeError(f"{layer.base} answers no rows")
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    return today - timedelta(days=today.weekday())
