"""Write the latitude bands of every city too large to build in one job.

A city whose dedup spills more than its worker's scratch disk holds (9.9
million rows did; six million do not) is cut along the map's own grid: its
manifest names the z12 block rows that start each band after the first
(`block_rows = [1564, 1567]`, north to south; tools/split_city.py picks them
from the city's tree counts), so a band is whole rows of the blocks the map
publishes, and its cuts are those rows' edges. Its tree model stays the one description
of the city, hand-written like any other, and nothing schedules it; from it
this writes

  raw/{code}/{slug}_band{n}.preql    the model over one band, to its own parquet
  raw/{code}/{slug}_tree_join.preql  the bands read back as one file: the
                                     city's published parquet, which is all
                                     that anything downstream reads

and tools/sync_cities.py writes their jobs: `band{n}-{code}` each, and
`city-{code}` pointing at the join. All of them share the city's cron and the
platform orders them by datasource name.

A band reads `MARGIN` past each cut and keeps the trees whose published
position is inside it, so a tree near a cut meets every row it would have met
in one build, and is published by one band. The outer bands are open-ended.

Run by sync_cities.py; tests/test_bands.py fails while it would write anything.
Edit the city's tree model or its manifest, never a file this writes.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
RAW = TOOLS.parent
sys.path.insert(0, str(TOOLS))

from city_manifest import City, load_all  # noqa: E402

BUCKET = "trilogy_public_models/duckdb/trees"
MARGIN = 0.005  # degrees, some 550 m: far past the largest dedup cell
NOTE = "# Written by tools/sync_bands.py: edit {model} or city.toml, not this.\n"

# A published tree parquet's columns, in the order the city models write them.
# None: tree_common or tree_published_columns declares it.
COLUMNS: dict[str, tuple[str | None, bool]] = {  # name: (type, nullable)
    "tree_id": (None, False), "city": (None, False), "species": (None, False),
    "tree_name": (None, True), "plant_date": (None, True), "diameter_at_breast_height": (None, True),
    "latitude": (None, True), "longitude": (None, True), "submission_photo_url": (None, True),
    "cultivar": (None, True), "crown_width_m": (None, True), "significance": (None, True),
    "significance_source": (None, True), "cluster_id": ("string", False), "merged_sources": ("string", False),
    "merged_tree_ids": ("string", True), "reported_missing": ("bool", False), "data_source": (None, False),
}


def replace_once(text: str, old: str, new: str, what: str, times: int = 1) -> str:
    if text.count(old) != times:
        raise ValueError(f"sync_bands: expected {times} x {what}, found {text.count(old)}")
    return text.replace(old, new)


def limits(city: City, n: int) -> tuple[float | None, float | None]:
    """Band n's southern and northern cut; None at the city's own edge."""
    cuts = [None, *city.bands, None]
    return cuts[n - 1], cuts[n]


def between(column: str, low: float | None, high: float | None, margin: float = 0.0) -> str:
    # What a band reads is rounded outward; what it keeps is the block row's exact edge.
    terms = []
    if low is not None:
        terms.append(f"{column} >= {round(low - margin, 4) if margin else low}")
    if high is not None:
        terms.append(f"{column} < {round(high + margin, 4) if margin else high}")
    return " and ".join(terms)


def band(city: City, text: str, n: int) -> str:
    lc, low, high = city.lc, *limits(city, n)
    reads = between("raw_latitude", low, high, MARGIN)
    sources = text.count("root partial datasource ")
    inventory = f"where city = '{city.code}';"
    text = replace_once(text, inventory, f"where city = '{city.code}' and {reads};", inventory, text.count(inventory))
    text, osm = re.subn(r"^where \((raw_latitude >= .*)\);$", rf"where (\1) and {reads};", text, flags=re.M)
    if text.count(f" and {reads};") != sources or osm != 1:
        raise ValueError(f"sync_bands: {city.code} has a source this does not know how to cut by latitude")
    text = replace_once(text, f"partial datasource {city.slug}_tree_info extends",
                        f"partial datasource {city.slug}_band{n}_tree_info extends", "the target's name")
    text = replace_once(text, f"{lc}_tree_info_v{{data_version}}", f"{lc}_tree_info_band{n}_v{{data_version}}",
                        "the target's path", 2)
    text = replace_once(text, f"freshness by {lc}_published_data_updated_through",
                        f"where {between('latitude', low, high)}\nfreshness by {lc}_published_data_updated_through",
                        "the target's freshness")
    return f"# Latitude band {n} of {len(city.bands) + 1} of {city.name}.\n" \
        + NOTE.format(model=f"{city.slug}_tree_info.preql") + "\n" + text


def join(city: City) -> str:
    lc, slug, numbers = city.lc, city.slug, range(1, len(city.bands) + 2)
    url = f"https://storage.googleapis.com/{BUCKET}/{lc}_tree_info"
    declared = "".join(f"property tree_id.{c} {t};\n" for c, (t, _) in COLUMNS.items() if t)
    reads = "".join(f"    {c}: {'?' if null else ''}{c},\n" for c, (_, null) in COLUMNS.items())
    writes = "".join(f"    {'?' if null else ''}{c},\n" for c, (_, null) in COLUMNS.items())
    files = ",\n".join(f"    f`{url}_band{n}_v{{data_version}}.parquet`" for n in numbers)
    edges = "\n".join(f"""key {lc}_band{n}_row string;
