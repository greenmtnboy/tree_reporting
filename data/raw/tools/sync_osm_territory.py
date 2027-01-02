"""Write each city's CITY_TERRITORY into its model's OSM datasource `where`.

Run after editing CITY_TERRITORY (from data/raw):

    uv run --no-project --with pyarrow --with "pytrilogy>=0.3.464" python tools/sync_osm_territory.py

A staged OSM extract keeps the territory it was cut with until its weekly
re-extract, so the city model filters it again on read (shared.ingest.
city_territory_where).  tests/test_city_territory.py fails while a model and
the table disagree.  Pass --check to only report the files that would change.

A town drawn by a polygon (boundaries/{code}.json) is filtered by its
envelope here; the polygon is applied by the extract itself
(shared.ingest.city_territory_where says why).

It writes the file too: a city of a country staged whole
(shared.osm.OSM_COUNTRY_EXTRACTS) reads its country's object, and its own rows
of it, so its `where` names the city as well.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

RAW = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RAW))

from shared.ingest import city_territory, city_territory_where  # noqa: E402
from shared.osm import osm_country, staging_name  # noqa: E402

# The staged parquet's file line, then an optional `where` already written.
_OSM_FILE = re.compile(
    r"(?P<claim>complete where city = '(?P<code>[A-Z]{5})' and [^\n]*\n)"
    r"(?P<file>file `https://storage\.googleapis\.com/trilogy_public_models/duckdb/staging/)"
    r"(?:[a-z]{2}|[a-z]{5})_osm_staging\.parquet`(?:\nwhere [^;]*)?;"
)


def sync(text: str) -> str:
    def write(m: re.Match) -> str:
        code = m.group("code")
        where = city_territory_where(code)
        if osm_country(code):
            own = where if len(city_territory(code)) == 1 else f"({where})"
            where = f"city = '{code}' and {own}"
        return f"{m['claim']}{m['file']}{staging_name(code)}`\nwhere {where};"

    return _OSM_FILE.sub(write, text).replace("import ..boundaries;\n", "")


def city_models() -> list[Path]:
    return sorted(p for p in RAW.glob("*/*_tree_info.preql") if _OSM_FILE.search(p.read_text(encoding="utf-8")))


def main(argv: list[str]) -> int:
    check = "--check" in argv
    changed = []
    for path in city_models():
        text = path.read_text(encoding="utf-8")
        synced = sync(text)
        if synced != text:
            changed.append(path.relative_to(RAW).as_posix())
            if not check:
                path.write_text(synced, encoding="utf-8", newline="\n")
    verb = "out of date" if check else "updated"
    print(f"{len(changed)} file(s) {verb}" + "".join(f"\n  {c}" for c in changed))
    return 1 if check and changed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
