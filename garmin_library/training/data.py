"""Training queries, local calendar dates, and small derived activity summaries."""
from datetime import date,datetime,timedelta
import math
from zoneinfo import ZoneInfo

from garmin_library.activity_identity import recording_identity
from garmin_library.errors import AppError
from garmin_library.geometry import point_time,gps_discontinuity

METRICS=('duration_s','distance_m','ascent_m')


def calendar_date(value):
    try:
        parsed=date.fromisoformat(value)
        if parsed.isoformat()!=value:raise ValueError()
        return parsed
    except (ValueError,TypeError):raise AppError(400,'Use a calendar date in YYYY-MM-DD format.')


def monday(value):
    value=calendar_date(value) if isinstance(value,str) else value
    return (value-timedelta(days=value.weekday())).isoformat()


def timezone_name(db):
    return db.execute('SELECT timezone FROM category_state WHERE id=1').fetchone()[0]


def local_date(activity,tz):
    seconds=point_time(activity.get('start_time'))
    return datetime.fromtimestamp(seconds,ZoneInfo(tz)).date() if seconds is not None else None


def activity_rows(db):
    return [dict(r) for r in db.execute('SELECT id,file_path,start_time,sport,duration_s,distance_m FROM activities')]


def unique_activities(rows):
    recordings={}
    for row in rows:
        key=recording_identity(row)
        if key not in recordings or str(row['id'])==key[1]:recordings[key]=row
    return list(recordings.values())


def ascent(db,aid):
    """Estimate only from continuous, valid stored elevation pairs; no source IO."""
    previous=None;total=0.;valid=0;pairs=0
    for row in db.execute('SELECT lat,lon,timestamp,altitude FROM track_points WHERE activity_id=? ORDER BY seq',(aid,)):
        point=(row['lat'],row['lon'],point_time(row['timestamp']))
        try:alt=float(row['altitude']) if row['altitude'] is not None else None
        except (ValueError,TypeError):alt=None
        if alt is not None and (not math.isfinite(alt) or not -1000<=alt<=10000):alt=None
        if previous is not None:
            pairs+=1
            before,before_alt=previous
            if alt is not None and before_alt is not None and not gps_discontinuity(before,point):
                delta=alt-before_alt
                # Reject abrupt sensor/GPS elevation spikes.
                elapsed=point[2]-before[2] if point[2] is not None and before[2] is not None else None
                plausible=0<elapsed<=300 and abs(delta)/elapsed<=10 if elapsed is not None else abs(delta)<=100
                if plausible:total+=max(0,delta);valid+=1
        previous=(point,alt)
    return {'ascent_m':total if valid else None,'ascent_estimated':bool(valid),
        'elevation_coverage':valid/pairs if pairs else 0.}


def link_owners(db):
    result={}
    for row in db.execute('''SELECT a.id,a.file_path,a.start_time,a.sport,a.duration_s,a.distance_m,
        l.item_id,t.title,t.week_start FROM training_activity_links l JOIN activities a ON a.id=l.activity_id
        JOIN training_items t ON t.id=l.item_id'''):
        row=dict(row);key=recording_identity(row)
        if key in result:
            if row['item_id'] not in result[key]['item_ids']:
                result[key]['item_ids'].append(row['item_id']);result[key]['title']+=' / '+row['title']
        else:result[key]={'item_id':row['item_id'],'item_ids':[row['item_id']],'title':row['title'],'week_start':row['week_start'],'activity_id':row['id']}
    return result


def item_row(db,iid):
    row=db.execute('SELECT * FROM training_items WHERE id=?',(iid,)).fetchone()
    if row is None:raise AppError(404,'Training item not found.')
    return dict(row)


def labels(db,iid):
    return [dict(r) for r in db.execute('''SELECT c.* FROM categories c JOIN training_item_categories p
        ON p.category_id=c.id WHERE p.item_id=? ORDER BY c.dimension,c.name,c.id''',(iid,))]


