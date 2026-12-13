"""Synthetic lock contention, transaction timing, retries, and worker recovery."""
import json
import sqlite3
import threading
import time
import unittest
from contextlib import closing
from unittest.mock import patch
from unittest.mock import Mock

from garmin_library import transactions
from garmin_library.segments import segment_worker
from garmin_library.route_matching import _recover_route_job, route_matching_worker
from support import TemporaryLibrary


class TransactionTests(TemporaryLibrary,unittest.TestCase):
    def test_whole_transaction_retry_rolls_back_partial_writes(self):
        attempts=[]
        with closing(self.context.connect()) as db:
            def publish(connection):
                attempts.append(1)
                connection.execute("INSERT INTO activities(id,file_path) VALUES('one','private-location')")
                if len(attempts)==1:raise sqlite3.OperationalError('database is locked')
                return 'published'
            self.assertEqual(transactions.write_transaction(db,'test.publish',publish),'published')
            self.assertEqual(len(attempts),2)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM activities').fetchone()[0],1)
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.execute('PRAGMA busy_timeout').fetchone()[0],30000)

    def test_actual_writer_contention_exhausts_budget_without_running_callback(self):
        with closing(self.context.connect()) as db,closing(sqlite3.connect(self.context.settings.database_path)) as writer:
            writer.execute('BEGIN IMMEDIATE')
            called=[]
            with self.assertRaises(sqlite3.OperationalError):
                transactions.write_transaction(db,'test.blocked',lambda connection: called.append(1),attempts=2)
            self.assertEqual(called,[])
            self.assertFalse(db.in_transaction)
            writer.rollback()
            transactions.write_transaction(db,'test.unblocked',lambda connection: called.append(1))
            self.assertEqual(called,[1])

    def test_cancellation_and_nonbusy_errors_are_not_retried(self):
        with closing(self.context.connect()) as db:
            stop=threading.Event();stop.set()
            with self.assertRaises(transactions.TransactionCancelled):
                transactions.write_transaction(db,'test.cancelled',lambda connection:self.fail('Must not run'),stop=stop)
            calls=[]
            def invalid(connection):
                calls.append(1)
                connection.execute('INSERT INTO missing_table VALUES(1)')
            with self.assertRaises(sqlite3.OperationalError):transactions.write_transaction(db,'test.invalid',invalid)
            self.assertEqual(calls,[1])
            db.execute('BEGIN')
            with self.assertRaises(RuntimeError):transactions.write_transaction(db,'test.snapshot',invalid)
            db.rollback()

    def test_logs_include_owner_and_timing_without_sql_parameters(self):
        with closing(self.context.connect()) as db:
            with self.assertLogs(transactions.LOG,level='DEBUG') as captured:
                transactions.write_transaction(db,'test.private',lambda connection: connection.execute(
                    'INSERT INTO activities(id,file_path) VALUES(?,?)',('activity','PRIVATE_GPS_AND_CREDENTIAL')),job_id='job-7')
            output='\n'.join(captured.output)
            self.assertNotIn('PRIVATE_GPS_AND_CREDENTIAL',output)
            self.assertNotIn('INSERT INTO',output)
            self.assertIn('test.private',output)
            self.assertIn('job-7',output)
            events=[json.loads(record.getMessage().split('transaction ',1)[1]) for record in captured.records]
            end=next(event for event in events if event['event']=='commit')
            for field in ('time','connection','pid','thread','command','wait_ms','hold_ms'):
                self.assertIsNotNone(end[field])

    def test_watchdog_reports_slow_transaction_before_commit(self):
        with closing(self.context.connect()) as db:
            with patch.object(transactions,'SLOW_SECONDS',.01),self.assertLogs(transactions.LOG,level='WARNING') as captured:
                with transactions.operation('test.slow'):
                    db.execute('BEGIN IMMEDIATE')
                    deadline=time.monotonic()+2
                    while not any('still_running' in record.getMessage() for record in captured.records) and time.monotonic()<deadline:
                        time.sleep(.01)
                    self.assertTrue(any('still_running' in record.getMessage() for record in captured.records))
                    db.rollback()

    def test_segment_worker_survives_progress_and_recovery_lock_failures(self):
        with closing(self.context.connect()) as db:
            db.execute("INSERT INTO activities(id,file_path,sport) VALUES('one','one.fit','cycling')")
            db.execute("INSERT INTO track_points(activity_id,seq,lat,lon) VALUES('one',0,48,11)")
            db.execute("INSERT INTO activity_bounds VALUES('one',48,48,11,11)")
            sid=db.execute("INSERT INTO segments(name,sport) VALUES('Checkpoint','cycling')").lastrowid
            db.execute('INSERT INTO segment_checkpoints VALUES(?,0,48,11)',(sid,));db.commit()
        stop=threading.Event();failed_progress=[];failed_recovery=[]
        def flaky(db,name,callback,**kwargs):
            if name=='segments.progress' and not failed_progress:
                failed_progress.append(1);raise sqlite3.OperationalError('database is locked')
            if name=='segments.recover' and not failed_recovery:
                failed_recovery.append(1);raise sqlite3.OperationalError('database is locked')
            result=transactions.write_transaction(db,name,callback,**kwargs)
            if name=='segments.publish':stop.set()
            return result
        with patch('garmin_library.segments.write_transaction',side_effect=flaky),patch.object(stop,'wait',side_effect=lambda timeout:stop.is_set()):
            thread=threading.Thread(target=segment_worker,args=(self.context,stop),daemon=True)
            thread.start();thread.join(5);stop.set();thread.join(2)
            self.assertFalse(thread.is_alive())
        with closing(self.context.connect()) as db:
            self.assertEqual(db.execute('SELECT status FROM segments WHERE id=?',(sid,)).fetchone()[0],'completed')
        self.assertEqual(failed_progress,[1]);self.assertEqual(failed_recovery,[1])

    def test_route_error_reporting_failure_does_not_escape(self):
        context=Mock()
        context.connect.side_effect=sqlite3.OperationalError('database is locked')
        _recover_route_job(context,'route-1',1,'pending',None)
        context.connect.assert_called_once()

    def test_route_worker_retries_initialization_and_unexpected_busy_errors(self):
        stop=threading.Event();initialized=[];processed=[]
        def flaky(db,name,callback,**kwargs):
            if name=='routes.resume' and not initialized:
                initialized.append(1);raise sqlite3.OperationalError('database is locked')
            return transactions.write_transaction(db,name,callback,**kwargs)
        def process(context,event):
            processed.append(1)
            if len(processed)==1:raise sqlite3.OperationalError('database is locked')
            event.set()
            return False
        with patch('garmin_library.route_matching.write_transaction',side_effect=flaky), \
             patch('garmin_library.route_matching.process_route_matching_job',side_effect=process), \
             patch.object(stop,'wait',side_effect=lambda timeout:stop.is_set()):
            thread=threading.Thread(target=route_matching_worker,args=(self.context,stop),daemon=True)
            thread.start();thread.join(5);stop.set();thread.join(2)
            self.assertFalse(thread.is_alive())
        self.assertEqual(initialized,[1]);self.assertEqual(len(processed),2)
