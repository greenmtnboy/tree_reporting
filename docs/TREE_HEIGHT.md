# Tree height

An optional `height_m` on every tree row: the tree's best known height. It
is the inventory's own recorded height where the city records one (below),
else the LIDAR canopy survey's crown over the tree, where a city has a
survey. LIDAR is a supplement, never authoritative. Boston's metro is the
LIDAR pilot, from two surveys:

| Survey | Layer | Crowns | Shape | Units |
|---|---|---|---|---|
| `BOSTON_LIDAR_2024` | [BPRD Tree_Canopy_Data_2024 / 12, Tree Centroids 2024](https://gisportal.boston.gov/arcgis/rest/services/BPRD/Tree_Canopy_Data_2024/FeatureServer/12) | 496,683 | point + `Radius` | feet (`Height` is a string column) |
| `CAMBRIDGE_LIDAR_2024` | [ENVIRONMENTAL_TreeCanopy2024](https://www.cambridgema.gov/gis/gisdatadictionary/environmental/environmental_treecanopy2024) ([FeatureServer](https://services1.arcgis.com/WnzC35krSYGuYov4/arcgis/rest/services/Tree_Canopy_2024/FeatureServer/0)) | 60,347 | crown polygon + `Radius` | feet (`Height_ft`, 98th percentile of the nDSM) |

Washington, DC is the second, from two layers off the District's LIDAR:

| Survey | Layer | Crowns | Shape | Units |
|---|---|---|---|---|
| `DC_UFD_LIDAR` | [Urban Forestry Street Trees](https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/Urban_Tree_Canopy/MapServer/23) (`MAX_CROWN_HEIGHT`, `CROWN_AREA`) | 165k of 224k street trees | the inventory trunk + crown area | feet, square feet |
| `DC_LIDAR_2022` | [DC Estimated Trees](https://opendata.dc.gov/datasets/b144ccc8c2824ee080e41d0ef5a3f396) (DDOT, CC BY 4.0) | 1.23M | treetop point + crown `Width` | feet |
| `DC_LIDAR_2024` | [Classified_LAS_2024](https://imagery.dcgis.dc.gov/dcgis/rest/services/Lidar/Classified_LAS_2024/ImageServer) (DC OCTO, QL1, CC0) | grown from the points | treetop + equal-area radius | metres |

Since December 2026 the map's DC heights come from the street trees' crowns
and the 2024 flight; the 2022 estimated trees stay in DC's segment table, for
review, out of the lookup (`lookup=False` in `CANOPY_LAYERS`).

Amsterdam and the eighteen municipalities around it (the PDOK prediction
run's ground, Amsterdam + 5 km) are the third, from the national flight:

| Survey | Source | Crowns | Shape | Units |
|---|---|---|---|---|
| `NL_AHN5_2023` | [AHN5](https://www.ahn.nl/) (CC0) via TU Delft's [GeoTiles](https://geotiles.citg.tudelft.nl/) sub-tiles (CC BY 4.0), flown 2023-03-17 | grown from the points | treetop + equal-area radius | metres |

The estimated trees are Esri's "Extract Trees using Cluster Analysis" run on
the 2022 flight: every tree the Urban Forestry Division does not manage
(parks, federal land, yards). DDOT removed any within 2 m of a UFD tree as a
duplicate, so a street tree's own crown is missing from that layer and has
to come from the street-tree layer's crown fields; that is why both are
staged. Two things were checked and left out (2026-11-29):

- **"DC Trees"** ([MapServer/11](https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/Urban_Tree_Canopy/MapServer/11),
  1.99M rows) is the same estimated points plus the inventory, run through
  i-Tree Eco. Its `HEIGHT` for an estimated tree is i-Tree's, not the
  LIDAR's (a 99 ft LIDAR tree reads 14 ft there), its 405 extra points per
  1,113 in a Rock Creek sample are short infill with no LIDAR counterpart,
  and every estimated row's species is imputed. None of it is read.
- **`Width`** on the estimated trees is modelled from the height (about
  0.66 x for tall trees), so for those crowns the radius says no more than
  the height. The shaded gate (below) still works on the street trees,
  whose `CROWN_AREA` is measured.

The flight stops at the District line, so the county cities around DC
publish no height.

## Los Angeles

The fourth survey, from a layer of high points:

| Survey | Layer | Crowns | Shape | Units |
|---|---|---|---|---|
| `LA_COUNTY_2023` | [Tree Canopy Tops 2023](https://www.arcgis.com/home/item.html?id=a81b2f106dbf4d48967d9be4a619de75) (LA County Public Works, off LARIAC-7; [terms](https://egis-lacounty.hub.arcgis.com/pages/terms-of-use) allow copying, adapting and redistributing) | ~9.8M inside the city of 44.5M in the county | treetop, a fixed 3 m circle | metres |

The points are the high points of the county's 2023 surface model where the
imagery is green, over 6 ft and off its building footprints. They are read
inside Los Angeles's own boundary (`CanopyLayer.territory`), so the cities it
surrounds (Santa Monica, Beverly Hills, West Hollywood) take no height from it;
the layer covers them, and each needs only its own boundary read.

Measured 2026-12-30 on one downtown square kilometre against the USGS 2023
point cloud, over 779 street trees (Bureau of Street Services). "Chance" is the
same trees moved 18 m each way; "right" is the share of matched trees whose
height is within 2 m of the cloud's highest vegetation-like return within 2 m:

| Circle | Matched | Chance | Right |
|---|---:|---:|---:|
| 2 m | 42% | 6% | 93% |
| **3 m** | **56%** | **12%** | **91%** |
| 4 m | 65% | 20% | 88% |
| 5 m | 71% | 26% | 85% |
| the layer's `Radius`, read as feet | 73% | 42% | 79% |

`Radius` is not read: it follows the size of the sink basin the model found
(about `5 * sqrt(Accum_1 + 1)`), not a crown, and its unit is undocumented. No
rule scaled from it beat a plain circle. Four other neighbourhoods matched
41-49% at 3 m, against 5-19% for trees moved 25 m each way.

What follows from it:

- **`height_crown_radius_m` is 3 for every Los Angeles tree**, a match radius
  and not a crown. The `shaded` gate therefore never fires there; the band
  still does. LA's inventory carries no diameter, so few of its trees reach
  either gate or the height fits.
- **Leafless trees are missing**: the imagery is from winter, and the county
  says so itself.
- **"Tree Canopy Tops 2024" is not a replacement**: 328k points, none in
  Koreatown.
- The fallback is the USGS cloud itself (`CA_LosAngeles_1_B23`, 96% of the
  city). Its trees and buildings share class 1 and its points carry no colour,
  so it needs imagery for the NDVI rule below.

## Luxembourg City

`LU_ACT_2024` is the cadastre's (ACT) [LiDAR 2024 - Arbres](https://data.public.lu/en/datasets/lidar-2024-arbres/):
24.9M trees segmented from the national flight of 28 February to 30 April 2024
(over 30 points a square metre, mostly leaf-off), CC0. It is staged **for
review only** (`lookup=False`): `lidar-segments-lulux` feeds the imagery
curator, there is no `canopy-lulux`, and no tree on the map takes a height
from it.

It is published as zips of one compressed table, 3 to 6.5 GB each, which
cannot be read in part. `shared/gdb_table.py` decodes the point table as it
downloads (about four minutes, nothing on disk) and keeps the crowns in the
city's bounding box: 1,006,907 of them.
The download host (`download.data.public.lu`) answers while the portal is down.

**`crown_mean` is a radius.** The portal describes a crown width, but over
13,611 of the survey's own crown polygons the equal-area radius is 0.90 of
`crown_mean` (correlation 0.998). The staged circle is `crown_mean`, so it is
about 10% wider than the polygon's equal-area circle.

Against the city's trees (2027-01-02), a tree counting as matched when it is
inside a crown's circle, and chance being the same trees moved 60 m:

| Trees | In a crown | By chance |
|---|---|---|
| City register (23,701) | 74% | 23% |
| OpenStreetMap (6,004) | 69% | 14% |

There is no offset between the two (median under 0.1 m). On the 17,462 matched
register trees the survey's height correlates 0.80 with the register's own and
65% are within 3 m; the register is lower (median 10.0 m against 12.5 m).

Small young trees are mostly missing from it: in a recently planted park few of
the register's trees have a crown.

To give the map these heights, drop `lookup=False`, run `tools/sync_canopy.py`
and follow "Rolling it out". Another commune needs its own layer entry with its
code as the `territory`.

## Point-cloud surveys: crowns we grow

Neither the 2024 DC flight nor AHN publishes crowns, only classified points,
so `data/raw/shared/point_clouds.py` grows them, in two staged steps (our own
reader for LAS, `shared/las.py`; `lazrs` for LAZ decompression, the one
dependency):

1. **Canopy height, per batch of tiles** (`lidar-chm-{survey}-{nn}`): each tile
   is downloaded, read and deleted in turn. Ground returns give the lowest
   z per 0.5 m cell (gaps under buildings and water filled coarse-to-fine),
   vegetation returns the highest, closed with a 3x3 maximum so a leaf-off
   crown's sparse branches read as one surface; the difference, where it is
   2 m and up, is staged as `staging/lidar/{survey}_chm_{nn}.parquet`. The
   grid is fixed in the survey's CRS, so neighbouring tiles' and batches'
   cells meet exactly. A tile whose vegetation was flown in another year is
   refused (DC's tiles carry 2022 ground and building fill, so the check is on
   vegetation only).
2. **Segments, per 1 km window** (inside `lidar-segments-{code}`): treetops are local
   maxima of the 3x3-smoothed canopy height, the search radius growing with
   height (1 m + 0.06 m per metre, at most 4 m); each top grows a ring at a
   time over cells at least 40% of its height and never higher than the cell
   it grew from, at most 15 m out, a contested cell going to the taller top.
   Crowns under 3 m² (a pole, a sign) are dropped. A window reads its
   neighbours' cells 20 m past its edge and keeps the crowns whose top is
   inside it, so a crown on a seam is grown once and whole. A crown is a
   circle: its top, the 99th percentile of its cells, and the radius of a
   circle of its area.

AHN has no vegetation class: its class 1 is trees and roof edges, balconies,
cars and street furniture alike. GeoTiles colours each point from the aerial
photographs, and keeping class 1 only where its NDVI is above 0.1 drops the
buildings: on a 4 ha De Pijp window, 59 of the register's 71 trees have a
crown top within 3 m (683 "crowns" before the gate, 110 after). A 200 m DC trial
window (tile 1822) grew 384 crowns, 213 within 3 m of a
DDOT 2022 treetop and a median 0.6 m taller, two growing seasons on.

Measured on one tile each (2026-12-18): an AHN sub-tile is 31M points read
in 7 s and 0.7M cells (1.1 MB staged); a DC tile 12M points, 2 s, 2M cells
(3.6 MB). Growing the crowns is ~3 s a square kilometre. Amsterdam + 5 km is
662 sub-tiles (~170 GB to download, in 17 batches); DC 328 tiles (~115 GB,
16 batches).

## The LIDAR segment import

Every survey, published or grown, is staged into one segment table per owner
before anything is rasterised: `staging/{code}_lidar_segments.parquet`, one
row per segment (a crown the survey found) with its `segment_id`,
`segment_source`, `survey_year`, position, `height_m` and `radius_m`
(`build_segment_table`, `lidar-segments-{code}`). "Segment" rather than
"crown" because a crown is what the imagery model predicts; a segment is a
survey's object, never a tree row. The lookup is built from
that table's lookup surveys (`canopy-{code}`), and the imagery reviewer's
height review reads it instead of the portals and point clouds, so nothing
downstream queries a survey live. The stages are fired by hand in order --
the `lidar-chm` batches, the segments, the lookup -- and each refuses an input staged
before its own watermark (`LIDAR_STAGED_THROUGH` per survey,
`CANOPY_STAGED_THROUGH` per owner, both in `shared/canopy.py`).
`tools/sync_canopy.py` writes every staging model and job from the
registries.

The lookup is the world tile's (`attach_heights` in
`data/raw/shared/tile_build.py`, `docs/WORLD_TILES.md`), the builder is
`data/raw/shared/canopy.py`, the staging models are
`data/canopy_staging/{code}_lidar_segment_staging.preql` and
`{code}_canopy_staging.preql` (`lidar-segments-{code}` and `canopy-{code}`, for
USBOS, USLAX, USWAS and NLAMS), and the tests are
`data/raw/tests/test_tree_height.py` and `test_point_clouds.py`.

## Recorded height: the inventory's own

A height the inventory itself recorded (a field measurement or estimate;
methods vary by city) is the tree's `height_m`. The LIDAR lookup fills only
the trees that have none, so `height_crown_radius_m` is set exactly where
the height is LIDAR's, and null where it is the inventory's:

- **Ingest**: a city script emits `height_m`; `enforce_tree_schema` nulls
  zero, negative and anything over `RECORDED_HEIGHT_MAX_M` (60 m, the
  lookup's own ceiling) with a count in the log, and backfills a typed null
  for every source without one. Feet are converted in the script, and a
  source's own placeholder (Latrobe's 0, Sarasota's 99, Christchurch's 0.1)
  or obvious slips under 60 m (a 160 ft cherry) are nulled there.
- **Merge**: `tree_partition` binds `raw_height_m` to a literal null, so only
  a partition that re-binds it (`height_m: ?raw_height_m`) reads a column.
  The merge takes the municipal rows' value for the cluster
  (`tree_dedup.preql`): no approved report, OSM tag or imagery row carries
  one. Every city's `{code}_tree_source` carries the column.
- **The tile**: `attach_heights` (`shared/tile_build.py`) writes the crown's
  height and radius only on rows whose `height_m` is still null: a coalesce,
  inventory first. Every city's `{code}_tree_info_v2` carries `height_m`;
  a surveyed city's also carries the radius.
- **The gates**: `height_check` is `recorded` for a height with no crown
  radius, and a recorded height is always accepted
  (`tree_predictions.preql`). The shading and band gates exist for a crown
  matched to the wrong tree, which a recorded height cannot be. So the map
  draws an inventory's height wherever it has one (`accepted_height_m`, via
  each city's derived model, which now reads `height_m` for every city).
- **The fits** stay LIDAR's: `height_fit_tree` requires a crown radius
  (`allometry_fits.preql`), so the height model is unchanged until someone
  decides to let fifty cities' inventories train it.

Bands and classes (`5-10 m`, `boomhoogteklasse`, `01-15`) are never read: a
band is not a height. Fields only a sliver of a city carries (Prince
George's 182 rows), and fields that are not a tree's height (Wodonga's
breast height, Columbus's 0.1-0.7) are left out too.

Wired on 2026-12-16 (counts are trees with a positive value at the source):

| Region | City (field, positive rows; metres unless the row says feet) |
|---|---|
| Australia | Sydney (`TreeHeight`, 49.6k), Latrobe (`height_m`, 61.1k), Adelaide (`Height (Inspection)`, 5.8k), Bassendean (`height_metre`, 11.8k), Cockburn (`Approx_Height_m`, 73.9k), Colac Otway (`Height_m`, 3.3k), Geelong (`height`, 191.5k), Glen Eira (`Height`, 59.1k), Port Phillip (`height`, 44.4k), Perth (`TREE_HEIGHT`, 2.4k) |
| New Zealand | Christchurch (`Height`, 134k), Wellington (`height`, 13.8k) |
| Asia | Pune (`height_m`, 4.0M, from 2019), Taipei (`TreeHeight`, 174.8k), Tokyo (`樹高(m)` / `height`, 228k) |
| Europe | Frankfurt (`Baumhöhe`, 166.5k), Leipzig (`baumhoehe`, 175.9k), Geneva (`HAUTEUR_TOTALE`, 137.9k), Luxembourg (`BAUMHOEHE`, 24k), Madrid (`ALTURA_TOTAL`, 797.9k), Milan (`h_m`, 254.2k), Bordeaux (`hauteur`, 60.2k), Lyon (`hauteurtotale_m`, 106.2k), Rennes (`hauteur`, 49.6k), Strasbourg (`si_hauteur`, 81.5k), Nijmegen (`HOOGTE_EXACT`, 65.8k), Belfast (`Height`, 46.5k), Basingstoke (`Height`, 51.9k), Fareham (`HEIGHT`, 22.7k), Nottingham (`Height_m`, 43.8k) |
| South America | Buenos Aires (`altura_arbol`, 365.9k) |
| Canada | Medicine Hat (`HEIGHT_M`, 24.3k), Oakville (`HEIGHT`, 157k), Penticton (`HEIGHT`, 6.5k), Surrey (`HEIGHT_M`, 1.4k) |
| United States (feet) | Naples (`Height`, 29.4k), Washington DC's NPS cherries (`TreeHeight`, 3.5k), Berkeley (34.4k), Baton Rouge (14.8k), Bismarck (24.3k), Coral Springs (23k), Escondido (`ACTUALHEIGHT`, 2.1k), Eugene (85.2k), Loveland (24.8k), Moorhead (21.7k), Pinellas (`HEIGHT_TOTAL`, 20.4k), Pittsburgh (33k), Port St. Lucie (35.1k), San Jose (258.4k), Sarasota (57.3k), Sioux Falls (51.1k), Spokane (92k), Ventura (`HEIGHT_ACT`, 26.4k) |

Each script's docstring has its field's unit, median and junk. Left for a
decision: Bogotá's `Altura_Total` (1.48M rows, but two in three values look
computed, repeated to eight decimals), Bristol's `CROWN_HEIGHT` (tracks the
crown like a total height, but named and undefined as a crown height),
Cologne's `Höhe_-_m` (the WFS refused every connection), and Brest's `HAUTT`
(the portal licenses only the names).

## Why it is a lookup and not a source

A LIDAR crown is not a tree record. It has no species and no id that will
survive the next survey, and the watershed segmentation merges touching
crowns: 46% of Cambridge's inventory trees share their crown with another
published tree. If crowns went into the cluster merge as a sixth source
class they would add ~260k "trees" no person or model ever confirmed, and
they would compete with the inventory for position. So a crown is an
**attribute** that every tree row looks up by where it stands, the way
`tree_position.preql` looks up "is this point under a roof".

## The flow

```
portal crowns ──► shared/canopy.py ──► staging/usbos_canopy_height.parquet
(centroid, ft)    rasterise onto the     one row per ~2.2 x 2.5 m cell under a
                  position grid          crown: height_m, crown id, survey
                                                     │
raw tree rows (every partition) ─► canopy_cell ──────┘ LEFT JOIN
   municipal, OSM, satellite, predicted, community
                                         │
                          @by_survey over the cluster
                                         │
                               usbos_tree_info: height_m
```

1. **Stage** (`lidar-segments-usbos`, then `canopy-usbos`, by hand).
   `fetch_layer_segments` pages both layers into the segment table (centroids
   only; Cambridge's polygons come back as `returnCentroid`), converting feet
   to metres; from that table, `height_sql` draws each
   crown as a circle of its own radius (clamped to 1.5–15 m) on the fixed
   position grid. A cell two circles cover goes to the crown it is
   *relatively* nearer (distance over radius), so a big crown is not carved
   up by a small neighbour. Heights outside 2–60 m are dropped.
2. **Key**. Each world tile derives `canopy_cell` from every row's
   published (corrected) position with the position grid's constants
   (`SNAP_CELL_*`, pinned by the test), and reads the canopy tables that touch
   the tile, the cell range of its longitudes only. Source rows and
   predictions alike: a survey covers ground, not a city.
3. **No merge.** The height is the crown over the published tree. Until the
   world tiles it was the best crown over any member of the tree's cluster,
   so an inventory trunk beside a crown took the crown an absorbed prediction
   sat on; the tile no longer sees the absorbed rows (December 2026).
4. **Publish**. The city file of a surveyed city (`has_heights` in
   `tools/sync_tiles.py`) stores `?height_m` and `?height_crown_radius_m`.
   Which survey and which crown stay in the staging table: no other
   attribute publishes its own provenance (`merged_sources` is the row-level
   convention), both surveys are 2024 LIDAR made the same way so a label
   would restate the tree's city, and a crown id is not stable across
   surveys. A year or method column earns a place once heights of different
   kinds (an inventory's measured heights) or vintages are mixed. Nothing
   reads `height_m` yet: not the rollup, the browser projection, or the
   app.

## What it matches (measured 2026-10-29)

The published `usbos_tree_info_v2.parquet` keyed into the real raster
(6,445,941 cells from 554,141 crowns; 58 MB; 5 s to build):

| Source | Trees | Matched, all | Matched, inside survey coverage | Median height |
|---|---:|---:|---:|---:|
| CITY_OF_BOSTON | 52,033 | 75.9% | 75.9% | 10.5 m |
| CAMBRIDGE | 33,175 | 74.0% | 74.0% | 12.9 m |
| ARNOLD_ARBORETUM | 16,397 | 70.2% | 70.2% | 20.3 m |
| OSM_USBOS | 20,470 | 24.0% | 84.2% | 11.5 m |
| PREDICTED_USBOS | 1,527,072 | 19.7% | 71.4% | 16.4 m |
| Brookline, Somerville, Belmont, Watertown | 45,916 | <1% | (outside both surveys) | |

"Inside coverage" means within a 100 m bin holding at least one crown. The
predicted ring runs out to the whole metro circle, which is why its overall
rate is low.

Sanity checks:

- **Height tracks DBH** for matched Boston and Cambridge inventory trees:
  median 6.8 m under 6", 9.8 m at 6–12", 13.4 m at 12–24", 18.3 m at 24"+.
- **Units**: the medians in feet would be 34–45 m. The values are feet.
- **Unmatched inventory trees are not near misses.** The median distance to
  the nearest crown centroid is 8.5 m (quartiles 4.3 / 14.6 m). These look
  like trees the survey did not segment: young street trees under the
  canopy mask's height floor, trees planted since 2024, or trees removed
  since. A bigger radius would hand them a neighbour's height. Leave them
  null.

## Known limits

- **Merged crowns.** A segment can cover several trees, and its height is
  the 98th percentile of the whole segment, so a short tree under a tall
  neighbour's merged crown gets the tall one's height. The shading gate
  below catches the trees far smaller than their crown; a tree a few metres
  short of a crown it shares keeps the crown's height.
  The staging table's `canopy_crown_id` shows the sharing when re-derived
  from a tree's position. If it matters for analysis, publish it as a
  derived "shares its crown" flag, not the raw id.
- **Survey vintage.** 2024. A tree planted since then has no crown, and a
  tree felled since then still lends its crown's height to anything standing
  where it was.
- **One table, two cities.** Cambridge is its own city (`uscam/`), and its
  model reads the metro's table rather than staging one (`CANOPY_STAGED_WITH`
  in `shared/canopy.py`): a crown on the town line shades trees on both
  sides, and `canopy-usbos` rasterises both surveys.
- **Edges of the surveys.** Boston's layer stops at its city limit and
  Cambridge's at its own. They overlap in a thin seam along the Charles
  (12 of the 100 m bins hold crowns from both). Where they do, the
  relatively nearer crown wins.

## The gates

A LIDAR height is the height of whatever crown is over the tree's point, and
on review (November 2026) the trees whose survey height disagreed most with
their trunk were mostly reading somebody else's crown: 1-2" saplings at
22-27 m, crabapples at 26 m, and street elms and lindens at 41-43 m.
`tree_predictions.preql` checks every survey height against the tree's own
stem before the map draws it, and publishes the verdict as `height_check`:

| `height_check` | Rule | Map draws |
|---|---|---|
| `shaded` | the matched crown's radius (`height_crown_radius_m`, published by the city model) is more than `shaded_crown_ratio` (3) times the radius the crown model predicts from the stem | `predicted_height_m` |
| `out_of_band` | the height is outside 3 standard deviations of the height fit's log residual for the tree's genus, either way (`height_gate_low` / `height_gate_high`, multipliers on the uncapped prediction, `allometric_height_m`) | `predicted_height_m` |
| `accepted` | neither | `height_m` |
| `unchecked` | no stem someone measured: imagery predictions and reviewed satellite detections (their diameter is a model's, read off the same crown), and trees whose diameter comes from their age | `height_m` |

Imagery detections are left unchecked on purpose, not for want of a stem.
A detection is canopy seen from above, so the LIDAR height at its point *is*
the height of what was detected: the understorey case the shaded gate exists
for cannot arise. A shaded test against the detection's own imaged crown was
tried and withdrawn (2026-11-29): it flagged 3.1% of Boston's, 6.5% of
Cambridge's and 16% of DC's detections (24% in closed canopy, mostly Rock
Creek). It was catching the detector cutting one large crown into several
small boxes, where the crown width is wrong and the height right.

`height_m` stays what the survey said, for curation; `accepted_height_m` is
what passed, and is what the browser projection publishes as its `height_m`.

Both thresholds are relative, never a fixed height. The ratio is where the
bias starts: among inventory trees with a measured DBH, those whose crown is
under twice their predicted crown read no taller than predicted, from three
times up the survey reads 1.3x the prediction, and past eight times 2.2x
(inventory trees past the ratio read 40% tall on average). The band is the
fit's own spread, so a genus that varies more is given more room: about
x0.3 to x2.7 for the angiosperm fallback.

The fit leaves the same trees out: shaded rows before fitting (9,172 of
84,074 in November 2026), then out-of-band rows, refitting twice so the
outliers do not widen the band that judges them (fitting to convergence took
nine rounds and moved the band 1% past the second). Taking them out
steepened the fits (Acer r2 0.30 -> 0.55, Quercus -> 0.79): saplings stopped
borrowing mature heights, so a small stem now predicts shorter.

## What it opens up

- **Missing-tree candidates for the reviewer.** 262,448 crowns in the
  raster have no published tree under them. Many are on private land the
  imagery model also missed, and they would make a ready-made
  satellite-review queue with a height already attached.
- **Prediction quality.** A predicted tree with no LIDAR crown under it,
  inside survey coverage (~29% of in-coverage predictions), is either a
  post-2024 planting or a false positive. That gives a free precision probe
  for the NAIP model, and possibly a training-label source (crown centroids
  as positives).
- **Crown width.** The staged radius is an observed crown, so
  `2 * canopy_crown_radius_m` could fill `crown_width_m` where nothing else
  does. Not wired. It would change an existing published column.
- **Allometry.** Done: `predicted_height_m`, below.
- **Crown width, recalibrated.** Against the LIDAR crown diameter, Tallo's
  `predicted_crown_width_m` runs 1.15x (60 cm+ DBH) to 1.7x (under 15 cm)
  narrow for inventory trees alone in their crown (48k), by genus from 1.08x
  (Platanus) to 1.77x (Pyrus); Tokyo's measured crowns run the other way,
  0.57x. The small-tree end is partly the 3 m minimum crown. Refitting the
  crown model on `canopy_crown_radius_m`, the way the height model is
  fitted, is the follow-up.

## Predicted height, and the map

`tree_predictions.preql` publishes `predicted_height_m` for every tree the
crown model can size, from the same input diameter (measured, else predicted
from age), with the same fallbacks by growth form and no height for a palm:

    height_m = scale * dbh_cm ** b        (dbh clamped to the fitted range)

fitted per genus on every build, on the LIDAR-heighted inventory trees
`tree_height_source.preql` reads that pass the gates above (about 73k in
November 2026, all Boston metro): `allometry_fits.preql` publishes them as
`height_fit_sample`, `height_fits.preql` fits and trims them and publishes
`height_genus_fits` and `height_class_fits`, and `tree_predictions.preql`
applies those. Not Tallo: fitted on Boston and the Arboretum and
held out on Cambridge's 26.8k matched trees, a Tallo genus fit missed by a
median 6.2 m and called a 24"+ street tree 29 m against the survey's 19 m;
the LIDAR fit missed by 2.8 m with no bias in any diameter band (DBH alone,
3.0 m; one constant, 4.0 m). It is a northeastern-US street tree wherever it
is applied until another city's survey is added, so the map labels every
predicted height an estimate.

**The species cap.** The fit is a tree's. A shrub's stem (often measured at its
base, or several stems summed) runs it far past anything the species grows to:
Bogota's *Senna multiglandulosa* came out 14.7 m tall against a species that
tops out near 4 m. So the published `predicted_height_m` and
`predicted_crown_width_m` are capped at `prediction_cap_ratio` (1.5) times the
top of the species' typical mature height and spread, where the enrichment
table has them (`mature_height_max_ft`, `canopy_spread_max_ft`). The ratio is
generous on purpose, so a genuine old giant and a range that runs low are left
alone; it is for the order-of-magnitude miss. Measurements are never capped,
and the gate above judges a survey height against the uncapped estimate
(`allometric_height_m`), so a surveyed giant is not rejected for being taller
than its species usually is.

The predictions also carry the observed `height_m` and its crown's radius,
read from the height cities' parquets by `tree_height_source.preql`, and the
gated `accepted_height_m`, so the browser projection gets both heights from
one input. The worker probes the projection for `height_m` (or, on the
assembled path, the predictions file for `accepted_height_m`) and reads null
heights from a file built before them.

On the map: the tree card shows "Height 12.3 m (40 ft) aerial LIDAR, 2024"
for an accepted measured height and "~12 m (39 ft) est. from trunk diameter" for a
predicted one; the sprite is drawn to that height (MAP_CROWNS.md).

Adding a LIDAR city to the map, beyond the steps below: its parquet to
`tree_height_source.preql`'s file list (`test_tree_height.py` checks the list
against the surveyed cities), `tools/sync_city_derived.py` so its derived model
reads the heights from its own parquet, and a forced `derived-{code}` run
after its first build publishes `height_crown_radius_m`. The fits pick its
trees up at their next weekly refit.

## Rolling it out

1. For a point-cloud survey, fire its `lidar-chm-{survey}-{nn}` jobs (any
   order, one at a time out of politeness to the tile server); then
   `lidar-segments-{code}`, then `canopy-{code}`, which publishes
   `staging/{code}_canopy_height.parquet`. The tiles read it by URL on their
   next daily tick; a tile without it publishes no heights.
2. Force-build the tiles over the survey, then their cities' `city-` jobs,
   and check:
   `select data_source, count(height_m) * 1.0 / count(*) from usbos_tree_info_v2.parquet group by 1`
   should be close to the table above.
3. Adding another city means adding its layers to `CANOPY_LAYERS` (or its
   point cloud to `POINT_CLOUD_SURVEYS`, with a `LIDAR_STAGED_THROUGH`
   entry), a `CANOPY_STAGED_THROUGH` entry, then `tools/sync_canopy.py` (its
   staging models and jobs) and `tools/sync_cities.py` (the tiles over it
   read the table, and the city publishes the height columns).
   `test_tree_height.py` names whichever is missing.

Generalising beyond LIDAR (a municipal inventory's own height field) would
add `raw_height_m` to `tree_partition` and coalesce it ahead of the survey.
That touches every city's ingest and the schema of every published parquet,
so it was left out of the pilot.
