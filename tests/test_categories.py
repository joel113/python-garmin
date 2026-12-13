"""Category feedback, source analysis, and cache isolation using synthetic data only."""
from contextlib import closing
from datetime import datetime,timedelta,timezone
import json
import sqlite3
import threading
import unittest
from unittest.mock import patch

from garmin_library.activities import import_file
from garmin_library.activity_editing import edit_activity_sport
from garmin_library.categories import (activity_categories,activity_category_summaries,category_settings,
    save_assignments,save_definition,save_settings,schedule_analysis)
from garmin_library.category_learning import suggest
from garmin_library.category_signals import summarize_source,zone_summary
from garmin_library.category_worker import process_one
from garmin_library.errors import AppError
from support import TemporaryLibrary

GPX=b'''<gpx xmlns:g="http://www.garmin.com/xmlschemas/TrackPointExtension/v1"><trk><trkseg>
<trkpt lat="48" lon="11"><time>2026-01-01T10:00:00Z</time><extensions><g:TrackPointExtension><g:hr>130</g:hr><g:cad>80</g:cad></g:TrackPointExtension></extensions></trkpt>
<trkpt lat="48.00001" lon="11"><time>2026-01-01T10:00:10Z</time><extensions><g:TrackPointExtension><g:hr>130</g:hr></g:TrackPointExtension></extensions></trkpt>
<trkpt lat="48.00002" lon="11"><time>2026-01-01T10:00:20Z</time></trkpt>
</trkseg></trk></gpx>'''


