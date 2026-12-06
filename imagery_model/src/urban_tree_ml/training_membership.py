"""Review badges from a run's actual training membership, never inference coverage."""
import json
from pathlib import Path

import numpy as np
import polars as pl

from urban_tree_ml.catalog_imagery import resolve_catalog_raster, matches_catalog_imagery
from urban_tree_ml.chip_geometry import chip_offsets


def training_rows(root, run):
    """Prefer the consumed joint manifest; collected membership audits are equivalent.

    Per-city build manifests can precede the final admission filter and are NOT
    evidence that a tile trained the model. Missing evidence returns unknown.
    """
    directory = Path(root)/'runs'/run
    metadata_path = directory/'run-metadata.json'
    if not (directory/'COMPLETE').exists() or not metadata_path.exists():
        return None, 'Completed training record unavailable'
    metadata = json.loads(metadata_path.read_text())
    source = str(metadata.get('chip_manifest','')).replace('\\','/')
    manifest = None
    if '/chips/' in source:
        candidate = (Path(root)/'chips'/source.split('/chips/',1)[1]).resolve()
        if candidate.is_relative_to((Path(root)/'chips').resolve()) and candidate.is_file():
            manifest = candidate
    if manifest is not None:
        frame = pl.read_parquet(manifest)
        source_id = 'source_chip_id' if 'source_chip_id' in frame.columns else 'chip_id'
        city = metadata.get('config',{}).get('inventory',{}).get('city','').lower()
        if 'city' not in frame.columns:
            if not city: return None, 'Training source identity unavailable'
            frame = frame.with_columns(pl.lit(city).alias('city'))
        rows = frame.select('city',pl.col(source_id).alias('source_chip_id'),'split').to_dicts()
        evidence = 'Consumed training manifest'
    else:
        path = directory/'more-done-training-audit.json'
        if not path.exists(): return None, 'Consumed training manifest unavailable'
        audit = json.loads(path.read_text())
        rows = audit.get('membership',[])
        if not rows or sum(r['split']=='train' for r in rows) != audit.get('train') or sum(r['split']=='validation' for r in rows) != audit.get('validation'):
            return None, 'Training membership audit is incomplete'
        # This audit is written before explicitly admitted automatic supplements.
        auto = Path(root)/'run-inputs'/run/'auto-curated-training.json'
        if auto.exists():
            spec = json.loads(auto.read_text())
            if spec.get('run') != run or not spec.get('tiles'):
                return None, 'Automatic training membership unavailable'
            rows += [dict(city=r['source'],source_chip_id=r['chip'],split=r['split']) for r in spec['tiles']]
        evidence = 'Frozen training membership audit'
    if any(not r.get('city') or not r.get('source_chip_id') or r.get('split') not in ('train','validation','test') for r in rows):
        return None, 'Invalid training membership'
    return rows, evidence


def classify_footprints(query, trained, *, tolerance=1e-3):
    """Exact windows and overlapping shifted crops are distinct badges."""
    if not len(trained): return 'not-used'
    a = np.asarray(trained,dtype=float)
    if np.any(np.all(np.abs(a-np.asarray(query))<=tolerance,axis=1)): return 'used'
    x0,y0,x1,y1=query
    if np.any((a[:,0]<x1-tolerance)&(a[:,2]>x0+tolerance)&(a[:,1]<y1-tolerance)&(a[:,3]>y0+tolerance)):
        return 'overlap'
    return 'not-used'


def annotate_training_use(rows, root, run, raster, chip_pixels, city):
    """Read only small membership exports; include selected-run provenance."""
    import rasterio
    from collections import defaultdict
    try:
        members,evidence = training_rows(root,run)
        if members is None: raise ValueError(evidence)
        sources=defaultdict(list)
        for row in members:
            if row['split']=='train': sources[row['city'].lower()].append(row['source_chip_id'])
        rectangles=[]
        with rasterio.open(raster) as target:
            inverse=~target.transform
            for source,chips in sources.items():
                if source.split('-')[0] != city.lower(): continue
                config_path=Path(root)/'runs'/run/('config-'+source+'.json')
                if not config_path.exists():
                    metadata=json.loads((Path(root)/'runs'/run/'run-metadata.json').read_text())
                    config=metadata.get('config',{})
                    if config.get('inventory',{}).get('city','').lower()!=source:
                        raise ValueError('Training source configuration unavailable')
                else: config=json.loads(config_path.read_text())
                source_raster=resolve_catalog_raster(root,config['imagery'].get('local_raster'))
                if source_raster is None: raise ValueError('Training imagery identity unavailable')
                if not matches_catalog_imagery(root,source_raster,raster,allow_resolution_derivative=True):
                    continue
                with rasterio.open(source_raster) as image:
                    if image.crs!=target.crs: raise ValueError('Training imagery grid differs')
                    size=config['imagery']['chip_pixels']
                    for chip in chips:
                        row,col=chip_offsets(chip,size)
                        points=[inverse*(image.transform*p) for p in ((col,row),(col+size,row),(col,row+size),(col+size,row+size))]
                        xs,ys=zip(*points)
                        rectangles.append((min(xs),min(ys),max(xs),max(ys)))
        def badge(row):
            y,x=chip_offsets(row['chip_id'],chip_pixels)
            status=classify_footprints((x,y,x+chip_pixels,y+chip_pixels),rectangles)
            return {**row,'training_use':status,'training_use_run':run,'training_use_evidence':evidence}
        return [badge(row) for row in rows]
    except (OSError,ValueError,KeyError,TypeError) as error:
        return [{**row,'training_use':'unknown','training_use_run':run,'training_use_evidence':str(error)} for row in rows]


TRAINING_BADGE_JS = r'''
function trainingUseBadge(chip){
 const status=chip.training_use||'unknown',labels={used:'Used in this training run','not-used':'Not in this training run',overlap:'Training crop overlaps',unknown:'Training use unknown'};
 const color={used:'#f1bd68','not-used':'#8ed7b1',overlap:'#f1bd68',unknown:'#bdc8d5'}[status]||'#bdc8d5';
 const title=`${chip.training_use_run||state.training_run_id||'Selected run'} · ${chip.training_use_evidence||'Membership unavailable'}. Selected run only; excludes ancestor/pretraining exposure. Overlap means some pixels were used in a shifted or differently sized crop.`;
 return `<span class="training-use-badge" data-training-use="${escapeHtml(status)}" title="${escapeHtml(title)}" style="display:inline-block;border:1px solid ${color};color:${color};border-radius:4px;padding:2px 5px;font-size:11px">${labels[status]||labels.unknown}</span>`;
}
'''
