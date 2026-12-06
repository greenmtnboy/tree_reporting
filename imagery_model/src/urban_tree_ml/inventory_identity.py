"""Restore a city inventory while keeping durable curator annotation identities."""
import math

import numpy as np
import polars as pl
from pyproj import Transformer

from urban_tree_ml.published_predictions import PREDICTION_COLUMNS
from urban_tree_ml.splits import Block, split_for_block, _is_guarded


def verified_crosswalk(legacy, crosswalk, *, reviewed_moves=None):
    """Use an official ID crosswalk, never a nearest-tree or prefix guess.

    Coordinates are a reuse/error check, not a matching algorithm. Large moves
    require investigation rather than silently moving an annotation's identity.
    """
    for column in ('tree_id', 'published_tree_id'):
        if crosswalk[column].null_count() or crosswalk[column].n_unique() != crosswalk.height:
            raise ValueError(f'Crosswalk {column} must be non-null and unique')
    joined = legacy.select('tree_id', 'longitude', 'latitude').join(crosswalk, on='tree_id', how='inner', validate='1:1')
    delta = (((pl.col('longitude')-pl.col('source_longitude'))*85000).pow(2)
             + ((pl.col('latitude')-pl.col('source_latitude'))*111000).pow(2)).sqrt()
    joined = joined.with_columns(delta.alias('source_move_m'))
    reviewed_moves = reviewed_moves or {}
    if any(not isinstance(reason,str) or not reason.strip() for reason in reviewed_moves.values()):
        raise ValueError('Reviewed coordinate moves require a written reason')
    if joined.filter(pl.col('source_move_m').is_null() | ~pl.col('source_move_m').is_finite() |
                     ((pl.col('source_move_m') > 100) & ~pl.col('tree_id').is_in(list(reviewed_moves)))).height:
        raise ValueError('Official ID mapping moved over 100 m or has invalid coordinates; investigate before migration')
    return joined.select('tree_id', 'published_tree_id', 'source_move_m')


def restore_city_inventory(legacy, current, published, crosswalk, *, reviewed_moves=None):
    """Keep historical geometry/labels and curator keys; append new published IDs.

    An unresolved historical row remains explicitly unlinked. It cannot acquire
    a prediction by falling back to an old numeric ID. Published IDs are unique
    across retained rows and additions, so overlapping review tiles don't seed
    the same tree under both names.
    """
    for frame in (legacy, current, published):
        if frame['tree_id'].null_count() or frame['tree_id'].n_unique() != frame.height:
            raise ValueError('Inventory tree IDs must be non-null and unique')
    if set(legacy['city'].str.to_uppercase()) != set(published['city'].str.to_uppercase()):
        raise ValueError('Inventories must belong to the same city')
    # Existing local rows are authoritative for their labels/positions/splits.
    kept = pl.concat([current, legacy.join(current.select('tree_id'), on='tree_id', how='anti')], how='diagonal_relaxed')
    identities = verified_crosswalk(kept, crosswalk, reviewed_moves=reviewed_moves)
    kept = kept.drop([c for c in (*PREDICTION_COLUMNS, 'published_tree_id') if c in kept.columns])
    kept = kept.join(identities.select('tree_id', 'published_tree_id'), on='tree_id', how='left', validate='1:1', maintain_order='left')
    if kept['published_tree_id'].drop_nulls().n_unique() != kept['published_tree_id'].drop_nulls().len():
        raise ValueError('Two curator trees resolve to the same published tree')
    additions = published.join(kept.select(pl.col('published_tree_id').alias('tree_id')).drop_nulls(), on='tree_id', how='anti')
    additions = additions.with_columns(pl.col('tree_id').alias('published_tree_id'))
    result = pl.concat([kept, additions], how='diagonal_relaxed')
    if result['tree_id'].n_unique() != result.height:
        raise ValueError('Published and curator ID namespaces collide')
    return result, identities


def encode_review_inventory(frame, config, taxonomy):
    """Fill review metadata using the existing geographic split policy.

    Retained split/eligibility values win. These are geographic assignments,
    not permission to train on uncurated inventory or evaluate sealed tests.
    """
    xy = Transformer.from_crs('EPSG:4326', config.split.projected_crs, always_xy=True)
    xs, ys = xy.transform(frame['longitude'].to_numpy(), frame['latitude'].to_numpy())
    if not np.isfinite(xs).all() or not np.isfinite(ys).all():
        raise ValueError('Inventory contains invalid coordinates')
    size = config.split.block_size_m
    blocks = [Block(math.floor(x/size), math.floor(y/size)) for x,y in zip(xs,ys)]
    splits = {b:split_for_block(b,config.split,config.seed) for b in set(blocks)}
    values = dict(projected_x=xs, projected_y=ys,
                  split_block_x=[b.x for b in blocks], split_block_y=[b.y for b in blocks],
                  split=[splits[b] for b in blocks],
                  split_eligible=[not _is_guarded(x,y,b,splits[b],config.split,config.seed) for x,y,b in zip(xs,ys,blocks)])
    for name, value in values.items():
        frame = frame.with_columns(pl.Series('_computed',value)).with_columns(
            (pl.coalesce(name,'_computed') if name in frame.columns else pl.col('_computed')).alias(name)).drop('_computed')
    # Taxonomy comes from the curator, never a newly inferred vocabulary.
    species_ids = dict(zip(taxonomy['species'],range(len(taxonomy['species']))))
    genus_ids = dict(zip(taxonomy['genera'],range(len(taxonomy['genera']))))
    frame = frame.with_columns(pl.col('plant_date').cast(pl.Date),
        pl.col('species').str.strip_chars().str.split(' ').list.first().alias('genus'))
    frame = frame.with_columns(
        pl.col('species').replace_strict(species_ids,default=-1,return_dtype=pl.Int32).alias('species_id'),
        pl.col('genus').replace_strict(genus_ids,default=-1,return_dtype=pl.Int32).alias('genus_id'),
        (pl.col('diameter_at_breast_height').is_finite() & pl.col('diameter_at_breast_height').is_between(config.inventory.min_dbh_in,config.inventory.max_dbh_in)).fill_null(False).alias('dbh_eligible'),
        (pl.col('species').is_not_null() & (pl.col('species')!='') & ~pl.col('species').is_in(config.inventory.excluded_species)).alias('taxon_eligible'))
    frame = frame.with_columns((pl.col('taxon_eligible') & (pl.col('species_id')>=0)).alias('species_eligible'),
        (pl.col('taxon_eligible') & (pl.col('genus_id')>=0)).alias('genus_eligible'),
        pl.when('dbh_eligible').then(pl.col('diameter_at_breast_height').log1p()).otherwise(float('nan')).alias('dbh_log1p'))
    # A single acquisition's planting cutoff cannot describe a citywide source.
    return frame.drop('post_imagery_planting', strict=False)
