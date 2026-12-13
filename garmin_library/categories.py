"""Personal category definitions, authoritative feedback, and analysis scheduling."""
from contextlib import closing
from datetime import date
import hashlib
import json
import math
import uuid
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from garmin_library.category_policy import CLASSIFIER_VERSION
from garmin_library.errors import AppError
from garmin_library.transactions import write_transaction

DIMENSIONS=('purpose','session','intensity')


def encoded(value):
    return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def revision(value):
    if isinstance(value,bool) or not isinstance(value,int) or value<0:
        raise AppError(400,'Provide a valid revision.')
    return value


def activity_exists(db,aid):
    if not db.execute('SELECT 1 FROM activities WHERE id=?',(aid,)).fetchone():raise AppError(404,'Activity not found.')


def definitions(db):
    return [dict(row) for row in db.execute('SELECT * FROM categories ORDER BY dimension,name,id')]


def queue_analyzed(db,sports=None):
    db.execute('UPDATE category_state SET revision=revision+1 WHERE id=1')
    where,params=('1',()) if sports is None else ('a.sport IN ('+','.join('?' for _ in sports)+')',tuple(sports)) if sports else ('0',())
    db.execute(f'''INSERT INTO category_jobs(activity_id) SELECT f.activity_id FROM category_features f
        JOIN activities a ON a.id=f.activity_id WHERE {where}
        ON CONFLICT(activity_id) DO UPDATE SET revision=revision+1,status='pending',error=NULL''',params)


def category_settings(db):
    state=dict(db.execute('SELECT * FROM category_state WHERE id=1').fetchone())
    profiles=[]
    for row in db.execute('SELECT * FROM category_zone_profiles ORDER BY sport,effective_date DESC'):
        profile=dict(row)
        for key in ('heart_rate','power'):
            profile[key]=json.loads(profile.pop(key+'_json') or 'null')
        profiles.append(profile)
    return {**state,'profiles':profiles}


def save_settings(context,payload):
    expected=revision(payload.get('revision'));timezone=payload.get('timezone','Europe/Berlin')
    try:
        if not isinstance(timezone,str):raise ValueError()
        ZoneInfo(timezone)
    except (ValueError,ZoneInfoNotFoundError):raise AppError(400,'Select a valid IANA timezone.')
    profiles=payload.get('profiles')
    if not isinstance(profiles,list) or len(profiles)>200:raise AppError(400,'Provide up to 200 zone profiles.')
    values=[];seen=set()
    for profile in profiles:
        if not isinstance(profile,dict):raise AppError(400,'Invalid zone profile.')
        sport=profile.get('sport');effective=profile.get('effective_date');preferred=profile.get('preferred_source')
        if not isinstance(sport,str) or not 0<len(sport)<=80:raise AppError(400,'Provide a sport.')
        try:
            if date.fromisoformat(effective).isoformat()!=effective:raise ValueError()
        except (TypeError,ValueError):raise AppError(400,'Provide an effective date (YYYY-MM-DD).')
        if (sport,effective) in seen:raise AppError(400,'Only one profile per sport and effective date is allowed.')
        seen.add((sport,effective))
        if preferred not in ('heart_rate','power'):raise AppError(400,'Choose heart rate or power.')
        bounds={}
        for key,maximum in (('heart_rate',250),('power',3000)):
            value=profile.get(key)
            if value is not None and (not isinstance(value,list) or len(value)!=4 or
                any(isinstance(x,bool) or not isinstance(x,(float,int)) or not math.isfinite(x) or not 0<x<=maximum for x in value) or
                any(a>=b for a,b in zip(value,value[1:]))):
                raise AppError(400,'Each configured source needs four increasing boundaries (starts of Zones 2–5).')
            bounds[key]=value
        if not bounds.get(preferred):raise AppError(400,'Configure boundaries for the preferred source.')
        pid=hashlib.sha256((sport+'|'+effective).encode()).hexdigest()[:24]
        values.append((pid,sport,effective,preferred,encoded(bounds['heart_rate']),encoded(bounds['power'])))
    with closing(context.connect()) as db:
        def persist(c):
            if c.execute('SELECT settings_revision FROM category_state').fetchone()[0]!=expected:raise AppError(409,'Settings changed. Reload before saving.')
            old=category_settings(c)
            old_profiles={p['sport']:[] for p in old['profiles']}
            for p in old['profiles']:old_profiles[p['sport']].append((p['effective_date'],p['preferred_source'],p['heart_rate'],p['power']))
            new_profiles={}
            for _,sport,effective,preferred,hr,power in values:new_profiles.setdefault(sport,[]).append((effective,preferred,json.loads(hr),json.loads(power)))
            affected=[sport for sport in old_profiles.keys() | new_profiles.keys() if sorted(old_profiles.get(sport,[]))!=sorted(new_profiles.get(sport,[]))]
            c.execute('DELETE FROM category_zone_profiles')
            c.executemany('INSERT INTO category_zone_profiles VALUES(?,?,?,?,?,?)',values)
            c.execute('UPDATE category_state SET settings_revision=settings_revision+1,timezone=? WHERE id=1',(timezone,))
            queue_analyzed(c,None if old['timezone']!=timezone else affected)
            return category_settings(c)
        return write_transaction(db,'categories.settings',persist)


