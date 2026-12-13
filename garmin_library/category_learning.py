"""Conservative personal classification with bounded, distance-weighted neighbours."""
from datetime import datetime, timedelta
import hashlib
import json
import math
from zoneinfo import ZoneInfo

import numpy as np
from sklearn.feature_extraction import DictVectorizer
from sklearn.neighbors import NearestNeighbors

from garmin_library.activity_identity import unique_reviewed_examples, recording_identity
from garmin_library.category_signals import zone_summary
from garmin_library.geometry import point_time

from garmin_library.category_policy import (CLASSIFIER_VERSION,MIN_REVIEWED,MIN_SUPPORT,
    MAX_NEIGHBOURS,MAX_DISTANCE,MIN_WEIGHTED_AGREEMENT)


def local_start(value,timezone):
    seconds=point_time(value)
    return datetime.fromtimestamp(seconds,ZoneInfo(timezone)) if seconds is not None else None


def numeric(value):
    try:
        number=float(value)
        return number if math.isfinite(number) and number>=0 else None
    except (TypeError,ValueError):return None


def model_vector(activity,features,destinations,timezone):
    """Fixed scales avoid magnifying rare destination indicators or sensor gaps."""
    result={};start=local_start(activity['start_time'],timezone)
    means=features.get('means',{})
    for key,value,scale,logarithmic in (
        ('duration',activity.get('duration_s'),.8,True),
        ('distance',activity.get('distance_m'),.8,True),
        ('ascent',features.get('ascent_m'),.15,True),
        ('stop_fraction',features.get('stop_fraction'),.5,False),
        ('hr',means.get('hr'),.0035,False),('cadence',means.get('cadence'),.0015,False),
        ('power',means.get('power'),.15,True),('speed',means.get('speed'),.35,True)):
        value=numeric(value)
        result[key]=(math.log2(1+value)*scale if logarithmic else value*scale) if value is not None else None
    result['loop']=.25*float(features['loop']) if features.get('loop') is not None else None
    if start:
        hour=start.hour+start.minute/60
        result.update(hour_sin=.1*math.sin(hour*math.pi/12),hour_cos=.1*math.cos(hour*math.pi/12),weekday=.1*float(start.weekday()<5))
    else:result.update(hour_sin=None,hour_cos=None,weekday=None)
    for role,destination in destinations.items():result[role+'='+destination]=.2
    return result


def feature_matrix(group,activity,features,timezone):
    rows=[model_vector(e,e['features'],e.get('destinations',{}),timezone) for e in group]
    target=model_vector(activity,features,activity.get('destinations',{}),timezone)
    # Missing readings get a training-set median and a small missing flag,
    # rather than being mistaken for a measured heart rate or power of zero.
    for key in [key for key in target if '=' not in key]:
        known=[r[key] for r in rows if r.get(key) is not None]
        if not known:
            for row in [*rows,target]:row.pop(key,None)
            continue
        median=float(np.median(known))
        for row in [*rows,target]:
            missing=row.get(key) is None
            row[key+'_missing']=.1*float(missing)
            if missing:row[key]=median
    vectorizer=DictVectorizer(sparse=False)
    # Include query-only destinations so unseen places are not silently dropped.
    matrix=vectorizer.fit_transform([*rows,target])
    return matrix[:-1],matrix[-1:]


def compatible_lengths(first,second):
    """Similarity must include genuinely comparable distance and active duration."""
    known=0
    for field in ('distance_m','duration_s'):
        a,b=numeric(first.get(field)),numeric(second.get(field))
        if a is None or b is None:continue
        if a==b==0:continue
        if min(a,b)<=0:return False
        known+=1
        if max(a,b)>2*min(a,b):return False
    return known>0


def matching_destinations(first,second):
    a=first.get('destinations',{});b=second.get('destinations',{})
    if not all(p.get('start') and p.get('end') for p in (a,b)):return False
    return (a['start'],a['end']) in ((b['start'],b['end']),(b['end'],b['start']))


