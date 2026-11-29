# Tree height

An optional `height_m` on every tree row, filled where a city publishes a
LIDAR canopy survey. Boston's metro is the pilot, from two surveys:

| Survey | Layer | Crowns | Shape | Units |
|---|---|---|---|---|
| `BOSTON_LIDAR_2024` | [BPRD Tree_Canopy_Data_2024 / 12, Tree Centroids 2024](https://gisportal.boston.gov/arcgis/rest/services/BPRD/Tree_Canopy_Data_2024/FeatureServer/12) | 496,683 | point + `Radius` | feet (`Height` is a string column) |
| `CAMBRIDGE_LIDAR_2024` | [ENVIRONMENTAL_TreeCanopy2024](https://www.cambridgema.gov/gis/gisdatadictionary/environmental/environmental_treecanopy2024) ([FeatureServer](https://services1.arcgis.com/WnzC35krSYGuYov4/arcgis/rest/services/Tree_Canopy_2024/FeatureServer/0)) | 60,347 | crown polygon + `Radius` | feet (`Height_ft`, 98th percentile of the nDSM) |

Washington, DC is the second, from two layers off the District's LIDAR:

| Survey | Layer | Crowns | Shape | Units |
|---|---|---|---|---|
| `DC_UFD_LIDAR` | [Urban Forestry Street Trees](https://maps2.dcgis.dc.gov/dcgis/rest/services/DCGIS_DATA/Urban_Tree_Canopy/MapServer/23) (`MAX_CROWN_HEIGHT`, `CROWN_AREA`) | 165k of 224k street trees | the inventory trunk + crown area | feet, square feet |
| `DC_LIDAR_2022` | [DC Estimated Trees](https://opendata.dc.gov/datasets/b144ccc8c2824ee080e41d0ef5a3f396) (DDOT, CC BY 4.0) | 1.23M | treetop point + crown `Width` | feet |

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

The model is `data/raw/tree_height.preql`, the builder is
`data/raw/shared/canopy.py`, the staging job is
`data/canopy_staging/{code}_canopy_staging.preql` (`canopy-usbos`,
`canopy-uswas`), and the
tests are `data/raw/tests/test_tree_height.py`.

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

1. **Stage** (`canopy-usbos`, by hand). `fetch_city_crowns` pages both
   layers (centroids only; Cambridge's polygons come back as
   `returnCentroid`), converts feet to metres, and `height_sql` draws each
   crown as a circle of its own radius (clamped to 1.5–15 m) on the fixed
   position grid. A cell two circles cover goes to the crown it is
   *relatively* nearer (distance over radius), so a big crown is not carved
   up by a small neighbour. Heights outside 2–60 m are dropped.
2. **Key**. `tree_height.preql` derives `canopy_cell` from each raw row's
   own coordinates with the position grid's constants (pinned against
   `shared/ingest.py` by the test). The partitions need no new column.
3. **Merge**. `@by_survey` is `@by_source` with one change: an absorbed
   **prediction's** value is admitted last whatever else is in the cluster.
   `@by_source` keeps predictions out because their species and position are
   a model's guesses; this value is the survey's, and a prediction's point
   is a crown centre read off NAIP, where an inventory point is a kerbside
   geocode. When an inventory trunk misses every crown but the prediction it
   absorbed sits on one, the tree gets that crown's height
   (`test_an_absorbed_prediction_lends_its_crown`).
4. **Publish**. Boston's target stores `?height_m` and nothing else new.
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
against the importers), `tools/sync_city_derived.py` so its derived model
reads the heights from its own parquet, and a forced `derived-{code}` run
after its first build publishes `height_crown_radius_m`. The fits pick its
trees up at their next weekly refit.

## Rolling it out

1. `canopy-usbos` publishes `staging/usbos_canopy_height.parquet` (or, from
   a workstation, `uv run python -c "from shared.canopy import
   extract_city_height; extract_city_height('USBOS')"` from `data/raw`).
   **The city model reads the object by URL, so it must exist before the
   first `city-usbos` refresh after merge.**
2. Force-build `city-usbos` (a new staged input reads as up_to_date on the
   cloud; see the new-source note in memory), then check:
   `select data_source, count(height_m) * 1.0 / count(*) from usbos_tree_info_v2.parquet group by 1`
   should be close to the table above.
3. Adding another city means adding its layers to `CANOPY_LAYERS`, a
   `CANOPY_STAGED_THROUGH` entry, a `canopy_staging/{code}_canopy_staging.preql`,
   a `canopy-{code}` job, and the import, lookup, probe and three target
   columns in the city model. `test_tree_height.py` names whichever is
   missing.

Generalising beyond LIDAR (a municipal inventory's own height field) would
add `raw_height_m` to `tree_partition` and coalesce it ahead of the survey.
That touches every city's ingest and the schema of every published parquet,
so it was left out of the pilot.
