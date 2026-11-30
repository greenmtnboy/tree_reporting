# Prediction masks

Ground the imagery no longer shows: a site cleared or built on since the flight
the predictions were made from. `bulk_predict assemble` drops every staged row
inside a mask polygon for its city, whether the run is new or patched onto an
earlier file, so a rerun or a new model never brings those rows back.
`bulk_predict mask` applies the masks to a city's published staged file as it
stands, for a mask added after the city was published:

```bash
uv run --group imagery python -m urban_tree_ml.bulk_predict mask --city USWAS --out artifacts/bulk/uswas-mask
uv run --group imagery python -m urban_tree_ml.bulk_predict upload --city USWAS --out artifacts/bulk/uswas-mask
```

Then force the city's build, its derived job and `publish-world-blocks`. The
blocks are content-addressed, so only the cells under the mask change.

Write one GeoJSON file per mask, as a Polygon or MultiPolygon feature. Each
feature's `properties` hold:

| Property | |
|---|---|
| `city` | The staged file it applies to (a town staged with that city counts as the city). Omit it to apply the mask to every city. |
| `name` | Short label; it appears in `mask.json`. |
| `reason` | Why the ground differs from the imagery. Required. |
| `source` | Where the geometry came from (an OSM way and version, a portal layer). Required. |
| `license` | The geometry's licence, when one applies. |
| `added` | The date the mask was added. |

A mask is for ground that has changed. A model that sees trees where there are
none is a different problem, for the reviewer or the next training round.
