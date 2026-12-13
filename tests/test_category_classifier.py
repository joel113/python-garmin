"""Regression cases for unrelated neighbours, class imbalance, and duplicate exports."""
from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import unittest

from garmin_library.activities import activity_id
from garmin_library.activity_identity import recording_identity
from garmin_library.category_learning import suggest,CLASSIFIER_VERSION
from garmin_library.category_schema import STARTERS
from garmin_library.categories import activity_categories,activity_category_summaries
from garmin_library.category_worker import upgrade_classifier
from garmin_library.transactions import write_transaction
from support import TemporaryLibrary

DEFINITIONS=[{'id':cid,'name':name,'dimension':dimension,'sport':sport,'archived':0} for cid,name,dimension,sport in STARTERS]


def activity(aid='900',km=132.2,duration=18784,labels=None,reviewed=None,**extra):
    return {'id':aid,'file_path':f'storage/activities/{aid}.fit','sport':'cycling',
        'start_time':'2026-09-27T08:54:34Z','duration_s':duration,'distance_m':km*1000,
        'destinations':{'start':'home','end':'station'},
        'features':{'means':{'speed':7,'hr':130},'ascent_m':500,'stop_fraction':.05,'loop':False},
        'labels':labels or [],'reviewed':['purpose'] if reviewed is None else reviewed,**extra}


def classify(target,examples,reviewed=()):
    return suggest(target,target['features'],None,DEFINITIONS,list(reviewed),[],examples,'Europe/Berlin')


