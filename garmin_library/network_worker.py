"""Single-server orchestration for regional graph builds and activity coverage jobs."""
import logging
import time
from contextlib import closing

from garmin_library.network_coverage import aggregate_dirty, refresh_publication
from garmin_library.network_maps import build_generation, request_json
from garmin_library.network_matching import process_activity_job
from garmin_library.network_cleanup import maintain_network_storage
from garmin_library.transactions import TransactionCancelled, is_busy, write_transaction

LOG=logging.getLogger(__name__)


def network_worker(context,stop):
    recover=True
    last_cleanup=0
    while not stop.is_set():
        generation=None
        try:
            with closing(context.connect()) as db:
                if recover:
                    def resume(connection):
                        connection.execute("UPDATE network_jobs SET status='pending',error=NULL WHERE status='processing'")
                        connection.execute("UPDATE network_generations SET status='queued' WHERE status='building'")
                    write_transaction(db,'coverage.resume',resume,stop=stop)
                    recover=False
                state=db.execute('SELECT * FROM network_state WHERE id=1').fetchone()
                if state['status']=='unconfigured':
                    if time.monotonic()-last_cleanup>60:
                        last_cleanup=time.monotonic();maintain_network_storage(context)
                    stop.wait(2);continue
                staged=db.execute("SELECT id FROM network_generations WHERE id=? AND status='queued'",(state['staging_generation'],)).fetchone()
                if staged:
                    generation=staged[0]
                    db.execute("UPDATE network_generations SET status='building' WHERE id=?",(generation,));db.commit()
            if generation:
                build_generation(context,generation,stop)
                continue
            with closing(context.connect()) as db:
                if aggregate_dirty(db):
                    stop.wait(.01)
                    continue
                refresh_publication(db)
                pending=db.execute("SELECT 1 FROM network_jobs j JOIN network_generations g ON g.id=j.generation WHERE j.status='pending' AND g.status IN ('matching','published') LIMIT 1").fetchone()
            if time.monotonic()-last_cleanup>60:
                last_cleanup=time.monotonic();maintain_network_storage(context)
            if pending:
                try:request_json(context.settings.network_engine_url+'/status',timeout=5)
                except Exception:
                    with closing(context.connect()) as db:
                        db.execute("UPDATE network_state SET error='Local map-matching service unavailable; waiting to reconnect.' WHERE id=1");db.commit()
                    stop.wait(5);continue
                if process_activity_job(context,stop):continue
            stop.wait(2)
        except TransactionCancelled:
            return
        except Exception as error:
            recover=True
            if is_busy(error):
                LOG.warning('Coverage worker waiting for database; generation=%s',generation)
            else:
                LOG.exception('Network coverage processing failed')
                try:
                    with closing(context.connect()) as db:
                        def report(connection):
                            if generation:
                                connection.execute("UPDATE network_generations SET status='failed',error=? WHERE id=? AND status!='cancelled'",('Coverage processing failed.',generation))
                                connection.execute("UPDATE network_state SET status='failed',error=? WHERE staging_generation=?",('Coverage processing failed.',generation))
                            else:connection.execute("UPDATE network_state SET status='failed',error='Coverage processing failed.' WHERE id=1")
                        write_transaction(db,'coverage.failure',report,job_id=generation,stop=stop)
                except TransactionCancelled:
                    return
                except Exception:
                    LOG.warning('Could not record coverage failure; worker will retry')
            stop.wait(3)
