import json
import subprocess
from types import SimpleNamespace

from urban_tree_ml.review_status import auto_curated_scene_ids, inject_review_status_options
from urban_tree_ml.review_gallery import gallery_page
from urban_tree_ml.model_debug import MODEL_DEBUG_HTML


def test_draft_provenance_is_scoped_and_independent_of_human_completion(tmp_path):
    context=SimpleNamespace(directory=tmp_path/'review',city='usbos',config=SimpleNamespace(paths=SimpleNamespace(annotations=tmp_path/'annotations')))
    folder=context.directory/'auto-curated';folder.mkdir(parents=True)
    scene=dict(scene_id='scene-1',validation_chip_id='r000000_c000000',splits=['train'],sample_ids=['a'])
    manifest={'metadata':{'curation_imagery_id':'image-A'},'scenes':[scene]}
    draft=dict(schema_version=1,city='usbos',imagery_id='image-A',scene='scene-1',chip='r000000_c000000',split='train',matches=[{'tree_id':'a'}])
    path=folder/'r000000_c000000.json';path.write_text(json.dumps(draft))
    selected=auto_curated_scene_ids(context,manifest)
    assert selected=={'scene-1'}
    state={'scene_reviews':{}}
    result=gallery_page(manifest,state,{'status':['auto-curated']},auto_curated=selected)
    assert result['total']==1 and result['items'][0]['auto_curated']
    assert not result['items'][0]['done'] and not result['items'][0]['more_done']
    path.write_text(json.dumps({**draft,'imagery_id':'image-B'}))
    assert not auto_curated_scene_ids(context,manifest)


def test_dropdown_and_client_filter_include_auto_curated():
    html=inject_review_status_options('<select id="review-status"></select><select id="status"></select>')
    assert html.count('<option value="auto-curated">Auto-curated</option>')==2
    start=MODEL_DEBUG_HTML.index('function matchesReviewStatus(')
    end=MODEL_DEBUG_HTML.index('\n',start)
    script="const assert=require('node:assert/strict');const $=()=>({value:'auto-curated'});"+MODEL_DEBUG_HTML[start:end]+"""
assert.equal(matchesReviewStatus({auto_curated:true}),true);
assert.equal(matchesReviewStatus({reviewed:true,more_done:true}),false);
assert.equal(matchesReviewStatus({auto_curated:true,more_done:true}),true);
assert.equal(matchesReviewStatus(undefined),false);
"""
    subprocess.run(['node','-'],input=script,text=True,check=True)