def save_definition(context,payload,cid=None):
    name=payload.get('name');dimension=payload.get('dimension');sport=payload.get('sport') or None
    archived=payload.get('archived',False)
    if not isinstance(name,str) or not 0<len(name.strip())<=80 or dimension not in DIMENSIONS:
        raise AppError(400,'Provide a name (1–80 characters) and category dimension.')
    if sport is not None and (not isinstance(sport,str) or len(sport)>80):raise AppError(400,'Invalid sport restriction.')
    if not isinstance(archived,bool):raise AppError(400,'Archived must be true or false.')
    expected=revision(payload.get('revision')) if cid else None
    with closing(context.connect()) as db:
        def persist(c):
            category_id=cid or uuid.uuid4().hex
            if cid:
                old=c.execute('SELECT * FROM categories WHERE id=?',(cid,)).fetchone()
                if old is None:raise AppError(404,'Category not found.')
                if old['revision']!=expected:raise AppError(409,'Category changed. Reload before saving.')
                if old['dimension']!=dimension or old['sport']!=sport:
                    raise AppError(400,'Dimension and sport restriction cannot change; archive and create a new label instead.')
                c.execute('UPDATE categories SET name=?,archived=?,revision=revision+1 WHERE id=?',(name.strip(),archived,cid))
            else:c.execute('INSERT INTO categories(id,name,dimension,sport,archived) VALUES(?,?,?,?,?)',(category_id,name.strip(),dimension,sport,archived))
            queue_analyzed(c)
            return dict(c.execute('SELECT * FROM categories WHERE id=?',(category_id,)).fetchone())
        return write_transaction(db,'categories.definition',persist)


def activity_categories(db,aid):
    activity_exists(db,aid)
    row=db.execute('SELECT * FROM activity_categories WHERE activity_id=?',(aid,)).fetchone()
    result={'activity_id':aid,'revision':row['revision'] if row else 0,
        'labels':json.loads(row['labels_json']) if row else [],'reviewed':json.loads(row['reviewed_json']) if row else []}
    rejects=json.loads(row['rejections_json']) if row else {}
    cached=db.execute('SELECT * FROM category_suggestions WHERE activity_id=?',(aid,)).fetchone()
    analysis=json.loads(cached['analysis_json']) if cached else None
    fresh=bool(analysis and analysis.get('classifier_version',1)==CLASSIFIER_VERSION)
    defs={d['id']:d for d in definitions(db)}
    result['suggestions']=[s for s in json.loads(cached['suggestions_json'])
        if rejects.get(s['category_id'])!=s['signature'] and s['dimension'] not in result['reviewed']
        and s['category_id'] not in result['labels']
        and s['category_id'] in defs and not defs[s['category_id']]['archived']] if cached and fresh else []
    result['analysis']=analysis if fresh else None
    job=db.execute('SELECT status,error FROM category_jobs WHERE activity_id=?',(aid,)).fetchone()
    result['job']=dict(job) if job else {'status':'not_analyzed','error':None}
    if cached and not fresh and result['job']['status'] in ('completed','not_analyzed'):
        result['job']={'status':'pending','error':None}
    result['definitions']=definitions(db)
    return result


