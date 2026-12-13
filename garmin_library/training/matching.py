"""On-demand candidate ranking from explicit plans; no model training or workers."""
from contextlib import closing
from datetime import timedelta
import hashlib
import json
import math

from garmin_library.activity_identity import recording_identity
from garmin_library.errors import AppError
from garmin_library.transactions import write_transaction
from garmin_library.training.data import (METRICS,activity_rows,unique_activities,item_row,labels,
    timezone_name,local_date,calendar_date,link_owners,ascent)
from garmin_library.training import current,touch


def route_evidence(db,item,aid):
    if not item['route_id']:return None
    if db.execute('SELECT 1 FROM route_matching_jobs WHERE route_id=?',(item['route_id'],)).fetchone():return None
    state=db.execute('SELECT revision FROM route_matching_state WHERE id=1').fetchone()[0]
    row=db.execute('SELECT classification,route_coverage,shared_m,generation FROM route_track_matches WHERE route_id=? AND activity_id=?',(item['route_id'],aid)).fetchone()
    if row and row['generation']!=state:return None
    return dict(row) if row else {'classification':'none','route_coverage':0,'shared_m':0,'generation':state}


def signature(db,item,activity):
    plan={key:item[key] for key in ('week_start','scheduled_date','sport',*METRICS,'route_id')}
    plan['labels']=sorted(c['id'] for c in labels(db,item['id']))
    feedback=db.execute('SELECT labels_json FROM activity_categories WHERE activity_id=?',(activity['id'],)).fetchone()
    imported=db.execute('SELECT imported_at FROM activities WHERE id=?',(activity['id'],)).fetchone()[0]
    body={'timezone':timezone_name(db),'plan':plan,'activity':activity,'imported_at':imported,'labels':sorted(json.loads(feedback[0])) if feedback else [],'route':route_evidence(db,item,activity['id'])}
    return hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':'),allow_nan=False).encode()).hexdigest()


def candidates(db,iid,query):
    item=item_row(db,iid);tz=timezone_name(db)
    try:offset=max(0,int(query.get('offset',['0'])[0]))
    except (ValueError,TypeError):raise AppError(400,'Invalid page offset.')
    manual=query.get('manual')==['1'];all_sports=query.get('all_sports')==['1']
    search=query.get('q',[''])[0].lower().strip()
    if len(search)>160:raise AppError(400,'Search text is too long.')
    anchor=calendar_date(item['scheduled_date'] or item['week_start']);end=anchor if item['scheduled_date'] else anchor+timedelta(days=6)
    start,end_window=anchor-timedelta(days=3),end+timedelta(days=3)
    desired={c['id'] for c in labels(db,iid)}
    owners=link_owners(db)
    rejected={r['activity_id']:r['signature'] for r in db.execute('SELECT * FROM training_candidate_rejections WHERE item_id=?',(iid,))}
    rows=[]
    for activity in unique_activities(activity_rows(db)):
        day=local_date(activity,tz)
        if not manual and (day is None or not start<=day<=end_window):continue
        if (not manual or not all_sports) and activity['sport']!=item['sport']:continue
        if search and search not in (' '.join(str(activity.get(key) or '') for key in ('id','start_time','sport'))).lower():continue
        owner=owners.get(recording_identity(activity))
        if owner and owner['item_id']==iid:continue
        if owner and not manual:continue
        stamp=signature(db,item,activity)
        if rejected.get(activity['id'])==stamp and not manual:continue
        actual_labels=db.execute('SELECT labels_json FROM activity_categories WHERE activity_id=?',(activity['id'],)).fetchone()
        confirmed=set(json.loads(actual_labels[0])) if actual_labels else set()
        route=route_evidence(db,item,activity['id'])
        delta=(anchor-day).days if day and day<anchor else (day-end).days if day and day>end else 0 if day else 99999
        differences={metric:activity[metric]-item[metric] if item[metric] is not None and activity.get(metric) is not None else None for metric in ('duration_s','distance_m')}
        known=[abs(differences[m])/item[m] for m in differences if differences[m] is not None and item[m]>0]
        # Date relevance leads; route evidence, relative targets, and tags refine it.
        rank=(delta,{'full':0,'partial':1,'none':3}.get(route['classification'],2) if route else 2,
            sum(known)/len(known) if known else 1.,-len(confirmed&desired),activity['start_time'] or '',activity['id'])
        rows.append((rank,{**activity,'local_date':day.isoformat() if day else None,'date_difference_days':delta,
            'route_match':route,'matching_labels':sorted(confirmed&desired),'differences':differences,'signature':stamp,
            'already_linked':owner,'rejected':rejected.get(activity['id'])==stamp,'sport_mismatch':activity['sport']!=item['sport']}))
    rows.sort(key=lambda pair:pair[0])
    selected=rows[offset:offset+20]
    ranked=[]
    for rank,row in selected:
        row.update(ascent(db,row['id']))
        row['differences']['ascent_m']=row['ascent_m']-item['ascent_m'] if row['ascent_m'] is not None and item['ascent_m'] is not None else None
        row['evidence']=[f"{row['date_difference_days']} days outside the planned day/week" if row['date_difference_days'] else 'Recorded on the planned day or within the planned week']
        if row['route_match']:row['evidence'].append('Planned route match: '+row['route_match']['classification'])
        if row['matching_labels']:row['evidence'].append('Shares confirmed category labels with this plan')
        errors=[abs(row['differences'][m])/max(item[m],100 if m=='ascent_m' else 1) for m in METRICS if row['differences'].get(m) is not None and item[m] is not None]
        refined=(rank[0],rank[1],sum(errors)/len(errors) if errors else rank[2],*rank[3:])
        ranked.append((refined,row))
    ranked.sort(key=lambda pair:pair[0]);page=[row for _,row in ranked]
    return {'item_id':iid,'revision':item['revision'],'items':page,'total':len(rows),'offset':offset,'limit':20,
        'window_start':start.isoformat(),'window_end':end_window.isoformat(),'manual':manual}


def reject_candidate(context,iid,payload):
    aid=payload.get('activity_id');stamp=payload.get('signature')
    if not isinstance(aid,str) or not isinstance(stamp,str):raise AppError(400,'Provide an activity and candidate signature.')
    with closing(context.connect()) as db:
        def persist(c):
            item=current(c,iid,payload.get('revision'))
            row=c.execute('SELECT id,file_path,start_time,sport,duration_s,distance_m FROM activities WHERE id=?',(aid,)).fetchone()
            if row is None:raise AppError(404,'Activity not found.')
            if signature(c,item,dict(row))!=stamp:raise AppError(409,'Candidate evidence changed. Reload before rejecting.')
            c.execute('''INSERT INTO training_candidate_rejections VALUES(?,?,?) ON CONFLICT(item_id,activity_id)
                DO UPDATE SET signature=excluded.signature''',(iid,aid,stamp))
            touch(c,iid)
            return {'id':iid,'revision':item['revision']+1}
        return write_transaction(db,'training.reject',persist,job_id=iid)
