"""Same-origin category review/settings endpoints."""
from contextlib import closing
import logging
import sqlite3
from urllib.parse import parse_qs, unquote, urlsplit

from garmin_library import categories
from garmin_library.errors import AppError
from garmin_library.transactions import write_transaction

LOG=logging.getLogger(__name__)


def handle(handler,method):
    path=urlsplit(handler.path).path
    parts=path.strip('/').split('/')
    context=handler.context
    try:
        if method=='GET':
            with closing(context.connect()) as db:
                db.execute('BEGIN')
                if path=='/api/category-settings':return handler.send_json(categories.category_settings(db))
                if path=='/api/category-analysis':return handler.send_json(categories.analysis_status(db))
                if len(parts)==4 and parts[:2]==['api','track'] and parts[3]=='categories':
                    return handler.send_json(categories.activity_categories(db,unquote(parts[2])))
                if path=='/api/categories':return handler.send_json(categories.definitions(db))
                if path=='/api/categories/review':
                    query=parse_qs(urlsplit(handler.path).query)
                    try:offset=max(0,int(query.get('offset',['0'])[0]))
                    except ValueError:raise AppError(400,'Invalid page offset.')
                    mode=query.get('mode',['pending'])[0]
                    if mode not in ('pending','all'):raise AppError(400,'Choose pending or all activities.')
                    # Cache payloads are small. Build a bounded response without returning sensor data.
                    summaries=categories.activity_category_summaries(db)
                    rows=[]
                    for row in db.execute('SELECT id,start_time,sport,distance_m,duration_s FROM activities ORDER BY start_time DESC,id'):
                        summary=summaries.get(row['id'],{})
                        if mode=='pending' and not summary.get('category_suggestions_pending'):continue
                        rows.append({**dict(row),**summary})
                    page=rows[offset:offset+50]
                    for row in page:
                        detail=categories.activity_categories(db,row['id'])
                        row.update({key:detail[key] for key in ('revision','labels','reviewed','suggestions','job')})
                    return handler.send_json({'items':page,'total':len(rows),'offset':offset,'limit':50})
        else:
            payload=handler.mutation_payload()
            if path=='/api/category-settings' and method=='PUT':return handler.send_json(categories.save_settings(context,payload))
            if path=='/api/category-analysis' and method=='POST':return handler.send_json(categories.schedule_analysis(context,payload.get('action')))
            if path=='/api/categories' and method=='POST':return handler.send_json(categories.save_definition(context,payload),201)
            if len(parts)==3 and parts[:2]==['api','categories'] and method=='PUT':
                return handler.send_json(categories.save_definition(context,payload,unquote(parts[2])))
            if len(parts)==4 and parts[:2]==['api','track'] and parts[3]=='categories' and method=='PUT':
                return handler.send_json(categories.save_assignments(context,unquote(parts[2]),payload))
            if path=='/api/categories/bulk' and method=='POST':
                items=payload.get('items')
                if not isinstance(items,list) or not 1<=len(items)<=100 or any(not isinstance(i,dict) or not isinstance(i.get('id'),str) for i in items):
                    raise AppError(400,'Select 1–100 activities with their revisions.')
                results=[]
                for item in items:
                    try:
                        result=categories.save_assignments(context,item['id'],item,invalidate=False)
                        results.append({'id':item['id'],'status':200,'revision':result['revision']})
                    except AppError as error:results.append({'id':item['id'],'status':error.status,'error':error.message})
                with closing(context.connect()) as db:
                    write_transaction(db,'categories.bulk_recalculate',categories.flush_feedback)
                return handler.send_json({'results':results})
        raise AppError(404,'Category endpoint or method not found.')
    except AppError as error:handler.send_json({'error':error.message},error.status)
    except sqlite3.OperationalError:
        handler.send_json({'error':'Database busy. Retry shortly.'},503)
    except Exception:
        LOG.exception('Category request failed')
        handler.send_json({'error':'Could not process category request.'},500)
