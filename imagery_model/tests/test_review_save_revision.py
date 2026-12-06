import json
import subprocess

import pytest

from urban_tree_ml.feedback import ReviewStateConflictError, load_persisted_reviews
from urban_tree_ml.review_gallery import _primed, apply_scene_patch, read_collection


@pytest.fixture
def collection(tmp_path):
    metadata = dict(review_id='amsterdam', curation_schema_version=2,
                    curation_crs='EPSG:28992', curation_imagery_id='pdok-2025')
    sample = dict(sample_id='a', tree_id='tree-a', longitude=4.9, latitude=52.37,
                  target_x=100, target_y=100, transform_a=.3, transform_b=0,
                  transform_d=0, transform_e=-.3)
    manifest = dict(metadata=metadata, samples=[sample], scenes=[dict(
        scene_id='tile', sample_ids=['a'], image_width=512, image_height=512)])
    stored = dict(schema_version=2, metadata=metadata, scene_reviews={}, mask_regions=[],
                  tree_reviews={'tree-a': dict(status='offset', source='human',
                      corrected_longitude=4.90002, corrected_latitude=52.37001)})
    (tmp_path/'manifest.json').write_text(json.dumps(manifest))
    (tmp_path/'reviews.json').write_text(json.dumps(stored))
    return tmp_path


def test_completion_and_noop_do_not_reproject_untouched_tree(collection):
    original = json.loads((collection/'reviews.json').read_text())['tree_reviews']
    for patch in ({'scene_reviews': {'tile': {'done': True}}}, {}, {}):
        _primed.clear()  # A restart or cache eviction must not change the revision.
        _, before = read_collection(collection)
        result = apply_scene_patch(collection, 'tile', dict(base_revision=before['state_revision'], **patch))
        assert json.loads((collection/'reviews.json').read_text())['tree_reviews'] == original
        assert result['state_revision'] == load_persisted_reviews(collection)['state_revision']


def test_edit_acknowledgement_matches_cold_reload_and_conflicts_still_rejected(collection):
    _, before = read_collection(collection)
    result = apply_scene_patch(collection, 'tile', dict(base_revision=before['state_revision'],
        reviews={'a': dict(status='offset', east_m=3, north_m=1, crown_radius_m=4, source='human')}))
    assert result['state_revision'] == load_persisted_reviews(collection)['state_revision']
    saved = (collection/'reviews.json').read_bytes()
    _primed.clear()
    with pytest.raises(ReviewStateConflictError):
        apply_scene_patch(collection, 'tile', dict(base_revision=before['state_revision'], reviews={'a': {'status':'not-tree'}}))
    assert (collection/'reviews.json').read_bytes() == saved
    # Retrying the acknowledged revision after a restart succeeds.
    again = apply_scene_patch(collection, 'tile', dict(base_revision=result['state_revision']))
    assert again['state_revision'] == result['state_revision']


def test_conflict_stops_automatic_retries_and_exports_current_unsaved_delta():
    from urban_tree_ml.quality import _render_grouped_registration_html
    html = _render_grouped_registration_html([], {}, [])
    logic = html[html.index('let savedSnapshot='):html.index('function persist(sceneId=')]
    script = r'''
const assert=require('node:assert/strict');
const elements=new Map(),handlers=new Map();
const document={getElementById(id){if(!elements.has(id))elements.set(id,{hidden:true,textContent:'',addEventListener:(event,fn)=>handlers.set(id,fn)});return elements.get(id)},
 createElement:()=>({click(){}})};
const cards={inert:false},metadata={editor_scene_id:'tile'},scenes=[];
let reviewLoadError=null,serverRevision='base',syncTimer,localSaveTimer;
let reviewSaveChain=Promise.resolve();
let reviews={a:{status:'not-tree'}},sceneReviews={},maskRegions=[];
const storedState={reviews:{obsolete:{status:'aligned'}}},storageKey='draft';
const localStorage={value:null,setItem(k,v){this.value=v},removeItem(){this.value=null}};
const location={protocol:'http:'};let calls=0,code=409,exported;
const URL={createObjectURL(blob){exported=blob;return 'blob:test'},revokeObjectURL(){}};
async function fetch(){calls++;return {ok:code===200,status:code,json:async()=>code===409?{error:'Changed'}:{state_revision:'saved'}}}
''' + logic + r'''
(async()=>{
editVersion++;
assert.equal(await syncReviews(),false);
assert.equal(document.getElementById('review-save-error').hidden,false);
assert.equal(cards.inert,true);
assert.notEqual(savedVersion,editVersion);
assert.equal(await syncReviews(),false);assert.equal(calls,1);
assert.deepEqual(JSON.parse(localStorage.value).reviews,reviews);
downloadPendingDraft();const draft=JSON.parse(await exported.text());
assert.deepEqual(draft.reviews,reviews);assert.equal(draft.base_revision,'base');assert.ok(draft.base_state);
code=200;handlers.get('retry-review-save')();await reviewSaveChain;
assert.equal(calls,2);assert.equal(cards.inert,false);
assert.equal(document.getElementById('review-save-error').hidden,true);
assert.equal(localStorage.value,null);assert.equal(savedVersion,editVersion);
})().catch(error=>{console.error(error);process.exitCode=1});
'''
    subprocess.run(['node', '-'], input=script, text=True, check=True)
