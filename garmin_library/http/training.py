"""Training calendar, session editing, and explicit activity-link HTTP endpoints."""
from contextlib import closing
from datetime import datetime
import logging
import sqlite3
from urllib.parse import parse_qs,urlsplit,unquote
from zoneinfo import ZoneInfo

from garmin_library.errors import AppError
from garmin_library.activity_editing import sport_choices
from garmin_library.categories import definitions
from garmin_library.training import save_item,delete_item,copy_items,update_links,order_item
from garmin_library.training.data import monday,week_detail,item_detail,timezone_name,track_training
from garmin_library.training.matching import candidates,reject_candidate
from garmin_library.training.json_import import IMPORT_LIMIT,preview_import,import_sessions

LOG=logging.getLogger(__name__)


def handle(handler,method):
    path=urlsplit(handler.path).path;parts=[unquote(p) for p in path.strip('/').split('/')]
    query=parse_qs(urlsplit(handler.path).query);context=handler.context
    try:
        if method=='GET':
            with closing(context.connect()) as db:
                db.execute('BEGIN')
                if len(parts)==4 and parts[:2]==['api','track'] and parts[3]=='training':return handler.send_json(track_training(db,parts[2]))
                if parts==['api','training']:
                    tz=timezone_name(db);week=query.get('week',[monday(datetime.now(ZoneInfo(tz)).date())])[0]
                    result=week_detail(db,week)
                    result['sports']=sport_choices(db);result['categories']=definitions(db)
                    result['routes']=[dict(r) for r in db.execute('SELECT id,name,sport,distance_m,ascent_m FROM planned_routes ORDER BY name,id')]
                    return handler.send_json(result)
                if len(parts)==4 and parts[:3]==['api','training','items']:return handler.send_json(item_detail(db,parts[3]))
                if len(parts)==5 and parts[:3]==['api','training','items'] and parts[4]=='suggestions':return handler.send_json(candidates(db,parts[3],query))
        else:
            payload=handler.mutation_payload(IMPORT_LIMIT if parts[:3]==["api","training","import"] else 65536)
            if parts==["api","training","import","preview"] and method=="POST":return handler.send_json(preview_import(context,payload))
            if parts==["api","training","import"] and method=="POST":return handler.send_json(import_sessions(context,payload),201)
            if parts==['api','training','items'] and method=='POST':return handler.send_json(save_item(context,payload),201)
            if len(parts)==4 and parts[:3]==['api','training','items']:
                if method=='PUT':return handler.send_json(save_item(context,payload,parts[3]))
                if method=='DELETE':return handler.send_json(delete_item(context,parts[3],payload))
            if len(parts)==5 and parts[:3]==['api','training','items']:
                if parts[4]=='order' and method=='POST':return handler.send_json(order_item(context,parts[3],payload))
                if parts[4]=='activities' and method=='PUT':return handler.send_json(update_links(context,parts[3],payload))
                if parts[4]=='rejections' and method=='POST':return handler.send_json(reject_candidate(context,parts[3],payload))
                if parts[4]=='copy' and method=='POST':return handler.send_json(copy_items(context,payload,iid=parts[3]),201)
            if len(parts)==5 and parts[:3]==['api','training','weeks'] and parts[4]=='copy' and method=='POST':return handler.send_json(copy_items(context,payload,week=parts[3]),201)
        raise AppError(404,'Training endpoint or method not found.')
    except AppError as error:handler.send_json({'error':error.message},error.status)
    except sqlite3.OperationalError:
        handler.send_json({'error':'Database busy. Retry shortly.'},503)
    except Exception:
        LOG.exception('Training request failed');handler.send_json({'error':'Could not process training request.'},500)
