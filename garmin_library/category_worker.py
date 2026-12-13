"""One local server worker; source parsing and learning never hold a writer lock."""
from contextlib import closing
import json
import logging
from pathlib import Path
import sqlite3

from garmin_library.categories import category_settings, definitions, encoded, queue_analyzed, flush_feedback
from garmin_library.category_learning import suggest, local_start, CLASSIFIER_VERSION
from garmin_library.category_signals import summarize_source, VERSION
from garmin_library.transactions import write_transaction

LOG=logging.getLogger(__name__)


def source_path(context,activity):
    stored=Path(activity['file_path'])
    if stored.parts[:1] in (('activities',),('storage',)):
        return context.settings.activities_path/stored.name
    return stored if stored.is_absolute() else context.settings.root/stored


def fingerprint(path):
    stat=path.stat()
    return f'{VERSION}:{stat.st_size}:{stat.st_mtime_ns}'


def process_one(context,db,job,stop):
    aid=job['activity_id']
    # Read a coherent snapshot, then release it before parsing/training.
    db.execute('BEGIN')
    try:
        activity=dict(db.execute('SELECT * FROM activities WHERE id=?',(aid,)).fetchone())
        state=category_settings(db);defs=definitions(db)
        cached=db.execute('SELECT * FROM category_features WHERE activity_id=?',(aid,)).fetchone()
        reviewed=db.execute('SELECT reviewed_json FROM activity_categories WHERE activity_id=?',(aid,)).fetchone()
        reviewed=json.loads(reviewed[0]) if reviewed else []
        history=[dict(r) for r in db.execute('SELECT id,file_path,start_time,sport,duration_s,distance_m FROM activities')]
        destinations={}
        for r in db.execute('SELECT activity_id,role,destination_id FROM destination_memberships'):
            destinations.setdefault(r['activity_id'],{})[r['role']]=r['destination_id']
        for other in history:other['destinations']=destinations.get(other['id'],{})
        activity['destinations']=destinations.get(aid,{})
        examples=[]
        for row in db.execute('''SELECT a.id,a.file_path,a.start_time,a.sport,a.duration_s,a.distance_m,c.labels_json,c.reviewed_json,f.features_json
            FROM activity_categories c JOIN activities a ON a.id=c.activity_id
            JOIN category_features f ON f.activity_id=a.id WHERE a.sport=?''',(activity['sport'],)):
            example=dict(row);example['features']=json.loads(example.pop('features_json'))
            example['reviewed']=json.loads(example.pop('reviewed_json'));example['labels']=json.loads(example.pop('labels_json'))
            example['destinations']=destinations.get(example['id'],{});examples.append(example)
    finally:db.rollback()
    path=source_path(context,activity)
    current_fingerprint=fingerprint(path) if path.is_file() else None
    if cached is not None and (current_fingerprint is None or cached['fingerprint']==current_fingerprint):
        features=json.loads(cached['features_json']);stamp=cached['fingerprint']
    else:
        if current_fingerprint is None:raise FileNotFoundError('Source file is unavailable.')
        features=summarize_source(path);stamp=current_fingerprint
    start=local_start(activity['start_time'],state['timezone'])
    profiles=[p for p in state['profiles'] if p['sport']==activity['sport'] and start and p['effective_date']<=start.date().isoformat()]
    profile=max(profiles,key=lambda p:p['effective_date']) if profiles else None
    suggestions,analysis=suggest(activity,features,profile,defs,reviewed,history,examples,state['timezone'])
    if current_fingerprint is None:
        analysis['training'].setdefault('warnings',[]).append('Source unavailable; using the last cached analysis.')
    if stop.is_set():return
    def publish(c):
        current=c.execute('SELECT revision FROM category_jobs WHERE activity_id=?',(aid,)).fetchone()
        if not current or current[0]!=job['revision'] or c.execute('SELECT revision FROM category_state').fetchone()[0]!=state['revision']:
            return
        # Import/sport edits queue a new revision; also fence files changed externally.
        if current_fingerprint is not None and (not path.is_file() or fingerprint(path)!=stamp):
            c.execute("UPDATE category_jobs SET revision=revision+1,status='pending' WHERE activity_id=?",(aid,));return
        c.execute('''INSERT INTO category_features VALUES(?,?,?) ON CONFLICT(activity_id) DO UPDATE SET
            fingerprint=excluded.fingerprint,features_json=excluded.features_json''',(aid,stamp,encoded(features)))
        c.execute('''INSERT INTO category_suggestions(activity_id,suggestions_json,analysis_json) VALUES(?,?,?)
            ON CONFLICT(activity_id) DO UPDATE SET suggestions_json=excluded.suggestions_json,
            analysis_json=excluded.analysis_json,updated_at=CURRENT_TIMESTAMP''',(aid,encoded(suggestions),encoded(analysis)))
        c.execute("UPDATE category_jobs SET status='completed',error=NULL WHERE activity_id=?",(aid,))
    write_transaction(db,'categories.publish',publish,job_id=aid,stop=stop)


