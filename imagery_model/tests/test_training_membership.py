import json
from pathlib import Path

import numpy as np
import polars as pl
import rasterio
from rasterio.transform import from_origin

from urban_tree_ml.training_membership import annotate_training_use, classify_footprints, training_rows


def setup_run(tmp_path):
    run=tmp_path/'runs/model';run.mkdir(parents=True)
    (run/'COMPLETE').write_text('complete')
    image=tmp_path/'imagery/usbos/2023/image.tif';image.parent.mkdir(parents=True)
    with rasterio.open(image,'w',driver='GTiff',width=20,height=20,count=1,dtype='uint8',crs='EPSG:26919',transform=from_origin(300000,4700000,.3,.3)) as f:
        f.write(np.ones((1,20,20),dtype='uint8'))
    config={'inventory':{'city':'USBOS'},'imagery':{'local_raster':str(image),'chip_pixels':4}}
    (run/'config-usbos.json').write_text(json.dumps(config))
    (run/'run-metadata.json').write_text(json.dumps({'chip_manifest':'/remote/chips/model/chips.parquet','config':config}))
    (run/'more-done-training-audit.json').write_text(json.dumps({'train':1,'validation':1,'membership':[
        {'city':'usbos','source_chip_id':'r000000_c000000','split':'train'},
        {'city':'usbos','source_chip_id':'r000001_c000000','split':'validation'}]}))
    return run,image


def test_actual_membership_not_inference_or_prefilter_catalog(tmp_path):
    run,image=setup_run(tmp_path)
    rows=[{'chip_id':c} for c in ['r000000_c000000','r000001_c000000','shift_r000002_c000002']]
    result=annotate_training_use(rows,tmp_path,'model',image,4,'usbos')
    assert [r['training_use'] for r in result]==['used','not-used','overlap']
    assert all(r['training_use_run']=='model' for r in result)
    # A city's pre-filter export cannot override the consumed membership.
    build=tmp_path/'chips/model-usbos';build.mkdir(parents=True)
    pl.DataFrame({'chip_id':['r000001_c000000'],'split':['train']}).write_parquet(build/'chips.parquet')
    assert annotate_training_use(rows,tmp_path,'model',image,4,'usbos')[1]['training_use']=='not-used'
    (run/'more-done-training-audit.json').unlink()
    assert {r['training_use'] for r in annotate_training_use(rows,tmp_path,'model',image,4,'usbos')}=={'unknown'}


def test_consumed_manifest_wins_and_validation_is_not_training(tmp_path):
    run,image=setup_run(tmp_path)
    path=tmp_path/'chips/model/chips.parquet';path.parent.mkdir(parents=True)
    pl.DataFrame({'city':['usbos','usbos'],'source_chip_id':['r000001_c000000','r000000_c000000'],
                  'split':['train','validation']}).write_parquet(path)
    result=annotate_training_use([{'chip_id':'r000000_c000000'},{'chip_id':'r000001_c000000'}],tmp_path,'model',image,4,'usbos')
    assert [r['training_use'] for r in result]==['not-used','used']
    assert result[0]['training_use_evidence']=='Consumed training manifest'


def test_auto_training_supplements_and_missing_or_wrong_imagery(tmp_path):
    run,image=setup_run(tmp_path)
    inputs=tmp_path/'run-inputs/model';inputs.mkdir(parents=True)
    (inputs/'auto-curated-training.json').write_text(json.dumps({'run':'model','tiles':[
        {'source':'usbos','chip':'r000002_c000000','split':'train'}]}))
    rows=[{'chip_id':'r000002_c000000'}]
    assert annotate_training_use(rows,tmp_path,'model',image,4,'usbos')[0]['training_use']=='used'
    other=image.with_name('different-imagery.tif');other.write_bytes(image.read_bytes())
    assert annotate_training_use(rows,tmp_path,'model',other,4,'usbos')[0]['training_use']=='not-used'
    image.unlink()
    assert annotate_training_use(rows,tmp_path,'model',other,4,'usbos')[0]['training_use']=='unknown'


def test_crop_boundaries_are_not_overlap():
    assert classify_footprints((4,0,8,4),[(0,0,4,4)])=='not-used'
    assert classify_footprints((2,0,6,4),[(0,0,4,4)])=='overlap'
    assert classify_footprints((0,0,4,4),[(0,0,4,4)])=='used'