class ClassifierRegressionTests(unittest.TestCase):
    def test_slow_short_ride_does_not_trigger_duration_based_long_ride(self):
        target=activity(km=19.41774,duration=8236.575)
        history=[activity(str(i+1),km=15,duration=1800,start_time=f'2026-09-{i+1:02d}T08:00:00Z') for i in range(20)]
        result,_=suggest(target,target['features'],None,DEFINITIONS,[],history,[],'Europe/Berlin')
        self.assertNotIn('long-ride',[s['category_id'] for s in result])
        self.assertNotIn('endurance',[s['category_id'] for s in result])

    def test_custom_short_ride_labels_can_explain_a_slow_short_ride(self):
        target=activity(km=19.4,duration=8237)
        definitions=DEFINITIONS+[{'id':'personal-short','name':'Short ride','dimension':'session','sport':'cycling','archived':0}]
        examples=[activity(str(i+1),km=19.4,duration=8237,labels=['personal-short'],reviewed=['session']) for i in range(20)]
        result,_=suggest(target,target['features'],None,definitions,[],[],examples,'Europe/Berlin')
        self.assertIn('personal-short',[s['category_id'] for s in result])
        self.assertNotIn('long-ride',[s['category_id'] for s in result])

    def test_long_ride_can_be_learned_without_a_fixed_kilometre_boundary(self):
        target=activity(km=80,duration=12000)
        examples=[activity(str(i+1),km=80,duration=12000,labels=['long-ride'],reviewed=['session']) for i in range(20)]
        result,_=classify(target,examples)
        self.assertIn('long-ride',[s['category_id'] for s in result])
        self.assertTrue(all(e['method']=='neighbours' for s in result if s['category_id']=='long-ride' for e in s['evidence']))

    def test_long_ride_is_not_outvoted_by_unrelated_commutes(self):
        target=activity()
        commutes=[activity(str(i+1),km=2.2+i%25,duration=600+i*30,labels=['commute']) for i in range(102)]
        suggestions,analysis=classify(target,commutes)
        self.assertNotIn('commute',[s['category_id'] for s in suggestions])
        self.assertEqual(analysis['learning']['purpose']['status'],'insufficient_similarity')
        self.assertEqual(analysis['classifier_version'],CLASSIFIER_VERSION)

    def test_known_duplicate_uses_correct_confirmed_review_not_102_commutes(self):
        original=activity('24519075570',labels=['leisure','endurance','long-ride'],reviewed=['purpose','session','intensity'])
        target=activity('ACTIVITY',file_path='activities/24519075570_ACTIVITY.fit',labels=['long-ride','endurance'],reviewed=['session'])
        examples=[original]+[activity(str(i+1),km=20,duration=3600,labels=['commute']) for i in range(102)]
        result,analysis=classify(target,examples,reviewed=['session'])
        self.assertEqual([s['category_id'] for s in result],['leisure'])
        self.assertEqual(result[0]['evidence'][0]['method'],'same_recording')
        self.assertEqual([n['activity_id'] for n in result[0]['evidence'][0]['neighbors']],['24519075570'])
        self.assertEqual(analysis['learning']['purpose']['status'],'same_recording')

    def test_one_exact_neighbour_cannot_be_outvoted_by_four_weaker_neighbours(self):
        target=activity()
        examples=[activity('1',labels=['leisure'])]
        examples += [activity(str(i+2),km=180,duration=25000,labels=['commute']) for i in range(4)]
        examples += [activity(str(i+20),km=20,duration=1800,labels=['commute']) for i in range(20)]
        result,analysis=classify(target,examples)
        self.assertNotIn('commute',[s['category_id'] for s in result])
        self.assertEqual(analysis['learning']['purpose']['status'],'insufficient_agreement')

    def test_nearby_repeated_commutes_can_still_be_suggested(self):
        target=activity(km=15,duration=2400)
        examples=[activity(str(i+1),km=15+i*.03,duration=2400+i*5,labels=['commute']) for i in range(25)]
        result,_=classify(target,examples)
        commute=next(s for s in result if s['category_id']=='commute')
        evidence=commute['evidence'][0]
        self.assertGreaterEqual(evidence['weighted_agreement'],.85)
        self.assertLessEqual(len(evidence['neighbors']),5)
        self.assertTrue(all(n['similarity_distance']<=1 for n in evidence['neighbors']))

    def test_unrelated_destinations_do_not_establish_a_commute(self):
        target=activity(km=15,duration=2400)
        examples=[activity(str(i+1),km=15,duration=2400,labels=['commute'],destinations={'start':'elsewhere','end':'other'}) for i in range(25)]
        result,_=classify(target,examples)
        self.assertNotIn('commute',[s['category_id'] for s in result])

    def test_duplicate_votes_do_not_create_twenty_independent_reviews(self):
        target=activity()
        copies=[activity(str(i+1),file_path='storage/activities/123_ACTIVITY.fit',labels=['commute']) for i in range(25)]
        result,analysis=classify(target,copies)
        self.assertEqual(analysis['learning']['purpose']['reviewed_examples'],1)
        self.assertEqual(result,[])

    def test_conflicting_duplicate_reviews_require_manual_choice(self):
        original=activity('123',labels=['leisure'])
        conflicting=activity('copy',file_path='storage/activities/123_ACTIVITY.fit',labels=['commute'])
        target=activity('ACTIVITY',file_path='storage/activities/123_ACTIVITY.fit')
        before=deepcopy([original,conflicting])
        result,analysis=classify(target,[original,conflicting])
        self.assertEqual(result,[])
        self.assertEqual(analysis['learning']['purpose']['status'],'conflicting_duplicates')
        self.assertEqual([original,conflicting],before,'Classification must never rewrite confirmed reviews')

    def test_same_timing_without_the_same_garmin_identity_is_not_a_duplicate(self):
        self.assertNotEqual(recording_identity(activity('1')),recording_identity(activity('2')))
        result,analysis=classify(activity('1'),[activity('2',labels=['leisure'])])
        self.assertEqual(result,[])
        self.assertNotEqual(analysis['learning']['purpose']['status'],'same_recording')

    def test_mismatched_export_metadata_is_not_a_duplicate(self):
        self.assertNotEqual(recording_identity(activity('123')),recording_identity(activity('ACTIVITY',file_path='123_ACTIVITY.fit',km=1)))

    def test_unknown_sensor_channels_do_not_make_an_otherwise_close_activity_distant(self):
        target=activity(km=15,duration=2400)
        target['features']['means']['power']=250
        examples=[activity(str(i+1),km=15,duration=2400,labels=['commute']) for i in range(25)]
        result,_=classify(target,examples)
        self.assertIn('commute',[s['category_id'] for s in result])

    def test_reviewed_groups_remain_authoritative(self):
        target=activity(km=15,duration=2400)
        examples=[activity(str(i+1),km=15,duration=2400,labels=['commute']) for i in range(25)]
        result,_=classify(target,examples,reviewed=['purpose'])
        self.assertNotIn('commute',[s['category_id'] for s in result])

    def test_a_few_relevant_minority_examples_can_support_a_label(self):
        target=activity()
        examples=[activity(str(i+1),labels=['leisure']) for i in range(3)]
        examples += [activity(str(i+20),km=10,duration=1500,labels=['commute']) for i in range(100)]
        result,_=classify(target,examples)
        self.assertIn('leisure',[s['category_id'] for s in result])
        self.assertNotIn('commute',[s['category_id'] for s in result])


