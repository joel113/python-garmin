"""UI fetch jobs use temporary libraries and never call the live Garmin API."""
import threading
import unittest
from contextlib import closing
from dataclasses import replace
from unittest.mock import patch

from garmin_library.context import AppContext
from garmin_library.errors import AppError
from garmin_library.garmin import GarminFetchError
from garmin_library.garmin_lock import fetch_lock,GarminFetchBusy
from garmin_library.garmin_sync import fetch_status,request_fetch,fetch_worker,_finish
from support import TemporaryLibrary


class GarminSyncTests(TemporaryLibrary,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.context=AppContext(replace(self.context.settings,api_key='synthetic-key'))

    def test_status_and_queue_are_offline_and_reject_duplicate_requests(self):
        with patch('garmin_library.garmin_sync._fetch_new',side_effect=AssertionError('No network on status or queue')):
            self.assertEqual(fetch_status(self.context)['status'],'idle')
            state=request_fetch(self.context)
            self.assertEqual(state['status'],'queued')
            self.assertNotIn('synthetic-key',str(state))
            with self.assertRaises(AppError) as error:request_fetch(self.context)
            self.assertEqual(error.exception.status,409)

    def test_missing_configuration_and_shared_cli_lock(self):
        missing=AppContext(replace(self.context.settings,api_key=None))
        with self.assertRaises(AppError):request_fetch(missing)
        self.assertFalse(fetch_status(missing)['configured'])
        with fetch_lock(self.context):
            with self.assertRaises(GarminFetchBusy):
                with fetch_lock(self.context):self.fail('A concurrent fetch must not acquire the lock')
        with fetch_lock(self.context):pass

    def test_worker_publishes_progress_and_completion(self):
        request_fetch(self.context)
        stop=threading.Event()
        def download(context,progress,stop):
            counters={'scanned':3,'skipped':2,'downloaded':1,'failed':0,'warnings':0}
            progress({**counters,'phase':'Importing activity','activity_id':'123'})
            self.assertEqual(fetch_status(context)['downloaded'],1)
            stop.set()
            return counters
        with patch('garmin_library.garmin_sync._fetch_new',side_effect=download):fetch_worker(self.context,stop)
        state=fetch_status(self.context)
        self.assertEqual(state['status'],'completed')
        self.assertEqual(state['scanned'],3)
        self.assertEqual(state['downloaded'],1)
        self.assertIsNotNone(state['finished_at'])

    def test_authentication_failure_is_recorded_without_killing_worker(self):
        request_fetch(self.context)
        stop=threading.Event()
        def finish(context,*args):
            _finish(context,*args);stop.set()
        with patch('garmin_library.garmin_sync._fetch_new',side_effect=GarminFetchError('Garmin authentication failed.')), \
             patch('garmin_library.garmin_sync._finish',side_effect=finish):
            fetch_worker(self.context,stop)
        self.assertEqual(fetch_status(self.context)['status'],'failed')

    def test_restart_marks_running_job_interrupted_without_fetching(self):
        state=request_fetch(self.context)
        with closing(self.context.connect()) as db:
            db.execute("UPDATE garmin_fetch_state SET status='running',downloaded=2 WHERE id=1");db.commit()
        stop=threading.Event()
        def finish(context,*args):
            _finish(context,*args);stop.set()
        with patch('garmin_library.garmin_sync._fetch_new',side_effect=AssertionError('Interrupted jobs require an explicit retry')), \
             patch('garmin_library.garmin_sync._finish',side_effect=finish):
            fetch_worker(self.context,stop)
        result=fetch_status(self.context)
        self.assertEqual(result['status'],'interrupted')
        self.assertEqual(result['downloaded'],2)
        self.assertEqual(result['job_id'],state['job_id'])
