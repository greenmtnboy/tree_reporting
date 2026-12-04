"""Freeze the exact input coordinates, cartography and summer shades for a poster.

Input JSON maps named sources (see each edition's snapshot.json) to local files.
Normal poster renders use only the committed scene, without a database or network.
"""

import argparse
import hashlib
import json
from pathlib import Path

import duckdb
import numpy as np
import shapely
from matplotlib.colors import to_hex, to_rgb
from scipy.spatial import cKDTree
from shapely.geometry import box, shape
from shapely.ops import unary_union
from treelines_data import project_lonlat, project_water_polygons, visible_tree_filters

EDITIONS = Path(__file__).with_name("treelines_posters")


def summer_colors(db, trees):
    db.execute("""create temp view shades as
        select lower(trim(species)) taxon, foliage_colors colors from enrichment""")
    rows = db.execute(f"""
        select tree_id, longitude, latitude, data_source,
            coalesce(colors[1 + cast(hash(tree_id) % nullif(len(colors),0) as integer)], '') shade
        from ({trees}) t left join shades on lower(trim(t.species))=shades.taxon order by tree_id
    """).fetchnumpy()
    if len(np.unique(rows["tree_id"])) != len(rows["tree_id"]):
        raise ValueError("Tree joins must preserve one row per visible tree")
    return rows


