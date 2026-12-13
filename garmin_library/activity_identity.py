"""Conservative recording identities shared by import and activity classification."""
from pathlib import Path
import math
import re

from garmin_library.geometry import point_time


def filename_activity_id(path):
    stem=Path(path).stem
    # Garmin device exports also use <id>_ACTIVITY.fit. The final word is
    # a file type, not an activity identifier shared by every such export.
    match=re.search(r'(?:^|_)(\d+)_ACTIVITY$',stem,re.IGNORECASE)
    if match:return match.group(1)
    if stem.upper().endswith('_ACTIVITY'):return stem
    return stem.rsplit('_',1)[-1] if '_' in stem else stem


def recording_identity(activity):
    """Identify known Garmin recordings; never merge merely similar journeys."""
    aid=str(activity['id'])
    source=filename_activity_id(activity.get('file_path') or aid)
    canonical=source if source.isascii() and source.isdecimal() else aid
    if not canonical.isascii() or not canonical.isdecimal():return ('activity',aid)
    seconds=point_time(activity.get('start_time'))
    metrics=[]
    for key in ('distance_m','duration_s'):
        value=activity.get(key)
        try:
            if value is None or not math.isfinite(float(value)):return ('activity',aid)
            metrics.append(round(float(value),3))
        except (TypeError,ValueError):return ('activity',aid)
    if seconds is None:return ('activity',aid)
    return ('garmin',canonical,seconds,*metrics)


def unique_reviewed_examples(examples,dimension,target):
    """One consistent review per recording; self-copies never become ML evidence."""
    own=recording_identity(target);groups={};duplicates=[]
    for example in examples:
        if example['sport']!=target['sport'] or dimension not in example['reviewed']:continue
        key=recording_identity(example)
        if key==own:
            if example['id']!=target['id']:duplicates.append(example)
            continue
        if example['id']!=target['id']:groups.setdefault(key,[]).append(example)
    result=[];conflicts=0
    for key,copies in groups.items():
        # The caller supplies dimension-specific labels for conflict checks.
        sets={tuple(sorted(example['dimension_labels'])) for example in copies}
        if len(sets)>1:conflicts+=1;continue
        copies.sort(key=lambda e:(str(e['id'])!=key[1],str(e['id'])))
        result.append(copies[0])
    result.sort(key=lambda e:str(e['id']))
    return result,duplicates,conflicts
