# Rejected and parked sources

Tree inventories and landmark registers we looked at and did not wire, with
the reason, so a later batch does not re-probe them or wire one by mistake.
Add a row whenever a lead is dropped. Licence rows matter most: a source here
for its licence stays out until the publisher's terms change or the publisher
gives written permission, and the row should say which.

A source with **no licence stated** is not a reason to skip it: wire it and
label it display-only (EXTENDING.md, step 10-11). Only an explicit
prohibition (no redistribution, written consent required, all reuse
forbidden) belongs under "Licence". A ban on resale ("copying and selling
the data is prohibited"), or a licence line that mentions restrictions
without stating them, is not one: free display is not selling.

## Licence

| Source | Code (if scaffolded) | Checked | Why it is out | What would change it |
|---|---|---|---|---|
| Hutt City Council (Lower Hutt, NZ) street trees, ArcGIS item `237eb7c547e44b4eac64a64a02474daf` | NZLHT | 2026-11-21 | The council's open-data hub terms forbid republishing without the council's written consent. The ingest was written and then removed (batch 13, PR #266). | Written consent from Hutt City Council, or a CC BY release. |
| Sheffield City Council street trees, ArcGIS item `7b2df397e9994ca5984bad0b679ce6d9` | GBSHF | 2026-11-19 | The layer is under the OS INSPIRE End User Licence, which forbids redistribution. data.gov.uk lists OGL, but the council's own item is the stricter one. | Written permission from the council and Ordnance Survey. |
| City of Peterborough (ON) tree inventory, ArcGIS item `b5c84f53b4414d539bca94ba3383292c` | CAPBO | 2026-11-22 | The City's Open Data Terms of Use (data-ptbo.opendata.arcgis.com/pages/terms-of-use) license only "the unmodified Open Datasets", and redistribution requires giving each recipient the terms and obtaining "the recipient's agreement to abide by them"; all other rights reserved. A public map changes the data and cannot collect visitors' agreement. The ingest was written and removed (batch 14); its live MapServer `citymaps.peterborough.ca/.../TreesExternal/MapServer/1` (33k rows with DBH) states no licence but is outside the open-data catalogue. | An open licence (OGL-style) from the City, or written permission. |
| Victorian Heritage Database API (api.heritagecouncil.vic.gov.au), landmarks | | 2026-11-21 | Terms forbid reproduction without written permission. Victorian cities use the Vicmap VHR layer (CC BY 4.0) instead. | Not needed while Vicmap VHR is available. |

## Not an official or usable inventory

| Source | Checked | Why it is out |
|---|---|---|
| Zagreb, ArcGIS item `07e1bc958853430d84d1f0ba0a66fd7b` | 2026-11-17 | An Esri/GDi demo account (`gdi3demo`), not the city's; no licence. |
| Cape Town, ArcGIS item `4ea4a97a40744b90a99e87a66270b6be` | 2026-11-17 | Polyphagous shot-hole borer sightings, not a tree inventory. |
| Hong Kong, data.gov.hk `hk-housing-lt-lt` | 2026-11-17 | Housing Authority estates only. The highway and park trees are wired as HKHKG. |
| Hong Kong, Architectural Services Department slope trees, CSDI `archsd_rcd_1629267205233_1276` | 2026-12-26 | 92,180 trees on government slopes, partly woodland, left out of HKHKG. Openly licensed; reconsider if slope trees are wanted. |
| Busan street trees, data.go.kr | 2026-12-26 | 190,172 trees with species and diameter, but no coordinates. |
| Daejeon street trees, data.go.kr | 2026-12-26 | 103,783 trees with coordinates, but no species or diameter. |
| Cartagena (Colombia) tree census, datos.gov.co | 2026-12-26 | 264,931 trees, no coordinates, and a no-derivatives licence. |
| Medellín, GeoMedellín dataset 398 | 2026-11-17 | The server returns 403 to scripted access. |
| Budapest, infogardenweb.hu/bpfatar | 2026-11-21 | The API needs authentication; no licence. |
| South Dublin County, ArcGIS item `af5db0cb62984fe8afea30e8b2389904` (IESDC) | 2026-11-17 | The council's March 2026 overwrite left 6,136 of 68,218 rows with a point. Recheck if the layer is repaired. |
| Fairfax City (USFXC), GMU student ArcGIS copy | 2026-11-08 | Unofficial copy, licence unclear; kept as calibration data only and never published. |
| Honolulu, ArcGIS item `2c573c2913434b6db62c75ceac32794b` | 2026-11-22 | A USDA Forest Service Region 5 copy (last edited 2022), not the city's layer. |
| Amherst MA, ArcGIS item `0d4e7c7e12ce42b5908570604ab8020d` | 2026-11-22 | An Amherst College student account's copy of the town's data. Wire the town's own hub layer instead if it is found. |
| Hingham MA, ArcGIS services `Hingham_Tree_Data` and `Hingham11` (owner `PlantHealthcare`) | 2026-12-04 | A tree-care contractor's account: 346 trees surveyed on one site, last edited 2024, no licence. Not the town's inventory; Hingham, Weymouth, Braintree and Hull publish none (no ArcGIS layer, no TreeKeeper site), so all four are community-only. |
| Abbotsford BC, ArcGIS item `a6f44ffead21443c8b8201c0fef87e39` | 2026-11-22 | A consultant's account (`DHC_Consultant`), a 2019 snapshot last edited 2021. |
| Minneapolis, Ann Arbor, Lincoln NE leads | 2026-11-19 | University or personal accounts, not the city's. |
| Gelsenkirchen, opendata.ruhr `neupflanzungen-der-stadt-gelsenkirchen` (GeoServer `baumkataster/neupflanzungen`) | 2026-12-23 | New plantings only, not the city's tree register; the city's `baumkataster` GeoServer workspace publishes no other collection. Recheck for a full Baumkataster. |
| Duisburg Denkmalliste (opendata-duisburg.de `denkmalliste`), landmarks | 2026-12-23 | The four list CSVs give an address and a description but no coordinates, and the Ruhr register (RVR) carries no Duisburg rows; Duisburg's landmarks are staged OpenStreetMap historic sites instead. Wire it if the city publishes positions. |
| Aachen, Baumkataster (GovData `baumkataster-stadt-aachen7288d`, `geoserver.aachen.de/opendata/baumkataster` WFS, DL-DE BY 2.0, ~120,000 trees) | 2026-12-26 | Parked, not refused: the GeoServer reset every connection from the workstation (HTTPS and HTTP, WFS and shape-zip export), so neither its schema nor its ids could be read. Recheck from another network; the licence is fine. |
| Bonn, Baumstandorte (opendata.bonn.de `baumstandorte`, `stadtplan.bonn.de/geojson?Thema=21367`, CC0 on Bonn's portal, ~60,000 trees) | 2026-12-27 | Parked, not refused: the dataset's only distribution answered `{}` (HTTP 200, 2 bytes), as did every other `Thema` tried, including ones other catalogues cite, so the city map's GeoJSON export looks broken rather than empty. GovData's `other-closed` label is a harvest artefact; Bonn's own record says CC0. Recheck the endpoint. |
| Barcelona protected-heritage catalogue `patrimoni-arquitectonic-protegit` (landmarks for ESBCN) | 2026-11-22 | CC BY 4.0, but published only as SHP/DGN/WMS file downloads, which Open Data BCN answers with 403 to scripted clients. ESBCN uses the cultural points of interest (datastore API) instead. The same 403 blocks the street-tree file `arbrat-viari`; ESBCN reads every tree from the Biodiversity Atlas datastore instead. | 
| Brisbane, data.brisbane.qld.gov.au `botanic-collection-sherwood-arboretum` | 2026-11-22 | One arboretum's botanic collection, not a city inventory; Brisbane City Council publishes no street or park tree inventory (only street-tree species lists and vegetation overlays). Wire Brisbane if the council releases one. |
| Los Gatos and Sunnyvale CA, Santa Clara County's copies (`services.arcgis.com/NkcnS0qk4w2wasOJ`, `Los_Gatos_Tree_Inventory`, `Tree_Inventories_in_Santa_Clara_County_WFL1/1`) | 2026-12-28 | The County's copies, not the towns' layers, with no id but `OBJECTID`. Los Gatos is 13,207 rows dated 2018; Sunnyvale stops at exactly 10,000, so it looks truncated. Neither town publishes a layer of its own that could be found, so both are OpenStreetMap only. Wire the town's layer if one appears. |
| Helmond NL, ArcGIS item `4a82243cb1ba4fe681be3d0433b0bf54`; Oost Gelre NL, `56933b23ddda4dafab59981f1f258a1c` | 2026-12-13 | A tree-care contractor's uploads (Bomenbank), no licence; the councils publish no layer of their own. |
| Rijswijk, Coevorden, Dronten, Zwijndrecht, Geldrop-Mierlo, Aa en Hunze, Best and Reusel-De Mierden NL, ArcGIS layers | 2026-12-13 | Uploads by contractors, consultants and private accounts (Werkwijzer, Terra Nostra, idverde, Orbis and others), no licence; not the councils' own. |
| Lansingerland NL, ArcGIS item `e6cd06eb769e40019ceeeb2e31a1b29a` | 2026-12-13 | The province's layer, which mixes in NEO's commercial Boomregister; no licence. |
| Nunspeet NL, ArcGIS item `d91b7fb9a1c3421d8e3f7936fb055e74` | 2026-12-13 | The province's oak-processionary-moth survey of 2021, not an inventory. |
| Hoeksche Waard NL, ArcGIS item `277bb8d52695453684d5ba58bb2af024` | 2026-12-13 | The water board's own trees, across several councils; not the council's inventory. |
| Almere and Apeldoorn NL, several ArcGIS items | 2026-12-13 | Student and consultant copies. |
| "Vergers communaux TUTTI FRUTTI" (Luxembourg, features.geoportail.lu collection 2603) | 2026-12-15 | 88 orchard polygons in the south's communes with a count of trees per fruit; no single tree has a position. |
| Ville de Luxembourg `Hosted/30K_TREES` (maps.vdl.lu) | 2026-12-15 | 164 planting sites of the city's "30,000 trees" campaign, as polygons with a count per species (`Cerisiers`, 35); no single tree has a position. |
| LiDAR 2019 and 2024 - Arbres (Luxembourg, ACT, CC0) | 2026-12-14 | Detected crowns, not surveyed trees: model training data, and a height lookup at most (docs/TREE_HEIGHT.md), never a tree source. |
| Pune (India), Tree Census 2019 (data.opencity.in `pune-tree-census-2019`, 17 CSV parts, public domain, ~4.09 million trees; PMC's own copy at opendata.punecorporation.org) | 2026-12-30 | Parked, not refused, and the best next Indian city: OpenCity describes a species, position, girth and height per tree. OpenCity answers scripts with a browser challenge, and PMC's store answered 503 over HTTP and has a certificate for another name, so no column names could be read. Download the parts by hand, then stage them as Bengaluru does (`tools/stage_bengaluru_census.py`). |
| Mumbai, Thane, Pimpri-Chinchwad, Satara (India) tree censuses | 2026-12-30 | Censuses were taken (Mumbai's 2018 count is cited as 2,975,283 trees), but only reports and totals were found, no per-tree file. |
| Delhi, Chennai, Hyderabad, Chandigarh, Ahmedabad, Nagpur, Surat, Kolkata, Jaipur, Indore, Kochi, Mysuru (India) | 2026-12-30 | No municipal per-tree layer on ArcGIS Online or in web searches. Ahmedabad's `Ahmedabad Urban Ecology - Tree records` (item `d08c3aadb6a1418c93e529361d2f260d`) is a personal account's 67 trees. |

## Parked for territory

Usable sources that sit inside or across an existing city's territory and
need a carve (and a rebuild of the neighbour) first.

| Source | Neighbour |
|---|---|
| York Region ON | Toronto (CATOR) box |
| Albury NSW | Wodonga (AUWOD) box |
| St. Albert AB | Edmonton (CAEDM) box |
| Whitby ON | Ajax (CAAJX) box |
| Unley and Burnside SA | Adelaide (AUADL) box |
| Manningham and Brimbank VIC | Melbourne (AUMEL) box |