root datasource {slug}_band{n}_tree_info (
    tree_id: {lc}_band{n}_row,
)
grain ({lc}_band{n}_row)
file f`{url}_band{n}_v{{data_version}}.parquet`;
""" for n in numbers)
    return f"""# {city.name}'s published parquet, joined from its {len(numbers)} latitude bands.
{NOTE.format(model=f"{slug}_tree_info.preql")}
import ..tree_published_columns;

{declared}property <*>.{lc}_bands_published_through datetime; # when the newest band's parquet was published

root datasource {lc}_band_files (
    data_updated_through: {lc}_bands_published_through
)
file `../band_probe.py`('{city.code}:{len(numbers)}');

root datasource {lc}_bands (
{reads})
grain (tree_id)
file [
{files}
];

# Nothing selects these. A root named like a band job's output is the edge the
# platform orders the tick by: this job runs after its bands.
{edges}
# A city's rows are in exactly one band, so this is a read and a write. A tree
# two bands both publish is refused by the grain, until the next tick rebuilds both.
datasource {slug}_tree_info (
{writes}    {lc}_published_data_updated_through: {lc}_bands_published_through,
)
grain (tree_id)
file f`{url}_v{{data_version}}.parquet`:f`gcs://{BUCKET}/{lc}_tree_info_v{{data_version}}.parquet`
freshness by {lc}_bands_published_through
assert @kept(tree_id, 0.75);
"""


def planned() -> dict[Path, str]:
    """Every file this writes, with the content it should have."""
    files: dict[Path, str] = {}
    for city in load_all():
        if not city.bands:
            continue
        here = city.path.parent
        text = (here / f"{city.slug}_tree_info.preql").read_text(encoding="utf-8")
        for n in range(1, len(city.bands) + 2):
            files[here / f"{city.slug}_band{n}.preql"] = band(city, text, n)
        files[here / f"{city.slug}_tree_join.preql"] = join(city)
    return files


def leftovers(files: dict[Path, str]) -> list[Path]:
    """Bands of a city that now has fewer, or none."""
    found = [*RAW.glob("*/*_band[0-9]*.preql"), *RAW.glob("*/*_tree_join.preql")]
    return sorted(p for p in found if p not in files)


def main(argv: list[str]) -> int:
    files = planned()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    gone = leftovers(files)
    for p in stale + gone:
        print(f"{'would change' if '--check' in argv else 'changed'} {p.relative_to(RAW)}")
        if "--check" not in argv:
            p.unlink() if p in gone else p.write_text(files[p], encoding="utf-8", newline="\n")
    return 1 if "--check" in argv and (stale or gone) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
