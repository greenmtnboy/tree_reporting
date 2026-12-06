"""Stage a citywide NYC inventory and verified publisher-ID aliases; apply offline.

The official Socrata crosswalk must include objectid, globalid, location (WKT).
Saved annotations and frozen inputs are never rewritten. Keep the staging
directory as the provenance record and rollback backup.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import socket

import polars as pl

from urban_tree_ml.config import ProjectConfig
from urban_tree_ml.inventory_identity import restore_city_inventory, encode_review_inventory
from urban_tree_ml.published_predictions import enrich_inventory, PREDICTION_COLUMNS


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def stage(root, output, legacy_path, published_path, predictions_path, crosswalk_paths, config_path, reviewed_moves_path=None, *, crosswalk_count):
    if output.exists():
        raise ValueError('Choose a new staging directory')
    output.mkdir(parents=True)
    destination = root/'inventory/usnyc'
    current_path = destination/'inventory.parquet'
    config = ProjectConfig.model_validate(json.loads(config_path.read_text()))
    taxonomy = json.loads((destination/'taxonomy.json').read_text())
    before = {name:digest(destination/name) for name in ('inventory.parquet','taxonomy.json','summary.json')}
    for name in before:
        shutil.copy2(destination/name,output/('before-'+name))
    legacy,current,published = [pl.read_parquet(p) for p in (legacy_path,current_path,published_path)]
    raw = pl.concat([pl.read_csv(p,schema_overrides={'objectid':pl.String}) for p in crosswalk_paths])
    if crosswalk_count <= 0 or raw.height != crosswalk_count:
        raise ValueError('Crosswalk is incomplete: row count differs from the official source count')
    crosswalk = raw.select(('nyc-'+pl.col('objectid')).alias('tree_id'),
        ('nyc-'+pl.col('globalid').str.strip_chars('{} ').str.to_lowercase()).alias('published_tree_id'),
        pl.col('location').str.extract(r'POINT \(([^ ]+) ',1).cast(pl.Float64).alias('source_longitude'),
        pl.col('location').str.extract(r' ([^ ]+)\)',1).cast(pl.Float64).alias('source_latitude'))
    reviewed_moves=json.loads(reviewed_moves_path.read_text()) if reviewed_moves_path else {}
    restored,identities = restore_city_inventory(legacy,current,published,crosswalk,reviewed_moves=reviewed_moves)
    encoded = encode_review_inventory(restored,config,taxonomy)
    # Encoding is for additions/restored rows. Keep every existing local label
    # and split byte-equivalent at the value level, including intentional NaNs.
    retained = [c for c in current.columns if c not in PREDICTION_COLUMNS and c != 'post_imagery_planting']
    encoded = pl.concat([current.select(retained).join(encoded.select('tree_id','published_tree_id'),on='tree_id',how='left'),
                         encoded.join(current.select('tree_id'),on='tree_id',how='anti')],how='diagonal_relaxed')
    enriched = enrich_inventory(encoded,predictions_path,refresh=True)
    if not enriched.head(current.height).select(retained).equals(current.select(retained)):
        raise ValueError('Migration changed retained inventory values')
    identities.write_parquet(output/'identity-crosswalk.parquet')
    enriched.write_parquet(output/'inventory.parquet')
    # Report every current NYC manifest/reference without modifying it.
    references={}; inventory_ids=set(enriched['tree_id']); missing=set()
    for path in (root/'qa/registration').glob('*/manifest.json'):
        manifest=json.loads(path.read_text())
        ids={str(s.get('tree_id','')) for s in manifest.get('samples',[]) if str(s.get('tree_id','')).startswith('nyc-')}
        if not ids: continue
        missing.update(ids-inventory_ids)
        files={p.name:digest(p) for name in ('manifest.json','reviews.json','training-feedback.json','chip-tags.json') if (p:=path.parent/name).exists()}
        references[str(path.parent)]=dict(trees=len(ids),files=files)
    if missing:
        raise ValueError(f'Existing NYC references absent from restored inventory: {sorted(missing)[:10]}')
    eligible=enriched.filter(pl.col('split_eligible'))
    summary=dict(city='USNYC',rows=enriched.height,eligible_rows=eligible.height,
        split_rows=dict(eligible.group_by('split').len().iter_rows()),
        eligible_labels={'detection':eligible.height,**{k:int(eligible[v].sum()) for k,v in [('dbh','dbh_eligible'),('genus','genus_eligible'),('species','species_eligible')]}},
        selected_species=len(taxonomy['species']),selected_genera=len(taxonomy['genera']),
        taxonomy_source=str(destination/'taxonomy.json'),
        scope='citywide inventory; geographic splits do not grant training admission',
        paths={'inventory':str(current_path),'taxonomy':str(destination/'taxonomy.json')})
    (output/'summary.json').write_text(json.dumps(summary,indent=2)+'\n')
    report=dict(rows_before=current.height,rows_after=enriched.height,
        official_crosswalk_rows=crosswalk.height,expected_crosswalk_rows=crosswalk_count,legacy_links=identities.height,
        unresolved_legacy=legacy.height-identities.height,
        published_links=enriched['published_tree_id'].is_in(published['tree_id'].implode()).sum(),
        crowns=enriched['predicted_crown_width_m'].is_not_null().sum(),
        source_moves_over_10m=identities.filter(pl.col('source_move_m')>10).height,
        max_source_move_m=identities['source_move_m'].max(),reviewed_moves=reviewed_moves,
        before=before,after={n:digest(output/n) for n in ('inventory.parquet','summary.json')},
        inputs={str(p):digest(p) for p in [legacy_path,published_path,predictions_path,config_path,*crosswalk_paths]},
        references=references,applied=False)
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    return {k:v for k,v in report.items() if k not in ('inputs','references','before','after')}


def apply(root, output, port):
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=1):
            raise ValueError('Stop the curator with its guarded launcher before applying')
    except (ConnectionRefusedError,TimeoutError):
        pass
    if (root/'curation-archive/backup.lock').exists():
        raise ValueError('Curation backup is active')
    report=json.loads((output/'report.json').read_text())
    if report['applied']: raise ValueError('Migration already applied')
    destination=root/'inventory/usnyc'
    for name,sha in report['before'].items():
        if digest(destination/name)!=sha: raise ValueError('Inventory changed after staging')
    for name,sha in report['after'].items():
        if digest(output/name)!=sha: raise ValueError('Staged inventory changed')
    for directory,info in report['references'].items():
        for name,sha in info['files'].items():
            if digest(Path(directory)/name)!=sha: raise ValueError('Curation changed after staging; rebuild the audit')
    for name in ('inventory.parquet','summary.json'):
        temporary=destination/(name+'.migration-tmp')
        shutil.copy2(output/name,temporary)
        temporary.replace(destination/name)
    report['applied']=True
    (output/'report.json').write_text(json.dumps(report,indent=2)+'\n')
    return {'applied':True,'rows':report['rows_after'],'crowns':report['crowns']}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--apply',action='store_true')
    parser.add_argument('--port',type=int,default=8765)
    for name in ('legacy','published','predictions','config'):
        parser.add_argument('--'+name,type=Path)
    parser.add_argument('--crosswalk',type=Path,nargs='+')
    parser.add_argument('--crosswalk-count',type=int,help='Official Socrata count(*) captured with the crosswalk download')
    parser.add_argument('--reviewed-moves',type=Path,help='JSON of explicitly investigated large coordinate changes and reasons')
    args=parser.parse_args()
    if args.apply:
        result=apply(args.root,args.output,args.port)
    else:
        if not all((args.legacy,args.published,args.predictions,args.config,args.crosswalk,args.crosswalk_count)):
            parser.error('Staging requires --legacy, --published, --predictions, --config, --crosswalk and --crosswalk-count')
        result=stage(args.root,args.output,args.legacy,args.published,args.predictions,args.crosswalk,args.config,args.reviewed_moves,crosswalk_count=args.crosswalk_count)
    print(json.dumps(result,indent=2))