def linked_activities(db,item,tz):
    rows=[dict(r) for r in db.execute('''SELECT a.id,a.file_path,a.start_time,a.sport,a.duration_s,a.distance_m
        FROM training_activity_links l JOIN activities a ON a.id=l.activity_id WHERE l.item_id=? ORDER BY a.start_time,a.id''',(item['id'],))]
    result=[]
    for activity in unique_activities(rows):
        day=local_date(activity,tz)
        result.append({**activity,**ascent(db,activity['id']),'local_date':day.isoformat() if day else None,
            'sport_mismatch':activity['sport']!=item['sport']})
    return result


def item_detail(db,iid,tz=None):
    item=item_row(db,iid);tz=tz or timezone_name(db)
    item['categories']=labels(db,iid);item['labels']=[c['id'] for c in item['categories']]
    item['activities']=linked_activities(db,item,tz)
    item['status']='skipped' if item['skipped'] else 'completed' if item['manual_completed'] or item['activities'] else 'planned'
    route=db.execute('SELECT id,name,distance_m,ascent_m FROM planned_routes WHERE id=?',(item['route_id'],)).fetchone() if item['route_id'] else None
    item['route']=dict(route) if route else None
    actual={metric:None for metric in METRICS}
    coverage={}
    for metric in METRICS:
        known=[a[metric] for a in item['activities'] if a.get(metric) is not None]
        actual[metric]=sum(known) if known else None
        coverage[metric]={'known':len(known),'total':len(item['activities'])}
    item['actual']=actual;item['actual_coverage']=coverage
    item['differences']={metric:actual[metric]-item[metric] if actual[metric] is not None and item[metric] is not None else None for metric in METRICS}
    item['warnings']=['A linked activity has a different sport.'] if any(a['sport_mismatch'] for a in item['activities']) else []
    owners=link_owners(db)
    if any(len(owners.get(recording_identity(a),{}).get('item_ids',[]))>1 for a in item['activities']):item['warnings'].append('A recording now duplicates one linked to another training item. Review the links.')
    if any(c['sport'] and c['sport']!=item['sport'] for c in item['categories']):item['warnings'].append('A retained planned category belongs to another sport.')
    return item


def week_detail(db,week):
    start=calendar_date(week)
    if start.weekday()!=0:raise AppError(400,'Week must start on Monday.')
    tz=timezone_name(db)
    items=[item_detail(db,r[0],tz) for r in db.execute('SELECT id FROM training_items WHERE week_start=? ORDER BY scheduled_date IS NULL,scheduled_date,position,id',(week,))]
    totals={'items':len(items),'completed':sum(i['status']=='completed' for i in items),'skipped':sum(i['status']=='skipped' for i in items)}
    included=[i for i in items if i['status']!='skipped']
    actual_activities=unique_activities([a for i in included for a in i['activities']])
    totals['planned']={metric:sum(i[metric] or 0 for i in included) for metric in METRICS}
    totals['planned_known']={metric:sum(i[metric] is not None for i in included) for metric in METRICS}
    totals['actual']={metric:sum(a[metric] or 0 for a in actual_activities) for metric in METRICS}
    totals['actual_known']={metric:sum(a[metric] is not None for a in actual_activities) for metric in METRICS}
    return {'week_start':week,'timezone':tz,'today':datetime.now(ZoneInfo(tz)).date().isoformat(),
        'items':items,'totals':totals}


def track_training(db,aid):
    row=db.execute('SELECT * FROM activities WHERE id=?',(aid,)).fetchone()
    if row is None:raise AppError(404,'Activity not found.')
    owner=link_owners(db).get(recording_identity(dict(row)))
    return {'activity_id':aid,'item':item_detail(db,owner['item_id']) if owner else None}


def detail_snapshot(db,iid):
    db.execute('BEGIN')
    try:return item_detail(db,iid)
    finally:db.rollback()