def freeze(city, inputs):
    edition = EDITIONS / city
    spec = json.loads((edition / "edition.json").read_bytes())
    files = {k: Path(v) for k, v in inputs.items()}
    projection = spec["projection"]

    def project(lon, lat):
        return project_lonlat(lon, lat, projection)

    features = json.loads(files["boundary"].read_bytes())["features"]
    if "municipalities" in spec:
        towns = set(spec["municipalities"])
        features = [f for f in features if f["properties"]["TOWN"] in towns]
        if {f["properties"]["TOWN"] for f in features} != towns:
            raise ValueError("Missing a requested municipal boundary")
    elif len(features) != 1:
        raise ValueError(
            "An edition with multiple boundaries must name its municipalities"
        )
    polygons = [shape(f["geometry"]) for f in features]
    boundary = shapely.transform(
        unary_union(polygons) if len(polygons) > 1 else polygons[0],
        project,
        interleaved=False,
    )
    shapely.prepare(boundary)
    with duckdb.connect() as db:
        for key in files.keys() - {"boundary", "water", "ring"}:
            db.read_parquet(str(files[key])).create_view(key)
        if city == "dc":
            tree_query = """
                select p.tree_id, p.longitude, p.latitude, p.data_source,
                    coalesce(i.species, b.species, u.species, e.species) species
                from centers p left join inventory i on p.tree_id=i.tree_id
                left join baseline b on p.data_source='PREDICTED_USWAS' and p.tree_id=b.tree_id
                left join updated u on p.data_source='PREDICTED_KENILWORTH_FTV2' and p.tree_id=u.tree_id
                left join updated e on p.data_source='PREDICTED_DC_EDGE' and p.latitude=e.latitude and p.longitude=e.longitude
            """
            with np.load(files["ring"]) as ring:
                rx, ry = project(ring["lon"], ring["lat"])
                distances = ring["distance_m"]
        else:
            partitions = spec["inventory_partitions"]
            selections = []
            for table, code in partitions.items():
                filters = visible_tree_filters(code, db.table(table).columns)
                selections.append(
                    f"select tree_id, longitude, latitude, data_source, species, city "
                    f'from "{table}" where {" AND ".join(filters)}'
                )
            db.execute(
                "create temp table visible as " + " union all ".join(selections),
                list(partitions.values()),
            )
            if (
                len(partitions) > 1
                and db.execute("""
                select 1 from visible group by longitude, latitude having count(distinct city)>1 limit 1
            """).fetchone()
            ):
                raise ValueError(
                    "Resolve overlapping tree centers between source partitions before freezing"
                )
            tree_query = (
                "select tree_id, longitude, latitude, data_source, species from visible"
            )
            db.read_parquet(str(files["ring"])).create_view("metro")
            xmin, ymin, xmax, ymax = spec["viewport_lonlat"]
            coords = db.execute(
                """
                select distinct longitude, latitude from metro
                where longitude between ? and ? and latitude between ? and ? order by longitude, latitude
            """,
                [xmin, xmax, ymin, ymax],
            ).fetchnumpy()
            rx, ry = project(coords["longitude"], coords["latitude"])
            band = boundary.buffer(spec["band_width_m"] / 1000)
            shapely.prepare(band)
            keep = shapely.contains_xy(band, rx, ry) & ~shapely.intersects_xy(
                boundary, rx, ry
            )
            rx, ry = rx[keep], ry[keep]
            # Three-metre boundary samples affect only the gray alpha ramp.
            outline = shapely.get_coordinates(
                shapely.segmentize(boundary.boundary, 0.003)
            )
            distances = cKDTree(outline).query(np.column_stack([rx, ry]))[0] * 1000
        rows = summer_colors(db, tree_query)

    x, y = project(rows["longitude"], rows["latitude"])
    inside = shapely.intersects_xy(boundary, x, y)
    if city == "dc" and not inside.all():
        raise ValueError("Approved clipped DC centers do not agree with the boundary")
    x, y = x[inside], y[inside]
    shades = rows["shade"][inside]
    matched = shades != ""
    if not matched.any():
        raise ValueError("No summer shades available")
    palette, idx = np.unique(shades[matched], return_inverse=True)
    rgb = np.empty((len(x), 3), dtype=np.uint8)
    rgb[matched] = np.rint(np.array([to_rgb(c) for c in palette]) * 255).astype(
        np.uint8
    )[idx]
    median = np.rint(np.median(rgb[matched], axis=0)).astype(np.uint8)
    rgb[~matched] = median
    source = rows["data_source"][inside]
    aerial = np.char.startswith(source.astype(str), "PREDICTED_")
    clip = box(*spec["viewport_lonlat"])
    parts = []
    for f in json.loads(files["water"].read_bytes())["features"]:
        geom = shape(f["geometry"])
        if not geom.is_valid:
            geom = geom.buffer(0)
        parts.append(geom.intersection(clip))
    paths = project_water_polygons(unary_union(parts), projection)
    np.savez_compressed(
        edition / "scene.npz",
        x=x,
        y=y,
        aerial=aerial,
        rgb=rgb,
        ring_x=rx,
        ring_y=ry,
        ring_distance_m=distances,
        boundary_wkb=np.frombuffer(boundary.wkb, np.uint8),
        water_xy=np.concatenate([p.vertices for p in paths]),
        water_codes=np.concatenate([p.codes for p in paths]),
        water_splits=np.cumsum([len(p.vertices) for p in paths[:-1]]),
    )
    names, counts = np.unique(source, return_counts=True)
    provenance = {
        "tree_count": len(x),
        "excluded_outside_city": int((~inside).sum()),
        "gray_context": len(rx),
        "median_color": to_hex(median / 255),
        "unmatched_shades": int((~matched).sum()),
        "counts_by_source": dict(zip(names.tolist(), counts.tolist())),
        "inputs": {
            k: {
                "filename": f.name,
                "sha256": hashlib.sha256(f.read_bytes()).hexdigest(),
            }
            for k, f in sorted(files.items())
        },
    }
    (edition / "snapshot.json").write_text(
        json.dumps(provenance, indent=2) + "\n", encoding="utf-8"
    )
    print(city, len(x), len(rx), provenance["median_color"], flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "city", choices=sorted(p.parent.name for p in EDITIONS.glob("*/edition.json"))
    )
    parser.add_argument(
        "sources", type=Path, help="JSON map of source keys to file paths"
    )
    args = parser.parse_args()
    freeze(args.city, json.loads(args.sources.read_bytes()))
