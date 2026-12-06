import json
from types import SimpleNamespace

import polars as pl
import pytest

import migrate_nyc_inventory as migration


def test_staging_refuses_partial_official_crosswalk_without_changing_inventory(tmp_path, monkeypatch):
    directory = tmp_path/'inventory/usnyc'
    directory.mkdir(parents=True)
    inventory = directory/'inventory.parquet'
    pl.DataFrame({'tree_id':['nyc-1']}).write_parquet(inventory)
    before = inventory.read_bytes()
    (directory/'taxonomy.json').write_text('{}')
    (directory/'summary.json').write_text('{}')
    config = tmp_path/'config.json'
    config.write_text('{}')
    monkeypatch.setattr(migration, 'ProjectConfig', SimpleNamespace(model_validate=lambda _:None))
    crosswalk = tmp_path/'crosswalk.csv'
    crosswalk.write_text('objectid,globalid,location\n1,uuid,POINT (0 0)\n')
    with pytest.raises(ValueError, match='Crosswalk is incomplete'):
        migration.stage(tmp_path,tmp_path/'staged',inventory,inventory,inventory,
                        [crosswalk],config,crosswalk_count=2)
    assert inventory.read_bytes() == before
    assert (tmp_path/'staged/before-inventory.parquet').read_bytes() == before


def test_apply_refuses_inventory_changed_after_staging(tmp_path, monkeypatch):
    directory = tmp_path/'inventory/usnyc'
    directory.mkdir(parents=True)
    inventory = directory/'inventory.parquet'
    inventory.write_bytes(b'newer inventory')
    output = tmp_path/'staged'
    output.mkdir()
    (output/'report.json').write_text(json.dumps({'applied':False,'before':{'inventory.parquet':'old-sha'}}))
    def refused(*args, **kwargs):
        raise ConnectionRefusedError()
    monkeypatch.setattr(migration.socket,'create_connection',refused)
    with pytest.raises(ValueError,match='Inventory changed after staging'):
        migration.apply(tmp_path,output,8765)
    assert inventory.read_bytes() == b'newer inventory'
