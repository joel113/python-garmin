"""Explicitly requested Garmin downloads, owned by the single local server."""
from contextlib import closing
import logging
import uuid

from garmin_library.errors import AppError
from garmin_library.garmin import _fetch_new, GarminFetchCancelled, GarminFetchError
from garmin_library.garmin_lock import fetch_lock, GarminFetchBusy
from garmin_library.transactions import TransactionCancelled, write_transaction

LOG=logging.getLogger(__name__)


def fetch_status(context):
    with closing(context.connect()) as db:
        state=dict(db.execute('SELECT * FROM garmin_fetch_state WHERE id=1').fetchone())
    state.pop('id',None)
    state['configured']=bool(context.settings.api_key)
    return state


def request_fetch(context):
    if not context.settings.api_key:
        raise AppError(400,'Configure GARMIN_API_KEY in the server environment or .env and restart the app first.')
    identifier=uuid.uuid4().hex
    with closing(context.connect()) as db:
        def queue(connection):
            state=connection.execute('SELECT status FROM garmin_fetch_state WHERE id=1').fetchone()
            if state[0] in ('queued','running'):
                raise AppError(409,'A Garmin fetch is already queued or running.')
            connection.execute("UPDATE garmin_fetch_state SET job_id=?,status='queued',phase='Waiting to fetch from Garmin',scanned=0,skipped=0,downloaded=0,failed=0,warnings=0,activity_id=NULL,started_at=NULL,finished_at=NULL,error=NULL WHERE id=1",(identifier,))
        write_transaction(db,'garmin.fetch.queue',queue,job_id=identifier)
    return fetch_status(context)


def _finish(context,identifier,status,error):
    with closing(context.connect()) as db:
        write_transaction(db,'garmin.fetch.finish',lambda connection: connection.execute(
            "UPDATE garmin_fetch_state SET status=?,phase='',activity_id=NULL,finished_at=CURRENT_TIMESTAMP,error=? WHERE id=1 AND job_id=?",
            (status,error,identifier)),job_id=identifier)


def fetch_worker(context,stop):
    recovery=None
    while not stop.is_set():
        identifier=None
        try:
            if recovery is not None:
                _finish(context,*recovery)
                recovery=None
            state=fetch_status(context)
            if state['status'] not in ('queued','running'):
                stop.wait(2)
                continue
            with fetch_lock(context):
                # Acquiring the OS lock proves a previous running job no longer
                # owns a fetch, even after a container/process crash.
                state=fetch_status(context)
                identifier=state['job_id']
                if state['status']=='running':
                    recovery=(identifier,'interrupted','The previous fetch was interrupted. Already imported tracks are preserved; fetch again to resume.')
                    _finish(context,*recovery)
                    recovery=None
                    continue
                if state['status']!='queued':continue
                with closing(context.connect()) as db:
                    write_transaction(db,'garmin.fetch.claim',lambda connection: connection.execute(
                        "UPDATE garmin_fetch_state SET status='running',phase='Starting Garmin fetch',started_at=CURRENT_TIMESTAMP WHERE id=1 AND job_id=? AND status='queued'",
                        (identifier,)),job_id=identifier,stop=stop)
                def progress(values):
                    with closing(context.connect()) as db:
                        write_transaction(db,'garmin.fetch.progress',lambda connection: connection.execute(
                            'UPDATE garmin_fetch_state SET phase=?,activity_id=?,scanned=?,skipped=?,downloaded=?,failed=?,warnings=? WHERE id=1 AND job_id=?',
                            (values['phase'],values['activity_id'],values['scanned'],values['skipped'],values['downloaded'],values['failed'],values['warnings'],identifier)),
                            job_id=identifier,stop=stop)
                counters=_fetch_new(context,progress=progress,stop=stop)
                status='completed_with_errors' if counters['failed'] else 'completed'
                error='Some activities could not be downloaded or imported. Fetch again to retry.' if counters['failed'] else None
                recovery=(identifier,status,error)
                _finish(context,*recovery)
                recovery=None
        except GarminFetchBusy:
            stop.wait(2)
        except (GarminFetchCancelled,TransactionCancelled):
            if identifier is not None:
                recovery=(identifier,'interrupted','Fetching was interrupted. Imported tracks are preserved; fetch again to resume.')
        except GarminFetchError as error:
            if identifier is not None:recovery=(identifier,'failed',str(error))
        except Exception:
            LOG.exception('Background Garmin fetch failed')
            if identifier is not None and recovery is None:
                recovery=(identifier,'failed','Fetching stopped because of a local error. Imported tracks are preserved; check the app logs and retry.')
            stop.wait(2)
    if recovery is not None:
        try:_finish(context,*recovery)
        except Exception:LOG.warning('Could not record Garmin fetch shutdown; it will be marked interrupted on restart')
