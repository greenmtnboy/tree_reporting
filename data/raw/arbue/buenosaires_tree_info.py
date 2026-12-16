#!/usr/bin/env -S uv run
# /// script
# requires-python = ">=3.13"
# dependencies = ["pyarrow", "requests", "pytrilogy>=0.3.580"]
# ///
"""Buenos Aires' street tree census (arbolado publico lineal, 2017-2018).

**`altura_arbol` is total height in metres**, whole metres (370,180 rows;
365,858 filled, median 8, none zero or negative, the tallest 40), published
as `recorded_height_m`; the 4,322 blanks are null.  Measured 2026-12-16.
"""

import io
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.csv as pv
from trilogy.io import run

sys.path.insert(0, str(Path(__file__).parent.parent))
from shared.ingest import (
    cm_to_inches,
    enforce_tree_schema,
    normalize_species,
    stream_table_batches,
    validate_coordinates,
)

DATASET_URL = 'https://cdn.buenosaires.gob.ar/datosabiertos/datasets/atencion-ciudadana/arbolado-publico-lineal/arbolado-publico-lineal-2017-2018.csv'


def download_csv() -> io.BytesIO:
    import requests

    response = requests.get(DATASET_URL, stream=True, timeout=300)
    response.raise_for_status()
    buf = io.BytesIO()
    for chunk in response.iter_content(chunk_size=1024 * 1024):
        if chunk:
            buf.write(chunk)
    buf.seek(0)
    return buf


def load_table(csv_bytes: io.BytesIO) -> pa.Table:
    return pv.read_csv(
        csv_bytes,
        convert_options=pv.ConvertOptions(
            strings_can_be_null=True,
            column_types={
                'long': pa.string(),
                'lat': pa.string(),
                'nro_registro': pa.string(),
                'nombre_cientifico': pa.string(),
                'diametro_altura_pecho': pa.string(),
                'altura_arbol': pa.float64(),
            },
        ),
    )


def transform(table: pa.Table) -> pa.Table:
    n = table.num_rows
    ids = table['nro_registro'].to_pylist()
    species_raw = table['nombre_cientifico'].to_pylist()
    diam_raw = table['diametro_altura_pecho'].to_pylist()
    height_raw = table['altura_arbol'].to_pylist()
    lat_raw = table['lat'].to_pylist()
    lon_raw = table['long'].to_pylist()

    return pa.table({
        'tree_id': pa.array([f'bue-{value}' if value else None for value in ids], type=pa.string()),
        'city': pa.array(['ARBUE'] * n, type=pa.string()),
        'species': pa.array([normalize_species(value) for value in species_raw], type=pa.string()),
        'plant_date': pa.array([None] * n, type=pa.date32()),
        'latitude': pa.array([float(value) if value not in (None, '') else None for value in lat_raw], type=pa.float64()),
        'longitude': pa.array([float(value) if value not in (None, '') else None for value in lon_raw], type=pa.float64()),
        'diameter_at_breast_height': pa.array([cm_to_inches(value) for value in diam_raw], type=pa.float64()),
        'recorded_height_m': pa.array([value if value is not None and value > 0 else None for value in height_raw], type=pa.float64()),
    })


def tree_info() -> pa.Table:
    # Batched: the Arrow table is compact, but `transform` calls
    # `.to_pylist()` on each column, materialising a Python object per
    # value across all ~355k rows. See shared.ingest.stream_table_batches.
    table = stream_table_batches(
        load_table(download_csv()), transform, label='Buenos Aires ingest'
    )
    table = validate_coordinates(table, city='Buenos Aires', city_code='ARBUE')
    table = enforce_tree_schema(table, city='Buenos Aires', data_source="BUENOSAIRES_OPENDATA")
    return table


if __name__ == "__main__":
    raise SystemExit(run(tree_info))