def suggest(activity,features,profile,definitions,reviewed,history,examples,timezone):
    sport=activity['sport'];aid=activity['id'];start=local_start(activity['start_time'],timezone)
    eligible={d['id']:d for d in definitions if not d['archived'] and (not d['sport'] or d['sport']==sport)}
    dimensions={d['id']:d['dimension'] for d in definitions}
    candidates={};zones=zone_summary(features,profile,activity['duration_s']);decided=set(reviewed);learning={}
    def add(cid,method,reason,**extra):
        if cid not in eligible or eligible[cid]['dimension'] in decided:return
        item=candidates.setdefault(cid,{'category_id':cid,'dimension':eligible[cid]['dimension'],'evidence':[]})
        item['evidence'].append({'method':method,'reason':reason,**extra})
    groups={}
    for dimension in ('purpose','session','intensity'):
        prepared=[{**e,'dimension_labels':[cid for cid in e['labels'] if dimensions.get(cid)==dimension]} for e in examples]
        group,copies,conflicts=unique_reviewed_examples(prepared,dimension,activity)
        groups[dimension]=group
        if dimension in decided:continue
        info={'reviewed_examples':len(group),'minimum':MIN_REVIEWED,'similar_examples':0,'conflicting_duplicate_examples':conflicts}
        if dimension!='intensity' or copies:learning[dimension]=info
        if copies:
            labels={tuple(sorted(e['dimension_labels'])) for e in copies}
            if len(labels)==1:
                sources=[{'activity_id':e['id'],'start_time':e['start_time'],'has_label':True} for e in copies]
                for cid in next(iter(labels)):
                    add(cid,'same_recording','Confirmed category on another import of this same Garmin recording.',neighbors=sources)
                decided.add(dimension);info.update(status='same_recording',reason='Using a consistent confirmed review of this same recording; duplicate copies do not vote independently.')
            else:
                decided.add(dimension);info.update(status='conflicting_duplicates',reason='Imports of this recording have conflicting confirmed reviews. Choose the categories manually.')
    if zones['status']=='available':
        add(zones['label'],'measurement',f"Measured {zones['source'].replace('_',' ')}: {zones['dominant_fraction']:.0%} in the largest zone, {zones['coverage']:.0%} coverage.",zone_seconds=zones['seconds'])
    distinct={}
    for other in history:
        if other['sport']!=sport:continue
        key=recording_identity(other)
        if key not in distinct or str(other['id'])==key[1]:distinct[key]=other
    history=list(distinct.values())
    prior=[]
    for other in history:
        when=local_start(other['start_time'],timezone)
        if other['id']!=aid and other['sport']==sport and start and when and timedelta(0)<start-when<=timedelta(days=180):prior.append(other)
    durations=[r['duration_s'] for r in prior if r['duration_s'] is not None and r['duration_s']>0]
    # Cycling session labels are learned from reviewed examples. Duration alone
    # must not force a short, slow ride into Long ride or Endurance.
    if sport=='running' and len(durations)>=10 and activity['duration_s'] is not None:
        limit=max(3600,float(np.percentile(durations,75)))
        if activity['duration_s']>=limit:
            add('long-run','pattern',f"Duration exceeds {limit/60:.0f} minutes, the long-session threshold from {len(durations)} prior sessions.")
            add('endurance','pattern','Long-duration run; confirm that endurance was its intended character.')
    repetitions=features.get('explicit_interval_repetitions',0)
    if repetitions>=3:add('intervals','pattern',f'{repetitions} explicit effort/recovery pairs in recorded laps or workout steps.')
    pair=activity.get('destinations',{})
    if start and pair.get('start') and pair.get('end') and pair['start']!=pair['end']:
        similar=[]
        for other in history:
            when=local_start(other['start_time'],timezone)
            if other['id']!=aid and other['sport']==sport and other.get('destinations')==pair and when and when<start and compatible_lengths(activity,other):
                delta=abs((when.hour*60+when.minute)-(start.hour*60+start.minute));delta=min(delta,1440-delta)
                if delta<=90:similar.append(when)
        if len({x.date() for x in similar})>=5 and sum(x.weekday()<5 for x in similar)/len(similar)>=.7:
            add('commute','pattern',f'Repeated journey of comparable distance and duration between the same destinations on {len({x.date() for x in similar})} days, mostly weekdays at similar times. Purpose needs confirmation.')
    for dimension in ('purpose','session'):
        if dimension in decided:continue
        group=groups[dimension];info=learning[dimension]
        if len(group)<MIN_REVIEWED:
            info.update(status='insufficient_reviews',reason='Not enough independent reviewed activities yet.');continue
        comparable=[e for e in group if compatible_lengths(activity,e)]
        if len(comparable)<MIN_SUPPORT:
            info.update(similar_examples=len(comparable),status='insufficient_similarity',reason='Too few reviewed activities with comparable distance and duration; no learned suggestion.');continue
        matrix,query=feature_matrix(comparable,activity,features,timezone)
        distances,indices=NearestNeighbors(n_neighbors=min(MAX_NEIGHBOURS,len(comparable))).fit(matrix).kneighbors(query)
        close=[(comparable[int(index)],float(distance)) for distance,index in zip(distances[0],indices[0]) if distance<=MAX_DISTANCE]
        info['similar_examples']=len(close)
        if len(close)<MIN_SUPPORT:
            info.update(status='insufficient_similarity',reason='The nearest activities are not similar enough; no learned suggestion.');continue
        weights=[1/(distance+.1)**2 for _,distance in close];total=sum(weights);suggested=False
        for cid,definition in eligible.items():
            if definition['dimension']!=dimension:continue
            # A commute prediction additionally needs matching destinations, not
            # just other commutes being the least dissimilar examples available.
            positives=[i for i,(e,_) in enumerate(close) if cid in e['labels'] and (cid!='commute' or matching_destinations(activity,e))]
            share=sum(weights[i] for i in positives)/total
            if len(positives)>=MIN_SUPPORT and share>=MIN_WEIGHTED_AGREEMENT:
                neighbours=[{'activity_id':e['id'],'start_time':e['start_time'],'has_label':i in positives,
                    'similarity_distance':round(distance,4),'vote_weight':round(weights[i]/total,4)} for i,(e,distance) in enumerate(close)]
                add(cid,'neighbours',f'{len(positives)} of {len(close)} comparable reviewed activities support this label ({share:.0%} distance-weighted agreement; not a probability).',
                    agreement=len(positives),weighted_agreement=round(share,4),neighbors=neighbours)
                suggested=True
        info.update(status='suggested' if suggested else 'insufficient_agreement',reason='Close examples support a suggestion.' if suggested else 'Comparable examples do not provide enough consistent support; no learned suggestion.')
    suggestions=[]
    for item in candidates.values():
        item['signature']=hashlib.sha256(json.dumps(item,sort_keys=True,separators=(',',':')).encode()).hexdigest()[:24]
        suggestions.append(item)
    return suggestions,{'classifier_version':CLASSIFIER_VERSION,'zones':zones,'learning':learning,
        'training':{k:v for k,v in features.items() if k!='histograms'},'message':'Suggestions require review. Session labels can overlap.'}
