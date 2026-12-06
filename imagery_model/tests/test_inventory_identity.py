import polars as pl
import pytest

from urban_tree_ml.inventory_identity import restore_city_inventory
from urban_tree_ml.published_predictions import enrich_inventory, PREDICTION_COLUMNS


def test_restore_full_city_preserves_curator_keys_and_joins_only_verified_identity(tmp_path):
    legacy = pl.DataFrame(dict(tree_id=['nyc-1','nyc-2','nyc-3'],city=['USNYC']*3,
                              longitude=[-74.]*3,latitude=[40.]*3,species=['old']*3))
    current = legacy.head(1).with_columns(pl.lit('saved').alias('species'),pl.lit('validation').alias('split'))
    published = pl.DataFrame(dict(tree_id=['nyc-uuid1','nyc-uuid2','nyc-new'],city=['USNYC']*3,
                                 longitude=[-74.]*3,latitude=[40.]*3,species=['new']*3))
    crosswalk = pl.DataFrame(dict(tree_id=['nyc-1','nyc-2'],published_tree_id=['nyc-uuid1','nyc-uuid2'],
                                 source_longitude=[-74.]*2,source_latitude=[40.]*2))
    result, _ = restore_city_inventory(legacy,current,published,crosswalk)
    assert result['tree_id'].to_list() == ['nyc-1','nyc-2','nyc-3','nyc-new']
    assert result['published_tree_id'].to_list() == ['nyc-uuid1','nyc-uuid2',None,'nyc-new']
    assert result.head(1).select(current.columns).equals(current)
    predictions = pl.DataFrame(dict(tree_id=['nyc-uuid1','nyc-3','nyc-new'],city=['USNYC']*3,
                                    predicted_crown_width_m=[6.,99.,8.]))
    predictions = predictions.with_columns([pl.lit(None).alias(c) for c in PREDICTION_COLUMNS if c not in predictions.columns])
    path=tmp_path/'predictions.parquet'; predictions.write_parquet(path)
    attached = enrich_inventory(result,path)
    assert attached['predicted_crown_width_m'].to_list()==[6.,None,None,8.]
    assert attached.select(result.columns).equals(result)
    # Duplicate mappings and suspicious coordinate changes cannot be applied.
    with pytest.raises(ValueError,match='unique'):
        restore_city_inventory(legacy,current,published,pl.concat([crosswalk,crosswalk.head(1)]))
    with pytest.raises(ValueError,match='100 m'):
        restore_city_inventory(legacy,current,published,crosswalk.with_columns(pl.lit(-73.).alias('source_longitude')))


def test_review_metadata_uses_existing_split_policy_and_preserves_pinned_split():
    from types import SimpleNamespace
    from urban_tree_ml.config import SplitConfig
    from urban_tree_ml.inventory_identity import encode_review_inventory
    from urban_tree_ml.splits import Block, split_for_block, _is_guarded
    frame=pl.DataFrame(dict(tree_id=['old','new'],longitude=[-74.,-74.01],latitude=[40.7,40.71],
                           species=['Tilia americana','Unknown'],plant_date=[None,None],
                           diameter_at_breast_height=[10.,None],split=['test',None],split_eligible=[False,None]))
    cfg=SimpleNamespace(split=SplitConfig(projected_crs='EPSG:32618',block_size_m=768,guard_m=64,
        train_fraction=.7,validation_fraction=.15,test_fraction=.15),seed=42,
        inventory=SimpleNamespace(min_dbh_in=4,max_dbh_in=60,excluded_species=['Unknown']))
    result=encode_review_inventory(frame,cfg,dict(species=['Tilia americana'],genera=['Tilia']))
    old,new=result.to_dicts()
    assert old['split']=='test' and not old['split_eligible']
    block=Block(new['split_block_x'],new['split_block_y'])
    assert new['split']==split_for_block(block,cfg.split,cfg.seed)
    assert new['split_eligible']==(not _is_guarded(new['projected_x'],new['projected_y'],block,new['split'],cfg.split,cfg.seed))
    assert old['species_id']==0 and old['dbh_eligible']
    assert new['species_id']==-1 and not new['dbh_eligible'] and not new['taxon_eligible']
