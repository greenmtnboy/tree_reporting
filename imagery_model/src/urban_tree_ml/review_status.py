"""Shared first/second-pass review choices for chip and registration galleries."""
import re

REVIEW_STATUSES = (
    ('all', 'All statuses'), ('pending', 'Unreviewed'),
    ('not-final', 'Not final reviewed'), ('second-pending', 'First pass only'),
    ('done', 'Done (any pass)'), ('more-done', 'Final reviewed'),
    ('auto-curated', 'Auto-curated'),
)


def auto_curated_scene_ids(context, manifest):
    """Automatic provenance is independent of a person's completion flags."""
    import json
    from types import SimpleNamespace
    from urban_tree_ml.chip_tags import load_tags, chip_key
    scenes = {s.get('validation_chip_id'):s for s in manifest['scenes'] if s.get('validation_chip_id')}
    selected=set()
    for path in (context.directory/'auto-curated').glob('*.json'):
        try:
            draft=json.loads(path.read_text())
            scene=scenes.get(draft.get('chip'))
            if (scene and draft.get('schema_version')==1 and draft.get('matches')
                    and draft.get('city')==context.city and draft.get('scene')==scene['scene_id']
                    and draft.get('imagery_id')==manifest['metadata'].get('curation_imagery_id')
                    and draft.get('split')=='train' and scene.get('splits')==['train']):
                selected.add(scene['scene_id'])
        except (OSError, ValueError, TypeError):
            continue
    tagged={key for key,entry in load_tags(context)['chips'].items() if 'auto-curated' in entry.get('tags',[])}
    if tagged:
        bundle=SimpleNamespace(raster_path=context.raster,config=context.config)
        for chip,scene in scenes.items():
            if chip_key(bundle,chip) in tagged: selected.add(scene['scene_id'])
    return selected


def inject_review_status_options(html):
    # Coverage's separate workflow status (including not-in-review) is not a
    # first/second-pass completion selector and intentionally does not match.
    for identifier, all_value in [('review-status', 'all'), ('status', '')]:
        options = ''.join(f'<option value="{all_value if value == "all" else value}">{label}</option>'
                          for value, label in REVIEW_STATUSES)
        html = re.sub(f'(<select id="{identifier}">).*?(</select>)',
                      lambda match: match[1] + options + match[2], html, flags=re.S)
    return html
