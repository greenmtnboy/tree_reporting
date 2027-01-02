"""Write the LIDAR staging models and their jobs (docs/TREE_HEIGHT.md).

From the registries in shared/canopy.py this writes, in data/canopy_staging/:

  lidar/{survey}_chm_{nn}.preql   one per batch of a point-cloud survey's
                                  tiles: its canopy height cells, published to
                                  staging/lidar/{survey}_chm_{nn}.parquet
  {code}_lidar_segment_staging.preql
                                  one per owner: its segment table, every
                                  survey's segments, published to
                                  staging/{code}_lidar_segments.parquet
  {code}_canopy_staging.preql     one per owner with a lookup survey: its
                                  height lookup, the
                                  segments of its lookup surveys on the snap
                                  grid, published to staging/{code}_canopy_height.parquet

and the jobs between the `sync_canopy: jobs` markers in trilogy.toml:
`lidar-chm-{survey}-{nn}`, `lidar-segments-{code}` and `canopy-{code}`, all
fired by hand in that order (the surveys are one-off flights; a stage refuses an input staged
before its own watermark).  Each model names the datasources it reads by the
names their jobs write, so the platform can order them.

    cd data/raw && uv run tools/sync_canopy.py [--check]

tests/test_tree_height.py fails while it would write anything.
"""

from __future__ import annotations

import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent
RAW = TOOLS.parent
DATA = RAW.parent
sys.path.insert(0, str(RAW))

from shared.canopy import (  # noqa: E402
    CANOPY_STAGED_WITH,
    canopy_owners,
    chm_staging_name,
    segment_staging_name,
    height_staging_name,
    lookup_owners,
    lookup_sources,
    owner_layers,
    owner_point_clouds,
)
from shared.ingest import STAGING_BASE_URL, STAGING_GCS_PREFIX  # noqa: E402

STAGING = DATA / "canopy_staging"
LIDAR = STAGING / "lidar"
TOML = DATA / "trilogy.toml"
JOBS_MARKERS = ("# >>> sync_canopy: jobs\n", "# <<< sync_canopy: jobs\n")
NOTE = "# Written by tools/sync_canopy.py: edit raw/shared/canopy.py, not this.\n"

# A batch is ~40 tiles of a few hundred MB, each downloaded, read and dropped:
# ~8 s of reading a tile, the rest the download.  Its cells (18 bytes each,
# 0.7M a tile in Amsterdam, 2M in DC's forests) are held until the write.
LIDAR_TIMEOUT = 7200
LIDAR_MEMORY = 4096
# The segments: DC's 1.4M published segments page at 2,000 a request, and
# growing a point cloud's takes ~3 s a square kilometre.
SEGMENTS_TIMEOUT = 7200
SEGMENTS_MEMORY = {"USLAX": 8192}  # 10M points, four times the next largest table
SEGMENTS_MEMORY_DEFAULT = 4096
# The lookup rasterises every segment onto the ~2 m grid: Boston's 6.4M cells.
CANOPY_TIMEOUT = 3600
# LA's table is held whole for the write: about 36M cells against
# Amsterdam's 18M (an estimate; trim after the first build).
CANOPY_MEMORY = {"USBOS": 3072, "USLAX": 14336}
CANOPY_MEMORY_DEFAULT = 6144


def published(name: str) -> str:
    return f"file `{STAGING_BASE_URL}/{name}`:`{STAGING_GCS_PREFIX.replace('gs://', 'gcs://')}/{name}`"


def chm_datasource(label: str, batch: int) -> str:
    return f"{label.lower()}_chm_{batch:02d}"


def segments_datasource(code: str) -> str:
    return f"{code.lower()}_lidar_segments"


def batch_model(label: str, batch: int, batches: int) -> str:
    name = chm_datasource(label, batch)
    return f"""# {label}'s canopy height cells, batch {batch + 1} of {batches}: a strip of its
# tiles, each downloaded, read and dropped (raw/shared/point_clouds.py).
{NOTE}
import ..lidar_common;

root datasource {label.lower()}_staged (
    data_updated_through: lidar_staged_through
)
file `../lidar_staged_through.py`('{label}');

root datasource {name}_rows (
    cell: lidar_cell,
    window: lidar_window,
    chm_dm: lidar_chm_dm,
)
grain (lidar_cell)
file `../lidar_chm.py`('{label}', {batch});

datasource {name} (
    cell: lidar_cell,
    window: lidar_window,
    chm_dm: lidar_chm_dm,
    staged_through: lidar_staged_through,
)
grain (lidar_cell)
{published(chm_staging_name(label, batch))}
freshness by lidar_staged_through
order by lidar_window asc, lidar_cell asc
storage (row_group_size = 131072);
"""


def segment_model(code: str) -> str:
    lc = code.lower()
    surveys = [layer.label for layer in owner_layers(code)] + [s.label for s in owner_point_clouds(code)]
    edges = "".join(f"""
key {lc}_{chm_datasource(s.label, b)}_row bigint;
root datasource {chm_datasource(s.label, b)} (
    cell: {lc}_{chm_datasource(s.label, b)}_row,
)
grain ({lc}_{chm_datasource(s.label, b)}_row)
file `{STAGING_BASE_URL}/{chm_staging_name(s.label, b)}`;
""" for s in owner_point_clouds(code) for b in range(s.batches))
    return f"""# {code}'s LIDAR segment table: every segment of {", ".join(surveys)},
# one shape whatever the survey published (raw/shared/canopy.py, "The LIDAR
# segment import"), run by the `lidar-segments-{lc}` [[cloud.job]] in ../trilogy.toml.
{NOTE}
import staging_common;
{edges}
root datasource {lc}_segment_rows (
    city: segment_city,
    segment_id: segment_id,
    segment_source: segment_source,
    survey_year: segment_survey_year,
    latitude: segment_latitude,
    longitude: segment_longitude,
    height_m: segment_height_m,
    radius_m: segment_radius_m,
)
grain (segment_id)
file `./segment_rows.py`
where segment_city = '{code}';

datasource {segments_datasource(code)} (
    city: segment_city,
    segment_id: segment_id,
    segment_source: segment_source,
    survey_year: segment_survey_year,
    latitude: segment_latitude,
    longitude: segment_longitude,
    height_m: segment_height_m,
    radius_m: segment_radius_m,
    canopy_staged_through: canopy_staged_through,
)
grain (segment_id)
{published(segment_staging_name(code))}
freshness by canopy_staged_through
order by segment_latitude asc, segment_longitude asc
storage (row_group_size = 65536);
"""


