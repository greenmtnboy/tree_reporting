import subprocess

from urban_tree_ml.crown_overlay import CROWN_JS
from urban_tree_ml.quality import _render_grouped_registration_html


def test_inventory_estimate_never_borrows_a_vision_crown():
    script = r'''
const assert=require('node:assert/strict');
const window={predictedCrownBySample:{missing:12,palm:15,known:20},crownCoefficients:{
 'genus:Tilia':{scale:1,b:.5,dbh_max_cm:100,fit_level:'genus',fit_taxon:'Tilia'},
 'division:Angiosperm':{scale:.5,b:.5,dbh_max_cm:100,fit_level:'division',fit_taxon:'Angiosperm'}}};
''' + CROWN_JS + r'''
assert.equal(window.estimateCrown({sample_id:'missing',species:'Tilia americana',dbh_in:null}),null);
assert.equal(window.estimateCrown({sample_id:'palm',species:'Palm',dbh_in:20}),null);
const tree={sample_id:'known',species:'Tilia americana',dbh_in:10};
assert.ok(Math.abs(window.estimateCrown(tree).width_m-window.talloReviewScale(10)*2*Math.sqrt(25.4))<1e-9);
window.predictedCrownBySample.known=100;
assert.ok(Math.abs(window.estimateCrown(tree).width_m-window.talloReviewScale(10)*2*Math.sqrt(25.4))<1e-9);
assert.equal(window.estimateCrown({species:'Palm',crown_radius_m:3}).width_m,6);
const published={sample_id:'missing',species:'Tilia americana',dbh_in:null,predicted_crown_width_m:6.4,
 crown_dbh_source:'age',crown_model_level:'genus',crown_model_taxon:'Tilia'};
assert.equal(window.estimateCrown(published).width_m,6.4);
assert.ok(window.crownDescription(published).includes('age-derived DBH'));
assert.equal(window.estimateCrown({...published,crown_radius_m:5}).width_m,10);
assert.ok(Math.abs(window.estimateCrown({...published,dbh_in:10}).width_m-window.talloReviewScale(10)*2*Math.sqrt(25.4))<1e-9);
assert.equal(window.estimateCrown({...published,predicted_crown_width_m:null}),null);
assert.equal(window.estimateCrown({...published,predicted_crown_width_m:-1}),null);
'''
    result=subprocess.run(['node','-'],input=script,text=True,capture_output=True)
    assert result.returncode==0,result.stderr
    html=_render_grouped_registration_html([],{},[])
    assert 'loadCrownFallback' not in html
    assert 'predictedCrownBySample' not in html