def save_assignments(context,aid,payload,*,invalidate=True):
    expected=revision(payload.get('revision'));action=payload.get('action','save')
    if action not in ('save','reject','clear'):raise AppError(400,'Unknown review action.')
    with closing(context.connect()) as db:
        def persist(c):
            current=activity_categories(c,aid)
            if current['revision']!=expected:raise AppError(409,'Categories changed. Reload this activity before saving.')
            labels=current['labels'];reviewed=current['reviewed']
            existing=c.execute('SELECT rejections_json FROM activity_categories WHERE activity_id=?',(aid,)).fetchone()
            rejects=json.loads(existing[0]) if existing else {}
            if action=='save':
                labels=payload.get('labels');reviewed=payload.get('reviewed')
                if not isinstance(labels,list) or not all(isinstance(x,str) for x in labels) or len(set(labels))!=len(labels):
                    raise AppError(400,'Provide distinct category IDs.')
                if not isinstance(reviewed,list) or not all(isinstance(x,str) and x in DIMENSIONS for x in reviewed) or len(set(reviewed))!=len(reviewed):
                    raise AppError(400,'Choose reviewed dimensions.')
                defs={d['id']:d for d in current['definitions']};sport=c.execute('SELECT sport FROM activities WHERE id=?',(aid,)).fetchone()[0]
                for label in labels:
                    d=defs.get(label)
                    if d is None:raise AppError(400,'Unknown category.')
                    if label not in current['labels'] and (d['archived'] or (d['sport'] and d['sport']!=sport)):
                        raise AppError(400,'This category is archived or belongs to another sport.')
                for dimension in ('purpose','intensity'):
                    if sum(defs[x]['dimension']==dimension for x in labels)>1:raise AppError(400,'Choose at most one purpose and intensity.')
            elif action=='clear':labels=[];reviewed=[];rejects={}
            else:
                cid=payload.get('category_id');signature=payload.get('signature')
                if not any(s['category_id']==cid and s['signature']==signature for s in current['suggestions']):
                    raise AppError(409,'Suggestion changed. Reload before rejecting.')
                rejects[cid]=signature
            c.execute('''INSERT INTO activity_categories(activity_id,revision,labels_json,reviewed_json,rejections_json)
                VALUES(?,?,?,?,?) ON CONFLICT(activity_id) DO UPDATE SET revision=excluded.revision,
                labels_json=excluded.labels_json,reviewed_json=excluded.reviewed_json,
                rejections_json=excluded.rejections_json,updated_at=CURRENT_TIMESTAMP''',
                (aid,expected+1,encoded(labels),encoded(reviewed),encoded(rejects)))
            if invalidate:
                sport=c.execute('SELECT sport FROM activities WHERE id=?',(aid,)).fetchone()[0]
                queue_analyzed(c,[sport])
            else:c.execute('UPDATE category_state SET revision=revision+1,learning_dirty=1 WHERE id=1')
            return activity_categories(c,aid)
        return write_transaction(db,'categories.feedback',persist,job_id=aid)


def analysis_status(db):
    counts={row[0]:row[1] for row in db.execute('SELECT status,COUNT(*) FROM category_jobs GROUP BY status')}
    return {'counts':counts,'total':sum(counts.values()),'library_total':db.execute('SELECT COUNT(*) FROM activities').fetchone()[0],
        'failures':[dict(r) for r in db.execute("SELECT activity_id,error FROM category_jobs WHERE status='failed' LIMIT 20")],
        'revision':db.execute('SELECT revision FROM category_state').fetchone()[0]}


def schedule_analysis(context,action):
    if action not in ('analyze','recalculate','retry'):raise AppError(400,'Choose analyze, recalculate, or retry.')
    with closing(context.connect()) as db:
        def persist(c):
            if action=='analyze':
                c.execute('''INSERT INTO category_jobs(activity_id) SELECT id FROM activities WHERE 1
                    ON CONFLICT(activity_id) DO UPDATE SET revision=revision+1,status='pending',error=NULL''')
            elif action=='recalculate':queue_analyzed(c)
            else:c.execute("UPDATE category_jobs SET revision=revision+1,status='pending',error=NULL WHERE status='failed'")
            return analysis_status(c)
        return write_transaction(db,'categories.schedule',persist)


def activity_category_summaries(db):
    names={r['id']:dict(r) for r in db.execute('SELECT * FROM categories')}
    result={}
    for row in db.execute('SELECT activity_id,labels_json FROM activity_categories'):
        result[row['activity_id']]={'categories':[names[x] for x in json.loads(row['labels_json']) if x in names]}
    for row in db.execute('SELECT s.activity_id,s.suggestions_json,s.analysis_json,c.rejections_json,c.reviewed_json,c.labels_json FROM category_suggestions s LEFT JOIN activity_categories c USING(activity_id)'):
        rejects=json.loads(row['rejections_json'] or '{}')
        reviewed=json.loads(row['reviewed_json'] or '[]')
        confirmed=json.loads(row['labels_json'] or '[]')
        fresh=json.loads(row['analysis_json']).get('classifier_version',1)==CLASSIFIER_VERSION
        pending=fresh and any(rejects.get(s['category_id'])!=s['signature'] and s['dimension'] not in reviewed and s['category_id'] not in confirmed
            and s['category_id'] in names and not names[s['category_id']]['archived'] for s in json.loads(row['suggestions_json']))
        result.setdefault(row['activity_id'],{})['category_suggestions_pending']=pending
    return result


def flush_feedback(db):
    """Durable bulk feedback survives an interrupted request without repeated full queues."""
    if db.execute('SELECT learning_dirty FROM category_state WHERE id=1').fetchone()[0]:
        queue_analyzed(db)
        db.execute('UPDATE category_state SET learning_dirty=0 WHERE id=1')
