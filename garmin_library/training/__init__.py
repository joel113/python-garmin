"""Local training plans and explicit, revision-checked activity associations."""
from contextlib import closing
from datetime import timedelta
import math
import uuid

from garmin_library.activity_editing import sport_choices
from garmin_library.activity_identity import recording_identity
from garmin_library.errors import AppError
from garmin_library.transactions import write_transaction
from garmin_library.training.data import (METRICS,calendar_date,monday,item_row,item_detail,week_detail,
    timezone_name,link_owners,labels,detail_snapshot)


def revision(value):
    if isinstance(value,bool) or not isinstance(value,int) or value<1:raise AppError(400,'Provide the current training item revision.')
    return value


def current(db,iid,expected):
    item=item_row(db,iid)
    if item['revision']!=revision(expected):raise AppError(409,'This training item changed. Reload before saving.')
    return item


def touch(db,iid):
    db.execute('UPDATE training_items SET revision=revision+1,updated_at=CURRENT_TIMESTAMP WHERE id=?',(iid,))


def validate(db,payload,old=None):
    old=old or {};value={**old,**payload}
    title=value.get('title');sport=value.get('sport');notes=value.get('notes','')
    if not isinstance(title,str) or not 1<=len(title.strip())<=160:raise AppError(400,'Provide a title (1–160 characters).')
    if sport not in sport_choices(db):raise AppError(400,'Choose an available sport.')
    if not isinstance(notes,str) or len(notes)>20000:raise AppError(400,'Notes must contain at most 20,000 characters.')
    week=value.get('week_start');scheduled=value.get('scheduled_date')
    if scheduled is not None and not isinstance(scheduled,str):raise AppError(400,'Use a planned date or null for a flexible session.')
    scheduled=scheduled or None
    if scheduled:
        scheduled=calendar_date(scheduled).isoformat();week=monday(scheduled)
    elif calendar_date(week).weekday()!=0:raise AppError(400,'Choose a Monday for the flexible week.')
    position=value.get('position',0)
    if isinstance(position,bool) or not isinstance(position,int) or not 0<=position<=100000:raise AppError(400,'Invalid session order.')
    manual=value.get('manual_completed',False);skipped=value.get('skipped',False)
    if ('manual_completed' in payload and not isinstance(payload['manual_completed'],bool)) or ('skipped' in payload and not isinstance(payload['skipped'],bool)):raise AppError(400,'Completion and skipped flags must be booleans.')
    if manual not in (True,False,0,1) or skipped not in (True,False,0,1):raise AppError(400,'Completion and skipped flags must be booleans.')
    if manual and skipped:raise AppError(400,'A session cannot be completed and skipped.')
    route=value.get('route_id') or None
    if route is not None and (not isinstance(route,str) or not db.execute('SELECT 1 FROM planned_routes WHERE id=?',(route,)).fetchone()):raise AppError(400,'Select an existing planned route.')
    result={'title':title.strip(),'sport':sport,'notes':notes,'week_start':week,'scheduled_date':scheduled,
        'position':position,'route_id':route,'manual_completed':int(manual),'skipped':int(skipped)}
    for key in METRICS:
        number=value.get(key)
        if number is not None and (isinstance(number,bool) or not isinstance(number,(int,float)) or not math.isfinite(number) or number<0 or (key!='ascent_m' and number==0)):
            raise AppError(400,'Targets must be positive finite values; ascent may be zero.')
        result[key]=number
    chosen=payload.get('labels',old.get('labels',[]))
    if not isinstance(chosen,list) or not all(isinstance(cid,str) for cid in chosen) or len(set(chosen))!=len(chosen):raise AppError(400,'Choose distinct category IDs.')
    definitions={r['id']:dict(r) for r in db.execute('SELECT * FROM categories')}
    for cid in chosen:
        c=definitions.get(cid)
        if not c:raise AppError(400,'Unknown category.')
        if cid not in old.get('labels',[]) and (c['archived'] or (c['sport'] and c['sport']!=sport)):raise AppError(400,'Category is archived or belongs to another sport.')
    for dimension in ('purpose','intensity'):
        if sum(definitions[cid]['dimension']==dimension for cid in chosen)>1:raise AppError(400,'Choose one purpose and intensity at most.')
    return result,chosen


def _save(db,values,labels,iid=None):
    if iid:
        db.execute('UPDATE training_items SET '+','.join(key+'=?' for key in values)+',revision=revision+1,updated_at=CURRENT_TIMESTAMP WHERE id=?',(*values.values(),iid))
        db.execute('DELETE FROM training_item_categories WHERE item_id=?',(iid,))
    else:
        iid=uuid.uuid4().hex
        db.execute('INSERT INTO training_items(id,'+','.join(values)+') VALUES('+','.join('?' for _ in range(len(values)+1))+')',(iid,*values.values()))
    db.executemany('INSERT INTO training_item_categories VALUES(?,?)',[(iid,cid) for cid in labels])
    return iid


