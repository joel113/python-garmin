"""Sport corrections preserve originals and queue only affected derived work."""
import json
import unittest
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import patch

from garmin_library.activities import import_file
from garmin_library.activity_editing import activity_metadata,edit_activity_sport
from garmin_library.errors import AppError
from garmin_library.network_coverage import aggregate_dirty
from support import GPX,TemporaryLibrary


class ActivityEditingTests(TemporaryLibrary,unittest.TestCase):
    def setUp(self):
        super().setUp()
        self.source=self.root/'one.gpx';self.source.write_bytes(GPX)
        self.generation='d'*32
        with closing(self.context.connect()) as db:
            db.execute("INSERT INTO network_generations(id,regions,status) VALUES(?,'[]','published')",(self.generation,))
            db.execute("UPDATE network_state SET active_generation=?,status='ready' WHERE id=1",(self.generation,))
            db.execute("INSERT INTO activities(id,file_path,sport,start_time) VALUES('one','one.gpx','cycling','2026-01-01')")
            db.execute("INSERT INTO track_points(activity_id,seq,lat,lon) VALUES('one',0,48,11)")
            db.execute("UPDATE network_jobs SET status='completed' WHERE activity_id='one'")
            self.sid=db.execute("INSERT INTO network_sections(generation,way_id,ordinal,name,road_class,cycling,running,geometry,length_m) VALUES(?,1,0,'Road','path',1,1,?,25)",
                                (self.generation,json.dumps([[11,48],[11.0003,48]]))).lastrowid
            db.execute("INSERT INTO network_contributions VALUES(?,'one',?, '[[0,1]]',25,5)",(self.generation,self.sid))
            for sport in ('cycling','running','walking'):
                db.execute("INSERT INTO segments(name,sport,status) VALUES(?,?,'completed')",(sport,sport))
            db.execute("INSERT INTO destinations(id,name,seed_lat,seed_lon,centroid_lat,centroid_lon) VALUES('home','My home',48,11,48,11)")
            db.commit();aggregate_dirty(db)

    def metadata(self):
        with closing(self.context.connect()) as db:return activity_metadata(db,'one')

    def test_change_sport_preserves_points_and_original_and_invalidates_matching(self):
        with closing(self.context.connect()) as db:
            before=db.execute("SELECT revision FROM destination_state").fetchone()[0]
            route_jobs=db.execute('SELECT COUNT(*) FROM route_matching_jobs').fetchone()[0]
        result=edit_activity_sport(self.context,'one',{'sport':'running','sport_revision':0})
        self.assertEqual(result['sport'],'running')
        self.assertEqual(result['source_sport'],'cycling')
        self.assertTrue(result['sport_edited'])
        self.assertEqual(self.source.read_bytes(),GPX)
        with closing(self.context.connect()) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM track_points WHERE activity_id='one'").fetchone()[0],1)
            self.assertEqual(dict(db.execute('SELECT sport,status FROM segments')),{'cycling':'pending','running':'pending','walking':'completed'})
            self.assertEqual(db.execute('SELECT COUNT(*) FROM route_matching_jobs').fetchone()[0],route_jobs)
            self.assertGreater(db.execute('SELECT revision FROM destination_state').fetchone()[0],before)
            self.assertEqual(db.execute("SELECT name FROM destinations WHERE id='home'").fetchone()[0],'My home')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM network_contributions').fetchone()[0],0)
            job=db.execute("SELECT status,revision FROM network_jobs WHERE activity_id='one'").fetchone()
            self.assertEqual(job['status'],'pending')
            self.assertEqual(job['revision'],db.execute("SELECT revision FROM network_source_versions WHERE activity_id='one'").fetchone()[0])
            aggregate_dirty(db)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM network_stats').fetchone()[0],0)

    def test_optimistic_revision_validation_reset_and_no_op(self):
        same=edit_activity_sport(self.context,'one',{'sport':'cycling','sport_revision':0})
        self.assertEqual(same['sport_revision'],0)
        changed=edit_activity_sport(self.context,'one',{'sport':'running','sport_revision':0})
        with self.assertRaises(AppError) as error:
            edit_activity_sport(self.context,'one',{'sport':'cycling','sport_revision':0})
        self.assertEqual(error.exception.status,409)
        reset=edit_activity_sport(self.context,'one',{'reset':True,'sport_revision':changed['sport_revision']})
        self.assertEqual(reset['sport'],'cycling')
        self.assertFalse(reset['sport_edited'])
        self.assertGreater(reset['sport_revision'],changed['sport_revision'])
        for payload in ({'sport':'unknown-type','sport_revision':reset['sport_revision']},
                        {'sport':'running','sport_revision':True},{'reset':'yes','sport_revision':1}):
            with self.assertRaises(AppError):edit_activity_sport(self.context,'one',payload)
        with self.assertRaises(AppError) as error:edit_activity_sport(self.context,'missing',{'sport':'running','sport_revision':0})
        self.assertEqual(error.exception.status,404)

    def test_gpx_reimport_preserves_override_and_updates_recorded_source_sport(self):
        changed=edit_activity_sport(self.context,'one',{'sport':'running','sport_revision':0})
        with closing(self.context.connect()) as db:self.assertTrue(import_file(db,self.source))
        metadata=self.metadata()
        self.assertEqual(metadata['sport'],'running')
        self.assertEqual(metadata['source_sport'],'gpx')
        self.assertGreater(metadata['sport_revision'],changed['sport_revision'])
        self.assertEqual(self.source.read_bytes(),GPX)
        reset=edit_activity_sport(self.context,'one',{'reset':True,'sport_revision':metadata['sport_revision']})
        self.assertEqual(reset['sport'],'gpx')
        with closing(self.context.connect()) as db:
            self.assertEqual(db.execute("SELECT status FROM network_jobs WHERE activity_id='one'").fetchone()[0],'cancelled')

    def test_first_reimport_invalidates_a_stale_editor_without_an_existing_correction(self):
        before=self.metadata()
        with closing(self.context.connect()) as db:self.assertTrue(import_file(db,self.source))
        self.assertGreater(self.metadata()['sport_revision'],before['sport_revision'])
        with self.assertRaises(AppError) as error:
            edit_activity_sport(self.context,'one',{'sport':'running','sport_revision':before['sport_revision']})
        self.assertEqual(error.exception.status,409)

    def test_fit_reimport_preserves_correction_and_reset_follows_later_source(self):
        source=self.root/'one.fit';source.write_bytes(b'synthetic original FIT')
        session={'start_time':'2026-01-01','sport':'cycling','total_timer_time':60,'total_distance':100}
        fit=SimpleNamespace(get_messages=lambda kind:[SimpleNamespace(get_value=session.get)] if kind=='session' else [])
        edit_activity_sport(self.context,'one',{'sport':'running','sport_revision':0})
        with patch('garmin_library.activities.fitparse.FitFile',return_value=fit):
            with closing(self.context.connect()) as db:self.assertTrue(import_file(db,source))
            metadata=self.metadata();self.assertEqual(metadata['sport'],'running')
            self.assertEqual(metadata['source_sport'],'cycling')
            edit_activity_sport(self.context,'one',{'reset':True,'sport_revision':metadata['sport_revision']})
            session['sport']='walking'
            with closing(self.context.connect()) as db:self.assertTrue(import_file(db,source))
        self.assertEqual(self.metadata()['sport'],'walking')
        self.assertFalse(self.metadata()['sport_edited'])
        self.assertEqual(source.read_bytes(),b'synthetic original FIT')