class CategoriesTests(TemporaryLibrary,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.context.settings.activities_path.mkdir(parents=True)
        self.source=self.context.settings.activities_path/'one.gpx';self.source.write_bytes(GPX)
        with closing(self.context.connect()) as db:
            import_file(db,self.source)
            db.execute("UPDATE activities SET sport='running' WHERE id='one'");db.commit()

    def details(self):
        with closing(self.context.connect()) as db:return activity_categories(db,'one')

    def profiles(self,**changes):
        with closing(self.context.connect()) as db:settings=category_settings(db)
        return {'revision':settings['settings_revision'],'timezone':'Europe/Berlin','profiles':[
            {'sport':'running','effective_date':'2000-01-01','preferred_source':'heart_rate','heart_rate':[120,140,160,180],'power':None}],**changes}

    def analyze(self):
        with closing(self.context.connect()) as db:
            job=dict(db.execute("SELECT * FROM category_jobs WHERE activity_id='one'").fetchone())
            process_one(self.context,db,job,threading.Event())

    def test_feedback_preserved_across_reimport_and_sport_change(self):
        result=save_assignments(self.context,'one',{'revision':0,'labels':['training','long-run','endurance','zone-2'],'reviewed':['purpose','session','intensity']})
        with closing(self.context.connect()) as db:self.assertTrue(import_file(db,self.source))
        current=self.details();self.assertEqual(current['labels'],result['labels']);self.assertGreater(current['revision'],result['revision'])
        with self.assertRaises(AppError) as conflict:
            save_assignments(self.context,'one',{'revision':result['revision'],'action':'clear'})
        self.assertEqual(conflict.exception.status,409)
        with closing(self.context.connect()) as db:revision=db.execute("SELECT revision FROM activity_sport_edits WHERE activity_id='one'").fetchone()[0]
        edit_activity_sport(self.context,'one',{'sport_revision':revision,'sport':'cycling'})
        self.assertEqual(self.details()['labels'],current['labels']);self.assertEqual(self.source.read_bytes(),GPX)

    def test_cardinality_review_and_sport_restrictions(self):
        for labels,reviewed in [(['training','commute'],['purpose']),(['long-ride'],['session']),(['zone-1','zone-2'],['intensity']),(['training'],['unknown'])]:
            with self.assertRaises(AppError):save_assignments(self.context,'one',{'revision':0,'labels':labels,'reviewed':reviewed})
        empty=save_assignments(self.context,'one',{'revision':0,'labels':[],'reviewed':['session']})
        self.assertEqual(empty['reviewed'],['session'])
        self.assertEqual(save_assignments(self.context,'one',{'revision':empty['revision'],'action':'clear'})['reviewed'],[])

    def test_archiving_and_renaming_preserve_history_and_seed(self):
        save_assignments(self.context,'one',{'revision':0,'labels':['endurance'],'reviewed':['session']})
        save_definition(self.context,{'revision':1,'name':'Base endurance','dimension':'session','sport':None,'archived':True},'endurance')
        with closing(self.context.connect()) as db:
            summary=activity_category_summaries(db)['one']['categories'][0]
            self.assertEqual(summary['name'],'Base endurance');self.assertTrue(summary['archived'])
        # A new connection runs schema setup without restoring starter defaults.
        with closing(self.context.connect()) as db:self.assertEqual(db.execute("SELECT name FROM categories WHERE id='endurance'").fetchone()[0],'Base endurance')

    def test_zone_validation_and_settings_revision_independent_of_feedback(self):
        payload=self.profiles()
        save_assignments(self.context,'one',{'revision':0,'labels':[],'reviewed':['session']})
        result=save_settings(self.context,payload)
        self.assertEqual(result['profiles'][0]['heart_rate'],[120,140,160,180])
        with self.assertRaises(AppError):save_settings(self.context,payload)
        for boundaries in ([140,120,160,180],[120,140,160],[120,float('nan'),160,180]):
            invalid=self.profiles();invalid['profiles'][0]['heart_rate']=boundaries
            with self.assertRaises(AppError):save_settings(self.context,invalid)

    def test_backfill_features_zones_and_no_network_or_other_matching_changes(self):
        save_settings(self.context,self.profiles())
        with closing(self.context.connect()) as db:
            before=[tuple(r) for r in db.execute('SELECT * FROM route_matching_jobs')]
        self.analyze()
        result=self.details();self.assertEqual(result['job']['status'],'completed')
        self.assertEqual(result['analysis']['zones']['label'],'zone-2')
        self.assertEqual(result['suggestions'][0]['category_id'],'zone-2')
        with closing(self.context.connect()) as db:
            self.assertEqual(before,[tuple(r) for r in db.execute('SELECT * FROM route_matching_jobs')])
            self.assertNotIn('samples',json.loads(db.execute('SELECT features_json FROM category_features').fetchone()[0]))
        with patch('garmin_library.category_worker.summarize_source',side_effect=AssertionError('unchanged sources must use cache')):
            schedule_analysis(self.context,'recalculate');self.analyze()

    def test_rejection_suppressed_until_evidence_changes_and_acceptance_immediate(self):
        save_settings(self.context,self.profiles());self.analyze()
        suggestion=self.details()['suggestions'][0]
        save_assignments(self.context,'one',{'revision':0,'action':'reject','category_id':suggestion['category_id'],'signature':suggestion['signature']})
        self.analyze();self.assertEqual(self.details()['suggestions'],[])
        current=self.details();save_assignments(self.context,'one',{'revision':current['revision'],'labels':['zone-2'],'reviewed':['intensity']})
        self.assertEqual(self.details()['suggestions'],[])
        with closing(self.context.connect()) as db:self.assertFalse(activity_category_summaries(db)['one']['category_suggestions_pending'])

    def test_stale_global_revision_cannot_publish(self):
        def stale(*args,**kwargs):
            with closing(self.context.connect()) as other:
                other.execute('UPDATE category_state SET revision=revision+1');other.commit()
            return [],{}
        with patch('garmin_library.category_worker.suggest',side_effect=stale):self.analyze()
        with closing(self.context.connect()) as db:self.assertEqual(db.execute('SELECT COUNT(*) FROM category_features').fetchone()[0],0)

    def test_historical_profiles_and_profile_edit_reuse_sensor_cache(self):
        payload=self.profiles()
        payload['profiles'].append({'sport':'running','effective_date':'2026-02-01','preferred_source':'heart_rate','heart_rate':[140,160,180,200],'power':None})
        save_settings(self.context,payload);self.analyze()
        self.assertEqual(self.details()['analysis']['zones']['label'],'zone-2')
        with closing(self.context.connect()) as db:
            db.execute("UPDATE activities SET start_time='2026-03-01T10:00:00Z' WHERE id='one'");db.commit()
        with patch('garmin_library.category_worker.summarize_source',side_effect=AssertionError('cached sensors should suffice')):self.analyze()
        self.assertEqual(self.details()['analysis']['zones']['label'],'zone-1')

    def test_whole_activity_confirmation_is_saved_and_clears_pending_suggestions(self):
        save_settings(self.context,self.profiles());self.analyze()
        saved=save_assignments(self.context,'one',{'revision':0,'labels':['endurance'],'reviewed':['purpose','session','intensity']})
        self.assertEqual(saved['reviewed'],['purpose','session','intensity'])
        self.assertEqual(saved['suggestions'],[])
        self.assertEqual(self.details()['labels'],['endurance'])
        self.assertEqual(self.details()['reviewed'],saved['reviewed'])
        with closing(self.context.connect()) as db:
            self.assertFalse(activity_category_summaries(db)['one']['category_suggestions_pending'])

    def test_missing_source_failed_retries_are_explicit(self):
        self.source.unlink()
        with self.assertRaises(FileNotFoundError):self.analyze()
        with closing(self.context.connect()) as db:
            db.execute("UPDATE category_jobs SET status='failed',error='missing'");db.commit()
        self.assertEqual(schedule_analysis(self.context,'retry')['counts'],{'pending':1})


class TrainingSignalTests(TemporaryLibrary,unittest.TestCase):
    def test_gpx_extensions_and_missing_sensors(self):
        source=self.root/'sensors.gpx';source.write_bytes(GPX)
        features=summarize_source(source)
        self.assertEqual(features['means']['hr'],130)
        self.assertIsNone(features['means']['power'])
        profile={'id':'test','preferred_source':'heart_rate','heart_rate':[120,140,160,180],'power':None}
        self.assertEqual(zone_summary(features,profile,20)['label'],'zone-2')
        self.assertEqual(zone_summary(features,profile,100)['status'],'unavailable')
        self.assertEqual(zone_summary(features,None,20)['status'],'unavailable')

    def test_no_bridging_gpx_parts_or_time_gaps(self):
        source=self.root/'parts.gpx';source.write_text('''<gpx><trk><trkseg><trkpt lat="48" lon="11"><time>2026-01-01T00:00:00Z</time></trkpt></trkseg><trkseg><trkpt lat="48" lon="11"><time>2026-01-01T00:00:10Z</time></trkpt><trkpt lat="48" lon="11"><time>2026-01-01T00:01:10Z</time></trkpt></trkseg></trk></gpx>''')
        self.assertEqual(summarize_source(source)['active_measured_s'],0)

    def test_indoor_fit_timer_pauses_and_lap_evidence(self):
        class Message:
            def __init__(self,name,**values):self.name=name;self.values=values
            def get_value(self,key):return self.values.get(key)
        base=datetime(2026,1,1,tzinfo=timezone.utc)
        messages=[Message('session',start_time=base),Message('record',timestamp=base-timedelta(seconds=10),heart_rate=200)]
        for seconds in (0,10,20,30,40):messages.append(Message('record',timestamp=base+timedelta(seconds=seconds),heart_rate=130,power=100))
        messages.extend([Message('event',event='timer',event_type='stop_all',timestamp=base+timedelta(seconds=10)),Message('event',event='timer',event_type='start',timestamp=base+timedelta(seconds=30))])
        messages.extend(Message('lap',intensity=value) for value in ['active','rest']*3)
        with patch('garmin_library.category_signals.fitparse.FitFile') as fit:
            fit.return_value.get_messages.return_value=messages
            result=summarize_source(self.root/'synthetic.fit')
        self.assertEqual(result['active_measured_s'],20);self.assertEqual(result['record_count'],5)
        self.assertEqual(result['explicit_interval_repetitions'],3);self.assertIsNone(result['loop'])


class CategoryLearningTests(unittest.TestCase):
    def test_relative_long_session_and_no_zone_inference_from_speed(self):
        from garmin_library.category_schema import STARTERS
        defs=[{'id':i,'name':n,'dimension':d,'sport':s,'archived':0} for i,n,d,s in STARTERS]
        activity={'id':'new','sport':'running','start_time':'2026-06-01T10:00:00Z','duration_s':5000,'distance_m':15000,'destinations':{}}
        history=[{**activity,'id':str(i),'duration_s':1800+i*60,'start_time':f'2026-05-{i+1:02d}T10:00:00Z'} for i in range(10)]
        suggestions,analysis=suggest(activity,{'means':{'speed':3}},None,defs,[],history,[],'Europe/Berlin')
        self.assertIn('long-run',[s['category_id'] for s in suggestions]);self.assertEqual(analysis['zones']['status'],'unavailable')
        self.assertNotIn('zone-2',[s['category_id'] for s in suggestions])
        suggestions,_=suggest(activity,{},None,defs,['session'],history,[],'Europe/Berlin')
        self.assertEqual(suggestions,[])

    def test_learning_uses_reviewed_sport_specific_examples_and_no_self(self):
        definition={'id':'tempo','name':'Tempo','dimension':'session','sport':None,'archived':0}
        activity={'id':'new','sport':'running','start_time':'2026-06-01T10:00:00Z','duration_s':3000,'distance_m':10000,'destinations':{}}
        examples=[{**activity,'id':str(i),'features':{},'reviewed':['session'],'labels':['tempo']} for i in range(20)]
        results,_=suggest(activity,{},None,[definition],[],[],examples[:19],'Europe/Berlin');self.assertEqual(results,[])
        results,_=suggest(activity,{},None,[definition],[],[],examples,'Europe/Berlin')
        self.assertEqual(results[0]['category_id'],'tempo');self.assertEqual(results[0]['evidence'][0]['agreement'],5)
        for example in examples:example['sport']='cycling'
        results,_=suggest(activity,{},None,[definition],[],[],examples,'Europe/Berlin');self.assertEqual(results,[])


class CategoryMigrationTests(TemporaryLibrary,unittest.TestCase):
    def test_existing_activities_are_not_automatically_backfilled(self):
        db=sqlite3.connect(self.context.settings.database_path)
        db.execute("CREATE TABLE activities(id TEXT PRIMARY KEY,file_path TEXT NOT NULL,start_time TEXT,sport TEXT,duration_s REAL,distance_m REAL,imported_at TEXT)")
        db.execute("INSERT INTO activities(id,file_path,sport) VALUES('old','old.fit','running')")
        db.commit();db.close()
        with closing(self.context.connect()) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM category_jobs').fetchone()[0],0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM activities').fetchone()[0],1)
        state=schedule_analysis(self.context,'analyze')
        self.assertEqual(state['counts'],{'pending':1})
