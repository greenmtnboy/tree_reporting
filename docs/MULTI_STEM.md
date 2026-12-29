# Multi-stem trees

A tree that forks below breast height, or grows as a clump (crape myrtle,
river birch, a coppiced maple), has several stems at 1.37 m.  Inventories
record its diameter in one of four ways, and the four differ by a factor of
two at five stems.  Every published row's `diameter_at_breast_height` is
the **combined diameter**, the one trunk with the stems' cross-section:

    combined = sqrt(d1² + d2² + ... + dn²)

That is the standard reduction (it keeps basal area), and it is what a
single-stem tree's diameter measures too, so a size chart, a species page
and the allometry treat the two alike.  A source that records something
else is converted where it records the count; one that does not is left as
recorded, and named here.

Where a source says how many stems a tree has, the row carries `stem_count`
(int, a lower bound: "multiple" with no number is 2, `>5` is 6; 1 is one
stem; null is not recorded).  It is a column of each city's
`{code}_tree_source` parquet only: the tile job's read-back
(`{code}_tree_info`, `tools/sync_tiles.py` `BASE`), the world blocks, the
rollup, the app models and the browser do not carry it (see "What reads
it").

## How the convention was read

Two kinds of evidence, both from 2026-12-21.

**Measured stems.**  Baton Rouge lists each stem of 51k trees (`STEM1`..`STEM6`),
Arlington of 122 and Marysville of 118.  From those stems, the four
conventions compare to the combined diameter as follows (median over Baton
Rouge's trees, Arlington and Marysville agreeing):

| From | Conversion | Error against the combined diameter |
|---|---|---|
| the sum of the stems | sum / sqrt(n) | within ~2% |
| the mean stem | mean × sqrt(n) | within ~2% |
| the largest stem | largest × {2: 1.28, 3: 1.51, 4: 1.68, 5+: 1.94} | ±10–15% |
| the largest stem | largest × sqrt(n) | 10–25% high; not used |

A clump's stems are near one size, which is why the first two are close and
the third is not.  The factors are `LARGEST_STEM_FACTOR` in
`data/raw/shared/diameters.py`.

**Within-species ratio curves.**  For a source with a count but no stems,
the recorded diameter of multi-stem trees over single-stem trees of the same
species, median across species (at least 20 single and 10 multi trees),
traces a curve by stem count.  The same ratio computed on Baton Rouge's
stems gives the four reference curves:

| Recorded as | 2 stems | 3 | 4 | 5+ |
|---|---|---|---|---|
| largest stem | 0.74 | 0.67 | 0.51 | 0.49 |
| mean stem | 0.63 | 0.55 | 0.38 | 0.35 |
| combined | 0.91 | 0.98 | 0.82 | 0.89 |
| sum | 1.25 | 1.65 | 1.54 | 2.02 |

A source's curve is read against these: one that rises with the count is a
sum, one that falls is the largest or the mean stem, one that stays flat
near 0.9–1.1 is the combined diameter.  A flag with no count gives one ratio,
which still separates a sum (1.4x and up) from the rest.

## Per source

| Source | Stem field | Curve (2 / 3 / 4 / 5+) | Recorded as | Published |
|---|---|---|---|---|
| Sioux Falls | `Trunks` | 1.61 / 1.88 / 2.09 / 2.32 | sum | sum / sqrt(n) |
| Victoria | `Trunks` | 1.17 / 1.43 / 1.41 / 1.80 | sum | sum / sqrt(n) |
| Orland Park | `STEMS` | 1.33 / 1.47 / 1.44 / 1.75 | sum | sum / sqrt(n) |
| Port St. Lucie | `Trunks` | 1.19 / 1.26 / 1.46 / 2.14 | sum | sum / sqrt(n) |
| Michigan City | `STEMS` | 1.13 / 1.16 / 2.03 / 2.06 | sum | sum / sqrt(n) |
| Oak Park | `STEMS` | – / 1.16 / – / 1.68 | sum | sum / sqrt(n) |
| Oakland | `Stems` | 0.74 / 0.64 / 0.41 / – | largest stem | largest × factor |
| Milpitas | `CountTrunk` (2018 survey layer) | 1.29 / 1.75 / 2.29 / 3.08 | sum | sum / sqrt(n) |
| Palo Alto | `TRUNKCOUNT` (2010 survey rows only) | 0.71 / 0.66 / 0.64 / 0.61 | largest stem | largest × factor |
| Baton Rouge (and East Baton Rouge, Central, St. George) | `STEM1`..`STEM6`, `NumbStems` | measured | mostly combined, rounded | combined of the stems |
| Arlington County | `DBHStem1`..`5`, `MultiStem` | measured | mostly the largest | combined of the stems |
| Marysville | `dbh_stem_1`..`4`, `MultiStemmed` | measured | no one rule | combined of the stems |
| Naperville | `MULTIPLE_DIAMETER` (`6+6`) | measured | no one rule | combined of the listed stems |
| Barrie, Lisbon, MIT | a typed or per-stem list | measured | – | combined (already), now with the count |
| Hod HaSharon | `TRUNK_DIMM` (`10+10`) | measured | – | combined of the listed stems |
| Bucaramanga | `dap_1`..`dap_4` (circumferences), `n_dap_tota` | measured | `dap_total` is the sum | combined of the stems |
| Niterói | `tx_cap` (`Multifurcado`) | – | not measured | no diameter, count 2 |
| Baltimore | `MULTI_STEM` (`1`..`5`, `>5`) | 0.95 / 0.97 / 1.12 / 1.02 | combined | as recorded |
| Lethbridge | `trunks` | 0.98 / 1.30 / – / 1.06 | combined | as recorded |
| New Orleans | `TrunkNum` (single/multiple) | 0.99 | combined | as recorded, count 1 or 2 |
| Aurora, CO | `multistem` (yes/no) | 1.05 (by genus) | combined | as recorded, count 1 or 2 |
| Fort St. John | `MULTISTEM` (0/1) | 0.98 | combined | as recorded, count 1 or 2 |
| Québec | `MULTI_TRONC` (O/N) | 1.16 | combined | as recorded, count 1 or 2 |
| Bordeaux | `cepee` (bool) | not run; a cépée averages 20 cm to others' 27 | not a sum | as recorded, count 1 or 2 |
| San Diego | `STEM_TYPE` (single/multi) | 1.39 | probably sum | **as recorded** (no count to convert), count 1 or 2 |
| Portland, ME | `TrunkNum` (single/multiple) | 1.61 | probably sum | **as recorded** (no count to convert), count 1 or 2 |

San Diego's and Portland's multi-stem diameters are probably overstated by
roughly sqrt(n); with no count they cannot be converted, and their
`stem_count` of 2 is what lets a later reader treat them with care.

**Left out, ambiguous.**  Spokane, Davenport and Pittsburgh have a stem
field whose curve fits no convention (Pittsburgh 0.92 / 0.81 / 0.57 / 0.79:
combined at two stems, nearer the largest past three), and San Jose's
`STEMS` is not clearly a count.  They publish no `stem_count` and their
diameters as recorded.

**Not measured.**  Sacramento, Denver, Las Vegas, Berkeley, Santa Monica,
San Mateo, Brookline, Moorhead, Kingston, Eugene and Richmond carry a stem
field whose convention was not measured; they publish no `stem_count` yet.
Berlin, Hamburg, Zurich, Athens,
Rotterdam, Syracuse (WFS layers), Boston (403) and Frankfurt (TLS) were not
read.

## Adding a source

A source with a stem field reads it through `shared.diameters.stem_count`
(numbers, `single`/`multiple`, yes/no, `O`/`N`, `>5`) into a `stem_count`
int32 column and binds it in its partition (`stem_count: ?raw_stem_count,`).
Run the within-species curve before choosing a conversion; publish the
diameter as recorded where the curve is flat, convert with
`combined_from_sum`, `combined_from_mean` or `combined_from_largest` where
it is not, and compute `combined_diameter` from listed stems where the
source has them.  Write the curve into the ingest's docstring.

`enforce_tree_schema` nulls a count below 1 or past `STEM_COUNT_MAX` (20: a
hedge or a slip, not a tree's stems) and backfills a null column for every
source without one.  The merge keeps the largest municipal count in a dedup
cluster (`merged_stem_count` in `tree_dedup.preql`).

## What reads it

Nothing yet, on purpose.  A multi-file scan takes its schema from the
first file, so a reader of a new column must wait until every city's file
carries it.  Every city's `{code}_tree_source` must be rebuilt first (the
footers say when; `tools/published_columns.py` reads the `{code}_tree_info`
read-backs, not the sources, and would need pointing at them).  Then the
tile job's contract (`BASE`) can carry it into `{code}_tree_info`, where the
derived job reads, and `published_columns.py stem_count` gates the readers
after that.  A model change rebuilds nothing on its own (`docs/DATA_PIPELINE.md`,
"Rebuilding"), so cities pick the column up at their next build.

The size is small: an all-null int32 column costs about 1 KB a city, and a
filled one well under 1% of the file (San Diego, a random-order worst case).

Planned once every city carries it:

- **Height** from diameter should use one stem's, combined / sqrt(stem_count):
  a clump of five 4-inch stems is not as tall as a 9-inch tree.
- **Crown** width tracks the total cross-section, so the combined diameter
  is already the right input.
- **Age and height fits** should exclude `stem_count > 1`, whose diameter
  growth is not a single trunk's.
