"""Training plans use temporary SQLite and synthetic recordings; no Garmin IO."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import threading
import unittest

from garmin_library.activities import import_file
from garmin_library.activity_editing import edit_activity_sport
from garmin_library.errors import AppError
from garmin_library.training import save_item,delete_item,copy_items,update_links,order_item
from garmin_library.training.data import item_detail,week_detail,track_training,ascent
from garmin_library.training.matching import candidates,reject_candidate
from support import GPX,TemporaryLibrary,seed_baseline


class TrainingTests(TemporaryLibrary,unittest.TestCase):
    def setUp(self):
        super().setUp();seed_baseline(self.context)

    def plan(self,**changes):
        return save_item(self.context,{'title':'Easy cycling','sport':'cycling','week_start':'2025-12-29',
            'scheduled_date':'2026-01-01','duration_s':3600,'distance_m':20000,'ascent_m':100,
            'labels':['training','endurance'],'notes':'Steady effort',**changes})

    def detail(self,iid):
        with closing(self.context.connect()) as db:return item_detail(db,iid)

    def suggestions(self,iid,**query):
        with closing(self.context.connect()) as db:
            db.execute('BEGIN');return candidates(db,iid,{k:[v] for k,v in query.items()})

    def add_activity(self,aid='second',**changes):
        values={'id':aid,'file_path':aid+'.fit','start_time':'2026-01-01T10:15:00Z','sport':'cycling','duration_s':60,'distance_m':100,**changes}
        with closing(self.context.connect()) as db:
            db.execute('INSERT INTO activities('+','.join(values)+') VALUES('+','.join('?' for _ in values)+')',tuple(values.values()));db.commit()

    def test_calendar_dates_flexible_items_and_validation(self):
        dated=self.plan();flex=self.plan(title='Flexible ride',scheduled_date=None)
        with closing(self.context.connect()) as db:week=week_detail(db,'2025-12-29')
        self.assertEqual(len(week['items']),2);self.assertEqual(week['timezone'],'Europe/Berlin')
        self.assertIsNone(flex['scheduled_date']);self.assertEqual(dated['status'],'planned')
        for changes in ({'title':''},{'duration_s':0},{'distance_m':float('nan')},{'labels':['zone-1','zone-2']},{'sport':'unsupported'},{'scheduled_date':None,'week_start':'2026-01-01'}):
            with self.assertRaises(AppError):self.plan(**changes)
        moved=save_item(self.context,{'revision':dated['revision'],'scheduled_date':'2026-01-06'},dated['id'])
        self.assertEqual(moved['week_start'],'2026-01-05')

    def test_links_complete_sessions_and_compare_targets_without_changing_categories(self):
        item=self.plan();self.add_activity()
        linked=update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['sample','second']})
        self.assertEqual(linked['status'],'completed');self.assertEqual(linked['actual']['duration_s'],180)
        self.assertEqual(linked['actual']['distance_m'],300);self.assertEqual(linked['differences']['distance_m'],-19700)
        self.assertEqual(linked['actual']['ascent_m'],10)
        self.assertEqual(linked['actual_coverage']['ascent_m'],{'known':1,'total':2})
        with closing(self.context.connect()) as db:
            self.assertEqual(track_training(db,'sample')['item']['id'],item['id'])
            self.assertEqual(db.execute('SELECT COUNT(*) FROM activity_categories').fetchone()[0],0)
        unlinked=update_links(self.context,item['id'],{'revision':linked['revision'],'activity_ids':[]})
        self.assertEqual(unlinked['status'],'planned')

    def test_manual_completion_skip_reopen_and_link_guards(self):
        item=self.plan()
        item=save_item(self.context,{'revision':item['revision'],'manual_completed':True},item['id'])
        self.assertEqual(item['status'],'completed')
        item=save_item(self.context,{'revision':item['revision'],'manual_completed':False,'skipped':True},item['id'])
        self.assertEqual(item['status'],'skipped')
        with self.assertRaises(AppError):update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['sample']})
        item=save_item(self.context,{'revision':item['revision'],'skipped':False},item['id'])
        item=update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['sample']})
        with self.assertRaises(AppError):save_item(self.context,{'revision':item['revision'],'skipped':True},item['id'])

    def test_one_recording_cannot_belong_to_two_items_and_cas_is_enforced(self):
        first=self.plan();second=self.plan(title='Second session')
        linked=update_links(self.context,first['id'],{'revision':first['revision'],'activity_ids':['sample']})
        with self.assertRaises(AppError) as error:update_links(self.context,second['id'],{'revision':second['revision'],'activity_ids':['sample']})
        self.assertEqual(error.exception.status,409)
        with self.assertRaises(AppError):save_item(self.context,{'revision':first['revision'],'notes':'stale'},first['id'])
        update_links(self.context,first['id'],{'revision':linked['revision'],'activity_ids':[]})
        self.assertEqual(update_links(self.context,second['id'],{'revision':second['revision'],'activity_ids':['sample']})['status'],'completed')

    def test_duplicate_garmin_imports_share_ownership_and_candidates(self):
        for aid,path in [('100','100.fit'),('alias','100_ACTIVITY.fit')]:self.add_activity(aid,file_path=path)
        first=self.plan();second=self.plan()
        update_links(self.context,first['id'],{'revision':first['revision'],'activity_ids':['100']})
        with self.assertRaises(AppError):update_links(self.context,second['id'],{'revision':second['revision'],'activity_ids':['alias']})
        with closing(self.context.connect()) as db:self.assertEqual(track_training(db,'alias')['item']['id'],first['id'])
        self.assertNotIn('alias',[a['id'] for a in self.suggestions(second['id'])['items']])

    def test_copy_sessions_and_weeks_clear_recordings_and_completion(self):
        first=self.plan();flex=self.plan(scheduled_date=None,title='Flexible')
        first=update_links(self.context,first['id'],{'revision':first['revision'],'activity_ids':['sample']})
        copied=copy_items(self.context,{'revision':first['revision'],'week_start':'2026-01-05'},iid=first['id'])
        new=self.detail(copied['copied'][0]);self.assertEqual(new['scheduled_date'],'2026-01-08')
        self.assertEqual(new['status'],'planned');self.assertEqual(new['activities'],[]);self.assertEqual(new['notes'],first['notes'])
        with self.assertRaises(AppError):copy_items(self.context,{'week_start':'2026-01-12','source_revisions':{}},week='2025-12-29')
        copied=copy_items(self.context,{'week_start':'2026-01-12','source_revisions':{first['id']:first['revision'],flex['id']:flex['revision']}},week='2025-12-29')
        self.assertEqual(len(copied['copied']),2)
        self.assertTrue(any(self.detail(iid)['scheduled_date'] is None for iid in copied['copied']))

    def test_rejections_survive_notes_changes_but_matching_changes_reopen_them(self):
        item=self.plan();candidate=self.suggestions(item['id'])['items'][0]
        rejected=reject_candidate(self.context,item['id'],{'revision':item['revision'],'activity_id':candidate['id'],'signature':candidate['signature']})
        self.assertEqual(self.suggestions(item['id'])['items'],[])
        item=save_item(self.context,{'revision':rejected['revision'],'notes':'Changed notes'},item['id'])
        self.assertEqual(self.suggestions(item['id'])['items'],[])
        item=save_item(self.context,{'revision':item['revision'],'distance_m':21000},item['id'])
        self.assertEqual(len(self.suggestions(item['id'])['items']),1)

    def test_sport_filters_manual_search_and_date_windows(self):
        item=self.plan();self.add_activity('far',start_time='2026-02-01T10:00:00Z');self.add_activity('run',sport='running')
        automatic=self.suggestions(item['id'])
        self.assertEqual([a['id'] for a in automatic['items']],['sample'])
        manual=self.suggestions(item['id'],manual='1',all_sports='1')
        self.assertEqual({a['id'] for a in manual['items']},{'sample','far','run'})
        self.assertTrue(next(a for a in manual['items'] if a['id']=='run')['sport_mismatch'])
        linked=update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['run']})
        self.assertTrue(linked['warnings'])

    def test_fresh_route_evidence_is_used_without_queueing_geometry_work(self):
        item=self.plan(route_id='plan')
        with closing(self.context.connect()) as db:
            db.execute("DELETE FROM route_matching_jobs WHERE route_id='plan'")
            revision=db.execute('SELECT revision FROM route_matching_state').fetchone()[0]
            db.execute("INSERT INTO route_track_matches VALUES('plan','sample','full',1,1,200,'forward','[]',?)",(revision,));db.commit()
        candidate=self.suggestions(item['id'])['items'][0]
        self.assertEqual(candidate['route_match']['classification'],'full')
        with closing(self.context.connect()) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM route_matching_jobs').fetchone()[0],0)
            db.execute("INSERT INTO route_matching_jobs(route_id) VALUES('plan')");db.commit()
        self.assertIsNone(self.suggestions(item['id'])['items'][0]['route_match'])

    def test_late_recordings_count_in_the_planned_week(self):
        item=self.plan(scheduled_date='2026-01-04')
        self.add_activity('late',start_time='2026-01-05T10:00:00Z',distance_m=1000,duration_s=300)
        update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['late']})
        with closing(self.context.connect()) as db:week=week_detail(db,'2025-12-29')
        self.assertEqual(week['totals']['actual']['distance_m'],1000)
        self.assertEqual(week['items'][0]['activities'][0]['local_date'],'2026-01-05')

    def test_timezone_boundary_and_dst_use_local_calendar_dates(self):
        item=self.plan(scheduled_date='2026-03-29')
        self.add_activity('dst',start_time='2026-03-28T23:30:00Z')
        rows=self.suggestions(item['id'])['items'];dst=next(a for a in rows if a['id']=='dst')
        self.assertEqual(dst['local_date'],'2026-03-29');self.assertEqual(dst['date_difference_days'],0)

    def test_missing_elevation_is_unknown_and_gps_gaps_are_not_added(self):
        self.add_activity('indoor')
        with closing(self.context.connect()) as db:
            self.assertIsNone(ascent(db,'indoor')['ascent_m'])
            db.execute("INSERT INTO track_points(activity_id,seq,lat,lon,timestamp,altitude) VALUES('sample',3,49,12,'2026-01-02T10:00:00',1000)");db.commit()
            self.assertEqual(ascent(db,'sample')['ascent_m'],10)

    def test_reimport_preserves_training_links_and_invalidates_old_editors(self):
        self.context.settings.activities_path.mkdir(parents=True)
        source=self.context.settings.activities_path/'sample.gpx';source.write_bytes(GPX)
        edit_activity_sport(self.context,'sample',{'sport_revision':0,'sport':'cycling'})
        item=self.plan();linked=update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['sample']})
        with closing(self.context.connect()) as db:self.assertTrue(import_file(db,source))
        latest=self.detail(item['id']);self.assertEqual([a['id'] for a in latest['activities']],['sample'])
        self.assertGreater(latest['revision'],linked['revision']);self.assertEqual(latest['status'],'completed')
        self.assertEqual(source.read_bytes(),GPX)

    def test_route_deletion_and_plan_deletion_preserve_recordings(self):
        item=self.plan(route_id='plan')
        with closing(self.context.connect()) as db:db.execute("DELETE FROM planned_routes WHERE id='plan'");db.commit()
        latest=self.detail(item['id']);self.assertIsNone(latest['route_id']);self.assertGreater(latest['revision'],item['revision'])
        delete_item(self.context,item['id'],{'revision':latest['revision']})
        with closing(self.context.connect()) as db:self.assertTrue(db.execute("SELECT 1 FROM activities WHERE id='sample'").fetchone())

    def test_item_order_changes_atomically(self):
        first=self.plan(title='First');second=self.plan(title='Second')
        order_item(self.context,second['id'],{'revision':second['revision'],'direction':-1})
        with closing(self.context.connect()) as db:items=week_detail(db,'2025-12-29')['items']
        self.assertEqual([i['id'] for i in items],[second['id'],first['id']])

    def test_competing_links_have_one_winner(self):
        items=[self.plan(title='One'),self.plan(title='Two')];barrier=threading.Barrier(2)
        def attempt(item):
            barrier.wait()
            try:return update_links(self.context,item['id'],{'revision':item['revision'],'activity_ids':['sample']})['status']
            except AppError as error:return error.status
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(attempt,items))
        self.assertCountEqual(results,['completed',409])
