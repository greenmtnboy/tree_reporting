import json
from types import SimpleNamespace

import polars as pl
import pytest

from urban_tree_ml.published_predictions import (
    PREDICTION_COLUMNS, enrich_inventory, refresh_inventory, attach_predictions,
)


def prediction_file(tmp_path):
    values = dict(tree_id=['same','same','other'],city=['NLAMS','USBOS','NLAMS'],
                  predicted_crown_width_m=[6.,12.,None],crown_dbh_source=['age','measured','none'])
    for column in PREDICTION_COLUMNS:
        values.setdefault(column,[None]*3)
    path=tmp_path/'predictions.parquet'
    pl.DataFrame(values).write_parquet(path)
    return path


def test_generic_exact_city_id_join_preserves_rows_labels_and_order(tmp_path):
    source=prediction_file(tmp_path)
    frame=pl.DataFrame(dict(tree_id=['missing','same','same','other'],city=['NLAMS','NLAMS','USBOS','NLAMS'],
                            diameter_at_breast_height=[None,None,10.,None],latitude=[1.,2.,3.,4.]))
    enriched=enrich_inventory(frame,source)
    assert enriched.select(frame.columns).equals(frame)
    assert enriched['predicted_crown_width_m'].to_list()==[None,6.,12.,None]
    assert enriched['crown_dbh_source'].to_list()==[None,'age','measured','none']
    assert set(PREDICTION_COLUMNS)<=set(enriched.columns)
    # Already-enriched final parquets need no network/join.
    assert enrich_inventory(enriched,'does-not-exist').equals(enriched)
    data=pl.read_parquet(source)
    unrelated=data.head(1).with_columns(pl.lit('not-in-this-inventory').alias('tree_id'))
    pl.concat([data,unrelated,unrelated]).write_parquet(source)
    assert enrich_inventory(frame,source).equals(enriched)
    pl.concat([data,data.head(1)]).write_parquet(source)
    with pytest.raises(ValueError,match='duplicate'):
        enrich_inventory(frame,source)


def test_final_parquet_supplies_render_copy_and_refresh_invalidates_cache(tmp_path):
    source=prediction_file(tmp_path)
    inventory=tmp_path/'inventory.parquet'
    original=pl.DataFrame(dict(tree_id=['same','missing'],city=['NLAMS']*2,diameter_at_breast_height=[None,4.]))
    original.write_parquet(inventory)
    refresh_inventory(inventory,source)
    assert pl.read_parquet(inventory).select(original.columns).equals(original)
    samples=[dict(tree_id='same',dbh_in=None),dict(tree_id='missing',dbh_in=4.),dict(tree_id='manual-new',dbh_in=None)]
    attached=attach_predictions(samples,inventory)
    assert attached[0]['predicted_crown_width_m']==6.
    assert attached[1]['predicted_crown_width_m'] is None
    assert 'predicted_crown_width_m' not in attached[2]
    assert 'predicted_crown_width_m' not in samples[0]
    json.dumps(attached,allow_nan=False)
    data=pl.read_parquet(source).with_columns(pl.lit(8.).alias('predicted_crown_width_m'))
    data.write_parquet(source);refresh_inventory(inventory,source)
    assert attach_predictions(samples,inventory)[0]['predicted_crown_width_m']==8.


def test_inventory_reader_retains_predictions_without_turning_them_into_measured_labels(tmp_path):
    from urban_tree_ml.inventory import _read_inventory, _add_source_label_eligibility
    path=tmp_path/'final.parquet'
    data=pl.DataFrame(dict(tree_id=['same'],city=['NLAMS'],data_source=['CITY'],species=['Tilia americana'],
                           plant_date=['1980-01-01'],diameter_at_breast_height=[None],latitude=[52.],longitude=[4.]))
    enriched=enrich_inventory(data,prediction_file(tmp_path))
    enriched.write_parquet(path)
    inventory=SimpleNamespace(parquet_url=str(path),city='NLAMS',min_dbh_in=4,max_dbh_in=60,excluded_species=[])
    result=_add_source_label_eligibility(_read_inventory(SimpleNamespace(inventory=inventory)),inventory)
    assert result.iloc[0].predicted_crown_width_m==6.
    assert not result.iloc[0].dbh_eligible
    assert result.iloc[0].crown_dbh_source=='age'

def test_default_uses_each_rows_current_city_partition_and_exact_id(tmp_path, monkeypatch):
    from urban_tree_ml import published_predictions as pub
    monkeypatch.setattr(pub, 'PREDICTIONS_URL', str(tmp_path/'{city}.parquet'))
    data = pl.read_parquet(prediction_file(tmp_path))
    for city, labels in [('USLAX', ['laxb-2','lax-1']), ('NLAMS', ['laxb-1'])]:
        part = data.head(2).with_columns(pl.lit(city).alias('city'), pl.Series('tree_id', labels if len(labels)==2 else labels+['other']))
        part.write_parquet(tmp_path/(city.lower()+'.parquet'))
    frame = pl.DataFrame({'tree_id':['laxb-2','laxb-1','laxb-1'], 'city':['USLAX','uslax','NLAMS']})
    result = enrich_inventory(frame)
    assert result.select(frame.columns).equals(frame)
    assert result['predicted_crown_width_m'].to_list() == [6.,None,6.]