def upgrade_classifier(db):
    """Refresh derived suggestions once per classifier version, preserving feedback."""
    name=f'categories_classifier_v{CLASSIFIER_VERSION}'
    if not db.execute('SELECT 1 FROM app_migrations WHERE name=?',(name,)).fetchone():
        queue_analyzed(db)
        db.execute('INSERT INTO app_migrations VALUES(?)',(name,))


def category_worker(context,stop):
    recovered=False
    while not stop.is_set():
        job=None
        try:
            with closing(context.connect()) as db:
                if not recovered:
                    write_transaction(db,'categories.classifier_upgrade',upgrade_classifier,stop=stop)
                    write_transaction(db,'categories.recover',lambda c:c.execute("UPDATE category_jobs SET status='pending' WHERE status='processing'"),stop=stop)
                    recovered=True
                if db.execute('SELECT learning_dirty FROM category_state WHERE id=1').fetchone()[0]:
                    write_transaction(db,'categories.feedback_refresh',flush_feedback,stop=stop)
                destination_revision=db.execute('SELECT published_revision FROM destination_state WHERE id=1').fetchone()[0]
                if destination_revision!=db.execute('SELECT destination_revision FROM category_state').fetchone()[0]:
                    def refresh(c):
                        if c.execute('SELECT destination_revision FROM category_state').fetchone()[0]!=destination_revision:
                            c.execute('UPDATE category_state SET destination_revision=? WHERE id=1',(destination_revision,));queue_analyzed(c)
                    write_transaction(db,'categories.destinations',refresh,stop=stop)
                row=db.execute("SELECT * FROM category_jobs WHERE status='pending' ORDER BY activity_id LIMIT 1").fetchone()
                if row is None:
                    stop.wait(2);continue
                job=dict(row)
                write_transaction(db,'categories.claim',lambda c:c.execute("UPDATE category_jobs SET status='processing' WHERE activity_id=? AND revision=?",(job['activity_id'],job['revision'])),job_id=job['activity_id'],stop=stop)
                process_one(context,db,job,stop)
                # Global feedback/settings could change during a calculation.
                write_transaction(db,'categories.release',lambda c:c.execute("UPDATE category_jobs SET status='pending' WHERE activity_id=? AND status='processing'",(job['activity_id'],)),stop=stop)
        except sqlite3.OperationalError:
            LOG.warning('Category analysis database busy; will retry.')
            recovered=False;stop.wait(2)
        except Exception:
            LOG.exception('Category analysis failed for activity %s',job['activity_id'] if job else 'initialization')
            if job:
                try:
                    with closing(context.connect()) as db:
                        write_transaction(db,'categories.failure',lambda c:c.execute("UPDATE category_jobs SET status='failed',error=? WHERE activity_id=? AND revision=?",('Source analysis failed. Check that the original is available and valid, then retry.',job['activity_id'],job['revision'])),stop=stop)
                except sqlite3.OperationalError:
                    recovered=False
            stop.wait(2)
