# Three-circle Treelines posters

Render an edition from the repository root:

```sh
uv run scripts/render_treelines_poster.py dc --output output/dc
uv run scripts/render_treelines_poster.py boston --output output/boston
uv run scripts/render_treelines_poster.py boston-brookline-cambridge --output output/boston-brookline-cambridge
```

Each command renders the 7200 × 6192 print PNG, a 1500-pixel preview and a full-resolution indexed PNG in `reddit/` (under 20 MB). The layout, typography, circle clipping, connectors, scale and export are shared. City-specific geography, inset crops and attribution live in `edition.json`. The renderer uses the bundled Jost face for the title and inset labels. It uses Segoe UI for the credit where available, with DejaVu Sans as a fallback.

The checked-in scenes contain the coordinates and summer colors needed to reproduce each print without downloading the original multi-million-row runs. Positions are in projected kilometres. Water paths preserve holes and islands. The headline counts visible tree centers inside the municipal boundary. Neighboring detections in the 1.4 km exterior band provide gray context. Trees without a matching foliage shade use the per-channel median of matched in-city trees. The word **TREES** uses that same color.

| Edition | Preview | Full-resolution sharing copy |
| --- | --- | --- |
| Washington, DC | [Preview](dc/preview.jpg) | [PNG](dc/washington-dc-three-circles.png) |
| Boston | [Preview](boston/preview.jpg) | [PNG](boston/boston-three-circles.png) |
| Boston, Brookline & Cambridge | [Preview](boston-brookline-cambridge/preview.jpg) | [PNG](boston-brookline-cambridge/boston-brookline-cambridge-three-circles.png) |

## Source snapshots

Each `snapshot.json` records input file hashes, per-source counts, the median shade and the number of unmatched trees. To rebuild a scene from those raw inputs, supply a JSON object mapping the listed input keys to their local paths and run `uv run --with duckdb --with matplotlib --with shapely --with scipy scripts/freeze_treelines_poster.py CITY sources.json`. Rendering an existing scene does not rerun the joins or the predictions.

- DC uses the approved May 2023 splice and Kenilworth FTv2 update, the DC GIS administrative boundary and the exterior `uswas-swin-small-v1-ring` aerial pass. The reference runs for species joins are `uswas-swin-small-v1-may-splice` and `uswas-ftv2-kenilworth`. [DC GIS](https://opendata.dc.gov/) · [Census hydrography](https://tigerweb.geo.census.gov/arcgis/rest/services/TIGERweb/Hydro/MapServer/1)
- Boston uses the published Boston partition with missing and clustered-away records excluded. The prepared scene clips survivors to the MassGIS Boston polygon and uses only exterior detections from the `usbos-towns-v25` metro run for the gray band. [Boston trees](https://storage.googleapis.com/trilogy_public_models/duckdb/trees/usbos_tree_info_v2.parquet) · [Municipalities](https://services1.arcgis.com/hGdibHYSPO59RG1h/ArcGIS/rest/services/Massachusetts_Municipalities_Hosted/FeatureServer/0) · [Open water](https://services1.arcgis.com/hGdibHYSPO59RG1h/ArcGIS/rest/services/Massachusetts_Water_Features/FeatureServer/8)
- The three-municipality edition combines the published Boston, Brookline and Cambridge partitions within the union of their MassGIS boundaries. The freeze checks for repeated tree IDs and exact positions shared across partitions. The gray band follows the outside of the union. [Brookline trees](https://storage.googleapis.com/trilogy_public_models/duckdb/trees/usbkl_tree_info_v2.parquet) · [Cambridge trees](https://storage.googleapis.com/trilogy_public_models/duckdb/trees/uscam_tree_info_v2.parquet)
- Summer shades are assigned deterministically by tree ID from the recorded or predicted species palette. [Arborary species enrichment](https://storage.googleapis.com/trilogy_public_models/duckdb/trees/tree_enrichment_v2.parquet)
