# Landmarks

Every city has a landmark model, `raw/{code}/{slug}_landmarks.preql`, even
when it yields zero rows; the worker skips a missing parquet at runtime, but
a missing model fails the pipeline and leaves the chat with no geographic
context for the city.

## Schema

| Column | Type | Notes |
|---|---|---|
| `landmark_id` | string | prefixed with the city abbreviation |
| `city` | string | city code |
| `name` | string | |
| `geometry_raw` | string | WKT; a polygon where available, else `POINT(lon lat)` |
| `latitude`, `longitude` | float64 | centroid |

City-specific extras are declared in `landmark_common.preql` next to the
existing per-city blocks. Each city also adds its freshness property to
`landmark_common.preql` (and to the `greatest()` there).

## Sources, in order of preference

1. An official historic-landmark or heritage designation registry (city or
   national). Read live where the portal supports it, unless several cities
   share it: see "Shared registers".
2. A heritage dataset on the same portal as the trees.
3. An OpenStreetMap extract (`historic=*`). **Stage it**: an extract script
   publishes `staging/{code}_landmarks_staging.parquet` and the model reads
   only that object, with the probe emitting the object's publication time.
   Overpass is never called at refresh time.
   A US town the National Register lists nothing in (no row anywhere in its
   box) uses this as its fallback: its ingest calls
   `national_register_table(..., osm_fallback=True)` and its probe is
   `landmarks_probe.py#nrhp_osm`, which stamps the staged object's time when
   the register has none. `tools/osm_landmarks_extract.py CODE ...` stages
   named `historic=*`/`heritage=*` sites inside the town's polygon
   (`shared/osm_landmarks.py`); a town with neither publishes an empty table.
4. A web directory geocoded with Nominatim (1 request/s, no key) into a
   committed `{slug}_landmarks.csv`, published as a staging parquet by an
   uncronned `landmarks-{code}` job (`landmark_staging/{code}_landmarks_staging.preql`,
   `operation = "run"`, `copy into`). Fire it after editing the CSV:
   `trilogy cloud jobs run urban-tree-landmarks-{code} --wait`. It must never
   gain a cron: an unconditional copy moves the staging object's
   `Last-Modified`, which is the city's landmark watermark.

Prefer pattern 4 for any curated CSV; it keeps upload credentials out of
the loop entirely.

## Shared registers

A register many cities read is read from its portal **once**, by one job, and
by the cities from the copy. `register-{name}` (Saturday evening) runs
`register_staging/{name}_register.preql`, which publishes the whole register
as `staging/{name}_register_staging.parquet`: one row per feature, its geometry
and properties as the portal wrote them. `shared/registers.py` reads it.

| Register | Portal | Read through |
|---|---|---|
| `nrhp` | US National Register (National Park Service) | `shared/nrhp.py` |
| `rce` | Dutch rijksmonumenten and municipalities (PDOK) | `shared/rce.py` |
| `geoportail` | Luxembourg's protected buildings (the geoportal), and its addresses (a data.public.lu file) | `shared/inpa.py` |
| `anf` | Luxembourg's national tree layers (ANF, two data.public.lu files), a tree source ninety communes share | `shared/anf.py` |
| `erfgoed` | Flemish designations (Onroerend Erfgoed) | `shared/onroerend_erfgoed.py` |
| `vicmap` | Victorian Heritage Register and council areas | `shared/vicmap.py` |
| `merimee` | France's protected buildings (Ministry of Culture) | `shared/merimee.py` |
| `kreiswesel` | The Kreis Wesel's road trees (KRZN tree WFS `gis:kwes_baum`), a tree source thirteen towns share | `shared/kreis_wesel_trees.py` |
| `pinellas` | Pinellas County's tree inventory (ArcGIS), for its twenty cities | `shared/county_layers.py` |
| `batonrouge` | East Baton Rouge Parish's tree inventory (ArcGIS), for its four cities | `shared/county_layers.py` |
| `sarasota` | Sarasota County's tree inventory (ArcGIS), for its four cities | `shared/county_layers.py` |
| `individualtrees` | Wikipedia's list of individual trees, from Wikidata: the trees and their names, read by the world tiles and `raw/world_trees.preql` (docs/WORLD_TILES.md, "Notable trees") | `shared/individual_trees.py` |

- **A city never calls these portals** (`tests/test_registers.py`). A field or
  layer a city needs and the copy lacks is added to
  `register_staging/portals.py`, the one file that knows their addresses.
- **A city's watermark is still its own**: the newest edit inside its box (or
  its municipality), where the register dates its rows. An edit in Texas does
  not rebuild a town in Ohio.
- A portal that is down fails or skips its one job; the cities build from the
  last copy. A register never staged degrades like a dead portal.
- **When a fifth city wants the same national register, stage it**: a `Portal`
  in `portals.py`, a model, a `register-{name}` job, and a run by hand before
  the first city needs it.

## Files

```
raw/{code}/{slug}_landmarks.py          fetch + transform, Arrow IPC to stdout (or a CSV read directly)
raw/landmarks_probe.py#{platform}       freshness, shared: the portal stamp, the staged object's time, or a hand-bumped date
raw/{code}/{slug}_landmarks_probe.py    freshness, bespoke: only where no platform source fits
raw/{code}/{slug}_landmarks.preql       the model, versioned GCS URL, imports ..landmark_common only
```

A register on a common platform needs no probe of its own: its model calls
one source of `raw/landmarks_probe.py` with the city's code and the register's
address, and each such call is its own source and watermark to Trilogy.

```
file `../landmarks_probe.py#nrhp`('USBEL');
file `../landmarks_probe.py#arcgis_edit`('AUPER', 'https://.../FeatureServer/1');
file `../landmarks_probe.py#wfs_max_property`('AUBAL', 'https://...', 'layer', 'ufi_created', timeout := 180);
file `../landmarks_probe.py#register`('FRPAR', 'merimee');
```

The sources (`nrhp`, `register`, `arcgis_edit`, `arcgis_field_max`, `arcgis_hub`, `ckan`,
`socrata`, `wfs_max_property`, `http_last_modified`, `staging`, `reviewed`) and
their arguments are listed in the script's docstring. A register that combines
several stamps, or needs a request no platform helper makes, keeps a
`{slug}_landmarks_probe.py` beside its model. The script declares contract 2
(`[tool.trilogy] contract = 2`), so any literal argument reaches it intact.

A source with no timestamp at all gets a hand-bumped date, the `reviewed`
source's argument (or a `LAST_REVIEWED` constant in a bespoke probe); a row
count is not a watermark.

## Building

Build a new city's landmark parquet from its own model, and check the row
count against the script's output.

```bash
cd data && trilogy refresh raw/{code}/{slug}_landmarks.preql -f {slug}_landmark_info
```

Each city's landmark parquet has its own weekly `refresh-landmarks-{code}`
job running exactly that command's model, staggered a minute or two apart on
Sunday from 00:00 so a VM left idle by one city takes the next; `publish-landmarks`
unions the published parquets at 15:00 (05:00 until the Dutch municipalities
filled the night, then 12:00 until Luxembourg's communes filled the morning,
then 13:00 until the December 2026 US batch filled that hour, then
14:00 until the Lower Rhine towns filled that one, Dec 2026). An outage fails one city's job, and a
city whose source did not move exits "up to date" after its probe.
`raw/tools/new_city.py` adds the job for a new city in the next free slot.

`landmark_info.preql` is the app's cross-city landmark model: one root
datasource over the published union, which the map chat imports as
`landmark`. It names no city and builds nothing.
