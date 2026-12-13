"""Atomic JSON plan insertion, duplicate protection and validation on temporary data."""
from contextlib import closing
from copy import deepcopy
import unittest
from unittest.mock import patch

from garmin_library.errors import AppError
from garmin_library.training.data import item_detail
from garmin_library.training.json_import import preview_import,import_sessions
from support import TemporaryLibrary,seed_baseline


class TrainingImportTests(TemporaryLibrary,unittest.TestCase):
    def setUp(self):
        super().setUp();seed_baseline(self.context)

    def document(self,**changes):
        return {'version':1,'week_start':'2026-12-14','sessions':[
            {'title':'Easy run','sport':'running','date':'2026-12-15','duration_minutes':45,'distance_km':8,'categories':['Training','Endurance'],'notes':'Steady effort'},
            {'title':'Flexible ski tour','sport':'Ski touring','duration_minutes':90,'ascent_m':600}],**changes}

    def count(self):
        with closing(self.context.connect()) as db:return db.execute('SELECT COUNT(*) FROM training_items').fetchone()[0]

    def test_preview_is_read_only_and_imports_dated_and_flexible_sessions(self):
        document=self.document();preview=preview_import(self.context,document)
        self.assertTrue(preview['valid']);self.assertEqual(self.count(),0)
        result=import_sessions(self.context,{**document,'preview_token':preview['preview_token']})
        self.assertEqual(result['created_count'],2)
        with closing(self.context.connect()) as db:
            first=item_detail(db,result['created'][0]['id']);second=item_detail(db,result['created'][1]['id'])
            self.assertEqual(first['duration_s'],2700);self.assertEqual(first['distance_m'],8000)
            self.assertEqual(set(first['labels']),{'training','endurance'});self.assertEqual(first['status'],'planned')
            self.assertEqual(second['sport'],'ski_touring');self.assertIsNone(second['scheduled_date'])
            self.assertEqual(second['week_start'],'2026-12-14')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM training_activity_links').fetchone()[0],0)

    def test_row_errors_prevent_the_entire_batch(self):
        document=self.document();document['sessions'][1]['sport']='not-a-sport'
        preview=preview_import(self.context,document)
        self.assertFalse(preview['valid']);self.assertEqual(preview['errors'][0]['row'],2)
        self.assertIsNone(preview['preview_token']);self.assertEqual(self.count(),0)
        with self.assertRaises(AppError):import_sessions(self.context,{**document,'preview_token':'invalid'})
        self.assertEqual(self.count(),0)

    def test_exact_duplicates_are_skipped_within_a_batch_and_across_retries(self):
        document=self.document();document['sessions']=[document['sessions'][0]]*2
        preview=preview_import(self.context,document)
        self.assertEqual((preview['create_count'],preview['skip_count']),(1,1))
        first=import_sessions(self.context,{**document,'preview_token':preview['preview_token']})
        self.assertEqual(first['created_count'],1)
        with self.assertRaises(AppError):import_sessions(self.context,{**document,'preview_token':preview['preview_token']})
        fresh=preview_import(self.context,document);self.assertEqual(fresh['skip_count'],2)
        result=import_sessions(self.context,{**document,'preview_token':fresh['preview_token']})
        self.assertEqual(result['created_count'],0);self.assertEqual(self.count(),1)

    def test_native_units_and_label_order_match_friendly_duplicates(self):
        document=self.document();document['sessions']=document['sessions'][:1]
        preview=preview_import(self.context,document);import_sessions(self.context,{**document,'preview_token':preview['preview_token']})
        native={'sessions':[{'title':'Easy run','sport':'running','scheduled_date':'2026-12-15','duration_s':2700,'distance_m':8000,'labels':['endurance','training'],'notes':'Steady effort'}]}
        self.assertEqual(preview_import(self.context,native)['skip_count'],1)

    def test_unknown_ambiguous_and_conflicting_fields_are_rejected(self):
        cases=[{'duration_minutes':20,'duration_s':1200},{'categories':['unknown']},{'labels':['zone-1','zone-2']},
            {'manual_completed':True},{'duration_minutes':float('nan')},{'distance_m':10**400},{'date':None,'week_start':'2026-12-15'}]
        for fields in cases:
            with self.subTest(fields=fields):
                document={'sessions':[{'title':'Test','sport':'running','date':'2026-12-15',**fields}]}
                self.assertFalse(preview_import(self.context,document)['valid'])
        with closing(self.context.connect()) as db:
            db.execute("INSERT INTO categories(id,name,dimension,sport) VALUES('duplicate','Endurance','session','running')");db.commit()
        self.assertFalse(preview_import(self.context,self.document())['valid'])

    def test_changed_json_or_archived_categories_require_a_new_preview(self):
        document=self.document();preview=preview_import(self.context,document)
        changed=deepcopy(document);changed['sessions'][0]['distance_km']=10
        with self.assertRaises(AppError) as error:import_sessions(self.context,{**changed,'preview_token':preview['preview_token']})
        self.assertEqual(error.exception.status,409)
        with closing(self.context.connect()) as db:db.execute("UPDATE categories SET archived=1 WHERE id='endurance'");db.commit()
        with self.assertRaises(AppError):import_sessions(self.context,{**document,'preview_token':preview['preview_token']})
        self.assertEqual(self.count(),0)

    def test_commit_failure_rolls_back_every_created_session(self):
        from garmin_library.training.json_import import _save
        document=self.document();preview=preview_import(self.context,document);calls=[]
        def fail_second(*args,**kwargs):
            calls.append(1)
            if len(calls)==2:raise AppError(400,'Synthetic insertion failure')
            return _save(*args,**kwargs)
        with patch('garmin_library.training.json_import._save',side_effect=fail_second):
            with self.assertRaises(AppError):import_sessions(self.context,{**document,'preview_token':preview['preview_token']})
        self.assertEqual(self.count(),0)

    def test_empty_oversized_and_unsupported_documents(self):
        for document in ({'sessions':[]},{'sessions':[{}]*101},{'version':2,'sessions':[{}]}):
            with self.assertRaises(AppError):preview_import(self.context,document)