class ActivityIdentityTests(unittest.TestCase):
    def test_garmin_export_names_keep_the_numeric_identity(self):
        for filename in ('123_ACTIVITY.fit','123_activity.FIT','2026-09-27_123_ACTIVITY.fit','2026-09-27_123.fit','123.gpx'):
            self.assertEqual(activity_id(Path(filename)),'123')
        self.assertEqual(activity_id(Path('ride_ACTIVITY.fit')),'ride_ACTIVITY')
        self.assertEqual(activity_id(Path('one.gpx')),'one')


class ClassifierUpgradeTests(TemporaryLibrary,unittest.TestCase):
    def test_upgrade_only_refreshes_derived_jobs_once(self):
        with closing(self.context.connect()) as db:
            db.execute("INSERT INTO activities(id,file_path,sport) VALUES('one','one.fit','cycling')")
            db.execute("INSERT INTO category_features VALUES('one','cached','{}')")
            db.execute("INSERT INTO activity_categories(activity_id,labels_json,reviewed_json,rejections_json) VALUES('one','[\"leisure\"]','[\"purpose\"]','{\"commute\":\"old\"}')")
            db.execute("UPDATE category_jobs SET status='completed'");db.commit()
            original=tuple(db.execute('SELECT * FROM activity_categories').fetchone())
            write_transaction(db,'test.upgrade',upgrade_classifier)
            row=dict(db.execute('SELECT * FROM category_jobs').fetchone())
            self.assertEqual(row['status'],'pending')
            self.assertEqual(tuple(db.execute('SELECT * FROM activity_categories').fetchone()),original)
            write_transaction(db,'test.upgrade',upgrade_classifier)
            self.assertEqual(dict(db.execute('SELECT * FROM category_jobs').fetchone()),row)

    def test_old_classifier_predictions_are_hidden_during_refresh(self):
        with closing(self.context.connect()) as db:
            db.execute("INSERT INTO activities(id,file_path,sport) VALUES('old','old.fit','cycling')")
            stale=[{'category_id':'commute','dimension':'purpose','signature':'old','evidence':[]}]
            db.execute("INSERT INTO category_suggestions(activity_id,suggestions_json,analysis_json) VALUES('old',?,'{}')",(json.dumps(stale),))
            db.execute("UPDATE category_jobs SET status='completed'");db.commit()
            detail=activity_categories(db,'old')
            self.assertEqual(detail['suggestions'],[])
            self.assertIsNone(detail['analysis'])
            self.assertEqual(detail['job']['status'],'pending')
            self.assertFalse(activity_category_summaries(db)['old']['category_suggestions_pending'])
