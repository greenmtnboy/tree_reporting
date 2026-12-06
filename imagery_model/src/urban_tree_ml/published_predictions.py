"""Carry shared published predictions through inventory exports into curator views."""
from functools import lru_cache
import re
from pathlib import Path
from uuid import uuid4

import duckdb
import polars as pl

PREDICTIONS_URL = 'https://storage.googleapis.com/trilogy_public_models/duckdb/trees/{city}_tree_predictions_v2.parquet'
PREDICTION_COLUMNS = (
    'age_years', 'predicted_dbh_cm', 'dbh_model_level', 'dbh_model_taxon', 'dbh_model_n',
    'crown_dbh_source', 'predicted_crown_width_m', 'crown_model_level', 'crown_model_taxon',
    'crown_model_n', 'predicted_height_m', 'predicted_age_years', 'prediction_inputs_published_through',
)
CROWN_COLUMNS = ('predicted_crown_width_m', 'crown_dbh_source', 'crown_model_level',
                 'crown_model_taxon', 'prediction_inputs_published_through')


def enrich_inventory(frame, source=None, *, refresh=False):
    """Exact city/ID left join; retain measured labels, coordinates, order, and rows."""
    if 'predicted_crown_width_m' in frame.columns and not refresh:
        return frame
    cities = frame['city'].str.to_uppercase().drop_nulls().unique().to_list()
    if not cities:
        return frame
    with duckdb.connect() as connection:
        if source is None:
            # Each derived-city job publishes its own current ID namespace.
            # Some inventory exports include trees from several municipal sources.
            if not all(re.fullmatch(r'[A-Z0-9]+', c) for c in cities):
                raise ValueError('Invalid published prediction city code')
            sources = [(PREDICTIONS_URL.format(city=c.lower()), [c]) for c in sorted(cities)]
        else:
            sources = [(str(source), cities)]
        if any(path.startswith('https://') for path, _ in sources):
            connection.execute('LOAD httpfs')
            connection.execute('SET http_timeout=30')
        parts = []
        for path, codes in sources:
            query = ('SELECT tree_id, upper(city) AS _prediction_city, ' + ', '.join(PREDICTION_COLUMNS)
                     + ' FROM read_parquet(?) WHERE upper(city) IN (' + ','.join('?' for _ in codes) + ')')
            parts.append(pl.from_arrow(connection.sql(query, params=[path, *codes]).to_arrow_table()))
        predictions = pl.concat(parts)
    # A curator ID may predate a publisher's ID migration. Keep that durable
    # annotation key while joining only the explicitly verified published ID.
    # Null in this column means unresolved; never fall back to a reused old ID.
    identity = 'published_tree_id' if 'published_tree_id' in frame.columns else 'tree_id'
    keys = frame.select(pl.col(identity).alias('tree_id'), pl.col('city').str.to_uppercase().alias('_prediction_city')).unique()
    predictions = predictions.join(keys, on=['tree_id','_prediction_city'], how='semi')
    if predictions.select('tree_id','_prediction_city').n_unique() != predictions.height:
        raise ValueError('Published predictions have duplicate city/tree IDs')
    base = frame.drop([c for c in PREDICTION_COLUMNS if c in frame.columns])
    return (base.with_columns(pl.col('city').str.to_uppercase().alias('_prediction_city'),
                              pl.col(identity).alias('_prediction_id'))
            .join(predictions.rename({'tree_id':'_prediction_id'}),
                  on=['_prediction_id','_prediction_city'], how='left', validate='m:1', maintain_order='left')
            .drop('_prediction_city', '_prediction_id'))


def refresh_inventory(path, source=None):
    """Refresh prediction columns in a mutable inventory export, never a frozen run."""
    path = Path(path)
    before = (path.stat().st_mtime_ns, path.stat().st_size)
    original = pl.read_parquet(path)
    enriched = enrich_inventory(original, source, refresh=True)
    temporary = path.with_suffix('.' + uuid4().hex + '.tmp')
    try:
        enriched.write_parquet(temporary)
        if before != (path.stat().st_mtime_ns, path.stat().st_size):
            raise ValueError('Inventory changed during prediction refresh')
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    return {'rows': enriched.height, 'crowns': enriched['predicted_crown_width_m'].is_not_null().sum()}


@lru_cache(maxsize=8)
def _inventory_crowns(path, modified_ns, size):
    names = pl.read_parquet_schema(path)
    columns = [c for c in CROWN_COLUMNS if c in names]
    if not columns:
        return None
    frame = pl.read_parquet(path, columns=['tree_id', *columns])
    if frame['tree_id'].n_unique() != frame.height:
        raise ValueError('Inventory has duplicate tree IDs')
    if 'prediction_inputs_published_through' in frame.columns:
        frame = frame.with_columns(pl.col('prediction_inputs_published_through').cast(pl.String))
    return frame


def attach_predictions(samples, inventory_path):
    """Enrich the render copy only, using the final inventory's published columns."""
    path = Path(inventory_path)
    if not path.is_file():
        return samples
    stat = path.stat()
    frame = _inventory_crowns(str(path), stat.st_mtime_ns, stat.st_size)
    if frame is None:
        return samples
    ids = [str(s['tree_id']) for s in samples if s.get('tree_id')]
    rows = {r['tree_id']:r for r in frame.filter(pl.col('tree_id').is_in(ids)).to_dicts()}
    return [{**sample, **rows.get(str(sample.get('tree_id')), {})} for sample in samples]
