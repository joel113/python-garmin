"""Validated, additive JSON training imports with preview and atomic confirmation."""
from contextlib import closing
import hashlib
import json
import math
import re

from garmin_library.activity_editing import sport_choices
from garmin_library.errors import AppError
from garmin_library.training import validate,_save
from garmin_library.transactions import write_transaction

IMPORT_LIMIT=1024*1024
MAX_SESSIONS=100
FIELDS={'title','sport','date','scheduled_date','week_start','duration_minutes','duration_s',
    'distance_km','distance_m','ascent_m','notes','labels','categories','route_id'}
IDENTITY_FIELDS=('title','sport','week_start','scheduled_date','duration_s','distance_m','ascent_m','notes','route_id')


def encoded(value):return json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False)


def fingerprint(values,labels):
    result={key:values.get(key) for key in IDENTITY_FIELDS}
    for key in ('duration_s','distance_m','ascent_m'):
        if result[key] is not None:result[key]=float(result[key])
    result['labels']=sorted(labels)
    return hashlib.sha256(encoded(result).encode()).hexdigest()


def existing_sessions(db):
    labels={}
    for row in db.execute('SELECT item_id,category_id FROM training_item_categories'):
        labels.setdefault(row['item_id'],[]).append(row['category_id'])
    result={}
    for row in db.execute('SELECT * FROM training_items ORDER BY created_at,id'):
        values=dict(row);result.setdefault(fingerprint(values,labels.get(row['id'],[])),row['id'])
    return result


def normalize(db,raw,default_week,definitions,sports):
    if not isinstance(raw,dict):raise AppError(400,'Each session must be a JSON object.')
    unknown=set(raw)-FIELDS
    if unknown:raise AppError(400,'Unknown session fields: '+', '.join(sorted(unknown))+'.')
    values=dict(raw)
    if 'date' in values:
        if 'scheduled_date' in values:raise AppError(400,'Use date or scheduled_date, not both.')
        values['scheduled_date']=values.pop('date')
    if not values.get('scheduled_date') and 'week_start' not in values:values['week_start']=default_week
    sport=values.get('sport')
    if isinstance(sport,str) and sport not in sports:
        normalized=re.sub(r'[\s-]+','_',sport.strip().lower())
        matches=[s for s in sports if re.sub(r'[\s-]+','_',s.lower())==normalized]
        if len(matches)==1:values['sport']=matches[0]
    for friendly,native,multiplier in (('duration_minutes','duration_s',60),('distance_km','distance_m',1000)):
        if friendly in values:
            if native in values:raise AppError(400,f'Use {friendly} or {native}, not both.')
            value=values.pop(friendly)
            if value is not None:
                if isinstance(value,bool) or not isinstance(value,(int,float)):raise AppError(400,f'{friendly} must be a finite JSON number.')
                try:value=float(value)*multiplier
                except OverflowError:raise AppError(400,f'{friendly} must be a finite JSON number.')
                if not math.isfinite(value):raise AppError(400,f'{friendly} must be a finite JSON number.')
            values[native]=value
    for field in ('duration_s','distance_m','ascent_m'):
        value=values.get(field)
        if value is not None and not isinstance(value,bool) and isinstance(value,(int,float)):
            try:value=float(value)
            except OverflowError:raise AppError(400,f'{field} must be a finite JSON number.')
            if not math.isfinite(value):raise AppError(400,f'{field} must be a finite JSON number.')
            values[field]=value
    if 'categories' in values:
        if 'labels' in values:raise AppError(400,'Use category names or label IDs, not both.')
        names=values.pop('categories')
        if not isinstance(names,list) or not all(isinstance(name,str) and name.strip() for name in names):raise AppError(400,'Categories must be a list of names.')
        chosen=[]
        for name in names:
            matches=[c for c in definitions if not c['archived'] and c['name'].casefold()==name.strip().casefold()
                and (not c['sport'] or c['sport']==values.get('sport'))]
            if not matches:raise AppError(400,f'No active category named "{name}" is available for this sport.')
            if len(matches)>1:raise AppError(400,f'Category "{name}" is ambiguous. Use labels with explicit IDs.')
            chosen.append(matches[0]['id'])
        values['labels']=chosen
    return validate(db,values)


def preview(db,payload):
    if not isinstance(payload,dict) or set(payload)-{'version','week_start','sessions','preview_token'}:
        raise AppError(400,'Use an object with sessions and optional version and week_start.')
    if isinstance(payload.get('version',1),bool) or payload.get('version',1)!=1:raise AppError(400,'Only JSON import version 1 is supported.')
    raw=payload.get('sessions')
    if not isinstance(raw,list) or not 1<=len(raw)<=MAX_SESSIONS:raise AppError(400,'Provide between 1 and 100 sessions.')
    definitions=[dict(r) for r in db.execute('SELECT * FROM categories')]
    by_id={c['id']:c for c in definitions};sports=sport_choices(db)
    existing=existing_sessions(db);seen={};rows=[];errors=[]
    for index,session in enumerate(raw,1):
        try:
            values,chosen=normalize(db,session,payload.get('week_start'),definitions,sports)
            stamp=fingerprint(values,chosen);prior=seen.get(stamp)
            row={'row':index,**values,'labels':chosen,'category_names':[by_id[cid]['name'] for cid in chosen],
                'action':'skip' if stamp in existing or prior is not None else 'create',
                'existing_id':existing.get(stamp),'duplicate_of_row':prior}
            rows.append(row);seen.setdefault(stamp,index)
        except AppError as error:errors.append({'row':index,'error':error.message})
    token=hashlib.sha256(encoded(rows).encode()).hexdigest() if not errors else None
    return {'version':1,'rows':rows,'errors':errors,'valid':not errors,
        'create_count':sum(r['action']=='create' for r in rows),'skip_count':sum(r['action']=='skip' for r in rows),
        'preview_token':token}


def preview_import(context,payload):
    with closing(context.connect()) as db:
        db.execute('BEGIN')
        return preview(db,payload)


def import_sessions(context,payload):
    if not isinstance(payload.get('preview_token'),str) or not payload['preview_token']:raise AppError(400,'Preview the sessions before importing.')
    with closing(context.connect()) as db:
        def persist(c):
            result=preview(c,payload)
            if not result['valid'] or result['preview_token']!=payload['preview_token']:
                raise AppError(409,'The JSON or matching plans/categories changed. Preview again before importing.')
            created=[]
            for row in result['rows']:
                if row['action']!='create':continue
                values={key:row[key] for key in (*IDENTITY_FIELDS,'position','manual_completed','skipped')}
                values['position']=c.execute('SELECT COALESCE(MAX(position),-1)+1 FROM training_items WHERE week_start=? AND scheduled_date IS ?',(values['week_start'],values['scheduled_date'])).fetchone()[0]
                iid=_save(c,values,row['labels']);created.append({'id':iid,'title':values['title'],'week_start':values['week_start'],'scheduled_date':values['scheduled_date']})
            return {'created':created,'created_count':len(created),'skipped_count':result['skip_count']}
        return write_transaction(db,'training.json_import',persist)