def canopy_model(code: str) -> str:
    lc = code.lower()
    covers = sorted(c for c, owner in CANOPY_STAGED_WITH.items() if owner == code)
    covered = f"; it also serves {', '.join(covers)}" if covers else ""
    return f"""# {code}'s LIDAR canopy-height lookup: its segment table's lookup surveys
# ({", ".join(lookup_sources(code))}) rasterised onto the position grid{covered}.
# Run by the `canopy-{lc}` [[cloud.job]] in ../trilogy.toml, after lidar-segments-{lc}.
{NOTE}
import staging_common;

key {lc}_lidar_segments_row string;
root datasource {segments_datasource(code)} (
    segment_id: {lc}_lidar_segments_row,
)
grain ({lc}_lidar_segments_row)
file `{STAGING_BASE_URL}/{segment_staging_name(code)}`;

root datasource {lc}_canopy_height_rows (
    canopy_cell: canopy_cell,
    city: city,
    canopy_crown_id: canopy_crown_id,
    canopy_height_m: canopy_height_m,
    canopy_crown_radius_m: canopy_crown_radius_m,
    canopy_source: canopy_source,
)
grain (canopy_cell)
file `./canopy_height_rows.py`
where city = '{code}';

datasource {lc}_canopy_height (
    canopy_cell,
    city,
    canopy_crown_id,
    canopy_height_m,
    canopy_crown_radius_m,
    canopy_source,
    canopy_staged_through,
)
grain (canopy_cell)
{published(height_staging_name(code))}
freshness by canopy_staged_through;
"""


def job(key: str, entrypoint: str, timeout: int, memory: int) -> str:
    return f"""[[cloud.job]]
key = "{key}"
name = "urban-tree-{key}"
entrypoint = "{entrypoint}"
operation = "refresh"
timeout_seconds = {timeout}
memory_mb = {memory}

"""


def jobs_block() -> str:
    out = [JOBS_MARKERS[0], """# By hand, in order: a survey's lidar-chm batches, then each owner's
# lidar-segments, then its canopy lookup.  No cron: the surveys are one-off flights, and their
# watermarks in raw/shared/canopy.py are moved by hand.

"""]
    for code in canopy_owners():
        lc = code.lower()
        for survey in owner_point_clouds(code):
            for b in range(survey.batches):
                key = f"lidar-chm-{survey.label.lower().replace('_', '-')}-{b:02d}"
                out.append(job(key, f"canopy_staging/lidar/{chm_datasource(survey.label, b)}.preql",
                               LIDAR_TIMEOUT, LIDAR_MEMORY))
        out.append(job(f"lidar-segments-{lc}", f"canopy_staging/{lc}_lidar_segment_staging.preql", SEGMENTS_TIMEOUT,
                       SEGMENTS_MEMORY.get(code, SEGMENTS_MEMORY_DEFAULT)))
        if code in lookup_owners():
            out.append(job(f"canopy-{lc}", f"canopy_staging/{lc}_canopy_staging.preql", CANOPY_TIMEOUT,
                           CANOPY_MEMORY.get(code, CANOPY_MEMORY_DEFAULT)))
    out.append(JOBS_MARKERS[1])
    return "".join(out)


def planned() -> dict[Path, str]:
    files: dict[Path, str] = {}
    for code in canopy_owners():
        for survey in owner_point_clouds(code):
            for b in range(survey.batches):
                files[LIDAR / f"{chm_datasource(survey.label, b)}.preql"] = batch_model(survey.label, b, survey.batches)
        files[STAGING / f"{code.lower()}_lidar_segment_staging.preql"] = segment_model(code)
        if code in lookup_owners():
            files[STAGING / f"{code.lower()}_canopy_staging.preql"] = canopy_model(code)
    toml = TOML.read_text(encoding="utf-8")
    start, end = toml.index(JOBS_MARKERS[0]), toml.index(JOBS_MARKERS[1]) + len(JOBS_MARKERS[1])
    files[TOML] = toml[:start] + jobs_block() + toml[end:]
    return files


def leftovers(files: dict[Path, str]) -> list[Path]:
    found = [*LIDAR.glob("*.preql"), *STAGING.glob("*_lidar_segment_staging.preql"), *STAGING.glob("*_canopy_staging.preql")]
    return sorted(p for p in found if p not in files)


def main(argv: list[str]) -> int:
    files = planned()
    stale = [p for p, text in files.items() if not p.exists() or p.read_text(encoding="utf-8") != text]
    gone = leftovers(files)
    for p in stale + gone:
        print(f"{'would change' if '--check' in argv else 'changed'} {p.relative_to(DATA)}")
    if "--check" not in argv:
        LIDAR.mkdir(exist_ok=True)
        for p in stale:
            p.write_text(files[p], encoding="utf-8", newline="\n")
        for p in gone:
            p.unlink()
    return 1 if "--check" in argv and (stale or gone) else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