def save_item(context,payload,iid=None):
    with closing(context.connect()) as db:
        def persist(c):
            old={**item_row(c,iid),'labels':[r['id'] for r in labels(c,iid)]} if iid else None
            if iid:current(c,iid,payload.get('revision'))
            values,chosen=validate(c,payload,old)
            if values['skipped'] and iid and c.execute('SELECT 1 FROM training_activity_links WHERE item_id=?',(iid,)).fetchone():raise AppError(409,'Unlink recorded activities before skipping this session.')
            if iid is None and 'position' not in payload:
                values['position']=c.execute('SELECT COALESCE(MAX(position),-1)+1 FROM training_items WHERE week_start=? AND scheduled_date IS ?',(values['week_start'],values['scheduled_date'])).fetchone()[0]
            return _save(c,values,chosen,iid)
        saved=write_transaction(db,'training.save',persist,job_id=iid)
        return detail_snapshot(db,saved)


def delete_item(context,iid,payload):
    with closing(context.connect()) as db:
        def persist(c):
            current(c,iid,payload.get('revision'))
            c.execute('DELETE FROM training_items WHERE id=?',(iid,))
            return {'deleted':iid}
        return write_transaction(db,'training.delete',persist,job_id=iid)


def copy_items(context,payload,iid=None,week=None):
    target=calendar_date(payload.get('week_start'))
    if target.weekday()!=0:raise AppError(400,'Choose a target Monday.')
    with closing(context.connect()) as db:
        def persist(c):
            if iid:current(c,iid,payload.get('revision'));sources=[{**item_row(c,iid),'labels':[r['id'] for r in labels(c,iid)]}]
            else:
                source=calendar_date(week)
                if source.weekday()!=0:raise AppError(400,'Source week must start on Monday.')
                sources=[{**dict(r),'labels':[v['id'] for v in labels(c,r['id'])]} for r in c.execute('SELECT * FROM training_items WHERE week_start=? ORDER BY scheduled_date,position,id',(week,))]
            supplied=payload.get('source_revisions')
            if not iid and isinstance(supplied,dict):
                for expected in supplied.values():revision(expected)
            if not iid and (not isinstance(supplied,dict) or supplied!={i['id']:i['revision'] for i in sources}):
                raise AppError(409,'The source week changed. Reload before copying.')
            ids=[]
            for source in sources:
                offset=(calendar_date(source['scheduled_date'])-calendar_date(source['week_start'])).days if source['scheduled_date'] else None
                proposal={**source,'week_start':target.isoformat(),'scheduled_date':(target+timedelta(days=offset)).isoformat() if offset is not None else None,
                    'manual_completed':False,'skipped':False}
                values,chosen=validate(c,proposal,source)
                values['position']=c.execute('SELECT COALESCE(MAX(position),-1)+1 FROM training_items WHERE week_start=? AND scheduled_date IS ?',(values['week_start'],values['scheduled_date'])).fetchone()[0]
                ids.append(_save(c,values,chosen))
            return {'copied':ids,'week_start':target.isoformat()}
        return write_transaction(db,'training.copy',persist,job_id=iid)


def update_links(context,iid,payload):
    ids=payload.get('activity_ids')
    if not isinstance(ids,list) or len(ids)>100 or not all(isinstance(aid,str) for aid in ids) or len(set(ids))!=len(ids):raise AppError(400,'Choose at most 100 distinct activities.')
    with closing(context.connect()) as db:
        def persist(c):
            item=current(c,iid,payload.get('revision'))
            if ids and item['skipped']:raise AppError(409,'Reopen this session before linking activities.')
            owners=link_owners(c);seen=set()
            for aid in ids:
                row=c.execute('SELECT * FROM activities WHERE id=?',(aid,)).fetchone()
                if row is None:raise AppError(404,'Recorded activity not found.')
                identity=recording_identity(dict(row));owner=owners.get(identity)
                if identity in seen:raise AppError(409,'These are duplicate imports of the same recording.')
                if owner and any(owner_id!=iid for owner_id in owner['item_ids']):raise AppError(409,'This recording is already linked to '+owner['title']+'. Unlink it there first.')
                seen.add(identity)
            c.execute('DELETE FROM training_activity_links WHERE item_id=?',(iid,))
            c.executemany('INSERT INTO training_activity_links(item_id,activity_id) VALUES(?,?)',[(iid,aid) for aid in ids])
            c.executemany('DELETE FROM training_candidate_rejections WHERE item_id=? AND activity_id=?',[(iid,aid) for aid in ids])
            touch(c,iid)
            return iid
        saved=write_transaction(db,'training.links',persist,job_id=iid)
        return detail_snapshot(db,saved)


def order_item(context,iid,payload):
    direction=payload.get('direction')
    if isinstance(direction,bool) or not isinstance(direction,int) or direction not in (-1,1):raise AppError(400,'Choose an order direction of -1 or 1.')
    with closing(context.connect()) as db:
        def persist(c):
            item=current(c,iid,payload.get('revision'))
            group=[dict(r) for r in c.execute('SELECT id,position FROM training_items WHERE week_start=? AND scheduled_date IS ? ORDER BY position,id',(item['week_start'],item['scheduled_date']))]
            index=next(i for i,row in enumerate(group) if row['id']==iid);other=index+direction
            if 0<=other<len(group):
                group[index],group[other]=group[other],group[index]
                for position,row in enumerate(group):
                    if row['position']!=position:
                        c.execute('UPDATE training_items SET position=? WHERE id=?',(position,row['id']));touch(c,row['id'])
            return iid
        saved=write_transaction(db,'training.order',persist,job_id=iid)
        return detail_snapshot(db,saved)
