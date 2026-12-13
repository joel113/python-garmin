"""HTTP compatibility and mutations against ephemeral localhost servers."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from garmin_library.http import Handler
from garmin_library.context import AppContext
from garmin_library.server import ApplicationServer
from support import GPX, TemporaryLibrary, seed_baseline


class HTTPTests(TemporaryLibrary, unittest.TestCase):
    def setUp(self):
        super().setUp()
        seed_baseline(self.context)
        self.root.joinpath('web').mkdir()
        self.root.joinpath('web/index.html').write_text('<html>Temporary library</html>')
        logger = patch.object(Handler, 'log_message')
        logger.start(); self.addCleanup(logger.stop)
        self.server = ApplicationServer(('127.0.0.1', 0), self.context)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.stop_server)
        self.base = 'http://127.0.0.1:' + str(self.server.server_port)

    def stop_server(self):
        self.server.shutdown()
        self.thread.join(timeout=5)
        self.assertFalse(self.thread.is_alive())

    def request(self, path, method='GET', body=None, headers=None):
        headers = dict(headers or {})
        if isinstance(body, dict):
            body = json.dumps(body).encode()
            headers.setdefault('Content-Type', 'application/json')
        request = urllib.request.Request(self.base+path, data=body, method=method, headers=headers)
        try:
            response = urllib.request.urlopen(request, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            data = response.read()
            return response.status, json.loads(data) if response.headers.get_content_type()=='application/json' else data, response.headers

    def test_baseline_read_contracts(self):
        expected = json.loads(Path(__file__).with_name('fixtures').joinpath('api_baseline.json').read_text())
        def normalize(value):
            if isinstance(value,dict):
                return {k:normalize(v) for k,v in value.items() if k not in {'created_at','updated_at','imported_at','changed_at'}}
            if isinstance(value,list):return [normalize(v) for v in value]
            return value
        for path, baseline in expected.items():
            with self.subTest(path=path):
                status, data, headers = self.request(path)
                self.assertEqual({'status':status,'body':normalize(data),'cache':headers.get('Cache-Control')},baseline)
        status, body, _ = self.request('/')
        self.assertEqual(status,200)
        self.assertIn(b'Temporary library',body)

    def test_categories_are_offline_revision_checked_and_same_origin(self):
        code,labels,_=self.request('/api/categories')
        self.assertEqual(code,200)
        self.assertTrue(any(label['id']=='intervals' for label in labels))
        payload={'revision':0,'labels':['training','endurance'],'reviewed':['purpose','session']}
        self.assertEqual(self.request('/api/track/sample/categories','PUT',payload,{'Origin':'https://untrusted.invalid'})[0],403)
        self.assertEqual(self.request('/api/track/sample/categories','PUT',payload,{'Host':'untrusted.invalid'})[0],403)
        code,result,_=self.request('/api/track/sample/categories','PUT',payload)
        self.assertEqual(code,200);self.assertEqual(result['labels'],payload['labels'])
        self.assertEqual(self.request('/api/track/sample/categories','PUT',payload)[0],409)
        self.assertEqual(self.request('/api/track/missing/categories')[0],404)
        self.assertEqual(self.request('/api/categories/review?mode=all')[1]['total'],1)
        settings=self.request('/api/category-settings')[1]
        self.assertEqual(self.request('/api/category-settings','PUT',{'revision':settings['settings_revision'],'timezone':'Europe/Berlin','profiles':[]})[0],200)
        self.assertEqual(self.request('/api/category-analysis','POST',{'action':'analyze'})[0],200)
        result=self.request('/api/categories/bulk','POST',{'items':[
            {'id':'sample','revision':result['revision'],'labels':['commute'],'reviewed':['purpose']},
            {'id':'missing','revision':0,'labels':[],'reviewed':[]}]})[1]
        self.assertEqual([r['status'] for r in result['results']],[200,404])
        self.assertEqual(self.request('/api/categories','POST',{'name':'Lunch run','dimension':'session','sport':'running'})[0],201)
        self.assertEqual(self.request('/api/categories','POST',{'name':'','dimension':'session'})[0],400)

    def test_track_preview_preserves_gaps_and_handles_missing_gps(self):
        code,preview,_=self.request('/api/track/sample/preview')
        self.assertEqual(code,200);self.assertEqual(preview['activity_id'],'sample')
        self.assertEqual(preview['segments'],self.request('/api/track/sample')[1])
        with closing(self.context.connect()) as db:
            db.execute("INSERT INTO track_points(activity_id,seq,lat,lon,timestamp) VALUES('sample',3,49,12,'2026-01-02T10:00:00')")
            db.execute("INSERT INTO track_points(activity_id,seq,lat,lon,timestamp) VALUES('sample',4,49.001,12.001,'2026-01-02T10:01:00')")
            db.execute("INSERT INTO activities(id,file_path,sport) VALUES('indoor','indoor.fit','running')")
            db.commit()
        result=self.request('/api/track/sample/preview')[1]
        self.assertEqual(len(result['segments']),2,'Preview must not connect a GPS discontinuity')
        self.assertEqual(self.request('/api/track/indoor/preview')[1]['segments'],[])
        self.assertEqual(self.request('/api/track/missing/preview')[0],404)

    def test_training_calendar_mutations_links_and_same_origin(self):
        code,week,_=self.request('/api/training?week=2025-12-29')
        self.assertEqual(code,200);self.assertEqual(week['items'],[])
        self.assertIn('ski_touring',week['sports']);self.assertIn('cross_country_skating',week['sports'])
        payload={'title':'Endurance session','sport':'cycling','week_start':'2025-12-29','scheduled_date':'2026-01-01','duration_s':3600,'labels':['endurance']}
        self.assertEqual(self.request('/api/training/items','POST',payload,{'Origin':'https://untrusted.invalid'})[0],403)
        self.assertEqual(self.request('/api/training/items','POST',payload,{'Host':'untrusted.invalid'})[0],403)
        code,item,_=self.request('/api/training/items','POST',payload)
        self.assertEqual(code,201);iid=item['id']
        base='/api/training/items/'+iid
        suggestions=self.request(base+'/suggestions')[1]
        self.assertEqual([a['id'] for a in suggestions['items']],['sample'])
        code,linked,_=self.request(base+'/activities','PUT',{'revision':item['revision'],'activity_ids':['sample']})
        self.assertEqual(code,200);self.assertEqual(linked['status'],'completed')
        self.assertEqual(self.request('/api/track/sample/training')[1]['item']['id'],iid)
        self.assertEqual(self.request(base,'PUT',{'revision':item['revision'],'notes':'stale'})[0],409)
        self.assertEqual(self.request(base+'/activities','PUT',{'revision':linked['revision'],'activity_ids':[]},{'Origin':'https://untrusted.invalid'})[0],403)
        copied=self.request(base+'/copy','POST',{'revision':linked['revision'],'week_start':'2026-01-05'})[1]
        self.assertEqual(self.request('/api/training/items/'+copied['copied'][0])[1]['status'],'planned')
        self.assertEqual(self.request(base,'DELETE',{'revision':linked['revision']})[0],200)
        self.assertIsNone(self.request('/api/track/sample/training')[1]['item'])
        self.assertEqual(self.request('/api/training?week=not-a-date')[0],400)
        self.assertEqual(self.request('/api/track/missing/training')[0],404)

    def test_training_json_import_requires_preview_and_same_origin(self):
        document={'sessions':[{'title':'Easy run','sport':'running','date':'2026-12-15','duration_minutes':45}]}
        path='/api/training/import'
        self.assertEqual(self.request(path+'/preview','POST',document,{'Origin':'https://untrusted.invalid'})[0],403)
        code,preview,_=self.request(path+'/preview','POST',document)
        self.assertEqual(code,200);self.assertTrue(preview['valid'])
        self.assertEqual(self.request('/api/training?week=2026-12-14')[1]['items'],[])
        self.assertEqual(self.request(path,'POST',document)[0],400)
        body={**document,'preview_token':preview['preview_token']}
        self.assertEqual(self.request(path,'POST',body,{'Host':'untrusted.invalid'})[0],403)
        code,result,_=self.request(path,'POST',body)
        self.assertEqual(code,201);self.assertEqual(result['created_count'],1)
        self.assertEqual(self.request('/api/training?week=2026-12-14')[1]['items'][0]['duration_s'],2700)

    def test_activity_sport_edit_requires_same_origin_and_current_revision(self):
        code,metadata,_=self.request('/api/track/sample/metadata')
        self.assertEqual(code,200)
        self.assertIn('running',metadata['sports'])
        body={'sport':'running','sport_revision':metadata['sport_revision']}
        self.assertEqual(self.request('/api/track/sample/metadata','PUT',body,{'Origin':'https://untrusted.invalid'})[0],403)
        self.assertEqual(self.request('/api/track/sample/metadata','PUT',body,{'Host':'untrusted.invalid'})[0],403)
        code,result,_=self.request('/api/track/sample/metadata','PUT',body)
        self.assertEqual(code,200)
        self.assertEqual(result['sport'],'running')
        self.assertEqual(self.request('/api/track/sample/metadata','PUT',body)[0],409)
        self.assertEqual(self.request('/api/track/missing/metadata')[0],404)
        self.assertEqual(self.request('/api/track/sample/metadata','DELETE',{})[0],405)

    def test_garmin_fetch_controls_are_same_origin_and_do_not_start_network_requests(self):
        self.server.context=AppContext(replace(self.context.settings,api_key='synthetic-key'))
        with patch('garmin_library.garmin_sync._fetch_new',side_effect=AssertionError('Queuing must remain offline')):
            code,state,_=self.request('/api/garmin/fetch')
            self.assertEqual(code,200)
            self.assertTrue(state['configured'])
            self.assertEqual(self.request('/api/garmin/fetch','POST',{}, {'Origin':'https://untrusted.invalid'})[0],403)
            self.assertEqual(self.request('/api/garmin/fetch','POST',{}, {'Host':'untrusted.invalid'})[0],403)
            code,state,_=self.request('/api/garmin/fetch','POST',{})
            self.assertEqual(code,202)
            self.assertEqual(state['status'],'queued')
            self.assertEqual(self.request('/api/garmin/fetch','POST',{})[0],409)
            self.assertEqual(self.request('/api/garmin/fetch','DELETE',{})[0],405)

    def test_track_equipment_is_local_and_reports_missing_activity(self):
        with patch('garmin_library.garmin.api_request', side_effect=AssertionError('HTTP reads must remain offline')):
            status, result, _ = self.request('/api/track/sample/equipment')
            self.assertEqual(status,200)
            self.assertEqual(result['status'],'not_fetched')
            self.assertEqual(result['equipment_types'],[])
            self.assertEqual(self.request('/api/track/missing/equipment')[0],404)
            with closing(self.context.connect()) as db:
                db.execute("INSERT INTO activity_workouts VALUES('sample','[]',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP,NULL)")
                db.commit()
            self.assertEqual(self.request('/api/track/sample/equipment')[1]['status'],'no_workouts')
            payload=[{'workoutName':'<Workout>', 'steps':[{'stepIndex':2,'name':'Kick','equipmentType':'SWIM_KICKBOARD'}]}]
            with closing(self.context.connect()) as db:
                db.execute('UPDATE activity_workouts SET payload_json=? WHERE activity_id=?',(json.dumps(payload),'sample'))
                db.commit()
            result=self.request('/api/track/sample/equipment')[1]
            self.assertEqual(result['equipment_types'],['SWIM_KICKBOARD'])
            self.assertEqual(result['workouts'],payload)

    def test_exploration_api_is_read_only_and_handles_unavailable_coverage(self):
        with patch('garmin_library.network_maps.request_json',side_effect=AssertionError('No matching requests')):
            code,result,_=self.request('/api/track/sample/exploration?geometry=1')
            self.assertEqual(code,200)
            self.assertEqual(result['status'],'unavailable')
            self.assertIsNone(result['new_percent'])
            self.assertEqual(result['geometry'],{'type':'FeatureCollection','features':[]})
            self.assertNotIn('geometry',self.request('/api/track/sample/exploration')[1])
            self.assertEqual(self.request('/api/track/missing/exploration')[0],404)

    def test_route_upload_collection_order_notes_and_download(self):
        status, collection, _ = self.request('/api/route-collections','POST',{'name':'Holiday'})
        self.assertEqual(status,201)
        cid=collection['id']
        status, uploaded, _ = self.request('/api/routes/upload?filename=holiday.gpx&collection_id='+cid,'POST',GPX,{'Content-Type':'application/gpx+xml'})
        self.assertEqual(status,201)
        route=uploaded['route'];rid=route['id']
        self.assertTrue(self.context.settings.routes_path.joinpath(rid+'.gpx').is_file())
        status, saved, _ = self.request('/api/routes/'+rid,'PUT',{'revision':route['revision'],'name':'Stage one','sport':'cycling','notes':'Pack lunch'})
        self.assertEqual(status,200)
        self.assertEqual(saved['notes'],'Pack lunch')
        self.assertEqual(self.request('/api/routes/'+rid+'/download')[1],GPX)
        self.assertIn(b'Pack lunch',self.request('/api/routes/'+rid+'/notes')[1])
        collection=self.request('/api/route-collections/'+cid)[1]
        self.assertEqual(self.request('/api/route-collections/'+cid+'/order','PUT',{'revision':collection['revision'],'route_ids':[rid]})[0],200)
        self.assertEqual(self.request('/api/route-collections/'+cid+'/order','PUT',{'revision':collection['revision'],'route_ids':[rid]})[0],409)
        self.assertEqual(self.request('/api/routes/'+rid,'DELETE',{'revision':saved['revision']})[0],200)
        self.assertFalse(self.context.settings.routes_path.joinpath(rid+'.gpx').exists())

    def test_segment_and_destination_mutations(self):
        status, segment, _ = self.request('/api/segments','POST',{'name':'Hill','sport':'cycling','radius_m':30,'checkpoints':[[48,11],[48.002,11.002]]})
        self.assertEqual(status,201)
        self.assertEqual(self.request('/api/segments/'+str(segment['id']),'DELETE',{'revision':segment['revision']})[0],200)
        self.assertEqual(self.request('/api/destinations/settings','PUT',{'epsilon_m':80,'min_trips':3})[0],202)

    def test_matching_settings_revision_and_security(self):
        state=self.request('/api/route-matching')[1]
        body={'revision':state['revision'],'tolerance_m':60,'partial_percent':25,'full_percent':95}
        self.assertEqual(self.request('/api/route-matching','PUT',body,{'Origin':'https://untrusted.invalid'})[0],403)
        self.assertEqual(self.request('/api/route-matching','PUT',body,{'Host':'untrusted.invalid'})[0],403)
        self.assertEqual(self.request('/api/route-matching','PUT',body,{'Sec-Fetch-Site':'cross-site'})[0],403)
        self.assertEqual(self.request('/api/route-matching','PUT',body,{'Origin':self.base})[0],200)
        self.assertEqual(self.request('/api/route-matching','PUT',body)[0],409)
        self.assertEqual(self.request('/api/route-matching','PUT',b'{broken',{'Content-Type':'application/json'})[0],400)
        self.assertEqual(self.request('/api/route-matching','PUT',b'no',{'Content-Type':'text/plain'})[0],415)

    def test_distance_settings_validation_disable_and_preserve_omitted_values(self):
        def save(**changes):
            state=self.request('/api/route-matching')[1]
            body={key:state[key] for key in ('revision','tolerance_m','partial_percent','full_percent')}
            body.update(changes)
            return self.request('/api/route-matching','PUT',body)
        for changes in ({'partial_km':0},{'partial_km':-1},{'partial_km':True},
                        {'partial_km':'5'},{'partial_km':float('inf')},
                        {'partial_km':20,'full_km':5}):
            with self.subTest(changes=changes):self.assertEqual(save(**changes)[0],400)
        status,state,_=save(partial_km=5,full_km=50)
        self.assertEqual(status,200)
        status,state,_=save(tolerance_m=60)
        self.assertEqual((state['partial_km'],state['full_km']),(5,50))
        status,state,_=save(partial_km=None,full_km=None)
        self.assertEqual(status,200)
        self.assertIsNone(state['partial_km']);self.assertIsNone(state['full_km'])
        self.assertEqual(state['status'],'pending')

    def test_network_coverage_setup_is_explicit_and_same_origin(self):
        status,state,_=self.request('/api/network-coverage')
        self.assertEqual(status,200);self.assertEqual(state['status'],'unconfigured')
        region={'id':'fixture','name':'Synthetic region','url':'https://download.geofabrik.de/fixture.osm.pbf',
                'geometry':{'type':'Polygon','coordinates':[[[11,48],[11.01,48],[11.01,48.01],[11,48.01],[11,48]]]}}
        body={'regions':['fixture'],'revision':state['revision']}
        with patch('garmin_library.network_coverage.catalog',return_value=[region]):
            self.assertEqual(self.request('/api/network-coverage/setup','POST',body,{'Origin':'https://untrusted.invalid'})[0],403)
            self.assertEqual(self.request('/api/network-coverage/setup','POST',body)[0],202)
            self.assertEqual(self.request('/api/network-coverage/setup','POST',body)[0],409)
        staged=self.request('/api/network-coverage')[1]
        self.assertIsNotNone(staged['staging_generation']);self.assertIsNone(staged['active_generation'])
        self.assertEqual(self.request('/api/network-coverage/cancel','POST',{'revision':staged['revision']})[0],202)
        self.assertEqual(self.request('/api/network-coverage')[1]['status'],'unconfigured')
        self.assertEqual(self.request('/api/network-coverage/tiles/40/0/0.pbf')[0],400)
        self.assertEqual(self.request('/api/network-coverage?sport=driving')[0],400)

    def test_track_based_preview_and_setup(self):
        region={'id':'tiny','name':'Tiny','url':'https://download.geofabrik.de/tiny.osm.pbf','geometry':{'type':'Polygon','coordinates':[[[10,47],[12,47],[12,49],[10,49],[10,47]]]}}
        with patch('garmin_library.network_coverage.catalog',return_value=[region]),patch('garmin_library.network_maps.region_size',return_value=1000):
            code,preview,_=self.request('/api/network-coverage/preview','POST',{'buffer_km':2})
            self.assertEqual(code,200);self.assertGreater(preview['area_km2'],0)
            self.assertEqual(preview['regions'][0]['id'],'tiny')
            state=self.request('/api/network-coverage')[1]
            code,created,_=self.request('/api/network-coverage/setup','POST',{'mode':'tracks','preview_id':preview['id'],'revision':state['revision']})
            self.assertEqual(code,202)
        state=self.request('/api/network-coverage')[1]
        self.assertEqual(state['generations'][0]['mode'],'tracks')
        self.assertIsNotNone(state['generations'][0]['footprint'])
        self.assertEqual(self.request('/api/network-coverage/preview','POST',{'buffer_km':True})[0],400)
