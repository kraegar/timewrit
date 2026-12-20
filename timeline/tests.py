from django.test import TestCase, Client
from django.urls import reverse
from django.contrib.contenttypes.models import ContentType
from .models import TimelineEvent, Location, Person, Timeline, EntityCitation, IngestionBatch
from .importers.csv_importer import EventImporter
import io
import json
import datetime
from datetime import date
from django.core.cache import cache

class TimelineApiTest(TestCase):
    def setUp(self):
        cache.clear()
        self.client = Client()
        self.parent_loc = Location.objects.create(name="Arizona")
        self.child_loc = Location.objects.create(name="Tombstone", parent=self.parent_loc)
        self.person = Person.objects.create(name="Wyatt Earp")
        
        self.parent_tl = Timeline.objects.create(name="US History")
        self.child_tl = Timeline.objects.create(name="Wild West", parent=self.parent_tl)
        
        self.event_parent = TimelineEvent.objects.create(
            title="State Founded",
            description="Arizona founded",
            start_date=date(1912, 2, 14),
            location=self.parent_loc
        )
        self.event_child = TimelineEvent.objects.create(
            title="OK Corral",
            description="Gunfight",
            start_date=date(1881, 10, 26),
            location=self.child_loc
        )
        self.event_parent.timelines.add(self.parent_tl)
        self.event_child.timelines.add(self.child_tl)

    def test_events_json(self):
        response = self.client.get(reverse('events_json') + f'?timeline={self.parent_tl.id}&timeline={self.child_tl.id}')
        self.assertEqual(response.status_code, 200)
        data = response.json()['events']
        self.assertEqual(len(data), 2)

    def test_filter_by_parent_location(self):
        # Filtering by Arizona (parent) should show Arizona AND Tombstone events
        response = self.client.get(reverse('events_json') + f'?location={self.parent_loc.id}&timeline={self.parent_tl.id}&timeline={self.child_tl.id}')
        data = response.json()['events']
        self.assertEqual(len(data), 2)
        titles = [e['content'] for e in data]
        self.assertIn("State Founded", titles)
        self.assertIn("OK Corral", titles)

    def test_filter_by_child_location(self):
        # Filtering by Tombstone (child) should ONLY show Tombstone events
        response = self.client.get(reverse('events_json') + f'?location={self.child_loc.id}&timeline={self.child_tl.id}')
        data = response.json()['events']
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['content'], "OK Corral")

    def test_filter_by_timeline_hierarchy(self):
        # Filter by US History (parent) -> Should include Wild West events and US History events
        response = self.client.get(reverse('events_json') + f'?timeline={self.parent_tl.id}')
        data = response.json()['events']
        self.assertEqual(len(data), 2) 
        titles = [e['content'] for e in data]
        self.assertIn("State Founded", titles)
        self.assertIn("OK Corral", titles)

    def test_filter_by_child_timeline(self):
        response = self.client.get(reverse('events_json') + f'?timeline={self.child_tl.id}')
        data = response.json()['events']
        self.assertEqual(len(data), 1)
        self.assertEqual(data[0]['content'], "OK Corral")

class ImportTest(TestCase):
    def test_csv_import(self):
        csv_content = "title,description,start_date,end_date,location,people,timelines\nTest Event,Desc,2023-01-01,,Test Loc,Wyatt Earp,Wild West"
        csv_file = io.BytesIO(csv_content.encode('utf-8'))
        
        importer = EventImporter(user=None)
        count, errors = importer.import_data(csv_file)
        
        self.assertEqual(count, 1)
        self.assertEqual(len(errors), 0)
        
        event = TimelineEvent.objects.first()
        self.assertEqual(event.title, "Test Event")
        self.assertEqual(event.location.name, "Test Loc")
        self.assertEqual(event.people.count(), 1)
        self.assertEqual(event.people.first().name, "Wyatt Earp")
        self.assertEqual(event.timelines.count(), 1)
        self.assertEqual(event.timelines.first().name, "Wild West")


class SecurityPrivacyAndRegressionTests(TestCase):
    def setUp(self):
        cache.clear()
        from django.contrib.auth import get_user_model
        User = get_user_model()
        self.staff_user = User.objects.create_user(
            username='staff1', email='staff1@example.com', password='pw', is_staff=True
        )
        self.other_user = User.objects.create_user(
            username='staff2', email='staff2@example.com', password='pw', is_staff=True
        )
        self.super_user = User.objects.create_superuser(
            username='admin1', email='admin1@example.com', password='pw'
        )
        self.client = Client()

    def test_person_save_does_not_create_auto_events_and_serializes_jdn_for_markers(self):
        from django.contrib.contenttypes.models import ContentType
        from .models import EntityCitation, Source, Timeline

        loc_b = Location.objects.create(name="Tombstone", owner=self.staff_user)
        loc_d = Location.objects.create(name="Denver", owner=self.staff_user)
        src_b = Source.objects.create(title="Parish Register", owner=self.staff_user)
        src_d = Source.objects.create(title="Denver Obituary", owner=self.staff_user)
        p = Person.objects.create(
            name="Wyatt Earp",
            birth_date=date(1848, 3, 19),
            birth_location=loc_b,
            death_date=date(1929, 1, 13),
            death_location=loc_d,
            owner=self.staff_user,
        )
        person_ct = ContentType.objects.get_for_model(Person)
        EntityCitation.objects.create(
            content_type=person_ct,
            object_id=p.id,
            field_name='birth_date',
            source=src_b,
            citation_detail='',
        )
        EntityCitation.objects.create(
            content_type=person_ct,
            object_id=p.id,
            field_name='death_date',
            source=src_d,
            citation_detail='p. 4',
        )

        # Person.save() must NOT synthesize TimelineEvent rows
        self.assertEqual(TimelineEvent.objects.filter(people=p).count(), 0)

        # Linking person to a real event exposes JDN, location, and citations on entities.people
        tl = Timeline.objects.create(name="West", owner=self.staff_user)
        ev = TimelineEvent.objects.create(
            title="Arrival", description="Arrived", start_date=date(1879, 12, 1), owner=self.staff_user
        )
        ev.timelines.add(tl)
        ev.people.add(p)

        self.client.login(username='staff1', password='pw')
        resp = self.client.get(reverse('events_json'), {'timeline': [tl.id]})
        self.assertEqual(resp.status_code, 200)
        people = resp.json()['entities']['people']
        self.assertEqual(len(people), 1)
        pdata = people[0]
        self.assertEqual(pdata['birth_date_jdn'], p.birth_date_jdn)
        self.assertEqual(pdata['death_date_jdn'], p.death_date_jdn)
        self.assertEqual(pdata['birth_location_name'], 'Tombstone')
        self.assertEqual(pdata['death_location_name'], 'Denver')
        cit_by_field = {c['field_name']: c for c in pdata['citations']}
        self.assertEqual(cit_by_field['birth_date']['source_title'], 'Parish Register')
        self.assertEqual(cit_by_field['death_date']['source_title'], 'Denver Obituary')

    def test_get_history_blocks_private_events(self):
        priv_ev = TimelineEvent.objects.create(
            title="Classified Event",
            description="Secret",
            start_date=date(1900, 1, 1),
            is_private=True,
            owner=self.staff_user,
        )
        resp = self.client.get(reverse('get_history', args=['TimelineEvent', priv_ev.id]))
        self.assertEqual(resp.status_code, 403)

        pub_ev = TimelineEvent.objects.create(
            title="Public Event",
            description="Initial",
            start_date=date(1900, 1, 1),
            is_private=False,
            owner=self.staff_user,
        )
        pub_ev.description = "Updated"
        pub_ev.save()

        resp = self.client.get(reverse('get_history', args=['TimelineEvent', pub_ev.id]))
        self.assertEqual(resp.status_code, 200)
        all_fields = [c['field'] for entry in resp.json()['history'] for c in entry['changes']]
        self.assertIn('description', all_fields)

    def test_privacy_across_search_sources_graph_and_events(self):
        from .models import Source, Story, StoryEvent, PersonRelationship

        tl = Timeline.objects.create(name="Public TL", owner=self.staff_user)
        pub_src = Source.objects.create(title="Public Book", is_private=False, owner=self.staff_user)
        priv_src = Source.objects.create(title="Private Diary", is_private=True, owner=self.staff_user)
        pub_person = Person.objects.create(name="Public Hero", is_private=False, owner=self.staff_user)
        priv_relative = Person.objects.create(name="Hidden Relative", is_private=True, owner=self.staff_user)
        PersonRelationship.objects.create(from_person=pub_person, to_person=priv_relative, relationship_type='spouse')
        priv_story = Story.objects.create(title="Secret Story", is_private=True, owner=self.staff_user)

        ev = TimelineEvent.objects.create(
            title="Public Event",
            description="Details",
            start_date=date(1880, 1, 1),
            is_private=False,
            owner=self.staff_user,
        )
        EntityCitation.objects.create(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=ev.id,
            field_name='start_date',
            source=priv_src,
            citation_detail='',
        )
        ev.timelines.add(tl)
        ev.people.add(pub_person)
        StoryEvent.objects.create(story=priv_story, event=ev, sequence=1)

        # global_search_json should hide Private Diary
        resp = self.client.get(reverse('global_search_json') + '?q=Diary')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['results']['sources'], [])

        # sources_library should hide Private Diary
        resp = self.client.get(reverse('sources_library'))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Public Book")
        self.assertNotContains(resp, "Private Diary")

        # events_json should hide Hidden Relative and Secret Story
        resp = self.client.get(reverse('events_json') + f'?timeline={tl.id}')
        self.assertEqual(resp.status_code, 200)
        payload = resp.json()
        person_names = [p['name'] for p in payload['entities']['people']]
        story_titles = [s['title'] for s in payload['entities']['stories']]
        self.assertIn("Public Hero", person_names)
        self.assertNotIn("Hidden Relative", person_names)
        self.assertNotIn("Secret Story", story_titles)

        # network_graph_api should hide Private Diary and Secret Story
        resp = self.client.get(reverse('network_graph_api') + f'?timeline={tl.id}')
        self.assertEqual(resp.status_code, 200)
        node_labels = [n['label'] for n in resp.json()['nodes']]
        self.assertNotIn("Private Diary", node_labels)
        self.assertNotIn("Secret Story", node_labels)

    def test_backup_all_json_requires_superuser(self):
        self.client.login(username='staff1', password='pw')
        resp = self.client.get(reverse('backup_json'))
        self.assertEqual(resp.status_code, 302)  # Redirected (not superuser)

        self.client.login(username='admin1', password='pw')
        resp = self.client.get(reverse('backup_json'))
        self.assertEqual(resp.status_code, 200)
        self.assertIn('timewrit_full_backup_', resp['Content-Disposition'])
        self.assertNotIn('d_', resp['Content-Disposition'])

    def test_export_gedcom_requires_login_and_handles_child_relationships(self):
        from .models import PersonRelationship

        # Anonymous user should be redirected to login (not 500)
        resp = self.client.get(reverse('export_gedcom'))
        self.assertEqual(resp.status_code, 302)

        parent = Person.objects.create(name="Parent One", owner=self.staff_user)
        child = Person.objects.create(name="Child One", owner=self.staff_user)
        # Store using 'child' direction: child is child of parent
        PersonRelationship.objects.create(from_person=child, to_person=parent, relationship_type='child')

        self.client.login(username='staff1', password='pw')
        resp = self.client.get(reverse('export_gedcom'))
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode('utf-8')
        self.assertIn(f"1 CHIL @I{child.id}@", body)
        self.assertIn(f"1 HUSB @I{parent.id}@", body)

    def test_json_importer_disputed_facts_portable_v2_and_user_isolation(self):
        import json
        from django.contrib.contenttypes.models import ContentType
        from .models import DisputedFact
        from .importers.json_importer import JsonEventImporter

        # Existing record owned by staff_user
        Location.objects.create(name="Shared Name", description="Staff1 original", owner=self.staff_user)

        # Deep archive imported by other_user must NOT overwrite staff_user's location
        deep_payload = {
            'version': '4.0',
            'type': 'deep-archive',
            'entities': {
                'tags': [],
                'sources': [],
                'locations': [{'name': 'Shared Name', 'description': 'Staff2 copy'}],
                'timelines': [{'name': 'T1'}],
                'people': [],
                'relationships': [],
                'stories': [],
                'events': [{
                    'event_title': 'Battle of X',
                    'title': 'Truncated tooltip...',
                    'description': 'A battle happened.',
                    'start_date': '1863-07-01',
                    'timelines': ['T1'],
                    'disputed_facts': {
                        'start_date': [{'alternative_value': '1863-07-02', 'notes': 'Alternate diary'}]
                    }
                }],
            }
        }
        importer = JsonEventImporter(user=self.other_user)
        count, reports = importer.import_data(json.dumps(deep_payload).encode('utf-8'))
        self.assertEqual(count, 1)
        self.assertEqual(Location.objects.get(name="Shared Name", owner=self.staff_user).description, "Staff1 original")
        self.assertEqual(Location.objects.get(name="Shared Name", owner=self.other_user).description, "Staff2 copy")

        ev = TimelineEvent.objects.get(title='Battle of X', owner=self.other_user)
        ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertTrue(DisputedFact.objects.filter(
            content_type=ct, object_id=ev.id, field_name='start_date', alternative_value='1863-07-02'
        ).exists())

        # Portable v2.0 JSON import
        portable_payload = {
            'version': '2.0',
            'type': 'portable-export',
            'events': [{
                'event_title': 'Portable Event',
                'description': 'From v2 export',
                'start_date': '1905-03-15',
                'timelines': ['Portable TL'],
                'people': ['Portable Person'],
            }],
            'sources': [],
        }
        p_importer = JsonEventImporter(user=self.other_user)
        p_count, _ = p_importer.import_data(json.dumps(portable_payload).encode('utf-8'))
        self.assertEqual(p_count, 1)
        self.assertTrue(TimelineEvent.objects.filter(title='Portable Event', owner=self.other_user).exists())

    def test_gedcom_date_parser_granularity(self):
        from .gedcom_import import GedcomImporter
        dummy = object.__new__(GedcomImporter)
        self.assertEqual(dummy._parse_date("19 MAR 1848"), ("1848-03-19", "exact", "day"))
        self.assertEqual(dummy._parse_date("ABT MAR 1848"), ("1848-03-01", "circa", "month"))
        self.assertEqual(dummy._parse_date("BEF 1850"), ("1850-01-01", "before", "year"))

    def test_iap_middleware_rejects_spoofed_email_without_jwt(self):
        import os
        from unittest.mock import patch
        from django.test import RequestFactory
        from .middleware import IAPMiddleware

        rf = RequestFactory()
        req = rf.get('/', HTTP_X_GOOG_AUTHENTICATED_USER_EMAIL='accounts.google.com:admin1@example.com')
        mw = IAPMiddleware(lambda r: None)

        with patch.dict(os.environ, {'USE_IAP': 'True', 'IAP_AUDIENCE': '/projects/1/apps/test'}):
            resp = mw(req)
            self.assertEqual(resp.status_code, 403)

    def test_parent_cycle_validation_and_safe_str(self):
        from django.core.exceptions import ValidationError
        from .models import Source

        loc_a = Location.objects.create(name="Region A", owner=self.staff_user)
        loc_b = Location.objects.create(name="City B", parent=loc_a, owner=self.staff_user)

        # Self-parenting rejected
        loc_a.parent = loc_a
        with self.assertRaises(ValidationError):
            loc_a.clean()

        # Cycle A -> B -> A rejected
        loc_a.parent = loc_b
        with self.assertRaises(ValidationError):
            loc_a.clean()

        # Cycle-safe __str__ even if forced in memory
        self.assertIsInstance(str(loc_a), str)

        # Same for Timeline and Source
        tl_a = Timeline.objects.create(name="TL A", owner=self.staff_user)
        tl_b = Timeline.objects.create(name="TL B", parent=tl_a, owner=self.staff_user)
        tl_a.parent = tl_b
        with self.assertRaises(ValidationError):
            tl_a.clean()

        src_a = Source.objects.create(title="Book A", owner=self.staff_user)
        src_b = Source.objects.create(title="Chapter B", parent=src_a, owner=self.staff_user)
        src_a.parent = src_b
        with self.assertRaises(ValidationError):
            src_a.clean()

    def test_modern_ui_templates_render_directly(self):
        resp = self.client.get(reverse('index'))
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, 'timeline/modern/index.html')

        resp_sources = self.client.get(reverse('sources_library'))
        self.assertEqual(resp_sources.status_code, 200)
        self.assertTemplateUsed(resp_sources, 'timeline/modern/sources.html')

        resp_help = self.client.get(reverse('help_index'))
        self.assertEqual(resp_help.status_code, 200)
        self.assertTemplateUsed(resp_help, 'timeline/modern/help_index.html')

    def test_refine_visible_history_renders_facet_search_inputs_and_actions(self):
        self.client.force_login(self.staff_user)
        resp = self.client.get(reverse('index'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')

        self.assertIn('id="m-filters-drawer"', html)
        self.assertIn('Refine Visible History', html)
        self.assertIn('id="m-filters-clear"', html)
        self.assertIn('Clear All', html)
        self.assertIn('id="m-merge-tags-btn"', html)
        self.assertIn('Merge…', html)

        for facet in ('locations', 'people', 'tags'):
            self.assertIn(f'id="m-filter-{facet}-search"', html)
            self.assertIn(f'data-facet-search="{facet}"', html)
            self.assertIn(f'data-facet-search-clear="{facet}"', html)
            self.assertIn(f'id="m-filter-{facet}"', html)
            self.assertIn('tw-filter-facet-list', html)

    def test_person_get_relationships_uses_indexed_dict_cache(self):
        from collections import defaultdict
        from .models import PersonRelationship

        p1 = Person.objects.create(name="Parent", owner=self.staff_user)
        p2 = Person.objects.create(name="Child A", owner=self.staff_user)
        p3 = Person.objects.create(name="Child B", owner=self.staff_user)
        r1 = PersonRelationship.objects.create(from_person=p1, to_person=p2, relationship_type='parent')
        r2 = PersonRelationship.objects.create(from_person=p1, to_person=p3, relationship_type='parent')

        cache_dict = {'from': defaultdict(list), 'to': defaultdict(list)}
        for r in (r1, r2):
            cache_dict['from'][r.from_person_id].append(r)
            cache_dict['to'][r.to_person_id].append(r)

        with self.assertNumQueries(0):
            rels = p2.get_relationships(relationship_cache=cache_dict)

        types = {(r['relationship_type'], r['to_person'].id) for r in rels}
        self.assertIn(('parent', p1.id), types)
        self.assertIn(('sibling', p3.id), types)

    def test_inline_editor_crud_permissions_and_save(self):
        import json

        # Anonymous user blocked
        resp = self.client.get(reverse('editor_options_json'))
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({'title': 'Hack', 'start_date': '1881-10-26'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)

        # Staff user can create & update Event, Person, and Location
        self.client.login(username='staff1', password='pw')
        tl = Timeline.objects.create(name="Inline TL", owner=self.staff_user)

        resp_loc = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({'name': 'Inline Town', 'coordinates': '31.71,-110.06'}),
            content_type='application/json',
        )
        self.assertEqual(resp_loc.status_code, 200)
        loc_id = resp_loc.json()['id']

        resp_p = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({'name': 'Inline Person', 'birth_date': '1848-03-19', 'birth_location_id': loc_id}),
            content_type='application/json',
        )
        self.assertEqual(resp_p.status_code, 200)
        person_id = resp_p.json()['id']

        resp_ev = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Inline Event',
                'start_date': '1881-10-26',
                'location_id': loc_id,
                'timeline_ids': [tl.id],
                'person_ids': [person_id],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_ev.status_code, 200)
        ev_id = resp_ev.json()['id']

        # Non-owner, non-Researcher staff2 cannot edit staff1's event
        self.client.login(username='staff2', password='pw')
        resp_deny = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({'id': ev_id, 'title': 'Hijack', 'start_date': '1881-10-26'}),
            content_type='application/json',
        )
        self.assertEqual(resp_deny.status_code, 403)

        # Owner staff1 can update
        self.client.login(username='staff1', password='pw')
        resp_upd = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({'id': ev_id, 'title': 'Inline Event Updated', 'start_date': '1881-10-26'}),
            content_type='application/json',
        )
        self.assertEqual(resp_upd.status_code, 200)
        self.assertEqual(TimelineEvent.objects.get(pk=ev_id).title, 'Inline Event Updated')

        # Multipart image upload & clear on Person
        from django.core.files.uploadedfile import SimpleUploadedFile
        tiny_gif = (
            b'GIF87a\x01\x00\x01\x00\x80\x00\x00\x00\x00\x00\xff\xff\xff!'
            b'\xf9\x04\x00\x00\x00\x00\x00,\x00\x00\x00\x00\x01\x00\x01\x00\x00\x02\x02D\x01\x00;'
        )
        img_file = SimpleUploadedFile('portrait.gif', tiny_gif, content_type='image/gif')
        resp_img = self.client.post(
            reverse('save_person_json'),
            data={'payload': json.dumps({'id': person_id, 'name': 'Inline Person'}), 'image': img_file},
        )
        self.assertEqual(resp_img.status_code, 200)
        p_obj = Person.objects.get(pk=person_id)
        self.assertTrue(bool(p_obj.image))

        # Clear image
        resp_clr = self.client.post(
            reverse('save_person_json'),
            data={'payload': json.dumps({'id': person_id, 'name': 'Inline Person', 'clear_image': True})},
        )
        self.assertEqual(resp_clr.status_code, 200)
        p_obj.refresh_from_db()
        self.assertFalse(bool(p_obj.image))

    def test_media_resize_and_orphan_cleanup_signals(self):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile

        # Create a 2000x1000 PNG (> MAX_IMAGE_DIMENSION=1600)
        buf = io.BytesIO()
        Image.new('RGB', (2000, 1000), color='blue').save(buf, format='PNG')
        buf.seek(0)
        upload = SimpleUploadedFile('big_photo.png', buf.read(), content_type='image/png')

        loc = Location.objects.create(name="Big Photo Loc", image=upload, owner=self.staff_user)
        file_name = loc.image.name
        storage = loc.image.storage
        self.assertTrue(storage.exists(file_name))

        # Verify image was resized down to <= 1600px
        with loc.image.open('rb') as f:
            resized = Image.open(f)
            self.assertLessEqual(max(resized.size), 1600)

        # Deleting the Location should clean up the orphaned file
        loc.delete()
        self.assertFalse(storage.exists(file_name))

    def test_nestable_events_api_cycle_guard_and_serialization(self):
        import json

        tl = Timeline.objects.create(name="OK Corral TL", owner=self.staff_user)
        parent_ev = TimelineEvent.objects.create(
            title="Gunfight at the O.K. Corral", description="Main event",
            start_date=date(1881, 10, 26), owner=self.staff_user,
        )
        parent_ev.timelines.add(tl)

        self.client.login(username='staff1', password='pw')

        # Create child event nested under parent_ev via inline API
        resp_child = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Death of Billy Clanton',
                'start_date': '1881-10-26',
                'parent_id': parent_ev.id,
                'timeline_ids': [tl.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_child.status_code, 200)
        child_id = resp_child.json()['id']

        # Verify events_json includes parent_id and parent_title
        resp_list = self.client.get(reverse('events_json') + f'?timeline={tl.id}')
        self.assertEqual(resp_list.status_code, 200)
        by_id = {e['id']: e for e in resp_list.json()['events']}
        self.assertEqual(by_id[child_id]['parent_id'], parent_ev.id)
        self.assertEqual(by_id[child_id]['parent_title'], 'Gunfight at the O.K. Corral')

        # Attempt circular nesting (parent_ev.parent = child) -> must return 400
        resp_cycle = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'id': parent_ev.id,
                'title': parent_ev.title,
                'start_date': '1881-10-26',
                'parent_id': child_id,
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_cycle.status_code, 400)

    def test_wikipedia_url_saved_and_serialized_across_entities(self):
        import json

        self.client.login(username='staff1', password='pw')
        tl = Timeline.objects.create(name="Wiki TL", owner=self.staff_user)

        resp_loc = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'name': 'Tombstone',
                'wikipedia_url': 'https://en.wikipedia.org/wiki/Tombstone,_Arizona',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_loc.status_code, 200)
        loc_id = resp_loc.json()['id']
        loc_detail = self.client.get(reverse('location_detail_json', args=[loc_id])).json()['location']
        self.assertEqual(loc_detail['wikipedia_url'], 'https://en.wikipedia.org/wiki/Tombstone,_Arizona')

        resp_p = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Wyatt Earp',
                'wikipedia_url': 'https://en.wikipedia.org/wiki/Wyatt_Earp',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_p.status_code, 200)
        p_id = resp_p.json()['id']
        p_detail = self.client.get(reverse('person_detail_json', args=[p_id])).json()['person']
        self.assertEqual(p_detail['wikipedia_url'], 'https://en.wikipedia.org/wiki/Wyatt_Earp')

        resp_ev = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Gunfight at the O.K. Corral',
                'start_date': '1881-10-26',
                'timeline_ids': [tl.id],
                'wikipedia_url': 'https://en.wikipedia.org/wiki/Gunfight_at_the_O.K._Corral',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_ev.status_code, 200)
        ev_id = resp_ev.json()['id']
        ev_detail = self.client.get(reverse('event_detail_json', args=[ev_id])).json()['event']
        self.assertEqual(ev_detail['wikipedia_url'], 'https://en.wikipedia.org/wiki/Gunfight_at_the_O.K._Corral')

    def test_user_default_timelines_and_owner_timeline_rename(self):
        import json

        tl1 = Timeline.objects.create(name="Staff1 Timeline", description="Initial desc", owner=self.staff_user)
        tl2 = Timeline.objects.create(name="Staff2 Timeline", owner=self.other_user)

        # Anonymous cannot save preferences or rename
        resp_anon = self.client.post(
            reverse('save_default_timelines_json'),
            data=json.dumps({'timeline_ids': [tl1.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp_anon.status_code, 403)

        # Staff1 saves tl1 as their personal default
        self.client.login(username='staff1', password='pw')
        resp_pref = self.client.post(
            reverse('save_default_timelines_json'),
            data=json.dumps({'timeline_ids': [tl1.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp_pref.status_code, 200)
        self.assertEqual(resp_pref.json()['default_timeline_ids'], [tl1.id])

        # Index page exposes staff1's saved default timeline IDs
        resp_idx = self.client.get(reverse('index'))
        self.assertEqual(resp_idx.context['user_default_timeline_ids'], [tl1.id])

        # Staff1 can rename their own timeline
        resp_ren = self.client.post(
            reverse('save_timeline_json', args=[tl1.id]),
            data=json.dumps({'name': 'Staff1 Renamed', 'description': 'Updated desc'}),
            content_type='application/json',
        )
        self.assertEqual(resp_ren.status_code, 200)
        tl1.refresh_from_db()
        self.assertEqual(tl1.name, 'Staff1 Renamed')
        self.assertEqual(tl1.description, 'Updated desc')

        # Staff1 CANNOT rename Staff2's timeline
        resp_deny = self.client.post(
            reverse('save_timeline_json', args=[tl2.id]),
            data=json.dumps({'name': 'Hijacked'}),
            content_type='application/json',
        )
        self.assertEqual(resp_deny.status_code, 403)

    def test_inline_source_creation_linking_and_person_relationships(self):
        import json
        from .models import PersonRelationship

        self.client.login(username='staff1', password='pw')

        # Quick-create a primary Source
        resp_src = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({'title': 'Tombstone Epitaph', 'author': 'John Clum', 'publication_date': '1881'}),
            content_type='application/json',
        )
        self.assertEqual(resp_src.status_code, 200)
        src_id = resp_src.json()['source']['id']

        # Attach source inline when creating an Event
        tl = Timeline.objects.create(name="Rel TL", owner=self.staff_user)
        resp_ev = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Cited Event',
                'start_date': '1881-10-26',
                'timeline_ids': [tl.id],
                'citations': [{'field_name': 'description', 'source_id': src_id, 'citation_detail': ''}],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_ev.status_code, 200)
        ev_id = resp_ev.json()['id']
        ev_detail = self.client.get(reverse('event_detail_json', args=[ev_id])).json()['event']
        self.assertEqual([c['source_id'] for c in ev_detail['citations']], [src_id])

        # Inline PersonRelationship create + self-relation guard + delete
        p1 = Person.objects.create(name="Virgil Earp", owner=self.staff_user)
        p2 = Person.objects.create(name="Wyatt Earp", owner=self.staff_user)

        resp_self = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({'from_person_id': p1.id, 'to_person_id': p1.id, 'relationship_type': 'sibling'}),
            content_type='application/json',
        )
        self.assertEqual(resp_self.status_code, 400)

        resp_rel = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({'from_person_id': p1.id, 'to_person_id': p2.id, 'relationship_type': 'sibling'}),
            content_type='application/json',
        )
        self.assertEqual(resp_rel.status_code, 200)
        rel_id = resp_rel.json()['id']
        self.assertTrue(PersonRelationship.objects.filter(pk=rel_id).exists())

        resp_del = self.client.post(reverse('delete_relationship_json', args=[rel_id]))
        self.assertEqual(resp_del.status_code, 200)
        self.assertFalse(PersonRelationship.objects.filter(pk=rel_id).exists())

    def test_source_tier_and_competing_accounts_and_sources_library(self):
        import json
        from .models import Source, DisputedFact

        self.client.force_login(self.staff_user)
        tl = Timeline.objects.create(name="Kinnear TL", owner=self.staff_user)

        # 1. Create source with explicit source_tier
        resp_src = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({
                'title': 'Tombstone Daily Nugget',
                'publication_date': '1881-03-17',
                'source_tier': 'contemporary',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_src.status_code, 200)
        src_data = resp_src.json()['source']
        self.assertEqual(src_data['source_tier'], 'contemporary')
        nugget_id = src_data['id']

        epitaph = Source.objects.create(
            title='Tombstone Epitaph',
            source_tier='contemporary',
            owner=self.staff_user,
        )

        # 2. Create public event & private event
        pub_ev = TimelineEvent.objects.create(
            title='Kinnear Stage Robbery',
            start_date='1881-03-15',
            description='Stagecoach robbed near Contention.',
            owner=self.staff_user,
            is_private=False,
        )
        pub_ev.timelines.add(tl)
        priv_ev = TimelineEvent.objects.create(
            title='Private Kinnear Draft',
            start_date='1881-03-15',
            owner=self.staff_user,
            is_private=True,
        )

        # 3. Record competing accounts via save_disputed_fact_json
        resp_df = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': pub_ev.id,
                'field_name': 'description',
                'source_id': nugget_id,
                'alternative_value': 'Claims Doc Holliday rented a horse and returned with it exhausted.',
                'notes': 'Anti-Earp partisan newspaper.',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_df.status_code, 200)
        df_id = resp_df.json()['id']

        # Also add a disputed fact on the private event to verify privacy filtering
        resp_priv_df = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': priv_ev.id,
                'field_name': 'description',
                'source_id': epitaph.id,
                'alternative_value': 'Secret claim.',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_priv_df.status_code, 200)

        # 4. Verify events_json includes disputed_facts with id + source_tier
        ev_resp = self.client.get(reverse('events_json'), {'timeline': [tl.id]}).json()
        matched = [e for e in ev_resp['events'] if e['id'] == pub_ev.id]
        self.assertEqual(len(matched), 1)
        desc_disputes = matched[0]['disputed_facts'].get('description', [])
        self.assertEqual(len(desc_disputes), 1)
        self.assertEqual(desc_disputes[0]['id'], df_id)
        self.assertEqual(desc_disputes[0]['source']['source_tier'], 'contemporary')

        # 5. Verify sources_library credits DisputedFact.source and hides private events for anon
        self.client.logout()
        lib_resp = self.client.get(reverse('sources_library'))
        self.assertEqual(lib_resp.status_code, 200)
        self.assertIn('source_tiers', lib_resp.context)
        sources_by_id = {s.obj.id: s for s in lib_resp.context['sources']}
        nugget_usages = sources_by_id[nugget_id].usages
        self.assertTrue(any(u['type'] == 'Disputed Claim' and u['open_kind'] == 'event' and u['id'] == pub_ev.id for u in nugget_usages))
        epitaph_usages = sources_by_id[epitaph.id].usages
        self.assertFalse(any(u['id'] == priv_ev.id for u in epitaph_usages))

        # 6. Non-staff cannot delete disputed fact; staff can
        resp_anon_del = self.client.post(reverse('delete_disputed_fact_json', args=[df_id]))
        self.assertIn(resp_anon_del.status_code, (302, 403))

        self.client.force_login(self.staff_user)
        resp_staff_del = self.client.post(reverse('delete_disputed_fact_json', args=[df_id]))
        self.assertEqual(resp_staff_del.status_code, 200)
        self.assertFalse(DisputedFact.objects.filter(pk=df_id).exists())

    def test_exports_historiography_privacy_and_source_rollups(self):
        import re
        import tempfile
        import zlib
        from PIL import Image
        from django.contrib.contenttypes.models import ContentType
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import DisputedFact, MapAnnotation, MapOverlay, Source

        buf = io.BytesIO()
        Image.new('RGB', (320, 240), color=(215, 205, 180)).save(buf, format='PNG')
        buf.seek(0)

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl = Timeline.objects.create(name="Cochise Export TL", owner=self.staff_user, is_private=False)

                book_src = Source.objects.create(
                    title="Cochise County Compendium",
                    source_tier="secondary",
                    author="Dr. Historian",
                    owner=self.staff_user,
                    is_private=False,
                )
                page_src = Source.objects.create(
                    title="Page 42 Sworn Deposition",
                    parent=book_src,
                    source_tier="primary",
                    author="Wyatt Earp",
                    publication_date="1881",
                    owner=self.staff_user,
                    is_private=False,
                )
                priv_src = Source.objects.create(
                    title="Sealed Private Diary",
                    source_tier="primary",
                    owner=self.staff_user,
                    is_private=True,
                )

                pub_person = Person.objects.create(
                    name="Virgil Earp",
                    description="City Marshal of Tombstone.",
                    owner=self.staff_user,
                    is_private=False,
                )
                priv_person = Person.objects.create(
                    name="Hidden Informant",
                    owner=self.staff_user,
                    is_private=True,
                )
                pub_loc = Location.objects.create(
                    name="Fremont Street",
                    description="Downtown street near vacant lot.",
                    owner=self.staff_user,
                    is_private=False,
                )
                priv_loc = Location.objects.create(
                    name="Secret Safe House",
                    owner=self.staff_user,
                    is_private=True,
                )

                ev = TimelineEvent.objects.create(
                    title="O.K. Corral Encounter",
                    start_date=date(1881, 10, 26),
                    start_date_precision="circa",
                    description="Thirty-second confrontation.",
                    location=pub_loc,
                    end_location=priv_loc,
                    owner=self.staff_user,
                    is_private=False,
                )
                ev.timelines.add(tl)
                ev.people.add(pub_person, priv_person)

                ev_ct = ContentType.objects.get_for_model(TimelineEvent)
                person_ct = ContentType.objects.get_for_model(Person)
                loc_ct = ContentType.objects.get_for_model(Location)
                EntityCitation.objects.create(content_type=ev_ct, object_id=ev.id, field_name='start_date', source=page_src, citation_detail='')
                EntityCitation.objects.create(content_type=ev_ct, object_id=ev.id, field_name='end_location', source=priv_src, citation_detail='')
                EntityCitation.objects.create(content_type=ev_ct, object_id=ev.id, field_name='description', source=priv_src, citation_detail='')

                # Event dispute (public child source) + private-source event dispute
                DisputedFact.objects.create(
                    content_type=ev_ct,
                    object_id=ev.id,
                    field_name='location',
                    alternative_value='Allen Street alley entrance',
                    source=page_src,
                    notes='Conflicting witness diagram',
                    owner=self.staff_user,
                )
                DisputedFact.objects.create(
                    content_type=ev_ct,
                    object_id=ev.id,
                    field_name='description',
                    alternative_value='SECRET DISPUTED NOTE MUST NOT LEAK',
                    source=priv_src,
                    owner=self.staff_user,
                )
                # Unattributed dispute (source=None) must still render in public exports
                DisputedFact.objects.create(
                    content_type=person_ct,
                    object_id=pub_person.id,
                    field_name='birth_date',
                    alternative_value='July 18, 1843 alternative register',
                    source=None,
                    owner=self.staff_user,
                )
                DisputedFact.objects.create(
                    content_type=loc_ct,
                    object_id=pub_loc.id,
                    field_name='name',
                    alternative_value='Fourth Street Northside',
                    source=page_src,
                    owner=self.staff_user,
                )

                # MapOverlay & MapAnnotation citing child page source (plus a private overlay on book_src)
                ov_pub = MapOverlay.objects.create(
                    title="Sanborn 1882 Sheet",
                    timeline=tl,
                    source=page_src,
                    map_date=date(1882, 1, 1),
                    image=SimpleUploadedFile('pub_sheet.png', buf.getvalue(), content_type='image/png'),
                    corners={'tl': [31.714, -110.070], 'tr': [31.714, -110.065], 'bl': [31.710, -110.070]},
                    owner=self.staff_user,
                    is_private=False,
                )
                ov_priv = MapOverlay.objects.create(
                    title="Private Unreleased Survey",
                    timeline=tl,
                    source=book_src,
                    map_date=date(1883, 1, 1),
                    image=SimpleUploadedFile('priv_sheet.png', buf.getvalue(), content_type='image/png'),
                    corners={'tl': [31.714, -110.070], 'tr': [31.714, -110.065], 'bl': [31.710, -110.070]},
                    owner=self.staff_user,
                    is_private=True,
                )
                ann_pub = MapAnnotation.objects.create(
                    timeline=tl,
                    overlay=ov_pub,
                    kind='pin',
                    label='Cowboys Fled Here',
                    geometry={'point': [31.713, -110.068]},
                    source=page_src,
                    owner=self.staff_user,
                    is_private=False,
                )

                # 1. Anonymous Markdown Export: includes disputes, tiers, unattributed dispute; excludes private entities/sources
                self.client.logout()
                md_resp = self.client.get(reverse('export_markdown'), {'timeline': [tl.id]})
                self.assertEqual(md_resp.status_code, 200)
                md_text = md_resp.content.decode('utf-8')
                self.assertIn('Competing Accounts:', md_text)
                self.assertIn('Allen Street alley entrance', md_text)
                self.assertIn('July 18, 1843 alternative register', md_text)
                self.assertIn('Fourth Street Northside', md_text)
                self.assertIn('[Primary / Eyewitness]', md_text)
                self.assertNotIn('Hidden Informant', md_text)
                self.assertNotIn('Secret Safe House', md_text)
                self.assertNotIn('Sealed Private Diary', md_text)
                self.assertNotIn('SECRET DISPUTED NOTE MUST NOT LEAK', md_text)

                # 2. Anonymous PDF Export: valid PDF containing disputes & tier labels, and zero private leaks
                pdf_resp = self.client.get(reverse('export_pdf'), {'timeline': [tl.id]})
                self.assertEqual(pdf_resp.status_code, 200)
                self.assertIn('pdf', pdf_resp.get('Content-Type', ''))
                pdf_bytes = b"".join(pdf_resp.streaming_content)
                pdf_resp.close()
                self.assertTrue(pdf_bytes.startswith(b'%PDF-'))

                raw_texts = []
                for raw_stream in re.findall(rb'stream\r?\n(.*?)\r?\nendstream', pdf_bytes, re.DOTALL):
                    try:
                        chunk = zlib.decompress(raw_stream).decode('latin-1', errors='replace')
                    except zlib.error:
                        chunk = raw_stream.decode('latin-1', errors='replace')
                    parts = [
                        p.replace('\\(', '(').replace('\\)', ')').replace('\\\\', '\\')
                        for p in re.findall(r'\(((?:\\.|[^\\()])*)\)', chunk)
                    ]
                    raw_texts.append("".join(parts))
                pdf_text = "\n".join(raw_texts)
                self.assertIn('Competing Accounts:', pdf_text)
                self.assertIn('Allen Street alley entrance', pdf_text)
                self.assertIn('July 18, 1843 alternative register', pdf_text)
                self.assertIn('Primary / Eyewitness', pdf_text)
                self.assertNotIn('Hidden Informant', pdf_text)
                self.assertNotIn('Secret Safe House', pdf_text)
                self.assertNotIn('Sealed Private Diary', pdf_text)
                self.assertNotIn('SECRET DISPUTED NOTE MUST NOT LEAK', pdf_text)

                # 3. /sources/ counts MapOverlay + MapAnnotation and rolls child citations up to parent book
                lib_resp = self.client.get(reverse('sources_library'))
                self.assertEqual(lib_resp.status_code, 200)
                by_id = {s.obj.id: s for s in lib_resp.context['sources']}
                self.assertNotIn(priv_src.id, by_id)

                page_stat = by_id[page_src.id]
                self.assertTrue(any(u['type'] == 'Map Overlay' and u['id'] == ov_pub.id for u in page_stat.usages))
                self.assertTrue(any(u['type'] == 'Map Markup' and u['id'] == ann_pub.id for u in page_stat.usages))

                book_stat = by_id[book_src.id]
                self.assertEqual(book_stat.direct_count, 0)
                self.assertEqual(book_stat.rolled_up_count, page_stat.direct_count)
                self.assertEqual(book_stat.total_usages, page_stat.direct_count)
                self.assertFalse(any(u['id'] == ov_priv.id and u['type'] == 'Map Overlay' for u in book_stat.usages))
                self.assertTrue(any(u.get('via_source_title') == page_src.title for u in book_stat.usages))

                # 4. /sources/<book.id>/ cross-examines child excerpts and shows map overlays/markup (respecting privacy)
                detail_resp = self.client.get(reverse('source_detail', args=[book_src.id]))
                self.assertEqual(detail_resp.status_code, 200)
                self.assertEqual([c.id for c in detail_resp.context['child_sources']], [page_src.id])
                self.assertEqual([item['event'].id for item in detail_resp.context['chronology']], [ev.id])
                self.assertEqual([o.id for o in detail_resp.context['cited_overlays']], [ov_pub.id])
                self.assertEqual([a.id for a in detail_resp.context['cited_annotations']], [ann_pub.id])

    def test_workspace_display_popover_and_welcome_starter_actions(self):
        resp = self.client.get(reverse('index'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        for marker in (
            'id="m-display-trigger"',
            'id="m-display-badge"',
            'id="m-display-reset"',
            'id="m-layout-select"',
            'id="m-group-select"',
            'id="m-compare-btn"',
            'id="m-welcome-start"',
            'id="m-welcome-map"',
            'id="m-welcome-tour"',
        ):
            self.assertIn(marker, html)

    def test_non_familial_historical_relationships_end_to_end(self):
        import json
        import re
        import zlib
        from .models import PersonRelationship, Source

        tl = Timeline.objects.create(name="Historical Rels TL", owner=self.staff_user, is_private=False)
        book = Source.objects.create(
            title="Tombstone Civic Archives",
            source_tier="secondary",
            owner=self.staff_user,
            is_private=False,
        )
        primary_src = Source.objects.create(
            title="1880 Wells Fargo Ledger",
            parent=book,
            source_tier="primary",
            owner=self.staff_user,
            is_private=False,
        )
        press_src = Source.objects.create(
            title="Tombstone Nugget Feud Notice",
            source_tier="contemporary",
            owner=self.staff_user,
            is_private=False,
        )
        priv_src = Source.objects.create(
            title="Private Whisper Note",
            source_tier="primary",
            owner=self.staff_user,
            is_private=True,
        )

        wyatt = Person.objects.create(name="Wyatt Earp", owner=self.staff_user, is_private=False)
        virgil = Person.objects.create(name="Virgil Earp", owner=self.staff_user, is_private=False)
        ike = Person.objects.create(name="Ike Clanton", owner=self.staff_user, is_private=False)
        boss = Person.objects.create(name="Marshal Boss", owner=self.staff_user, is_private=False)
        morgan = Person.objects.create(name="Morgan Earp", owner=self.staff_user, is_private=False)
        secret_p = Person.objects.create(name="Private Spy", owner=self.staff_user, is_private=True)

        ev = TimelineEvent.objects.create(
            title="Fremont Street Meeting",
            start_date=date(1881, 10, 25),
            description="Prelude to the confrontation.",
            owner=self.staff_user,
            is_private=False,
        )
        ev.timelines.add(tl)
        ev.people.add(wyatt, virgil, ike, boss, morgan, secret_p)

        self.client.force_login(self.staff_user)

        # 1. Create two distinct dated phases between Wyatt and Ike (Business Partner -> Rival)
        r_partner = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': wyatt.id,
                'to_person_id': ike.id,
                'relationship_type': 'business_partner',
                'start_date': '1880-01-01',
                'end_date': '1881-03-01',
                'source_id': primary_src.id,
                'notes': 'Short-lived livestock agreement',
            }),
            content_type='application/json',
        )
        self.assertEqual(r_partner.status_code, 200)

        r_rival = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': wyatt.id,
                'to_person_id': ike.id,
                'relationship_type': 'rival',
                'start_date': '1881-04-01',
                'end_date': '1882-03-18',
                'source_id': press_src.id,
                'notes': 'Open hostility prior to O.K. Corral',
            }),
            content_type='application/json',
        )
        self.assertEqual(r_rival.status_code, 200)

        # 2. Directional relationships: Commanding Officer -> Subordinate & Employer -> Employee
        r_cmd = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': virgil.id,
                'to_person_id': wyatt.id,
                'relationship_type': 'commanding_officer',
                'source_id': priv_src.id,
            }),
            content_type='application/json',
        )
        self.assertEqual(r_cmd.status_code, 200)

        r_emp = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': boss.id,
                'to_person_id': morgan.id,
                'relationship_type': 'employer',
            }),
            content_type='application/json',
        )
        self.assertEqual(r_emp.status_code, 200)

        # Private person linked with public primary_src to verify privacy exclusion in /sources/
        PersonRelationship.objects.create(
            from_person=secret_p,
            to_person=wyatt,
            relationship_type='associate',
            source=primary_src,
        )

        # 3. Verify person_detail_json as anonymous: both phases appear, directional inverses work, family_tree stays empty, private source excluded
        self.client.logout()
        wyatt_detail = self.client.get(reverse('person_detail_json', args=[wyatt.id])).json()['person']
        wyatt_rels = {(r['type'], r['to_person_id']): r for r in wyatt_detail['relationships']}
        self.assertIn(('business_partner', ike.id), wyatt_rels)
        self.assertIn(('rival', ike.id), wyatt_rels)
        self.assertIn(('commanding_officer', virgil.id), wyatt_rels)
        self.assertNotIn(('associate', secret_p.id), wyatt_rels)

        partner_rel = wyatt_rels[('business_partner', ike.id)]
        self.assertEqual(partner_rel['type_label'], 'Business Partner')
        self.assertFalse(partner_rel['is_familial'])
        self.assertEqual(partner_rel['start_date'], '1880-01-01')
        self.assertEqual(partner_rel['end_date'], '1881-03-01')
        self.assertEqual(partner_rel['source']['id'], primary_src.id)

        cmd_rel = wyatt_rels[('commanding_officer', virgil.id)]
        self.assertEqual(cmd_rel['type_label'], 'Commanding Officer')
        self.assertIsNone(cmd_rel['source'])  # priv_src must not leak anonymously

        # Family tree remains strictly blood/marriage (no non-familial links)
        self.assertEqual(wyatt_detail['family_tree']['links'], [])

        # Virgil sees Subordinate on Wyatt; Boss sees Employee on Morgan; Morgan sees Employer on Boss
        virgil_detail = self.client.get(reverse('person_detail_json', args=[virgil.id])).json()['person']
        self.assertTrue(any(r['type'] == 'subordinate' and r['type_label'] == 'Subordinate' and r['to_person_id'] == wyatt.id for r in virgil_detail['relationships']))
        boss_detail = self.client.get(reverse('person_detail_json', args=[boss.id])).json()['person']
        self.assertTrue(any(r['type'] == 'employee' and r['type_label'] == 'Employee' and r['to_person_id'] == morgan.id for r in boss_detail['relationships']))
        morgan_detail = self.client.get(reverse('person_detail_json', args=[morgan.id])).json()['person']
        self.assertTrue(any(r['type'] == 'employer' and r['type_label'] == 'Employer' and r['to_person_id'] == boss.id for r in morgan_detail['relationships']))

        # 4. Network graph includes non-familial styled edges and excludes private people
        graph_resp = self.client.get(reverse('network_graph_api'), {'timeline': [tl.id]}).json()
        node_ids = {n['id'] for n in graph_resp['nodes']}
        self.assertNotIn(f'person_{secret_p.id}', node_ids)
        edge_tuples = {(e['from'], e['to'], e['label']): e for e in graph_resp['edges']}
        self.assertIn((f'person_{wyatt.id}', f'person_{ike.id}', 'Rival / Enemy'), edge_tuples)
        self.assertTrue(edge_tuples[(f'person_{wyatt.id}', f'person_{ike.id}', 'Rival / Enemy')].get('dashes'))
        self.assertIn((f'person_{virgil.id}', f'person_{wyatt.id}', 'Commanding Officer'), edge_tuples)
        self.assertNotIn((f'person_{secret_p.id}', f'person_{wyatt.id}', 'Associate'), edge_tuples)

        # 5. Markdown & PDF exports render readable labels & relationship sources (no raw underscores)
        md_resp = self.client.get(reverse('export_markdown'), {'timeline': [tl.id]})
        self.assertEqual(md_resp.status_code, 200)
        md_text = md_resp.content.decode('utf-8')
        self.assertIn('Business Partner: Ike Clanton', md_text)
        self.assertIn('Rival / Enemy: Ike Clanton', md_text)
        self.assertIn('1880 Wells Fargo Ledger', md_text)
        self.assertNotIn('Business_Partner', md_text)
        self.assertNotIn('Private Whisper Note', md_text)

        pdf_resp = self.client.get(reverse('export_pdf'), {'timeline': [tl.id]})
        self.assertEqual(pdf_resp.status_code, 200)
        pdf_bytes = b"".join(pdf_resp.streaming_content)
        pdf_resp.close()
        raw_texts = []
        for raw_stream in re.findall(rb'stream\r?\n(.*?)\r?\nendstream', pdf_bytes, re.DOTALL):
            try:
                chunk = zlib.decompress(raw_stream).decode('latin-1', errors='replace')
            except zlib.error:
                chunk = raw_stream.decode('latin-1', errors='replace')
            parts = [
                p.replace('\\(', '(').replace('\\)', ')').replace('\\\\', '\\')
                for p in re.findall(r'\(((?:\\.|[^\\()])*)\)', chunk)
            ]
            raw_texts.append("".join(parts))
        pdf_text = "\n".join(raw_texts)
        self.assertIn('Business Partner: Ike Clanton', pdf_text)
        self.assertIn('Rival / Enemy: Ike Clanton', pdf_text)
        self.assertNotIn('Private Whisper Note', pdf_text)

        # 6. /sources/ & /sources/<book.id>/ include public relationship citations and exclude private-person links
        lib_resp = self.client.get(reverse('sources_library'))
        self.assertEqual(lib_resp.status_code, 200)
        by_id = {s.obj.id: s for s in lib_resp.context['sources']}
        primary_usages = by_id[primary_src.id].usages
        self.assertTrue(any(u['type'] == 'Relationship' and 'Wyatt Earp' in u['title'] for u in primary_usages))
        self.assertFalse(any('Private Spy' in u['title'] for u in primary_usages))
        book_usages = by_id[book.id].usages
        self.assertTrue(any(u['type'] == 'Relationship' and u.get('via_source_title') == primary_src.title for u in book_usages))

        book_detail = self.client.get(reverse('source_detail', args=[book.id]))
        self.assertEqual(book_detail.status_code, 200)
        cited_names = {p.name for p in book_detail.context['cited_people']}
        self.assertIn('Wyatt Earp', cited_names)
        self.assertIn('Ike Clanton', cited_names)
        self.assertNotIn('Private Spy', cited_names)

        # 7. Verify newly added roles: friend, romantic_partner, colleague, relative, mentor<->student, attorney<->client, guardian<->ward
        doc = Person.objects.create(name="Doc Holliday", owner=self.staff_user, is_private=False)
        mattie = Person.objects.create(name="Mattie Blaylock", owner=self.staff_user, is_private=False)
        fitch = Person.objects.create(name="Thomas Fitch", owner=self.staff_user, is_private=False)

        self.client.force_login(self.staff_user)
        for payload in (
            {'from_person_id': wyatt.id, 'to_person_id': doc.id, 'relationship_type': 'friend'},
            {'from_person_id': wyatt.id, 'to_person_id': mattie.id, 'relationship_type': 'romantic_partner', 'start_date': '1879-01-01'},
            {'from_person_id': doc.id, 'to_person_id': virgil.id, 'relationship_type': 'colleague'},
            {'from_person_id': boss.id, 'to_person_id': morgan.id, 'relationship_type': 'relative'},
            {'from_person_id': virgil.id, 'to_person_id': morgan.id, 'relationship_type': 'guardian'},
            {'from_person_id': boss.id, 'to_person_id': doc.id, 'relationship_type': 'mentor'},
            {'from_person_id': fitch.id, 'to_person_id': wyatt.id, 'relationship_type': 'attorney', 'start_date': '1881-10-31'},
        ):
            r = self.client.post(reverse('save_relationship_json'), data=json.dumps(payload), content_type='application/json')
            self.assertEqual(r.status_code, 200)

        wyatt_p2 = self.client.get(reverse('person_detail_json', args=[wyatt.id])).json()['person']
        wyatt_map = {(r['type'], r['to_person_id']): r for r in wyatt_p2['relationships']}
        self.assertEqual(wyatt_map[('friend', doc.id)]['type_label'], 'Friend / Confidant')
        self.assertEqual(wyatt_map[('romantic_partner', mattie.id)]['type_label'], 'Romantic Partner / Companion')
        self.assertFalse(wyatt_map[('romantic_partner', mattie.id)]['is_familial'])
        self.assertEqual(wyatt_map[('attorney', fitch.id)]['type_label'], 'Attorney / Counsel')
        self.assertEqual(wyatt_p2['family_tree']['links'], [])

        # Check directional inverses: student, client, ward, and relative's is_familial=True
        doc_p = self.client.get(reverse('person_detail_json', args=[doc.id])).json()['person']
        doc_map = {(r['type'], r['to_person_id']): r for r in doc_p['relationships']}
        self.assertEqual(doc_map[('mentor', boss.id)]['type_label'], 'Mentor / Teacher')
        self.assertEqual(doc_map[('colleague', virgil.id)]['type_label'], 'Colleague / Peer')

        boss_p = self.client.get(reverse('person_detail_json', args=[boss.id])).json()['person']
        boss_map = {(r['type'], r['to_person_id']): r for r in boss_p['relationships']}
        self.assertEqual(boss_map[('student', doc.id)]['type_label'], 'Student / Apprentice')
        self.assertTrue(boss_map[('relative', morgan.id)]['is_familial'])

        fitch_p = self.client.get(reverse('person_detail_json', args=[fitch.id])).json()['person']
        self.assertTrue(any(r['type'] == 'client' and r['to_person_id'] == wyatt.id for r in fitch_p['relationships']))

        morgan_p = self.client.get(reverse('person_detail_json', args=[morgan.id])).json()['person']
        self.assertTrue(any(r['type'] == 'guardian' and r['is_familial'] and r['to_person_id'] == virgil.id for r in morgan_p['relationships']))
        virgil_p2 = self.client.get(reverse('person_detail_json', args=[virgil.id])).json()['person']
        self.assertTrue(any(r['type'] == 'ward' and r['is_familial'] and r['to_person_id'] == morgan.id for r in virgil_p2['relationships']))

        # romantic_partner must NOT create a GEDCOM MARR record
        ged_resp = self.client.get(reverse('export_gedcom'))
        self.assertEqual(ged_resp.status_code, 200)
        self.assertNotIn('1 MARR', ged_resp.content.decode('utf-8'))

    def test_story_tour_narrative_stops_overlays_privacy_and_deep_copy(self):
        import json
        import re
        import tempfile
        import zlib
        from PIL import Image
        from django.contrib.contenttypes.models import ContentType
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import DisputedFact, MapAnnotation, MapOverlay, Source, Story, StoryEvent
        from .tasks import run_full_deep_copy

        buf = io.BytesIO()
        Image.new('RGB', (480, 320), color=(200, 185, 160)).save(buf, format='PNG')
        buf.seek(0)

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl = Timeline.objects.create(name="Tour TL", owner=self.staff_user, is_private=False)
                pub_src = Source.objects.create(title="Coroner Inquest Record", source_tier="primary", owner=self.staff_user, is_private=False)
                priv_src = Source.objects.create(title="Secret Diary Tour Source", source_tier="primary", owner=self.staff_user, is_private=True)
                pub_person = Person.objects.create(name="Virgil Earp", owner=self.staff_user, is_private=False)
                priv_person = Person.objects.create(name="Secret Tour Witness", owner=self.staff_user, is_private=True)
                pub_loc = Location.objects.create(name="O.K. Corral", coordinates="31.7131,-110.0679", owner=self.staff_user, is_private=False)

                ov_pub = MapOverlay.objects.create(
                    title="Sanborn 1882 Tour Sheet",
                    timeline=tl,
                    source=pub_src,
                    map_date=date(1882, 1, 1),
                    image=SimpleUploadedFile('tour_ov.png', buf.getvalue(), content_type='image/png'),
                    corners={'tl': [31.7145, -110.070], 'tr': [31.7145, -110.065], 'bl': [31.7105, -110.070]},
                    owner=self.staff_user,
                    is_private=False,
                )

                pub_ev = TimelineEvent.objects.create(
                    title=" confrontation on Fremont Street",
                    start_date=date(1881, 10, 26),
                    description="Public research event summary.",
                    location=pub_loc,
                    owner=self.staff_user,
                    is_private=False,
                )
                pub_ev.timelines.add(tl)
                pub_ev.people.add(pub_person, priv_person)
                ev_ct = ContentType.objects.get_for_model(TimelineEvent)
                EntityCitation.objects.create(content_type=ev_ct, object_id=pub_ev.id, field_name='start_date', source=pub_src, citation_detail='')
                EntityCitation.objects.create(content_type=ev_ct, object_id=pub_ev.id, field_name='description', source=priv_src, citation_detail='')

                DisputedFact.objects.create(
                    content_type=ContentType.objects.get_for_model(TimelineEvent),
                    object_id=pub_ev.id,
                    field_name='location',
                    alternative_value='Allen Street alley',
                    source=pub_src,
                    owner=self.staff_user,
                )
                DisputedFact.objects.create(
                    content_type=ContentType.objects.get_for_model(TimelineEvent),
                    object_id=pub_ev.id,
                    field_name='description',
                    alternative_value='PRIVATE TOUR DISPUTE MUST NOT LEAK',
                    source=priv_src,
                    owner=self.staff_user,
                )

                priv_ev = TimelineEvent.objects.create(
                    title="Private Unpublished Draft Event",
                    start_date=date(1881, 10, 27),
                    owner=self.staff_user,
                    is_private=True,
                )
                priv_ev.timelines.add(tl)

                ann_pub = MapAnnotation.objects.create(
                    timeline=tl,
                    overlay=ov_pub,
                    kind='pin',
                    label='Fly Street Corner',
                    geometry={'point': [31.7130, -110.0680]},
                    source=pub_src,
                    owner=self.staff_user,
                    is_private=False,
                )

                story = Story.objects.create(
                    title="The Road to Fremont Street",
                    description="Introductory essay on Tombstone tensions.",
                    conclusion="Aftermath and legal reckoning.",
                    cover_image=SimpleUploadedFile('cover.png', buf.getvalue(), content_type='image/png'),
                    owner=self.staff_user,
                    is_private=False,
                )
                priv_story = Story.objects.create(
                    title="Private Story Arc",
                    description="Secret draft story.",
                    owner=self.staff_user,
                    is_private=True,
                )

                # Multiple narrative-only slides (event=None) + framed event stop + private event stop
                se_ch1 = StoryEvent.objects.create(
                    story=story,
                    event=None,
                    sequence=1,
                    heading="Chapter I: Autumn Tensions",
                    narrative="Prologue bridging earlier robberies.",
                )
                se_ch2 = StoryEvent.objects.create(
                    story=story,
                    event=None,
                    sequence=2,
                    heading="Chapter II: Wednesday Afternoon",
                    narrative="Marshals walk west on Fremont Street.",
                    image=SimpleUploadedFile('stop.png', buf.getvalue(), content_type='image/png'),
                    image_caption="Archival street sketch",
                    map_overlay=ov_pub,
                    map_zoom=17,
                )
                se_ev = StoryEvent.objects.create(
                    story=story,
                    event=pub_ev,
                    sequence=3,
                    heading="Chapter III: Thirty Seconds",
                    narrative="Curated tour commentary replacing dry notes.",
                    replace_event_description=True,
                    map_overlay=ov_pub,
                    map_zoom=18,
                )
                StoryEvent.objects.create(story=story, event=priv_ev, sequence=4)
                StoryEvent.objects.create(story=priv_story, event=pub_ev, sequence=1)

                # 1. Anonymous GET story_tour_json returns 200, narrative stops, overlays, annotations, and excludes private records
                self.client.logout()
                resp_tour = self.client.get(reverse('story_tour_json', args=[story.id]))
                self.assertEqual(resp_tour.status_code, 200)
                payload = resp_tour.json()

                self.assertEqual(payload['story']['title'], 'The Road to Fremont Street')
                self.assertEqual(payload['story']['conclusion'], 'Aftermath and legal reckoning.')
                self.assertTrue(payload['story']['cover_image'])

                steps = payload['steps']
                self.assertEqual(len(steps), 3)  # priv_ev stop excluded
                self.assertTrue(steps[0]['is_narrative_only'])
                self.assertEqual(steps[0]['heading'], 'Chapter I: Autumn Tensions')
                self.assertTrue(steps[1]['is_narrative_only'])
                self.assertEqual(steps[1]['map_overlay_id'], ov_pub.id)
                self.assertEqual(steps[1]['map_zoom'], 17)
                self.assertFalse(steps[2]['is_narrative_only'])
                self.assertTrue(steps[2]['replace_event_description'])
                self.assertEqual(steps[2]['map_zoom'], 18)
                self.assertEqual(steps[2]['event']['people'], ['Virgil Earp'])
                self.assertEqual([d['name'] for d in steps[2]['event']['people_details']], ['Virgil Earp'])

                src_titles = {s['title'] for s in payload['sources']}
                self.assertIn('Coroner Inquest Record', src_titles)
                self.assertNotIn('Secret Diary Tour Source', src_titles)
                self.assertNotIn('PRIVATE TOUR DISPUTE MUST NOT LEAK', json.dumps(payload))
                self.assertIn(ov_pub.id, {o['id'] for o in payload['overlays']})
                self.assertIn(ann_pub.id, {a['id'] for a in payload['annotations']})

                # Private story blocked anonymously
                resp_priv_tour = self.client.get(reverse('story_tour_json', args=[priv_story.id]))
                self.assertEqual(resp_priv_tour.status_code, 403)

                # 2. Markdown & PDF exports handle narrative-only stops + conclusion cleanly
                md_resp = self.client.get(reverse('export_markdown'), {'timeline': [tl.id]})
                self.assertEqual(md_resp.status_code, 200)
                md_text = md_resp.content.decode('utf-8')
                self.assertIn('Chapter I: Autumn Tensions', md_text)
                self.assertIn('Aftermath and legal reckoning.', md_text)
                self.assertNotIn('Private Story Arc', md_text)

                pdf_resp = self.client.get(reverse('export_pdf'), {'timeline': [tl.id]})
                self.assertEqual(pdf_resp.status_code, 200)
                pdf_bytes = b"".join(pdf_resp.streaming_content)
                pdf_resp.close()
                raw_texts = []
                for raw_stream in re.findall(rb'stream\r?\n(.*?)\r?\nendstream', pdf_bytes, re.DOTALL):
                    try:
                        chunk = zlib.decompress(raw_stream).decode('latin-1', errors='replace')
                    except zlib.error:
                        chunk = raw_stream.decode('latin-1', errors='replace')
                    parts = [
                        p.replace('\\(', '(').replace('\\)', ')').replace('\\\\', '\\')
                        for p in re.findall(r'\(((?:\\.|[^\\()])*)\)', chunk)
                    ]
                    raw_texts.append("".join(parts))
                pdf_text = "\n".join(raw_texts)
                self.assertIn('Chapter I: Autumn Tensions', pdf_text)
                self.assertIn('Aftermath and legal reckoning.', pdf_text)

                # 3. Deep Copy preserves cover, conclusion, narrative-only stops & re-points StoryEvent.map_overlay
                cloned_tl = run_full_deep_copy(tl.id, self.other_user.id)
                self.assertIsNotNone(cloned_tl)
                cloned_story = Story.objects.get(owner=self.other_user, cloned_from=story)
                self.assertEqual(cloned_story.conclusion, 'Aftermath and legal reckoning.')
                cloned_steps = list(StoryEvent.objects.filter(story=cloned_story).order_by('sequence', 'id'))
                self.assertEqual(len(cloned_steps), 4)
                narrative_clones = [s for s in cloned_steps if s.event_id is None]
                self.assertEqual(len(narrative_clones), 2)
                self.assertEqual(narrative_clones[0].heading, 'Chapter I: Autumn Tensions')
                cloned_ov = MapOverlay.objects.get(timeline=cloned_tl)
                self.assertEqual(narrative_clones[1].map_overlay_id, cloned_ov.id)
                self.assertEqual(narrative_clones[1].map_zoom, 17)

                # 4. Workspace template includes upgraded Tour controls
                idx_resp = self.client.get(reverse('index'))
                idx_html = idx_resp.content.decode('utf-8')
                for marker in ('id="m-tour-jump"', 'id="m-tour-share"', 'id="m-tour-overlay-bar"'):
                    self.assertIn(marker, idx_html)

    def test_timeslice_snapshot_api(self):
        from .models import LocationAlias

        tl_active = Timeline.objects.create(name="Active Slice TL", owner=self.staff_user)
        tl_other = Timeline.objects.create(name="Other Slice TL", owner=self.staff_user)

        loc_town = Location.objects.create(
            name="Tombstone",
            established_date=date(1877, 1, 1),
            owner=self.staff_user,
        )
        LocationAlias.objects.create(
            location=loc_town,
            name="Goose Flats",
            valid_from=date(1877, 1, 1),
            valid_to=date(1879, 12, 31),
        )
        loc_future = Location.objects.create(
            name="Future Town",
            established_date=date(1890, 1, 1),
            owner=self.staff_user,
        )

        # Alive on 1879-06-15 (age 31)
        wyatt = Person.objects.create(
            name="Wyatt Earp",
            birth_date=date(1848, 3, 19),
            death_date=date(1929, 1, 13),
            owner=self.staff_user,
        )
        # Already deceased by 1879-06-15
        deceased = Person.objects.create(
            name="Old Timer",
            birth_date=date(1800, 1, 1),
            death_date=date(1875, 5, 1),
            owner=self.staff_user,
        )
        # Not yet born on 1879-06-15
        unborn = Person.objects.create(
            name="Future Kid",
            birth_date=date(1885, 1, 1),
            owner=self.staff_user,
        )
        # Private person
        secret_person = Person.objects.create(
            name="Secret Agent",
            birth_date=date(1850, 1, 1),
            is_private=True,
            owner=self.staff_user,
        )
        # Person in another timeline
        other_person = Person.objects.create(
            name="Outsider",
            birth_date=date(1850, 1, 1),
            owner=self.staff_user,
        )

        ev_prior = TimelineEvent.objects.create(
            title="Arrival at Camp",
            start_date=date(1879, 5, 1),
            location=loc_town,
            owner=self.staff_user,
        )
        ev_prior.timelines.add(tl_active)
        ev_prior.people.add(wyatt, deceased, unborn, secret_person)

        ev_far = TimelineEvent.objects.create(
            title="Much Later Event",
            start_date=date(1895, 1, 1),
            location=loc_future,
            owner=self.staff_user,
        )
        ev_far.timelines.add(tl_active)

        ev_other = TimelineEvent.objects.create(
            title="Other Timeline Event",
            start_date=date(1879, 6, 15),
            owner=self.staff_user,
        )
        ev_other.timelines.add(tl_other)
        ev_other.people.add(other_person)

        # Public request for 1879-06-15 within tl_active
        self.client.logout()
        resp = self.client.get(reverse('timeslice_json'), {
            'timeline': [tl_active.id],
            'date': '1879-06-15',
            'window_days': 90,
        })
        self.assertEqual(resp.status_code, 200)
        data = resp.json()

        # Only Wyatt should be alive & public in tl_active
        people_names = [p['name'] for p in data['people']]
        self.assertEqual(people_names, ['Wyatt Earp'])
        self.assertEqual(data['people'][0]['age'], 31)
        self.assertEqual(data['people'][0]['last_known']['location_name'], 'Goose Flats')

        # Active locations: Goose Flats alias for Tombstone; Future Town excluded
        self.assertEqual(len(data['locations']), 1)
        self.assertEqual(data['locations'][0]['period_name'], 'Goose Flats')
        self.assertTrue(data['locations'][0]['is_alias'])
        self.assertEqual(data['locations'][0]['name'], 'Tombstone')

        # Nearby events: ev_prior (+45d ago -> -45) included; ev_far & ev_other excluded
        ev_titles = [e['title'] for e in data['events']]
        self.assertEqual(ev_titles, ['Arrival at Camp'])
        self.assertEqual(data['events'][0]['diff_days'], -45)

        # Invalid date returns 400
        resp_bad = self.client.get(reverse('timeslice_json'), {
            'timeline': [tl_active.id],
            'date': 'not-a-date',
        })
        self.assertEqual(resp_bad.status_code, 400)

    def test_bulk_save_events_and_gallery_and_entity_disputes(self):
        import json
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        from .models import Source, EventImage, DisputedFact

        tl = Timeline.objects.create(name="Bulk TL", owner=self.staff_user)
        loc = Location.objects.create(name="Bisbee", owner=self.staff_user)
        person = Person.objects.create(name="Doc Holliday", owner=self.staff_user)
        src_default = Source.objects.create(title="Default Book", source_tier='secondary', owner=self.staff_user)
        src_override = Source.objects.create(title="Primary Diary", source_tier='primary', owner=self.staff_user)

        # Non-staff blocked from bulk save
        self.client.logout()
        resp_anon = self.client.post(
            reverse('bulk_save_events_json'),
            data=json.dumps({'timeline_ids': [tl.id], 'rows': [{'title': 'X', 'start_date': '1881-01-01'}]}),
            content_type='application/json',
        )
        self.assertEqual(resp_anon.status_code, 403)

        self.client.force_login(self.staff_user)

        # Validation error rolls back / creates zero events
        resp_bad = self.client.post(
            reverse('bulk_save_events_json'),
            data=json.dumps({
                'timeline_ids': [tl.id],
                'rows': [
                    {'title': 'Valid Row', 'start_date': '1881-01-01'},
                    {'title': 'Missing Date Row', 'start_date': ''},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_bad.status_code, 400)
        self.assertEqual(len(resp_bad.json().get('row_errors', [])), 1)
        self.assertFalse(TimelineEvent.objects.filter(title='Valid Row').exists())

        # Atomic bulk save skips blank rows and attaches default/override sources & people
        resp_ok = self.client.post(
            reverse('bulk_save_events_json'),
            data=json.dumps({
                'timeline_ids': [tl.id],
                'default_source_id': src_default.id,
                'rows': [
                    {'title': '', 'start_date': ''},  # blank row ignored
                    {
                        'title': 'Bulk Event 1',
                        'start_date': '1881-04-01',
                        'location_id': loc.id,
                        'person_ids': [person.id],
                        'description': 'First bulk event.',
                    },
                    {
                        'title': 'Bulk Event 2',
                        'start_date': '1881-04-05',
                        'source_id': src_override.id,
                    },
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_ok.status_code, 200)
        self.assertEqual(resp_ok.json()['created_count'], 2)
        ev1 = TimelineEvent.objects.get(title='Bulk Event 1')
        ev2 = TimelineEvent.objects.get(title='Bulk Event 2')
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertTrue(EntityCitation.objects.filter(content_type=ev_ct, object_id=ev1.id, field_name='description', source=src_default).exists())
        self.assertIn(person, ev1.people.all())
        self.assertTrue(EntityCitation.objects.filter(content_type=ev_ct, object_id=ev2.id, field_name='description', source=src_override).exists())

        # Inline EventImage gallery upload + event_detail_json + delete
        buf = io.BytesIO()
        Image.new('RGB', (60, 40), color=(40, 120, 200)).save(buf, format='PNG')
        buf.seek(0)
        img_file = SimpleUploadedFile('gal.png', buf.read(), content_type='image/png')

        resp_gal = self.client.post(
            reverse('add_event_gallery_image_json', args=[ev1.id]),
            data={'image': img_file, 'caption': 'Historic street'},
        )
        self.assertEqual(resp_gal.status_code, 200)
        gal_id = resp_gal.json()['image']['id']
        self.assertTrue(EventImage.objects.filter(pk=gal_id).exists())

        detail = self.client.get(reverse('event_detail_json', args=[ev1.id])).json()['event']
        self.assertEqual(len(detail['gallery_images']), 1)
        self.assertEqual(detail['gallery_images'][0]['caption'], 'Historic street')

        resp_gal_del = self.client.post(reverse('delete_event_gallery_image_json', args=[gal_id]))
        self.assertEqual(resp_gal_del.status_code, 200)
        self.assertFalse(EventImage.objects.filter(pk=gal_id).exists())

        # Inline DisputedFact on Person & Location
        resp_p_df = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'person',
                'entity_id': person.id,
                'field_name': 'birth_date',
                'source_id': src_override.id,
                'alternative_value': '1851-08-14',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_p_df.status_code, 200)
        resp_l_df = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'location',
                'entity_id': loc.id,
                'field_name': 'established_date',
                'source_id': src_default.id,
                'alternative_value': '1880',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_l_df.status_code, 200)
        self.assertEqual(DisputedFact.objects.count(), 2)

    def test_source_cross_examination_and_evidence_lens(self):
        from django.contrib.contenttypes.models import ContentType
        from .models import Source, DisputedFact

        tl = Timeline.objects.create(name="Evidence TL", owner=self.staff_user)
        src_primary = Source.objects.create(title="Court Transcript 1881", source_tier='primary', owner=self.staff_user)
        src_memoir = Source.objects.create(title="Late Memoir 1931", source_tier='memoir', owner=self.staff_user)
        src_private = Source.objects.create(title="Private Notebook", source_tier='secondary', is_private=True, owner=self.staff_user)

        ev_uncited = TimelineEvent.objects.create(title="Uncited Event", start_date=date(1881, 1, 1), owner=self.staff_user)
        ev_single_memoir = TimelineEvent.objects.create(title="Memoir Only Event", start_date=date(1881, 2, 1), owner=self.staff_user)
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        EntityCitation.objects.create(content_type=ev_ct, object_id=ev_single_memoir.id, field_name='description', source=src_memoir, citation_detail='')

        ev_multi_primary = TimelineEvent.objects.create(title="Corroborated Event", start_date=date(1881, 3, 1), owner=self.staff_user)
        EntityCitation.objects.create(content_type=ev_ct, object_id=ev_multi_primary.id, field_name='description', source=src_primary, citation_detail='')
        EntityCitation.objects.create(content_type=ev_ct, object_id=ev_multi_primary.id, field_name='description', source=src_memoir, citation_detail='')

        for ev in (ev_uncited, ev_single_memoir, ev_multi_primary):
            ev.timelines.add(tl)

        # Add a competing account from src_memoir disputing ev_multi_primary
        DisputedFact.objects.create(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=ev_multi_primary.id,
            field_name='description',
            alternative_value='Memoir remembers a different sequence.',
            source=src_memoir,
            owner=self.staff_user,
        )

        # 1. Test Evidence Strength Lens filters via events_json
        self.client.logout()
        def get_titles(ev_filter):
            r = self.client.get(reverse('events_json'), {'timeline': [tl.id], 'evidence': ev_filter})
            self.assertEqual(r.status_code, 200)
            return [e['event_title'] for e in r.json()['events']]

        self.assertEqual(get_titles('uncited'), ['Uncited Event'])
        self.assertEqual(get_titles('single'), ['Memoir Only Event'])
        self.assertEqual(get_titles('multi'), ['Corroborated Event'])
        self.assertEqual(get_titles('primary_tier'), ['Corroborated Event'])

        # 2. Test Source Cross-Examination page (/sources/<id>/)
        resp_pub = self.client.get(reverse('source_detail', args=[src_primary.id]))
        self.assertEqual(resp_pub.status_code, 200)
        chron = resp_pub.context['chronology']
        self.assertEqual(len(chron), 1)
        self.assertEqual(chron[0]['event'].id, ev_multi_primary.id)
        self.assertEqual([s.id for s in chron[0]['corroborating_sources']], [src_memoir.id])
        self.assertEqual(len(chron[0]['other_source_disputes']), 1)

        # 3. Private source returns 403 for anonymous visitors
        resp_priv = self.client.get(reverse('source_detail', args=[src_private.id]))
        self.assertEqual(resp_priv.status_code, 403)

    def test_help_center_content_and_retired_stubs(self):
        import json
        from pathlib import Path
        from .models import HelpTopic

        resp_idx = self.client.get(reverse('help_index'))
        self.assertEqual(resp_idx.status_code, 200)

        for slug in ('intro', 'navigating', 'bulk-entry', 'locations-mapping', 'historical-maps', 'timeslice-snapshot', 'sources', 'disputes', 'bulk-actions'):
            self.assertTrue(HelpTopic.objects.filter(slug=slug, is_published=True).exists(), f"Missing HelpTopic: {slug}")
            resp_detail = self.client.get(reverse('help_topic_detail', args=[slug]))
            self.assertEqual(resp_detail.status_code, 200, f"Help detail failed for slug={slug}")

        for retired in ('people', 'locations', 'storytelling', 'cloning'):
            self.assertFalse(HelpTopic.objects.filter(slug=retired).exists(), f"Retired stub still present: {retired}")

        json_path = Path(__file__).resolve().parent / 'help_assets' / 'help_data.json'
        data = json.loads(json_path.read_text(encoding='utf-8'))
        for topic in data.get('topics', []):
            content = topic.get('content', '')
            for forbidden in ('[!TIP]', '[!NOTE]', '[!IMPORTANT]', '/media/help_images/'):
                self.assertNotIn(forbidden, content, f"Forbidden token {forbidden} in topic {topic.get('slug')}")

    def test_quick_create_timeline_and_entity_endpoints(self):
        import json
        from .models import Source

        # 1. Anonymous user rejected from create_timeline_json
        self.client.logout()
        resp_anon = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({'name': 'Unauthorized TL'}),
            content_type='application/json',
        )
        self.assertEqual(resp_anon.status_code, 403)

        self.client.force_login(self.staff_user)

        # 2. Blank timeline name rejected
        resp_blank = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({'name': '   '}),
            content_type='application/json',
        )
        self.assertEqual(resp_blank.status_code, 400)

        # 3. Valid quick-create Timeline returns metadata for live UI sync
        resp_tl = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({'name': 'Lincoln County War', 'description': '1878 range war.'}),
            content_type='application/json',
        )
        self.assertEqual(resp_tl.status_code, 200)
        tl_data = resp_tl.json()['timeline']
        self.assertEqual(tl_data['name'], 'Lincoln County War')
        self.assertTrue(tl_data['can_edit'])
        self.assertTrue(Timeline.objects.filter(pk=tl_data['id'], owner=self.staff_user).exists())

        # 4. save_person_json returns name alongside id
        resp_p = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({'name': 'John Behan'}),
            content_type='application/json',
        )
        self.assertEqual(resp_p.status_code, 200)
        self.assertEqual(resp_p.json()['name'], 'John Behan')

        # 5. save_location_json returns name alongside id
        resp_l = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({'name': 'Contention City', 'coordinates': '31.76,-110.17'}),
            content_type='application/json',
        )
        self.assertEqual(resp_l.status_code, 200)
        self.assertEqual(resp_l.json()['name'], 'Contention City')

        # 6. save_source_json creates Source with source_tier and returns source id & name
        resp_s = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({'title': 'Coroner Inquest 1881', 'source_tier': 'primary'}),
            content_type='application/json',
        )
        self.assertEqual(resp_s.status_code, 200)
        src_data = resp_s.json()['source']
        self.assertIn('Coroner Inquest 1881', src_data['name'])
        self.assertEqual(Source.objects.get(pk=src_data['id']).source_tier, 'primary')

    def test_map_overlays_crud_privacy_scaling_and_cloning(self):
        import json
        import tempfile
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import MapOverlay, Source
        from .tasks import run_full_deep_copy

        def _make_png(w, h, name='map.png'):
            buf = io.BytesIO()
            Image.new('RGB', (w, h), color=(210, 195, 160)).save(buf, format='PNG')
            buf.seek(0)
            return SimpleUploadedFile(name, buf.read(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl_pub = Timeline.objects.create(name="Tombstone Public", owner=self.staff_user, is_private=False)
                tl_priv = Timeline.objects.create(name="Tombstone Private", owner=self.staff_user, is_private=True)
                src_priv = Source.objects.create(
                    title="Private Ledger 1882", source_tier='primary', owner=self.staff_user, is_private=True
                )

                # 1. Anonymous user gets 403 on save & delete
                self.client.logout()
                resp_anon_save = self.client.post(
                    reverse('save_map_overlay_json'),
                    data=json.dumps({'title': 'Blocked'}),
                    content_type='application/json',
                )
                self.assertEqual(resp_anon_save.status_code, 403)

                # 2. Staff multipart create with 2200x1400 PNG (>1600px, <=4096px) preserves full resolution
                self.client.force_login(self.staff_user)
                corners = {
                    'tl': [31.7145, -110.070],
                    'tr': [31.7145, -110.065],
                    'bl': [31.7105, -110.070],
                }
                resp_create = self.client.post(
                    reverse('save_map_overlay_json'),
                    data={
                        'payload': json.dumps({
                            'title': 'Sanborn Sheet 2',
                            'map_date': '1882',
                            'map_type': 'survey',
                            'timeline_id': tl_pub.id,
                            'source_id': src_priv.id,
                            'default_opacity': 0.8,
                            'corners': corners,
                            'is_private': False,
                        }),
                        'image': _make_png(2200, 1400, 'sanborn_1882.png'),
                    },
                )
                self.assertEqual(resp_create.status_code, 200)
                ov_data = resp_create.json()['overlay']
                self.assertEqual(ov_data['title'], 'Sanborn Sheet 2')
                self.assertEqual(ov_data['map_date'], '1882-01-01')
                self.assertEqual(ov_data['map_date_granularity'], 'year')
                self.assertEqual(ov_data['map_date_label'], '1882')
                self.assertEqual(ov_data['corners'], corners)

                ov = MapOverlay.objects.get(pk=ov_data['id'])
                with ov.image.open('rb') as f:
                    saved_img = Image.open(f)
                    self.assertEqual(saved_img.size, (2200, 1400))

                # 3. Oversized > 4096px image downscales to <= 4096px (NOT 1600px)
                resp_big = self.client.post(
                    reverse('save_map_overlay_json'),
                    data={
                        'payload': json.dumps({
                            'title': 'Oversized Sanborn',
                            'map_date': '1886-05',
                            'timeline_id': tl_pub.id,
                            'is_private': True,
                            'corners': corners,
                        }),
                        'image': _make_png(4500, 2000, 'big_sanborn.png'),
                    },
                )
                self.assertEqual(resp_big.status_code, 200)
                ov_big = MapOverlay.objects.get(pk=resp_big.json()['overlay']['id'])
                with ov_big.image.open('rb') as f:
                    big_img = Image.open(f)
                    self.assertEqual(max(big_img.size), 4096)

                # Overlay on private timeline
                MapOverlay.objects.create(
                    title='Priv TL Sheet',
                    timeline=tl_priv,
                    image=_make_png(400, 300, 'priv_tl.png'),
                    corners=corners,
                    owner=self.staff_user,
                    is_private=False,
                )

                # 4. Privacy isolation: anonymous user sees only public overlay on public timeline,
                #    and private source metadata is stripped
                self.client.logout()
                resp_pub_list = self.client.get(
                    reverse('map_overlays_json'),
                    {'timeline': [tl_pub.id, tl_priv.id]},
                )
                self.assertEqual(resp_pub_list.status_code, 200)
                pub_list = resp_pub_list.json()['overlays']
                self.assertEqual(len(pub_list), 1)
                self.assertEqual(pub_list[0]['id'], ov.id)
                self.assertIsNone(pub_list[0]['source_id'])
                self.assertEqual(pub_list[0]['source_title'], '')

                # Owner sees all 3 + private source
                self.client.force_login(self.staff_user)
                resp_owner_list = self.client.get(
                    reverse('map_overlays_json'),
                    {'timeline': [tl_pub.id, tl_priv.id]},
                )
                self.assertEqual(resp_owner_list.status_code, 200)
                self.assertEqual(len(resp_owner_list.json()['overlays']), 3)
                ov_owner = next(o for o in resp_owner_list.json()['overlays'] if o['id'] == ov.id)
                self.assertEqual(ov_owner['source_id'], src_priv.id)

                # 5. Calibration JSON-only update keeps image and title intact while updating corners & opacity
                rotated_corners = {
                    'tl': [31.7150, -110.071],
                    'tr': [31.7140, -110.064],
                    'bl': [31.7100, -110.070],
                }
                resp_cal = self.client.post(
                    reverse('save_map_overlay_json'),
                    data=json.dumps({
                        'id': ov.id,
                        'corners': rotated_corners,
                        'default_opacity': 0.55,
                    }),
                    content_type='application/json',
                )
                self.assertEqual(resp_cal.status_code, 200)
                ov.refresh_from_db()
                self.assertEqual(ov.title, 'Sanborn Sheet 2')
                self.assertEqual(ov.corners, rotated_corners)
                self.assertAlmostEqual(ov.default_opacity, 0.55)

                # 6. Deep copy clones MapOverlay onto cloned timeline
                cloned_tl = run_full_deep_copy(tl_pub.id, self.other_user.id)
                self.assertIsNotNone(cloned_tl)
                self.assertEqual(MapOverlay.objects.filter(timeline=cloned_tl).count(), 2)

                # 7. Delete works for owner and returns 403 for non-owner
                self.client.force_login(self.other_user)
                resp_forbidden_del = self.client.post(reverse('delete_map_overlay_json', args=[ov.id]))
                self.assertEqual(resp_forbidden_del.status_code, 403)

                self.client.force_login(self.staff_user)
                resp_del = self.client.post(reverse('delete_map_overlay_json', args=[ov_big.id]))
                self.assertEqual(resp_del.status_code, 200)
                self.assertFalse(MapOverlay.objects.filter(pk=ov_big.id).exists())

    def test_map_annotations_crud_combos_privacy_and_cloning(self):
        import json
        import tempfile
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import MapAnnotation, MapOverlay, Source
        from .tasks import run_full_deep_copy

        buf = io.BytesIO()
        Image.new('RGB', (400, 300), color=(210, 195, 160)).save(buf, format='PNG')
        buf.seek(0)
        map_png = SimpleUploadedFile('ov_ann.png', buf.read(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl_pub = Timeline.objects.create(name="OK Corral Public", owner=self.staff_user, is_private=False)
                tl_priv = Timeline.objects.create(name="OK Corral Private", owner=self.staff_user, is_private=True)

                ov_pub = MapOverlay.objects.create(
                    title="Wyatt Sketch",
                    timeline=tl_pub,
                    image=map_png,
                    corners={'tl': [31.7145, -110.070], 'tr': [31.7145, -110.065], 'bl': [31.7105, -110.070]},
                    owner=self.staff_user,
                    is_private=False,
                )
                ov_priv = MapOverlay.objects.create(
                    title="Private Sketch",
                    timeline=tl_pub,
                    image=SimpleUploadedFile('ov_priv.png', buf.getvalue(), content_type='image/png'),
                    corners={'tl': [31.7145, -110.070], 'tr': [31.7145, -110.065], 'bl': [31.7105, -110.070]},
                    owner=self.staff_user,
                    is_private=True,
                )

                p_pub = Person.objects.create(name="Doc Holliday", owner=self.staff_user, is_private=False)
                p_priv = Person.objects.create(name="Secret Witness", owner=self.staff_user, is_private=True)
                loc_pub = Location.objects.create(name="Vacant Lot", coordinates="31.7128,-110.0677", owner=self.staff_user, is_private=False)
                ev_pub = TimelineEvent.objects.create(
                    title="Gunfight Begins", start_date=date(1881, 10, 26), owner=self.staff_user, is_private=False
                )
                ev_pub.timelines.add(tl_pub)
                src_priv = Source.objects.create(
                    title="Confidential Note", source_tier='primary', owner=self.staff_user, is_private=True
                )

                # 1. Anonymous user rejected (403)
                self.client.logout()
                resp_anon = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({'kind': 'pin', 'label': 'No Access', 'geometry': {'point': [31.7128, -110.0677]}}),
                    content_type='application/json',
                )
                self.assertEqual(resp_anon.status_code, 403)

                self.client.force_login(self.staff_user)

                # 2. Malformed geometries rejected (400)
                for bad_geom in (
                    {'kind': 'pin', 'label': 'Bad Pin', 'geometry': {}},
                    {'kind': 'path', 'label': 'Bad Path', 'geometry': {'points': [[31.7, -110.0]]}},
                    {'kind': 'zone', 'label': 'Bad Zone', 'geometry': {'points': [[31.7, -110.0], [31.71, -110.01]]}},
                ):
                    r_bad = self.client.post(
                        reverse('save_map_annotation_json'),
                        data=json.dumps(bad_geom),
                        content_type='application/json',
                    )
                    self.assertEqual(r_bad.status_code, 400)

                # 3. Freeform Zone (no linked entities, overlay=None)
                resp_zone = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({
                        'kind': 'zone',
                        'label': '15-ft Vacant Lot',
                        'timeline_id': tl_pub.id,
                        'color': '#059669',
                        'style': {'show_label': True, 'dashed': True},
                        'geometry': {'points': [[31.7128, -110.0678], [31.7128, -110.0676], [31.7127, -110.0677]]},
                    }),
                    content_type='application/json',
                )
                self.assertEqual(resp_zone.status_code, 200)
                zone_data = resp_zone.json()['annotation']
                self.assertEqual(zone_data['people'], [])
                self.assertIsNone(zone_data['overlay_id'])

                # 4. Combo Pin linked to 2 People + Event + Location + Source + MapOverlay
                resp_pin = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({
                        'kind': 'pin',
                        'label': 'Holliday Shotgun Position',
                        'notes': 'Opening shot fired near alley entrance.',
                        'timeline_id': tl_pub.id,
                        'overlay_id': ov_pub.id,
                        'person_ids': [p_pub.id, p_priv.id],
                        'event_id': ev_pub.id,
                        'location_id': loc_pub.id,
                        'source_id': src_priv.id,
                        'color': '#dc2626',
                        'style': {'icon': 'crosshair', 'show_label': True},
                        'geometry': {'point': [31.7129, -110.0675]},
                    }),
                    content_type='application/json',
                )
                self.assertEqual(resp_pin.status_code, 200)
                pin_id = resp_pin.json()['annotation']['id']

                # Path / Arrow annotation + private annotations (excluded from public)
                resp_path = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({
                        'kind': 'path',
                        'label': 'Earps Walk West',
                        'timeline_id': tl_pub.id,
                        'geometry': {'points': [[31.7127, -110.0671], [31.7129, -110.0676]]},
                        'style': {'arrow': True, 'dashed': False, 'show_label': False},
                    }),
                    content_type='application/json',
                )
                self.assertEqual(resp_path.status_code, 200)

                MapAnnotation.objects.create(
                    timeline=tl_pub, overlay=ov_priv, kind='pin', label='On Priv Overlay',
                    geometry={'point': [31.71, -110.06]}, owner=self.staff_user,
                )
                MapAnnotation.objects.create(
                    timeline=tl_pub, kind='pin', label='Private Pin',
                    geometry={'point': [31.71, -110.06]}, owner=self.staff_user, is_private=True,
                )
                MapAnnotation.objects.create(
                    timeline=tl_priv, kind='pin', label='Priv TL Pin',
                    geometry={'point': [31.71, -110.06]}, owner=self.staff_user,
                )

                # 5. Privacy isolation for anonymous user
                self.client.logout()
                resp_pub = self.client.get(reverse('map_annotations_json'), {'timeline': [tl_pub.id, tl_priv.id]})
                self.assertEqual(resp_pub.status_code, 200)
                pub_anns = resp_pub.json()['annotations']
                self.assertEqual(len(pub_anns), 3)
                pub_pin = next(a for a in pub_anns if a['id'] == pin_id)
                self.assertEqual([p['name'] for p in pub_pin['people']], ['Doc Holliday'])
                self.assertEqual(pub_pin['event_id'], ev_pub.id)
                self.assertEqual(pub_pin['location_id'], loc_pub.id)
                self.assertIsNone(pub_pin['source_id'])

                # Owner sees all 6 + private links
                self.client.force_login(self.staff_user)
                resp_owner = self.client.get(reverse('map_annotations_json'), {'timeline': [tl_pub.id, tl_priv.id]})
                self.assertEqual(resp_owner.status_code, 200)
                owner_anns = resp_owner.json()['annotations']
                self.assertEqual(len(owner_anns), 6)
                owner_pin = next(a for a in owner_anns if a['id'] == pin_id)
                self.assertEqual(len(owner_pin['people']), 2)
                self.assertEqual(owner_pin['source_id'], src_priv.id)

                # 6. Partial geometry update preserves combo links & label
                resp_reshape = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({
                        'id': pin_id,
                        'geometry': {'point': [31.7130, -110.0674]},
                    }),
                    content_type='application/json',
                )
                self.assertEqual(resp_reshape.status_code, 200)
                reshaped = resp_reshape.json()['annotation']
                self.assertEqual(reshaped['label'], 'Holliday Shotgun Position')
                self.assertEqual(len(reshaped['people']), 2)
                self.assertEqual(reshaped['event_id'], ev_pub.id)
                self.assertEqual(reshaped['location_id'], loc_pub.id)
                self.assertEqual(reshaped['geometry'], {'point': [31.7130, -110.0674]})

                # 7. Deep-copy cloning re-points overlay & event and preserves people M2M
                cloned_tl = run_full_deep_copy(tl_pub.id, self.other_user.id)
                cloned_pin = MapAnnotation.objects.get(timeline=cloned_tl, label='Holliday Shotgun Position')
                self.assertNotEqual(cloned_pin.overlay_id, ov_pub.id)
                self.assertEqual(cloned_pin.overlay.timeline_id, cloned_tl.id)
                self.assertNotEqual(cloned_pin.event_id, ev_pub.id)
                self.assertIn(ev_pub.title, cloned_pin.event.title)
                self.assertEqual(cloned_pin.people.count(), 2)

                # 8. Delete permission check & cleanup
                self.client.force_login(self.other_user)
                resp_forb_del = self.client.post(reverse('delete_map_annotation_json', args=[pin_id]))
                self.assertEqual(resp_forb_del.status_code, 403)

                self.client.force_login(self.staff_user)
                resp_del = self.client.post(reverse('delete_map_annotation_json', args=[pin_id]))
                self.assertEqual(resp_del.status_code, 200)
                self.assertFalse(MapAnnotation.objects.filter(pk=pin_id).exists())

    def test_map_overlay_long_similar_filenames_do_not_collide(self):
        import json
        import tempfile
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import MapOverlay

        def _make_jpg(rgb, name):
            buf = io.BytesIO()
            Image.new('RGB', (64, 64), color=rgb).save(buf, format='JPEG', quality=95)
            buf.seek(0)
            return SimpleUploadedFile(name, buf.read(), content_type='image/jpeg')

        fn1 = 'Sanborn_Fire_Insurance_Map_from_Bisbee,_Cochise_County,_Arizona._LOC_sanborn00135_001-1_cropped.jpg'
        fn2 = 'Sanborn_Fire_Insurance_Map_from_Bisbee,_Cochise_County,_Arizona._LOC_sanborn00135_001-2_cropped.jpg'

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl = Timeline.objects.create(name='Bisbee', owner=self.staff_user)
                corners = {'tl': [31.448, -109.928], 'tr': [31.448, -109.920], 'bl': [31.442, -109.928]}
                self.client.force_login(self.staff_user)

                r1 = self.client.post(
                    reverse('save_map_overlay_json'),
                    data={'payload': json.dumps({'title': 'Sheet 1', 'timeline_id': tl.id, 'corners': corners}), 'image': _make_jpg((220, 20, 20), fn1)},
                )
                r2 = self.client.post(
                    reverse('save_map_overlay_json'),
                    data={'payload': json.dumps({'title': 'Sheet 2', 'timeline_id': tl.id, 'corners': corners}), 'image': _make_jpg((20, 20, 220), fn2)},
                )
                r3 = self.client.post(
                    reverse('save_map_overlay_json'),
                    data={'payload': json.dumps({'title': 'Sheet 1 Copy', 'timeline_id': tl.id, 'corners': corners}), 'image': _make_jpg((20, 180, 40), fn1)},
                )
                self.assertEqual(r1.status_code, 200)
                self.assertEqual(r2.status_code, 200)
                self.assertEqual(r3.status_code, 200)

                ov1 = MapOverlay.objects.get(pk=r1.json()['overlay']['id'])
                ov2 = MapOverlay.objects.get(pk=r2.json()['overlay']['id'])
                ov3 = MapOverlay.objects.get(pk=r3.json()['overlay']['id'])

                names = [ov1.image.name, ov2.image.name, ov3.image.name]
                self.assertEqual(len(set(names)), 3)
                for n in names:
                    self.assertLessEqual(len(n), 100)

                def _dominant_channel(field_file):
                    with field_file.open('rb') as f:
                        px = Image.open(f).getpixel((16, 16))
                    return max(range(3), key=lambda i: px[i])

                self.assertEqual(_dominant_channel(ov1.image), 0)  # Red
                self.assertEqual(_dominant_channel(ov2.image), 2)  # Blue
                self.assertEqual(_dominant_channel(ov3.image), 1)  # Green

                # Replace image on ov2 with fn1 filename; ov1 must remain untouched and red
                r2_rep = self.client.post(
                    reverse('save_map_overlay_json'),
                    data={'payload': json.dumps({'id': ov2.id, 'title': 'Sheet 2 Replaced'}), 'image': _make_jpg((20, 20, 220), fn1)},
                )
                self.assertEqual(r2_rep.status_code, 200)
                ov1.refresh_from_db()
                ov2.refresh_from_db()
                self.assertNotEqual(ov1.image.name, ov2.image.name)
                self.assertTrue(ov1.image.storage.exists(ov1.image.name))
                self.assertEqual(_dominant_channel(ov1.image), 0)

    def test_inline_story_builder_crud_permissions_reorder_and_images(self):
        import json
        import tempfile
        from PIL import Image
        from django.contrib.auth import get_user_model
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import MapOverlay, Story, StoryEvent, Tag

        User = get_user_model()
        other_staff = User.objects.create_user(username='other_sb_staff', password='pw', is_staff=True)

        def _make_png(rgb, name):
            buf = io.BytesIO()
            Image.new('RGB', (48, 48), color=rgb).save(buf, format='PNG')
            buf.seek(0)
            return SimpleUploadedFile(name, buf.read(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl = Timeline.objects.create(name='Tombstone Storyline', owner=self.staff_user)
                loc = Location.objects.create(name='Fremont Street', coordinates='31.7128,-110.0677', owner=self.staff_user)
                ev = TimelineEvent.objects.create(
                    title='Gunfight at the O.K. Corral',
                    description='Thirty seconds in a narrow lot.',
                    start_date=date(1881, 10, 26),
                    location=loc,
                    owner=self.staff_user,
                )
                ev.timelines.add(tl)
                tag = Tag.objects.create(name='Cochise', color='#D97706')

                pub_ov = MapOverlay.objects.create(
                    title='Sanborn 1882',
                    timeline=tl,
                    image=_make_png((200, 180, 140), 'sanborn.png'),
                    corners={'tl': [31.714, -110.069], 'tr': [31.714, -110.065], 'bl': [31.711, -110.069]},
                    owner=self.staff_user,
                    is_private=False,
                )
                priv_ov = MapOverlay.objects.create(
                    title='Other Secret Overlay',
                    timeline=tl,
                    image=_make_png((40, 40, 40), 'secret_ov.png'),
                    corners={'tl': [31.714, -110.069], 'tr': [31.714, -110.065], 'bl': [31.711, -110.069]},
                    owner=other_staff,
                    is_private=True,
                )

                # 1. Anonymous blocked from options and create
                self.client.logout()
                self.assertEqual(self.client.get(reverse('editor_options_json')).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        reverse('save_story_json'),
                        data=json.dumps({'title': 'Unauth Story', 'steps': []}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )

                # 2. editor_options_json includes visible map_overlays and excludes other user's private overlay
                self.client.force_login(self.staff_user)
                opts_resp = self.client.get(reverse('editor_options_json'))
                self.assertEqual(opts_resp.status_code, 200)
                ov_ids = {o['id'] for o in opts_resp.json()['map_overlays']}
                self.assertIn(pub_ov.id, ov_ids)
                self.assertNotIn(priv_ov.id, ov_ids)

                # 3. Create Story with cover image + 2 stops (interlude + linked event)
                create_payload = {
                    'title': 'Prelude & Confrontation',
                    'description': 'Opening framing essay.',
                    'conclusion': 'Aftermath & Spicer Hearing.',
                    'color': '#DC2626',
                    'is_private': False,
                    'tag_ids': [tag.id],
                    'steps': [
                        {
                            'event_id': None,
                            'heading': 'Part I — Rising Tensions',
                            'narrative': 'Tension escalated throughout October 1881.',
                            'image_caption': '1882 Sanborn detail',
                            'map_overlay_id': pub_ov.id,
                            'map_zoom': 17,
                        },
                        {
                            'event_id': ev.id,
                            'heading': 'Part II — The Vacant Lot',
                            'narrative': 'Custom stop commentary.',
                            'replace_event_description': True,
                        },
                    ],
                }
                create_resp = self.client.post(
                    reverse('save_story_json'),
                    data={
                        'payload': json.dumps(create_payload),
                        'cover_image': _make_png((20, 90, 180), 'cover.png'),
                        'step_image_0': _make_png((180, 40, 40), 'interlude.png'),
                    },
                )
                self.assertEqual(create_resp.status_code, 200)
                story_id = create_resp.json()['story']['id']
                story = Story.objects.get(pk=story_id)
                self.assertTrue(bool(story.cover_image))
                self.assertEqual(story.conclusion, 'Aftermath & Spicer Hearing.')
                self.assertEqual(list(story.tags.values_list('id', flat=True)), [tag.id])

                steps = list(StoryEvent.objects.filter(story=story).order_by('sequence', 'id'))
                self.assertEqual(len(steps), 2)
                self.assertIsNone(steps[0].event_id)
                self.assertEqual(steps[0].sequence, 1)
                self.assertTrue(bool(steps[0].image))
                self.assertEqual(steps[0].image_caption, '1882 Sanborn detail')
                self.assertEqual(steps[0].map_overlay_id, pub_ov.id)
                self.assertEqual(steps[0].map_zoom, 17)
                self.assertEqual(steps[1].event_id, ev.id)
                self.assertEqual(steps[1].sequence, 2)
                self.assertTrue(steps[1].replace_event_description)

                tour_resp = self.client.get(reverse('story_tour_json', args=[story_id]))
                self.assertEqual(tour_resp.status_code, 200)
                self.assertTrue(tour_resp.json()['story']['can_edit'])

                # 4. Non-owner staff blocked from edit detail, save update, and delete
                self.client.force_login(other_staff)
                self.assertEqual(self.client.get(reverse('story_edit_detail_json', args=[story_id])).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        reverse('save_story_json'),
                        data=json.dumps({'id': story_id, 'title': 'Hijacked'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertEqual(self.client.post(reverse('delete_story_json', args=[story_id])).status_code, 403)

                # 5. Owner fetches story_edit_detail_json
                self.client.force_login(self.staff_user)
                edit_resp = self.client.get(reverse('story_edit_detail_json', args=[story_id]))
                self.assertEqual(edit_resp.status_code, 200)
                edit_data = edit_resp.json()
                self.assertEqual(edit_data['story']['title'], 'Prelude & Confrontation')
                self.assertTrue(edit_data['story']['cover_image'])
                self.assertEqual(len(edit_data['steps']), 2)
                self.assertTrue(edit_data['steps'][0]['image'])
                self.assertEqual(edit_data['steps'][0]['map_zoom'], 17)
                self.assertEqual(edit_data['steps'][1]['event_id'], ev.id)

                # 6. Validation errors return 400
                for bad_steps in (
                    [{'event_id': ev.id}, {'event_id': ev.id}],
                    [{'event_id': None, 'heading': '', 'narrative': ''}],
                    [{'event_id': None, 'heading': 'Bad Zoom', 'map_zoom': 25}],
                ):
                    r_bad = self.client.post(
                        reverse('save_story_json'),
                        data=json.dumps({'id': story_id, 'title': 'Prelude & Confrontation', 'steps': bad_steps}),
                        content_type='application/json',
                    )
                    self.assertEqual(r_bad.status_code, 400)

                # 7. Reorder Stop 2 -> #1, Stop 1 -> #2, add 3rd narrative stop, preserve existing step image
                interlude_id = steps[0].id
                linked_id = steps[1].id
                orig_interlude_img_name = steps[0].image.name
                reorder_payload = {
                    'id': story_id,
                    'title': 'Prelude & Confrontation (Revised)',
                    'description': 'Opening framing essay.',
                    'conclusion': 'Updated synthesis.',
                    'color': '#2563EB',
                    'steps': [
                        {
                            'id': linked_id,
                            'event_id': ev.id,
                            'heading': 'Part I — Shootout First',
                            'narrative': 'Reordered first.',
                            'replace_event_description': False,
                        },
                        {
                            'id': interlude_id,
                            'event_id': None,
                            'heading': 'Part II — Context',
                            'narrative': 'Reordered second without re-uploading image.',
                            'map_overlay_id': pub_ov.id,
                            'map_zoom': 17,
                        },
                        {
                            'event_id': None,
                            'heading': 'Part III — Epilogue',
                            'narrative': 'Added third stop.',
                        },
                    ],
                }
                reorder_resp = self.client.post(
                    reverse('save_story_json'),
                    data={'payload': json.dumps(reorder_payload)},
                )
                self.assertEqual(reorder_resp.status_code, 200)
                steps_reordered = list(StoryEvent.objects.filter(story=story).order_by('sequence', 'id'))
                self.assertEqual(len(steps_reordered), 3)
                self.assertEqual(steps_reordered[0].id, linked_id)
                self.assertEqual(steps_reordered[0].sequence, 1)
                self.assertEqual(steps_reordered[1].id, interlude_id)
                self.assertEqual(steps_reordered[1].sequence, 2)
                self.assertEqual(steps_reordered[1].image.name, orig_interlude_img_name)
                self.assertEqual(steps_reordered[2].sequence, 3)
                self.assertEqual(steps_reordered[2].heading, 'Part III — Epilogue')

                # 8. Clear cover_image & interlude image, and remove 3rd stop
                clear_payload = {
                    'id': story_id,
                    'title': 'Prelude & Confrontation (Revised)',
                    'clear_cover_image': True,
                    'steps': [
                        {
                            'id': linked_id,
                            'event_id': ev.id,
                            'heading': 'Part I — Shootout First',
                            'narrative': 'Reordered first.',
                        },
                        {
                            'id': interlude_id,
                            'event_id': None,
                            'heading': 'Part II — Context',
                            'narrative': 'Image cleared.',
                            'clear_image': True,
                        },
                    ],
                }
                clear_resp = self.client.post(
                    reverse('save_story_json'),
                    data=json.dumps(clear_payload),
                    content_type='application/json',
                )
                self.assertEqual(clear_resp.status_code, 200)
                story.refresh_from_db()
                self.assertFalse(bool(story.cover_image))
                steps_after_clear = list(StoryEvent.objects.filter(story=story).order_by('sequence', 'id'))
                self.assertEqual(len(steps_after_clear), 2)
                self.assertFalse(bool(steps_after_clear[1].image))

                # 9. Workspace renders Story Builder controls for staff owner and hides them for anonymous
                home_staff = self.client.get(reverse('index'))
                self.assertEqual(home_staff.status_code, 200)
                html_staff = home_staff.content.decode('utf-8')
                self.assertIn('id="m-story-builder-modal"', html_staff)
                self.assertIn('id="m-story-new-btn"', html_staff)
                self.assertIn('id="m-tour-edit"', html_staff)
                self.assertIn('data-quick-add="story"', html_staff)
                self.assertIn(f'data-edit-story="{story_id}"', html_staff)

                self.client.logout()
                home_anon = self.client.get(reverse('index'))
                html_anon = home_anon.content.decode('utf-8')
                self.assertNotIn(f'data-edit-story="{story_id}"', html_anon)
                self.assertNotIn('id="m-story-new-btn"', html_anon)

                # 10. Delete Story cascades StoryEvent stops without deleting TimelineEvent
                self.client.force_login(self.staff_user)
                del_resp = self.client.post(reverse('delete_story_json', args=[story_id]))
                self.assertEqual(del_resp.status_code, 200)
                self.assertFalse(Story.objects.filter(pk=story_id).exists())
                self.assertFalse(StoryEvent.objects.filter(story_id=story_id).exists())
                self.assertTrue(TimelineEvent.objects.filter(pk=ev.id).exists())

    def test_map_photo_pin_crud_bearing_privacy_and_cloning(self):
        import json
        import tempfile
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import MapAnnotation, Source
        from .tasks import run_full_deep_copy

        def _make_png(rgb, name):
            buf = io.BytesIO()
            Image.new('RGB', (64, 48), color=rgb).save(buf, format='PNG')
            buf.seek(0)
            return SimpleUploadedFile(name, buf.read(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl = Timeline.objects.create(name='Tombstone Views', owner=self.staff_user)
                loc = Location.objects.create(name='Allen Street', coordinates='31.7128,-110.0677', owner=self.staff_user)
                src = Source.objects.create(title='C.S. Fly Cabinet Card', source_tier='primary', owner=self.staff_user)

                self.client.force_login(self.staff_user)

                # 1. Creating a photo pin WITHOUT an image returns 400
                r_no_img = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({
                        'kind': 'photo',
                        'label': 'Missing Photo',
                        'timeline_id': tl.id,
                        'geometry': {'point': [31.7128, -110.0677]},
                    }),
                    content_type='application/json',
                )
                self.assertEqual(r_no_img.status_code, 400)

                # 2. Create public Photo pin + private Photo pin via multipart upload
                create_resp = self.client.post(
                    reverse('save_map_annotation_json'),
                    data={
                        'payload': json.dumps({
                            'kind': 'photo',
                            'label': 'Looking East on Allen Street (c. 1882)',
                            'notes': 'Camera positioned opposite Oriental Saloon.',
                            'timeline_id': tl.id,
                            'location_id': loc.id,
                            'source_id': src.id,
                            'color': '#d97706',
                            'style': {'bearing': 90, 'show_label': False},
                            'geometry': {'point': [31.7128, -110.0677]},
                            'is_private': False,
                        }),
                        'image': _make_png((180, 120, 60), 'allen_1882.png'),
                    },
                )
                self.assertEqual(create_resp.status_code, 200)
                created_ann = create_resp.json()['annotation']
                photo_id = created_ann['id']
                self.assertEqual(created_ann['kind'], 'photo')
                self.assertTrue(bool(created_ann['image']))
                self.assertEqual(created_ann['style']['bearing'], 90)
                self.assertEqual(created_ann['style']['icon'], 'camera')
                self.assertFalse(created_ann['style']['show_label'])

                priv_resp = self.client.post(
                    reverse('save_map_annotation_json'),
                    data={
                        'payload': json.dumps({
                            'kind': 'photo',
                            'label': 'Private Field Recon Photo',
                            'timeline_id': tl.id,
                            'geometry': {'point': [31.7135, -110.0680]},
                            'is_private': True,
                        }),
                        'image': _make_png((50, 50, 50), 'priv_photo.png'),
                    },
                )
                self.assertEqual(priv_resp.status_code, 200)

                # Visible in map_annotations_json for staff and anonymous (public only)
                staff_anns = self.client.get(reverse('map_annotations_json'), {'timeline': [tl.id]}).json()['annotations']
                self.assertEqual(len(staff_anns), 2)

                self.client.logout()
                anon_anns = self.client.get(reverse('map_annotations_json'), {'timeline': [tl.id]}).json()['annotations']
                self.assertEqual(len(anon_anns), 1)
                self.assertEqual(anon_anns[0]['id'], photo_id)
                self.assertTrue(bool(anon_anns[0]['image']))
                self.assertEqual(anon_anns[0]['style']['bearing'], 90)

                # 3. Partial JSON reshape preserves ann.image & style.bearing
                self.client.force_login(self.staff_user)
                reshape_resp = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({
                        'id': photo_id,
                        'geometry': {'point': [31.7130, -110.0675]},
                    }),
                    content_type='application/json',
                )
                self.assertEqual(reshape_resp.status_code, 200)
                reshaped = reshape_resp.json()['annotation']
                self.assertEqual(reshaped['geometry'], {'point': [31.7130, -110.0675]})
                self.assertTrue(bool(reshaped['image']))
                self.assertEqual(reshaped['style']['bearing'], 90)

                # 4. Clearing photo without replacement returns 400; replacing photo succeeds (200)
                r_bad_clear = self.client.post(
                    reverse('save_map_annotation_json'),
                    data=json.dumps({'id': photo_id, 'clear_image': True}),
                    content_type='application/json',
                )
                self.assertEqual(r_bad_clear.status_code, 400)

                ann_obj = MapAnnotation.objects.get(pk=photo_id)
                old_img_name = ann_obj.image.name
                r_replace = self.client.post(
                    reverse('save_map_annotation_json'),
                    data={
                        'payload': json.dumps({
                            'id': photo_id,
                            'label': 'Looking East on Allen Street (Replacement)',
                        }),
                        'image': _make_png((30, 140, 200), 'allen_replaced.png'),
                    },
                )
                self.assertEqual(r_replace.status_code, 200)
                ann_obj.refresh_from_db()
                self.assertNotEqual(ann_obj.image.name, old_img_name)
                self.assertFalse(ann_obj.image.storage.exists(old_img_name))
                self.assertTrue(ann_obj.image.storage.exists(ann_obj.image.name))

                # 5. Sources library counts cited photo pin as 'Map Photo'
                sources_resp = self.client.get(reverse('sources_library'))
                self.assertEqual(sources_resp.status_code, 200)
                self.assertIn('Map Photo', sources_resp.content.decode('utf-8'))

                # 6. Deep-copy cloning copies photo pin + bearing; deleting clone preserves original file
                cloned_tl = run_full_deep_copy(tl.id, self.other_user.id)
                cloned_ann = MapAnnotation.objects.get(timeline=cloned_tl, kind='photo', label='Looking East on Allen Street (Replacement)')
                self.assertEqual(cloned_ann.style['bearing'], 90)
                self.assertEqual(cloned_ann.image.name, ann_obj.image.name)

                cloned_ann.delete()
                ann_obj.refresh_from_db()
                self.assertTrue(ann_obj.image.storage.exists(ann_obj.image.name))

                # 7. Workspace renders '+ Photo' control and photo modal fields for staff
                home_html = self.client.get(reverse('index')).content.decode('utf-8')
                self.assertIn('id="m-draw-photo-btn"', home_html)
                self.assertIn('id="m-ann-photo-wrap"', home_html)

    def test_per_timeline_collaborators_roles_cascade_privacy_and_isolation(self):
        import json
        import tempfile
        from PIL import Image
        from django.contrib.auth import get_user_model
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import MapAnnotation, MapOverlay, Source, Story, StoryEvent, TimelineCollaborator
        from .permissions import can_delete_entity, can_edit_entity
        from .tasks import run_full_deep_copy

        User = get_user_model()
        owner_user = self.staff_user
        outsider_user = self.other_user
        editor_user = User.objects.create_user(
            username='alice_editor', email='alice_ed@example.com', password='pw', is_staff=False
        )
        viewer_user = User.objects.create_user(
            username='bob_viewer', email='bob_vw@example.com', password='pw', is_staff=False
        )

        def _make_png(rgb, name):
            buf = io.BytesIO()
            Image.new('RGB', (32, 32), color=rgb).save(buf, format='PNG')
            buf.seek(0)
            return SimpleUploadedFile(name, buf.read(), content_type='image/png')

        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                tl_parent = Timeline.objects.create(name='Shared Parent TL', owner=owner_user, is_private=True)
                tl_child = Timeline.objects.create(name='Shared Child TL', parent=tl_parent, owner=owner_user, is_private=True)
                tl_other = Timeline.objects.create(name='Owner Unshared TL', owner=owner_user, is_private=True)
                tl_outsider = Timeline.objects.create(name='Outsider TL', owner=outsider_user, is_private=False)

                p_team = Person.objects.create(name='Team Person', owner=owner_user, is_private=True)
                p_other = Person.objects.create(name='Other Private Person', owner=owner_user, is_private=True)
                p_outsider = Person.objects.create(name='Outsider Shared Person', owner=outsider_user, is_private=False)
                loc_team = Location.objects.create(name='Team Place', coordinates='31.71,-110.06', owner=owner_user)
                src_team = Source.objects.create(title='Team Source', source_tier='primary', owner=owner_user, is_private=True)

                ev_parent = TimelineEvent.objects.create(
                    title='Parent Event',
                    description='Event on parent TL.',
                    start_date=date(1881, 10, 26),
                    location=loc_team,
                    owner=owner_user,
                    is_private=True,
                )
                EntityCitation.objects.create(
                    content_type=ContentType.objects.get_for_model(TimelineEvent),
                    object_id=ev_parent.id,
                    field_name='start_date',
                    source=src_team,
                    citation_detail='',
                )
                ev_parent.timelines.add(tl_parent)
                ev_parent.people.add(p_team, p_outsider)

                ev_child = TimelineEvent.objects.create(
                    title='Child Event',
                    description='Event on child TL.',
                    start_date=date(1882, 3, 18),
                    owner=owner_user,
                    is_private=True,
                )
                ev_child.timelines.add(tl_child)

                ev_other = TimelineEvent.objects.create(
                    title='Unshared Owner Event',
                    description='Event on unshared TL.',
                    start_date=date(1885, 1, 1),
                    owner=owner_user,
                    is_private=True,
                )
                ev_other.timelines.add(tl_other)
                ev_other.people.add(p_other)

                ov_parent = MapOverlay.objects.create(
                    title='Parent Draft Map',
                    timeline=tl_parent,
                    image=_make_png((200, 180, 150), 'parent_ov.png'),
                    corners={'tl': [31.72, -110.07], 'tr': [31.72, -110.06], 'bl': [31.71, -110.07]},
                    owner=owner_user,
                    is_private=True,
                )
                ann_parent = MapAnnotation.objects.create(
                    timeline=tl_parent,
                    overlay=ov_parent,
                    kind='pin',
                    label='Parent Marker',
                    geometry={'point': [31.715, -110.065]},
                    owner=owner_user,
                    is_private=True,
                )
                story_narrative = Story.objects.create(
                    title='Narrative Draft Arc',
                    description='Intro chapter only.',
                    timeline=tl_parent,
                    owner=owner_user,
                    is_private=True,
                )
                StoryEvent.objects.create(
                    story=story_narrative,
                    event=None,
                    heading='Chapter I',
                    narrative='Pure narrative stop.',
                    sequence=1,
                )

                # 1. Collaborator management API permissions & validation
                self.client.force_login(outsider_user)
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_collaborator_json', args=[tl_parent.id]),
                        data=json.dumps({'username': 'alice_editor', 'role': 'editor'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.get(reverse('timeline_collaborators_json', args=[tl_parent.id])).status_code,
                    403,
                )

                self.client.force_login(owner_user)
                # Unknown user -> 404; self-add owner -> 400
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_collaborator_json', args=[tl_parent.id]),
                        data=json.dumps({'username': 'no_such_user', 'role': 'editor'}),
                        content_type='application/json',
                    ).status_code,
                    404,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_collaborator_json', args=[tl_parent.id]),
                        data=json.dumps({'username': owner_user.username, 'role': 'editor'}),
                        content_type='application/json',
                    ).status_code,
                    400,
                )

                # Owner invites non-staff editor by email and viewer by username
                r_ed = self.client.post(
                    reverse('save_timeline_collaborator_json', args=[tl_parent.id]),
                    data=json.dumps({'username': 'alice_ed@example.com', 'role': 'editor'}),
                    content_type='application/json',
                )
                self.assertEqual(r_ed.status_code, 200)
                self.assertEqual(r_ed.json()['collaborator']['role'], 'editor')

                r_vw = self.client.post(
                    reverse('save_timeline_collaborator_json', args=[tl_parent.id]),
                    data=json.dumps({'username': 'bob_viewer', 'role': 'viewer'}),
                    content_type='application/json',
                )
                self.assertEqual(r_vw.status_code, 200)
                self.assertEqual(r_vw.json()['collaborator']['role'], 'viewer')

                # Editor can list collaborators (can_manage=False) but cannot add/remove them
                self.client.force_login(editor_user)
                list_ed = self.client.get(reverse('timeline_collaborators_json', args=[tl_parent.id]))
                self.assertEqual(list_ed.status_code, 200)
                self.assertFalse(list_ed.json()['can_manage'])
                self.assertEqual({c['username'] for c in list_ed.json()['collaborators']}, {'alice_editor', 'bob_viewer'})
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_collaborator_json', args=[tl_parent.id]),
                        data=json.dumps({'username': outsider_user.username, 'role': 'editor'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )

                # 2. Editor cascades to parent + child timeline, events, overlays, annotations, narrative story, and team entities
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_json', args=[tl_parent.id]),
                        data=json.dumps({'name': 'Shared Parent TL (Co-Edited)', 'description': 'Co-authored.'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_json', args=[tl_child.id]),
                        data=json.dumps({'name': 'Shared Child TL (Co-Edited)', 'description': 'Child edit.'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_event_json'),
                        data=json.dumps({'id': ev_child.id, 'title': 'Child Event Updated', 'start_date': '1882-03-18'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_map_overlay_json'),
                        data=json.dumps({'id': ov_parent.id, 'title': 'Parent Draft Map Updated'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_map_annotation_json'),
                        data=json.dumps({'id': ann_parent.id, 'label': 'Parent Marker Updated'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_story_json'),
                        data=json.dumps({
                            'id': story_narrative.id,
                            'timeline_id': tl_parent.id,
                            'title': 'Narrative Draft Arc Updated',
                            'steps': [{'event_id': None, 'heading': 'Chapter I', 'narrative': 'Updated prose.'}],
                        }),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                # Option 1A: team-owned linked Person, Location, Source on shared timeline are editable
                self.assertEqual(
                    self.client.post(
                        reverse('save_person_json'),
                        data=json.dumps({'id': p_team.id, 'name': 'Team Person Updated'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_location_json'),
                        data=json.dumps({'id': loc_team.id, 'name': 'Team Place Updated', 'coordinates': '31.71,-110.06'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_source_json'),
                        data=json.dumps({'id': src_team.id, 'title': 'Team Source Updated', 'source_tier': 'primary'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )

                # 3. Strict isolation & delete guards for editor
                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_json', args=[tl_other.id]),
                        data=json.dumps({'name': 'Hijack Other'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_person_json'),
                        data=json.dumps({'id': p_other.id, 'name': 'Hijack Other Person'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_person_json'),
                        data=json.dumps({'id': p_outsider.id, 'name': 'Hijack Outsider Person'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_event_json'),
                        data=json.dumps({
                            'title': 'Injected Event',
                            'start_date': '1881-11-01',
                            'timeline_ids': [tl_outsider.id],
                        }),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertFalse(can_delete_entity(editor_user, tl_parent))
                self.assertFalse(can_delete_entity(editor_user, p_team))
                self.assertTrue(can_delete_entity(editor_user, ev_parent))

                # events_json marks shared events as can_edit=True for editor
                ev_json_ed = self.client.get(reverse('events_json'), {'timeline': [tl_parent.id]}).json()
                ev_map_ed = {e['id']: e for e in ev_json_ed['events']}
                self.assertTrue(ev_map_ed[ev_parent.id]['can_edit'])

                # 4. Reverse ownership: editor creates Person + Event on tl_parent -> owner can edit both
                r_new_p = self.client.post(
                    reverse('save_person_json'),
                    data=json.dumps({'name': 'Editor Added Person'}),
                    content_type='application/json',
                )
                self.assertEqual(r_new_p.status_code, 200)
                new_p_id = r_new_p.json()['id']
                r_new_ev = self.client.post(
                    reverse('save_event_json'),
                    data=json.dumps({
                        'title': 'Editor Created Event',
                        'start_date': '1881-10-27',
                        'timeline_ids': [tl_parent.id],
                        'person_ids': [new_p_id],
                    }),
                    content_type='application/json',
                )
                self.assertEqual(r_new_ev.status_code, 200)
                new_ev_id = r_new_ev.json()['id']

                self.client.force_login(owner_user)
                self.assertEqual(
                    self.client.post(
                        reverse('save_person_json'),
                        data=json.dumps({'id': new_p_id, 'name': 'Owner Edited Collaborator Person'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_event_json'),
                        data=json.dumps({'id': new_ev_id, 'title': 'Owner Edited Collaborator Event', 'start_date': '1881-10-27'}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )

                # 5. Viewer role sees private shared timelines/overlays/annotations, hidden from tl_other, blocked from edits
                self.client.force_login(viewer_user)
                idx_vw = self.client.get(reverse('index'))
                self.assertFalse(idx_vw.context['can_edit_workspace'])
                vw_tl_ids = {t['id']: t for t in idx_vw.context['timelines_meta']}
                self.assertIn(tl_parent.id, vw_tl_ids)
                self.assertIn(tl_child.id, vw_tl_ids)
                self.assertEqual(vw_tl_ids[tl_parent.id]['role'], 'viewer')
                self.assertFalse(vw_tl_ids[tl_parent.id]['can_edit'])
                self.assertNotIn(tl_other.id, vw_tl_ids)

                vw_ovs = self.client.get(reverse('map_overlays_json'), {'timeline': [tl_parent.id, tl_other.id]}).json()['overlays']
                self.assertEqual([o['id'] for o in vw_ovs], [ov_parent.id])
                vw_anns = self.client.get(reverse('map_annotations_json'), {'timeline': [tl_parent.id, tl_other.id]}).json()['annotations']
                self.assertEqual([a['id'] for a in vw_anns], [ann_parent.id])
                vw_ev_json = self.client.get(reverse('events_json'), {'timeline': [tl_parent.id]}).json()
                self.assertFalse(any(e['can_edit'] for e in vw_ev_json['events']))

                self.assertEqual(
                    self.client.post(
                        reverse('save_timeline_json', args=[tl_parent.id]),
                        data=json.dumps({'name': 'Viewer Hack'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_event_json'),
                        data=json.dumps({'id': ev_parent.id, 'title': 'Viewer Hack', 'start_date': '1881-10-26'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )

                # Non-collaborator outsider does NOT see private shared timelines or their overlays/annotations
                self.client.force_login(outsider_user)
                idx_out = self.client.get(reverse('index'))
                out_tl_ids = {t['id'] for t in idx_out.context['timelines_meta']}
                self.assertNotIn(tl_parent.id, out_tl_ids)
                self.assertEqual(self.client.get(reverse('map_overlays_json'), {'timeline': [tl_parent.id]}).json()['overlays'], [])
                self.assertEqual(self.client.get(reverse('map_annotations_json'), {'timeline': [tl_parent.id]}).json()['annotations'], [])

                # 6. Revocation + cloning
                self.client.force_login(owner_user)
                rem_resp = self.client.post(reverse('remove_timeline_collaborator_json', args=[tl_parent.id, editor_user.id]))
                self.assertEqual(rem_resp.status_code, 200)
                self.assertFalse(can_edit_entity(editor_user, tl_parent))
                self.assertFalse(can_edit_entity(editor_user, ev_parent))
                self.client.force_login(editor_user)
                self.assertEqual(
                    self.client.post(
                        reverse('save_event_json'),
                        data=json.dumps({'id': ev_parent.id, 'title': 'After Revoke', 'start_date': '1881-10-26'}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )

                cloned_tl = run_full_deep_copy(tl_parent.id, outsider_user.id)
                self.assertEqual(TimelineCollaborator.objects.filter(timeline=cloned_tl).count(), 0)
                cloned_story = Story.objects.get(timeline=cloned_tl, cloned_from=story_narrative)
                self.assertEqual(cloned_story.owner_id, outsider_user.id)
                self.assertEqual(StoryEvent.objects.filter(story=cloned_story).count(), 1)

    def test_sourced_notes_crud_permissions_serialization_search_and_exports(self):
        import json
        from django.contrib.auth import get_user_model
        from django.contrib.contenttypes.models import ContentType
        from .models import Source, SourcedNote, TimelineCollaborator

        User = get_user_model()
        src_pub = Source.objects.create(
            title='Tombstone Epitaph (1881)',
            source_tier='contemporary',
            author='John P. Clum',
            owner=self.staff_user,
        )
        src_priv = Source.objects.create(
            title='Private Diary Excerpt',
            source_tier='primary',
            is_private=True,
            owner=self.staff_user,
        )
        tl = Timeline.objects.create(name='Cochise Research', owner=self.staff_user)

        editor_user = User.objects.create_user(username='sn_editor', password='pw', is_staff=False)
        viewer_user = User.objects.create_user(username='sn_viewer', password='pw', is_staff=False)
        TimelineCollaborator.objects.create(timeline=tl, user=editor_user, role='editor', added_by=self.staff_user)
        TimelineCollaborator.objects.create(timeline=tl, user=viewer_user, role='viewer', added_by=self.staff_user)

        # 1. Batch create via save_person_json, save_location_json, save_event_json (empty description allowed!)
        self.client.force_login(self.staff_user)
        p_resp = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Doc Holliday',
                'description': '',
                'sourced_notes': [
                    {
                        'note_type': 'fact',
                        'label': 'Occupation',
                        'date_context': '1880',
                        'text': 'Practiced dentistry briefly before moving west.',
                        'source_id': src_pub.id,
                        'citation_detail': 'p. 14',
                    },
                    {
                        'note_type': 'quote',
                        'label': 'Appearance',
                        'text': 'Thin as a lath and pale as death.',
                        'source_id': src_priv.id,
                        'citation_detail': 'folio 3v',
                    },
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(p_resp.status_code, 200)
        p_id = p_resp.json()['id']

        loc_resp = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'name': 'Fly Studio',
                'description': '',
                'sourced_notes': [
                    {
                        'note_type': 'fact',
                        'label': 'Architecture',
                        'date_context': '1881',
                        'text': 'Two-story wooden boarding house and photography gallery.',
                        'source_id': src_pub.id,
                        'citation_detail': 'col. 2',
                    },
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(loc_resp.status_code, 200)
        loc_id = loc_resp.json()['id']

        ev_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Fremont Street Confrontation',
                'start_date': '1881-10-26',
                'description': '',
                'timeline_ids': [tl.id],
                'person_ids': [p_id],
                'location_id': loc_id,
                'sourced_notes': [
                    {
                        'note_type': 'quote',
                        'label': 'Eyewitness Account',
                        'date_context': 'Oct 26, 1881',
                        'text': 'All stood within fifteen paces along Fremont Street.',
                        'source_id': src_pub.id,
                        'citation_detail': 'p. 1, col. 4',
                    },
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(ev_resp.status_code, 200)
        ev_id = ev_resp.json()['id']

        # Verify batch update: preserve ID, reorder, remove 2nd note
        p_detail = self.client.get(reverse('person_detail_json', args=[p_id])).json()['person']
        self.assertEqual(len(p_detail['sourced_notes']), 2)
        first_note_id = p_detail['sourced_notes'][0]['id']
        second_note_id = p_detail['sourced_notes'][1]['id']

        p_update = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'id': p_id,
                'name': 'Doc Holliday',
                'sourced_notes': [
                    {
                        'id': second_note_id,
                        'note_type': 'quote',
                        'label': 'Appearance',
                        'text': 'Thin as a lath and pale as death (revised).',
                        'source_id': src_priv.id,
                        'citation_detail': 'folio 3v',
                    },
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(p_update.status_code, 200)
        p_after = self.client.get(reverse('person_detail_json', args=[p_id])).json()['person']
        self.assertEqual([n['id'] for n in p_after['sourced_notes']], [second_note_id])
        self.assertIn('(revised)', p_after['sourced_notes'][0]['text'])
        self.assertFalse(SourcedNote.objects.filter(pk=first_note_id).exists())

        # Omitting sourced_notes preserves existing notes
        p_omit = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({'id': p_id, 'name': 'Doc Holliday'}),
            content_type='application/json',
        )
        self.assertEqual(p_omit.status_code, 200)
        self.assertEqual(Person.objects.get(pk=p_id).sourced_notes.count(), 1)

        # 2. Direct inline add/update/delete endpoints + collaborator permissions
        self.client.logout()
        self.assertEqual(
            self.client.post(
                reverse('save_sourced_note_json'),
                data=json.dumps({'entity_type': 'person', 'entity_id': p_id, 'text': 'Anon hack'}),
                content_type='application/json',
            ).status_code,
            403,
        )

        self.client.force_login(self.other_user)
        self.assertEqual(
            self.client.post(
                reverse('save_sourced_note_json'),
                data=json.dumps({'entity_type': 'person', 'entity_id': p_id, 'text': 'Unrelated staff hack'}),
                content_type='application/json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(reverse('delete_sourced_note_json', args=[second_note_id])).status_code,
            403,
        )

        self.client.force_login(viewer_user)
        self.assertEqual(
            self.client.post(
                reverse('save_sourced_note_json'),
                data=json.dumps({'entity_type': 'timelineevent', 'entity_id': ev_id, 'text': 'Viewer hack'}),
                content_type='application/json',
            ).status_code,
            403,
        )

        # Editor collaborator on tl can add/delete sourced notes on linked event & team-owned person/location
        self.client.force_login(editor_user)
        r_ed_ev = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev_id,
                'note_type': 'note',
                'label': 'Aftermath',
                'date_context': 'Nov 1881',
                'text': 'Hearing lasted a full month.',
                'source_id': src_pub.id,
                'citation_detail': 'p. 88',
            }),
            content_type='application/json',
        )
        self.assertEqual(r_ed_ev.status_code, 200)
        ed_note_id = r_ed_ev.json()['id']

        r_ed_p = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'person',
                'entity_id': p_id,
                'note_type': 'fact',
                'label': 'Residence',
                'text': 'Boarded near Fly Studio.',
                'source_id': src_pub.id,
            }),
            content_type='application/json',
        )
        self.assertEqual(r_ed_p.status_code, 200)
        ed_p_note_id = r_ed_p.json()['id']

        # Edit existing note inline, then delete it
        self.assertEqual(
            self.client.post(
                reverse('save_sourced_note_json'),
                data=json.dumps({
                    'id': ed_p_note_id,
                    'entity_type': 'person',
                    'entity_id': p_id,
                    'note_type': 'fact',
                    'label': 'Residence',
                    'text': 'Roomed at Mrs. Flys boarding house.',
                    'source_id': src_pub.id,
                }),
                content_type='application/json',
            ).status_code,
            200,
        )
        self.assertEqual(SourcedNote.objects.get(pk=ed_p_note_id).text, 'Roomed at Mrs. Flys boarding house.')
        self.assertEqual(self.client.post(reverse('delete_sourced_note_json', args=[ed_p_note_id])).status_code, 200)
        self.assertFalse(SourcedNote.objects.filter(pk=ed_p_note_id).exists())

        # 3. Serialization privacy & public source scrubbing
        self.client.logout()
        pub_p = self.client.get(reverse('person_detail_json', args=[p_id])).json()['person']
        self.assertEqual(len(pub_p['sourced_notes']), 1)
        self.assertIsNone(pub_p['sourced_notes'][0]['source'])
        self.assertIsNone(pub_p['sourced_notes'][0]['source_id'])

        pub_loc = self.client.get(reverse('location_detail_json', args=[loc_id])).json()['location']
        self.assertEqual(pub_loc['sourced_notes'][0]['source']['source_tier'], 'contemporary')
        self.assertEqual(pub_loc['sourced_notes'][0]['citation_detail'], 'col. 2')

        pub_evs = self.client.get(reverse('events_json'), {'timeline': [tl.id]}).json()['events']
        self.assertEqual(len(pub_evs), 1)
        self.assertEqual(len(pub_evs[0]['sourced_notes']), 2)

        # 4. Source detail cross-examination, Sources Library, Global Search & Markdown Export
        sd_resp = self.client.get(reverse('source_detail', args=[src_pub.id]))
        self.assertEqual(sd_resp.status_code, 200)
        self.assertContains(sd_resp, 'All stood within fifteen paces along Fremont Street.')
        self.assertContains(sd_resp, 'Two-story wooden boarding house and photography gallery.')
        self.assertContains(sd_resp, 'Attributed Statements &amp; Quotes')

        lib_resp = self.client.get(reverse('sources_library'))
        self.assertEqual(lib_resp.status_code, 200)
        self.assertContains(lib_resp, 'Fly Studio (Architecture, col. 2)')

        # Global search matches sourced_notes text and label, while excluding private entities for public
        Person.objects.filter(pk=p_id).update(is_private=True)
        gs_resp = self.client.get(reverse('global_search_json'), {'q': 'boarding'})
        self.assertEqual(gs_resp.status_code, 200)
        gs_data = gs_resp.json()['results']
        self.assertEqual([x['id'] for x in gs_data['locations']], [loc_id])
        gs_priv = self.client.get(reverse('global_search_json'), {'q': 'lath'}).json()['results']
        self.assertEqual(gs_priv['people'], [])
        Person.objects.filter(pk=p_id).update(is_private=False)

        md_resp = self.client.get(reverse('export_markdown'), {'timeline': [tl.id]})
        self.assertEqual(md_resp.status_code, 200)
        md_text = md_resp.content.decode('utf-8')
        self.assertIn('All stood within fifteen paces along Fremont Street.', md_text)
        self.assertIn('p. 1, col. 4', md_text)
        self.assertIn('Two-story wooden boarding house and photography gallery.', md_text)
        self.assertIn('Thin as a lath and pale as death (revised).', md_text)
        # Private diary source scrubbed from public Markdown export
        self.assertNotIn('Private Diary Excerpt', md_text)
        # Clean up extra event note check
        self.assertTrue(SourcedNote.objects.filter(pk=ed_note_id).exists())

    def test_tier1_inline_editor_parity_tags_field_sources_aliases_and_timelines(self):
        import json
        from django.contrib.auth import get_user_model
        from .models import LocationAlias, Source, Tag, TimelineCollaborator

        User = get_user_model()
        src1 = Source.objects.create(title='Parish Register', source_tier='primary', owner=self.staff_user)
        src2 = Source.objects.create(title='County Plat Map', source_tier='contemporary', owner=self.staff_user)
        tl_parent = Timeline.objects.create(name='Frontier Archive', owner=self.staff_user)

        editor_user = User.objects.create_user(username='t1_editor', password='pw', is_staff=False)
        viewer_user = User.objects.create_user(username='t1_viewer', password='pw', is_staff=False)
        TimelineCollaborator.objects.create(timeline=tl_parent, user=editor_user, role='editor', added_by=self.staff_user)
        TimelineCollaborator.objects.create(timeline=tl_parent, user=viewer_user, role='viewer', added_by=self.staff_user)

        # 1. save_tag_json: anon/viewer blocked (403), editor/staff allowed (200), duplicate rejected (400)
        self.client.logout()
        self.assertEqual(
            self.client.post(
                reverse('save_tag_json'),
                data=json.dumps({'name': 'AnonTag'}),
                content_type='application/json',
            ).status_code,
            403,
        )
        self.client.force_login(viewer_user)
        self.assertEqual(
            self.client.post(
                reverse('save_tag_json'),
                data=json.dumps({'name': 'ViewerTag'}),
                content_type='application/json',
            ).status_code,
            403,
        )
        self.client.force_login(editor_user)
        tag_resp = self.client.post(
            reverse('save_tag_json'),
            data=json.dumps({'name': 'Gunfight', 'color': '#DC2626'}),
            content_type='application/json',
        )
        self.assertEqual(tag_resp.status_code, 200)
        tag_data = tag_resp.json()['tag']
        self.assertEqual(tag_data['name'], 'Gunfight')
        self.assertEqual(tag_data['color'], '#DC2626')
        tag_id = tag_data['id']

        dup_resp = self.client.post(
            reverse('save_tag_json'),
            data=json.dumps({'name': 'gunfight'}),
            content_type='application/json',
        )
        self.assertEqual(dup_resp.status_code, 400)

        # 2. Per-field EntityCitation + tags + gender_custom + aliases across Person, Location, Event
        self.client.force_login(self.staff_user)
        loc_save = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'name': 'Tombstone',
                'coordinates': '31.7126, -110.0676',
                'established_date': '1879-03-05',
                'ceased_date': '1882-05-25',
                'citations': [
                    {'field_name': 'coordinates', 'source_id': src2.id, 'citation_detail': ''},
                    {'field_name': 'established_date', 'source_id': src1.id, 'citation_detail': ''},
                    {'field_name': 'ceased_date', 'source_id': src2.id, 'citation_detail': 'p. 9'},
                ],
                'tag_ids': [tag_id],
                'aliases': [
                    {'name': 'Goose Flats', 'valid_from': '1877-01-01', 'valid_to': '1879-03-04'},
                    {'name': 'Silver City West', 'valid_from': None, 'valid_to': None},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(loc_save.status_code, 200)
        loc_id = loc_save.json()['id']

        loc_detail = self.client.get(reverse('location_detail_json', args=[loc_id])).json()['location']
        self.assertEqual(loc_detail['tag_ids'], [tag_id])
        loc_cits = {c['field_name']: c for c in loc_detail['citations']}
        self.assertEqual(loc_cits['coordinates']['source_id'], src2.id)
        self.assertEqual(loc_cits['established_date']['source_id'], src1.id)
        self.assertEqual(loc_cits['ceased_date']['source_id'], src2.id)
        self.assertEqual(loc_cits['ceased_date']['citation_detail'], 'p. 9')
        self.assertEqual(len(loc_detail['aliases']), 2)
        first_alias_id = loc_detail['aliases'][0]['id']

        # Update aliases (keep 1 edited, remove 2nd), verify omitting citations/aliases preserves them
        loc_alias_update = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'id': loc_id,
                'name': 'Tombstone',
                'aliases': [
                    {'id': first_alias_id, 'name': 'Goose Flats Mining Camp', 'valid_from': '1877-01-01', 'valid_to': '1879-03-04'},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(loc_alias_update.status_code, 200)
        loc_after = self.client.get(reverse('location_detail_json', args=[loc_id])).json()['location']
        self.assertEqual(len(loc_after['aliases']), 1)
        self.assertEqual(loc_after['aliases'][0]['id'], first_alias_id)
        self.assertEqual(loc_after['aliases'][0]['name'], 'Goose Flats Mining Camp')
        # Omitted citations preserved
        self.assertEqual({c['field_name']: c['source_id'] for c in loc_after['citations']}['coordinates'], src2.id)

        # Quick-save without 'aliases' key preserves aliases
        self.assertEqual(
            self.client.post(
                reverse('save_location_json'),
                data=json.dumps({'id': loc_id, 'name': 'Tombstone'}),
                content_type='application/json',
            ).status_code,
            200,
        )
        self.assertEqual(LocationAlias.objects.filter(location_id=loc_id).count(), 1)

        # Person: gender_custom + all 5 per-field EntityCitation citations + tag_ids
        p_save = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Alex Sample',
                'gender': 'other',
                'gender_custom': 'Two-Spirit',
                'birth_date': '1850-01-02',
                'birth_location_id': loc_id,
                'death_date': '1890-06-07',
                'death_location_id': loc_id,
                'burial_location': 'Boot Hill',
                'citations': [
                    {'field_name': 'birth_date', 'source_id': src1.id, 'citation_detail': ''},
                    {'field_name': 'birth_location', 'source_id': src1.id, 'citation_detail': ''},
                    {'field_name': 'death_date', 'source_id': src2.id, 'citation_detail': ''},
                    {'field_name': 'death_location', 'source_id': src2.id, 'citation_detail': ''},
                    {'field_name': 'burial_location', 'source_id': src1.id, 'citation_detail': ''},
                ],
                'tag_ids': [tag_id],
            }),
            content_type='application/json',
        )
        self.assertEqual(p_save.status_code, 200)
        p_id = p_save.json()['id']
        p_detail = self.client.get(reverse('person_detail_json', args=[p_id])).json()['person']
        self.assertEqual(p_detail['gender'], 'other')
        self.assertEqual(p_detail['gender_custom'], 'Two-Spirit')
        p_cits = {c['field_name']: c['source_id'] for c in p_detail['citations']}
        self.assertEqual(p_cits['birth_date'], src1.id)
        self.assertEqual(p_cits['birth_location'], src1.id)
        self.assertEqual(p_cits['death_date'], src2.id)
        self.assertEqual(p_cits['death_location'], src2.id)
        self.assertEqual(p_cits['burial_location'], src1.id)
        self.assertEqual(p_detail['tag_ids'], [tag_id])

        # Event: tag_ids + all 4 per-field EntityCitation citations
        ev_save = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Survey Dispatch',
                'start_date': '1881-04-01',
                'end_date': '1881-04-03',
                'location_id': loc_id,
                'end_location_id': loc_id,
                'citations': [
                    {'field_name': 'start_date', 'source_id': src1.id, 'citation_detail': ''},
                    {'field_name': 'end_date', 'source_id': src2.id, 'citation_detail': ''},
                    {'field_name': 'location', 'source_id': src1.id, 'citation_detail': ''},
                    {'field_name': 'end_location', 'source_id': src2.id, 'citation_detail': ''},
                ],
                'timeline_ids': [tl_parent.id],
                'tag_ids': [tag_id],
            }),
            content_type='application/json',
        )
        self.assertEqual(ev_save.status_code, 200)
        ev_id = ev_save.json()['id']
        ev_detail = self.client.get(reverse('event_detail_json', args=[ev_id])).json()['event']
        self.assertEqual(ev_detail['tag_ids'], [tag_id])
        ev_cits = {c['field_name']: c['source_id'] for c in ev_detail['citations']}
        self.assertEqual(ev_cits['start_date'], src1.id)
        self.assertEqual(ev_cits['end_date'], src2.id)
        self.assertEqual(ev_cits['location'], src1.id)
        self.assertEqual(ev_cits['end_location'], src2.id)

        # 3. Timeline Settings Parity: create_timeline_json + save_timeline_json + index metadata privacy
        tl_create = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({
                'name': 'Cochise Sub-Timeline',
                'parent_id': tl_parent.id,
                'is_private': True,
                'needs_research': True,
                'description': 'Child timeline scope',
            }),
            content_type='application/json',
        )
        self.assertEqual(tl_create.status_code, 200)
        child_tl_data = tl_create.json()['timeline']
        child_tl_id = child_tl_data['id']
        self.assertEqual(child_tl_data['parent_id'], tl_parent.id)
        self.assertTrue(child_tl_data['is_private'])
        self.assertTrue(child_tl_data['needs_research'])

        # Self-parenting / cycle check rejected with 400
        self.assertEqual(
            self.client.post(
                reverse('save_timeline_json', args=[tl_parent.id]),
                data=json.dumps({'name': 'Frontier Archive', 'parent_id': tl_parent.id}),
                content_type='application/json',
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                reverse('save_timeline_json', args=[tl_parent.id]),
                data=json.dumps({'name': 'Frontier Archive', 'parent_id': child_tl_id}),
                content_type='application/json',
            ).status_code,
            400,
        )

        # Collaborator editor can edit notes/needs_research, CANNOT toggle owner's is_private (403)
        self.client.force_login(editor_user)
        self.assertEqual(
            self.client.post(
                reverse('save_timeline_json', args=[tl_parent.id]),
                data=json.dumps({'name': 'Frontier Archive', 'is_private': True}),
                content_type='application/json',
            ).status_code,
            403,
        )
        ed_tl_save = self.client.post(
            reverse('save_timeline_json', args=[tl_parent.id]),
            data=json.dumps({
                'name': 'Frontier Archive Updated',
                'needs_research': True,
                'sourced_notes': [
                    {'note_type': 'note', 'label': 'Researcher Note', 'text': 'Verify county plat folio', 'is_private': True},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(ed_tl_save.status_code, 200)
        self.assertTrue(ed_tl_save.json()['timeline']['needs_research'])
        self.assertEqual(ed_tl_save.json()['timeline']['sourced_notes'][0]['text'], 'Verify county plat folio')

        # Public visitor does NOT receive private sourced_notes in index timelines_meta_json
        self.client.logout()
        pub_idx = self.client.get(reverse('index'))
        pub_tls = {t['id']: t for t in pub_idx.context['timelines_meta']}
        self.assertEqual(pub_tls[tl_parent.id]['sourced_notes'], [])
        self.assertFalse(pub_tls[tl_parent.id]['needs_research'])

    def test_tier2_sources_attachments_research_questions_disputes_and_relationships(self):
        import json
        import tempfile
        from django.contrib.auth import get_user_model
        from django.core.files.uploadedfile import SimpleUploadedFile
        from django.test import override_settings
        from .models import Attachment, DisputedFact, PersonRelationship, ResearchQuestion, Source, Tag, TimelineCollaborator

        User = get_user_model()
        tl = Timeline.objects.create(name='Tier 2 Shared TL', owner=self.staff_user)
        tag = Tag.objects.create(name='Archival', color='#8B5CF6')
        p1 = Person.objects.create(name='Virgil Earp', owner=self.staff_user)
        p2 = Person.objects.create(name='Allie Earp', owner=self.staff_user)
        loc = Location.objects.create(name='Fremont St', owner=self.staff_user)
        ev = TimelineEvent.objects.create(title='Street Survey', start_date=date(1881, 10, 26), owner=self.staff_user, location=loc)
        ev.timelines.add(tl)
        ev.people.add(p1, p2)

        editor_user = User.objects.create_user(username='t2_editor', password='pw', is_staff=False)
        viewer_user = User.objects.create_user(username='t2_viewer', password='pw', is_staff=False)
        TimelineCollaborator.objects.create(timeline=tl, user=editor_user, role='editor', added_by=self.staff_user)
        TimelineCollaborator.objects.create(timeline=tl, user=viewer_user, role='viewer', added_by=self.staff_user)

        # 1. Source create with parent & privacy + edit + cycle guard + library/detail rendering
        self.client.force_login(self.staff_user)
        parent_src_resp = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({
                'title': 'Tombstone Epitaph Archive',
                'source_tier': 'contemporary',
                'is_private': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(parent_src_resp.status_code, 200)
        parent_src_id = parent_src_resp.json()['source']['id']

        child_src_resp = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({
                'title': 'Issue of Oct 27, 1881',
                'parent_id': parent_src_id,
                'source_tier': 'contemporary',
                'is_private': True,
                'needs_research': True,
                'sourced_notes': [
                    {'note_type': 'note', 'label': 'Researcher Note', 'text': 'Check page 2 microfilm', 'is_private': True},
                ],
                'tag_ids': [tag.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(child_src_resp.status_code, 200)
        child_src_id = child_src_resp.json()['source']['id']
        from django.contrib.contenttypes.models import ContentType
        from .models import EntityCitation
        EntityCitation.objects.create(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=ev.id,
            field_name='start_date',
            source_id=child_src_id,
            citation_detail='',
        )

        # Cycle check: cannot make parent_src a child of child_src
        self.assertEqual(
            self.client.post(
                reverse('save_source_json'),
                data=json.dumps({'id': parent_src_id, 'title': 'Tombstone Epitaph Archive', 'parent_id': child_src_id}),
                content_type='application/json',
            ).status_code,
            400,
        )

        # Edit child_src + fetch detail JSON
        upd_src_resp = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({
                'id': child_src_id,
                'title': 'Issue of Oct 27, 1881 (Morning)',
                'parent_id': parent_src_id,
                'source_tier': 'primary',
                'author': 'J. Clum',
                'is_private': True,
                'needs_research': False,
                'sourced_notes': [
                    {'note_type': 'note', 'label': 'Researcher Note', 'text': 'Verified scan', 'is_private': True},
                ],
                'tag_ids': [tag.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(upd_src_resp.status_code, 200)
        s_det = self.client.get(reverse('source_detail_json', args=[child_src_id])).json()['source']
        self.assertEqual(s_det['title'], 'Issue of Oct 27, 1881 (Morning)')
        self.assertEqual(s_det['parent_id'], parent_src_id)
        self.assertEqual(s_det['tag_ids'], [tag.id])
        self.assertFalse(s_det['needs_research'])
        self.assertEqual(s_det['sourced_notes'][0]['text'], 'Verified scan')

        # Editor collaborator on linked timeline can edit metadata, CANNOT flip owner's is_private (403)
        self.client.force_login(editor_user)
        self.assertEqual(
            self.client.post(
                reverse('save_source_json'),
                data=json.dumps({'id': child_src_id, 'title': 'Issue of Oct 27, 1881 (Morning)', 'is_private': False}),
                content_type='application/json',
            ).status_code,
            403,
        )
        lib_resp = self.client.get(reverse('sources_library'))
        self.assertContains(lib_resp, 'New Source')
        det_page = self.client.get(reverse('source_detail', args=[child_src_id]))
        self.assertContains(det_page, 'Edit Source')

        # 2. Attachments inline upload + cross-entity linking + conditional delete
        with tempfile.TemporaryDirectory() as tmp_media:
            with override_settings(MEDIA_ROOT=tmp_media):
                fake_pdf = SimpleUploadedFile('deposition.pdf', b'%PDF-1.4 test payload', content_type='application/pdf')
                up_resp = self.client.post(
                    reverse('save_attachment_json'),
                    data={
                        'entity_type': 'timelineevent',
                        'entity_id': str(ev.id),
                        'title': 'Coroner Deposition',
                        'file': fake_pdf,
                    },
                )
                self.assertEqual(up_resp.status_code, 200)
                att_id = up_resp.json()['attachment']['id']
                self.assertEqual(up_resp.json()['attachment']['type'], 'document')

                # Viewer blocked from uploading/linking/unlinking
                self.client.force_login(viewer_user)
                self.assertEqual(
                    self.client.post(
                        reverse('save_attachment_json'),
                        data=json.dumps({'entity_type': 'person', 'entity_id': p1.id, 'attachment_id': att_id}),
                        content_type='application/json',
                    ).status_code,
                    403,
                )

                # Editor links same attachment to Person and Source
                self.client.force_login(editor_user)
                self.assertEqual(
                    self.client.post(
                        reverse('save_attachment_json'),
                        data=json.dumps({'entity_type': 'person', 'entity_id': p1.id, 'attachment_id': att_id}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('save_attachment_json'),
                        data=json.dumps({'entity_type': 'source', 'entity_id': child_src_id, 'attachment_id': att_id}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )

                # Unlink from Person with delete_if_unused=True -> Attachment MUST remain because Event & Source still link it
                self.assertEqual(
                    self.client.post(
                        reverse('unlink_attachment_json', args=[att_id]),
                        data=json.dumps({'entity_type': 'person', 'entity_id': p1.id, 'delete_if_unused': True}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertTrue(Attachment.objects.filter(pk=att_id).exists())

                # Unlink from Event & Source -> now unreferenced, so delete_if_unused deletes it
                self.assertEqual(
                    self.client.post(
                        reverse('unlink_attachment_json', args=[att_id]),
                        data=json.dumps({'entity_type': 'timelineevent', 'entity_id': ev.id, 'delete_if_unused': True}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post(
                        reverse('unlink_attachment_json', args=[att_id]),
                        data=json.dumps({'entity_type': 'source', 'entity_id': child_src_id, 'delete_if_unused': True}),
                        content_type='application/json',
                    ).status_code,
                    200,
                )
                self.assertFalse(Attachment.objects.filter(pk=att_id).exists())

        # 3. Research Questions inline CRUD + privacy
        rq_resp = self.client.post(
            reverse('save_research_question_json'),
            data=json.dumps({
                'entity_type': 'person',
                'entity_id': p1.id,
                'question': 'Did Virgil hold federal deputy marshal credentials in Oct 1881?',
                'priority': 'high',
                'status': 'open',
            }),
            content_type='application/json',
        )
        self.assertEqual(rq_resp.status_code, 200)
        rq_id = rq_resp.json()['id']

        # Update with answer & mark answered
        self.assertEqual(
            self.client.post(
                reverse('save_research_question_json'),
                data=json.dumps({
                    'id': rq_id,
                    'entity_type': 'person',
                    'entity_id': p1.id,
                    'question': 'Did Virgil hold federal deputy marshal credentials in Oct 1881?',
                    'answer': 'Confirmed via Crawley Dake letterbook.',
                    'priority': 'high',
                    'status': 'answered',
                }),
                content_type='application/json',
            ).status_code,
            200,
        )
        p_det = self.client.get(reverse('person_detail_json', args=[p1.id])).json()['person']
        self.assertEqual(len(p_det['research_questions']), 1)
        self.assertEqual(p_det['research_questions'][0]['status'], 'answered')

        # Public sees NO research questions
        self.client.logout()
        self.assertEqual(self.client.get(reverse('person_detail_json', args=[p1.id])).json()['person']['research_questions'], [])

        # Viewer cannot delete question (403); editor can delete (200)
        self.client.force_login(viewer_user)
        self.assertEqual(self.client.post(reverse('delete_research_question_json', args=[rq_id])).status_code, 403)
        self.client.force_login(editor_user)
        self.assertEqual(self.client.post(reverse('delete_research_question_json', args=[rq_id])).status_code, 200)
        self.assertFalse(ResearchQuestion.objects.filter(pk=rq_id).exists())

        # 4. DisputedFact edit + resolve/reopen toggle + serialization on events_json & detail
        df_resp = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'field_name': 'location',
                'alternative_value': 'Vacant lot next to Fly Studio',
                'source_id': child_src_id,
            }),
            content_type='application/json',
        )
        self.assertEqual(df_resp.status_code, 200)
        df_id = df_resp.json()['id']

        self.assertEqual(
            self.client.post(
                reverse('save_disputed_fact_json'),
                data=json.dumps({
                    'id': df_id,
                    'field_name': 'location',
                    'alternative_value': 'Lot 2, Block 17 along Fremont',
                    'source_id': child_src_id,
                    'notes': 'Matches 1882 Sanborn plat',
                }),
                content_type='application/json',
            ).status_code,
            200,
        )
        self.assertEqual(DisputedFact.objects.get(pk=df_id).alternative_value, 'Lot 2, Block 17 along Fremont')

        # Mark resolved -> moves from active disputed_facts to resolved_disputed_facts
        tog1 = self.client.post(reverse('toggle_disputed_fact_resolved_json', args=[df_id]))
        self.assertEqual(tog1.status_code, 200)
        self.assertTrue(tog1.json()['is_resolved'])
        ev_data = self.client.get(reverse('events_json'), {'timeline': [tl.id]}).json()['events'][0]
        self.assertEqual(ev_data['disputed_facts'], {})
        self.assertEqual(len(ev_data['resolved_disputed_facts']), 1)

        # Reopen -> returns to active disputed_facts
        tog2 = self.client.post(reverse('toggle_disputed_fact_resolved_json', args=[df_id]))
        self.assertEqual(tog2.status_code, 200)
        self.assertFalse(tog2.json()['is_resolved'])

        # 5. PersonRelationship create with fuzzy dates + edit from both sides
        rel_create = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': p1.id,
                'to_person_id': p2.id,
                'relationship_type': 'spouse',
                'start_date': '1880-06-01',
                'start_date_precision': 'circa',
                'start_date_granularity': 'year',
                'source_id': child_src_id,
                'notes': 'Common-law marriage',
            }),
            content_type='application/json',
        )
        self.assertEqual(rel_create.status_code, 200)
        rel_id = rel_create.json()['id']

        # Edit from p2's side (reciprocal row now exists directly on p2)
        p2_det = self.client.get(reverse('person_detail_json', args=[p2.id])).json()['person']
        inv_rel = next(r for r in p2_det['relationships'] if r['to_person_id'] == p1.id and r['type'] == 'spouse')
        self.assertTrue(inv_rel['is_from_self'])
        self.assertEqual(inv_rel['raw_type'], 'spouse')

        rel_edit_inv = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'id': rel_id,
                'edit_from_inverse': True,
                'from_person_id': p2.id,
                'to_person_id': p1.id,
                'relationship_type': 'spouse',
                'start_date': '1880-06-01',
                'start_date_precision': 'circa',
                'start_date_granularity': 'month',
                'end_date': '1905-10-19',
                'end_date_precision': 'exact',
                'end_date_granularity': 'day',
                'source_id': child_src_id,
                'notes': 'Married until Virgil died',
            }),
            content_type='application/json',
        )
        self.assertEqual(rel_edit_inv.status_code, 200)
        rel_obj = PersonRelationship.objects.get(pk=rel_id)
        self.assertEqual(rel_obj.from_person_id, p1.id)
        self.assertEqual(rel_obj.to_person_id, p2.id)
        self.assertEqual(rel_obj.start_date_granularity, 'month')
        self.assertEqual(rel_obj.end_date.isoformat(), '1905-10-19')
        self.assertEqual(rel_obj.notes, 'Married until Virgil died')

    def test_tier3_inline_entity_deletes_quick_create_event_and_story_parity(self):
        import json
        from django.contrib.auth import get_user_model
        from .models import Source, Story, Tag, TimelineCollaborator

        User = get_user_model()
        tl_owned = Timeline.objects.create(name='Tier 3 Owned TL', owner=self.staff_user)
        tl_del = Timeline.objects.create(name='Tier 3 Disposable TL', owner=self.staff_user)
        editor_user = User.objects.create_user(username='t3_editor', password='pw', is_staff=False)
        viewer_user = User.objects.create_user(username='t3_viewer', password='pw', is_staff=False)
        TimelineCollaborator.objects.create(timeline=tl_owned, user=editor_user, role='editor', added_by=self.staff_user)
        TimelineCollaborator.objects.create(timeline=tl_owned, user=viewer_user, role='viewer', added_by=self.staff_user)

        person = Person.objects.create(name='Frank McLaury', owner=self.staff_user)
        loc = Location.objects.create(name='Fly Photo Studio', owner=self.staff_user)
        src = Source.objects.create(title='Nugget Clipping', owner=self.staff_user)
        tag = Tag.objects.create(name='Stagecoach', color='#10B981')

        # 1. Quick-create event returns display name "Title (Year)"
        self.client.force_login(editor_user)
        qc_ev_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Stagecoach Ambush',
                'start_date': '1881-03-15',
                'timeline_ids': [tl_owned.id],
                'location_id': loc.id,
            }),
            content_type='application/json',
        )
        self.assertEqual(qc_ev_resp.status_code, 200)
        qc_ev_data = qc_ev_resp.json()
        self.assertEqual(qc_ev_data['name'], 'Stagecoach Ambush (1881)')
        ev_id = qc_ev_data['id']

        # 2. Story Builder parity: needs_research + private SourcedNote + tag + timeline
        story_resp = self.client.post(
            reverse('save_story_json'),
            data=json.dumps({
                'title': 'Fremont Street Leadup',
                'timeline_id': tl_owned.id,
                'needs_research': True,
                'sourced_notes': [
                    {'note_type': 'note', 'label': 'Researcher Note', 'text': 'Confirm telegraph dispatch time.', 'is_private': True},
                ],
                'tag_ids': [tag.id],
                'steps': [{'event_id': ev_id, 'heading': 'Opening', 'narrative': 'First stop.'}],
            }),
            content_type='application/json',
        )
        self.assertEqual(story_resp.status_code, 200)
        story_json = story_resp.json()['story']
        self.assertTrue(story_json['needs_research'])
        self.assertEqual(story_json['sourced_notes'][0]['text'], 'Confirm telegraph dispatch time.')
        story_id = story_json['id']

        story_det = self.client.get(reverse('story_edit_detail_json', args=[story_id])).json()['story']
        self.assertTrue(story_det['needs_research'])
        self.assertEqual(story_det['sourced_notes'][0]['text'], 'Confirm telegraph dispatch time.')
        self.assertEqual(story_det['tag_ids'], [tag.id])

        upd_story = self.client.post(
            reverse('save_story_json'),
            data=json.dumps({
                'id': story_id,
                'title': 'Fremont Street Leadup',
                'timeline_id': tl_owned.id,
                'needs_research': False,
                'sourced_notes': [
                    {'note_type': 'note', 'label': 'Researcher Note', 'text': 'Dispatch verified.', 'is_private': True},
                ],
                'tag_ids': [tag.id],
                'steps': [{'event_id': ev_id, 'heading': 'Opening', 'narrative': 'Verified stop.'}],
            }),
            content_type='application/json',
        )
        self.assertEqual(upd_story.status_code, 200)
        self.assertFalse(upd_story.json()['story']['needs_research'])
        self.assertEqual(upd_story.json()['story']['sourced_notes'][0]['text'], 'Dispatch verified.')
        Story.objects.get(pk=story_id).delete()

        # 3. Detail JSON exposes can_delete accurately & delete endpoints enforce can_delete_entity
        self.assertTrue(self.client.get(reverse('event_detail_json', args=[ev_id])).json()['event']['can_delete'])
        self.assertFalse(self.client.get(reverse('person_detail_json', args=[person.id])).json()['person']['can_delete'])
        self.assertFalse(self.client.get(reverse('location_detail_json', args=[loc.id])).json()['location']['can_delete'])
        self.assertFalse(self.client.get(reverse('source_detail_json', args=[src.id])).json()['source']['can_delete'])

        # Editor collaborator cannot delete someone else's Person/Location/Source/Timeline
        self.assertEqual(self.client.post(reverse('delete_person_json', args=[person.id])).status_code, 403)
        self.assertEqual(self.client.post(reverse('delete_location_json', args=[loc.id])).status_code, 403)
        self.assertEqual(self.client.post(reverse('delete_source_json', args=[src.id])).status_code, 403)
        self.assertEqual(self.client.post(reverse('delete_timeline_json', args=[tl_owned.id])).status_code, 403)

        # GET rejected with 405
        self.assertEqual(self.client.get(reverse('delete_event_json', args=[ev_id])).status_code, 405)

        # Collaborator editor CAN delete event on their shared timeline
        self.assertEqual(self.client.post(reverse('delete_event_json', args=[ev_id])).status_code, 200)
        self.assertFalse(TimelineEvent.objects.filter(pk=ev_id).exists())

        # Viewer cannot delete
        ev_staff = TimelineEvent.objects.create(title='Staff Protected', start_date=date(1881, 10, 26), owner=self.staff_user)
        ev_staff.timelines.add(tl_owned)
        self.client.force_login(viewer_user)
        self.assertFalse(self.client.get(reverse('event_detail_json', args=[ev_staff.id])).json()['event']['can_delete'])
        self.assertEqual(self.client.post(reverse('delete_event_json', args=[ev_staff.id])).status_code, 403)

        # Owner / global researcher sees can_delete=True and can delete Person/Location/Source/Timeline/Event
        self.client.force_login(self.staff_user)
        self.assertTrue(self.client.get(reverse('person_detail_json', args=[person.id])).json()['person']['can_delete'])
        self.assertTrue(self.client.get(reverse('location_detail_json', args=[loc.id])).json()['location']['can_delete'])
        self.assertTrue(self.client.get(reverse('source_detail_json', args=[src.id])).json()['source']['can_delete'])

        self.assertEqual(self.client.post(reverse('delete_person_json', args=[person.id])).status_code, 200)
        self.assertEqual(self.client.post(reverse('delete_location_json', args=[loc.id])).status_code, 200)
        self.assertEqual(self.client.post(reverse('delete_source_json', args=[src.id])).status_code, 200)
        self.assertEqual(self.client.post(reverse('delete_timeline_json', args=[tl_del.id])).status_code, 200)
        self.assertEqual(self.client.post(reverse('delete_event_json', args=[ev_staff.id])).status_code, 200)

        self.assertFalse(Person.objects.filter(pk=person.id).exists())
        self.assertFalse(Location.objects.filter(pk=loc.id).exists())
        self.assertFalse(Source.objects.filter(pk=src.id).exists())
        self.assertFalse(Timeline.objects.filter(pk=tl_del.id).exists())
        self.assertFalse(TimelineEvent.objects.filter(pk=ev_staff.id).exists())

    def test_blank_parchment_map_canvas_basemaps(self):
        import json
        from .serializers import serialize_timeline

        self.client.force_login(self.staff_user)

        # 1. Create a timeline with Parchment Canvas basemap
        resp = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({
                'name': 'Sword Coast Campaign',
                'map_basemap': 'parchment',
                'description': 'Non-Earth parchment canvas timeline.',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        tl_data = resp.json()['timeline']
        self.assertEqual(tl_data['map_basemap'], 'parchment')
        tl_id = tl_data['id']

        tl = Timeline.objects.get(pk=tl_id)
        self.assertEqual(tl.map_basemap, 'parchment')
        self.assertEqual(serialize_timeline(tl)['map_basemap'], 'parchment')

        # 2. Switch across all valid canvas choices
        for bm in ('ocean', 'dark_canvas', 'blank', 'default'):
            up = self.client.post(
                reverse('save_timeline_json', args=[tl_id]),
                data=json.dumps({'name': tl.name, 'map_basemap': bm}),
                content_type='application/json',
            )
            self.assertEqual(up.status_code, 200)
            self.assertEqual(up.json()['timeline']['map_basemap'], bm)

        # Save parchment for index exposure verification
        self.client.post(
            reverse('save_timeline_json', args=[tl_id]),
            data=json.dumps({'name': tl.name, 'map_basemap': 'parchment'}),
            content_type='application/json',
        )

        # 3. Invalid map_basemap choice rejected cleanly with 400
        bad_create = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({'name': 'Invalid Basemap', 'map_basemap': 'not_a_real_canvas'}),
            content_type='application/json',
        )
        self.assertEqual(bad_create.status_code, 400)
        bad_save = self.client.post(
            reverse('save_timeline_json', args=[tl_id]),
            data=json.dumps({'name': tl.name, 'map_basemap': 'bogus'}),
            content_type='application/json',
        )
        self.assertEqual(bad_save.status_code, 400)

        # 4. index() includes map_basemap inside timelines_meta_json
        idx = self.client.get(reverse('index'))
        self.assertEqual(idx.status_code, 200)
        meta_by_id = {m['id']: m for m in idx.context['timelines_meta']}
        self.assertEqual(meta_by_id[tl_id]['map_basemap'], 'parchment')

    def test_bce_dates_and_custom_calendar_skin(self):
        import json
        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image
        import io
        from .dates import (
            astro_to_jdn,
            compute_age_jdn,
            format_historical_date,
            jdn_to_astro,
            jdn_to_iso,
            parse_historical_date,
            CALENDAR_PRESETS,
        )
        from .serializers import serialize_timeline

        # 1. Astronomical JDN invariants across BCE, Year 0 (1 BCE), CE, and far future
        for yr in (-10000, -752, -43, -1, 0, 1, 44, 1582, 1881, 12000):
            for mo, dy in ((1, 1), (2, 28), (3, 1), (12, 31)):
                self.assertEqual(jdn_to_astro(astro_to_jdn(yr, mo, dy)), (yr, mo, dy))
        self.assertEqual(jdn_to_astro(astro_to_jdn(0, 2, 29)), (0, 2, 29))
        self.assertEqual(astro_to_jdn(1, 1, 1) - astro_to_jdn(0, 12, 31), 1)

        # 2. Parsing & formatting BCE/CE + cross-era age math
        jdn_ides, g_ides = parse_historical_date('March 15, 44 BCE')
        self.assertEqual(g_ides, 'day')
        self.assertEqual(jdn_to_iso(jdn_ides), '-0043-03-15')
        self.assertEqual(format_historical_date(jdn_ides, 'exact', g_ides), 'March 15, 44 BCE')
        self.assertEqual(format_historical_date(jdn_ides, 'decade', 'day'), '40s BCE')

        jdn_y1_bce, _ = parse_historical_date('0000-01-01')
        self.assertEqual(format_historical_date(jdn_y1_bce, 'exact', 'day'), 'January 1, 1 BCE')

        jdn_b_caesar, _ = parse_historical_date('July 12, 100 BCE')
        self.assertEqual(compute_age_jdn(jdn_b_caesar, jdn_ides), 55)
        jdn_b10_bce, _ = parse_historical_date('March 15, 10 BCE')
        jdn_10_ce, _ = parse_historical_date('March 15, 10 CE')
        self.assertEqual(compute_age_jdn(jdn_b10_bce, jdn_10_ce), 19)

        # 3. End-to-end API flow with BCE Timeline, People, Location + Aliases, Events, Relationship, MapOverlay
        self.client.force_login(self.staff_user)
        tl_resp = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({
                'name': 'Ancient Rome & Republic',
                'calendar_config': CALENDAR_PRESETS['bc_ad'],
            }),
            content_type='application/json',
        )
        self.assertEqual(tl_resp.status_code, 200)
        tl_id = tl_resp.json()['timeline']['id']

        loc_resp = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'name': 'Rome',
                'coordinates': '41.9028, 12.4964',
                'established_date': 'April 21, 753 BCE',
                'aliases': [
                    {'name': 'Roma Quadrata', 'valid_from': '753 BCE', 'valid_to': '510 BCE'},
                    {'name': 'Urbs Roma', 'valid_from': '509 BCE', 'valid_to': '27 BCE'},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(loc_resp.status_code, 200)
        loc_id = loc_resp.json()['id']

        caesar_resp = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Julius Caesar',
                'birth_date': 'July 12, 100 BCE',
                'birth_location_id': loc_id,
                'death_date': 'March 15, 44 BCE',
                'death_location_id': loc_id,
            }),
            content_type='application/json',
        )
        self.assertEqual(caesar_resp.status_code, 200)
        caesar_id = caesar_resp.json()['id']

        brutus_resp = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Marcus Junius Brutus',
                'birth_date': '85 BCE',
                'death_date': '42 BCE',
            }),
            content_type='application/json',
        )
        self.assertEqual(brutus_resp.status_code, 200)
        brutus_id = brutus_resp.json()['id']

        rel_resp = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': caesar_id,
                'to_person_id': brutus_id,
                'relationship_type': 'ally',
                'start_date': '46 BCE',
                'end_date': 'March 15, 44 BCE',
            }),
            content_type='application/json',
        )
        self.assertEqual(rel_resp.status_code, 200)

        ev_found_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Founding of Rome',
                'start_date': '-0752-04-21',
                'timeline_ids': [tl_id],
                'location_id': loc_id,
            }),
            content_type='application/json',
        )
        self.assertEqual(ev_found_resp.status_code, 200)
        self.assertEqual(ev_found_resp.json()['name'], 'Founding of Rome (753 BC)')

        ev_ides_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Assassination of Julius Caesar',
                'start_date': 'March 15, 44 BCE',
                'timeline_ids': [tl_id],
                'location_id': loc_id,
                'person_ids': [caesar_id, brutus_id],
            }),
            content_type='application/json',
        )
        self.assertEqual(ev_ides_resp.status_code, 200)
        ev_ides_id = ev_ides_resp.json()['id']
        ev_ides_obj = TimelineEvent.objects.get(pk=ev_ides_id)
        self.assertIsNone(ev_ides_obj.start_date)
        self.assertEqual(ev_ides_obj.start_date_jdn, jdn_ides)

        # Chronological ordering across BCE + Year 0 + CE in bulk_save & events_json
        bulk_resp = self.client.post(
            reverse('bulk_save_events_json'),
            data=json.dumps({
                'timeline_ids': [tl_id],
                'rows': [
                    {'title': 'Crossing the Rubicon', 'start_date': 'January 10, 49 BCE', 'location_id': loc_id},
                    {'title': 'Year One BCE Marker', 'start_date': '0000-06-01'},
                    {'title': 'Augustan Settlement', 'start_date': '0014-08-19'},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(bulk_resp.status_code, 200)

        ev_list_resp = self.client.get(reverse('events_json'), {'timeline': [tl_id]})
        self.assertEqual(ev_list_resp.status_code, 200)
        titles = [e['event_title'] for e in ev_list_resp.json()['events']]
        self.assertEqual(titles, [
            'Founding of Rome',
            'Crossing the Rubicon',
            'Assassination of Julius Caesar',
            'Year One BCE Marker',
            'Augustan Settlement',
        ])

        # editor_options_json must not crash on start_date=None BCE events
        opts_resp = self.client.get(reverse('editor_options_json'))
        self.assertEqual(opts_resp.status_code, 200)
        opt_names = {e['id']: e['name'] for e in opts_resp.json()['events']}
        self.assertEqual(opt_names[ev_ides_id], 'Assassination of Julius Caesar (44 BCE)')

        # MapOverlay with BCE map_date
        buf = io.BytesIO()
        Image.new('RGB', (16, 16), color='tan').save(buf, format='PNG')
        buf.seek(0)
        ov_resp = self.client.post(
            reverse('save_map_overlay_json'),
            {
                'payload': json.dumps({
                    'timeline_id': tl_id,
                    'title': 'Republican Rome Sketch',
                    'map_date': '44 BCE',
                    'corners': {'tl': [41.92, 12.46], 'tr': [41.92, 12.52], 'bl': [41.88, 12.46]},
                }),
                'image': SimpleUploadedFile('rome.png', buf.read(), content_type='image/png'),
            },
        )
        self.assertEqual(ov_resp.status_code, 200)
        self.assertEqual(ov_resp.json()['overlay']['map_date'], '-0043-01-01')

        # 4. timeslice_json on March 15, 44 BCE (-0043-03-15)
        snap_resp = self.client.get(reverse('timeslice_json'), {'timeline': [tl_id], 'date': '-0043-03-15'})
        self.assertEqual(snap_resp.status_code, 200)
        snap = snap_resp.json()
        self.assertEqual(snap['date'], '-0043-03-15')
        alive_by_id = {p['id']: p for p in snap['people']}
        self.assertEqual(alive_by_id[caesar_id]['age'], 55)
        loc_by_id = {l['id']: l for l in snap['locations']}
        self.assertEqual(loc_by_id[loc_id]['period_name'], 'Urbs Roma')
        self.assertTrue(any(e['id'] == ev_ides_id and e['diff_days'] == 0 for e in snap['events']))

        # 5. Custom Calendar Skin (Harptos / Dalereckoning + custom eras + year_offset) + Exports
        custom_cfg = {
            'enabled': True,
            'preset': 'custom',
            'name': 'Dalereckoning',
            'year_offset': 100,
            'hide_zero_year': True,
            'bce_label': 'BDR',
            'ce_label': 'DR',
            'show_ce_label': True,
            'months': [
                'Hammer', 'Alturiak', 'Ches', 'Tarsakh', 'Mirtul', 'Kythorn',
                'Flamerule', 'Eleasis', 'Eleint', 'Marpenoth', 'Uktar', 'Nightal',
            ],
            'eras': [],
        }
        save_cc_resp = self.client.post(
            reverse('save_timeline_json', args=[tl_id]),
            data=json.dumps({
                'name': 'Forgotten Realms Chronicle',
                'calendar_config': custom_cfg,
            }),
            content_type='application/json',
        )
        self.assertEqual(save_cc_resp.status_code, 200)
        self.assertTrue(save_cc_resp.json()['timeline']['calendar_config']['enabled'])
        tl_obj = Timeline.objects.get(pk=tl_id)
        self.assertEqual(serialize_timeline(tl_obj)['calendar_config']['name'], 'Dalereckoning')

        idx = self.client.get(reverse('index'))
        self.assertEqual(idx.status_code, 200)
        meta_by_id = {m['id']: m for m in idx.context['timelines_meta']}
        self.assertEqual(meta_by_id[tl_id]['calendar_config']['months'][2], 'Ches')

        # Event on astro 1400-03-15 -> display with offset 100 & month Ches = "Ches 15, 1500 DR"
        dr_ev_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Fall of Castle Cormanthor',
                'start_date': '15 Ches 1500 DR',
                'timeline_ids': [tl_id],
            }),
            content_type='application/json',
        )
        self.assertEqual(dr_ev_resp.status_code, 200)
        self.assertEqual(dr_ev_resp.json()['name'], 'Fall of Castle Cormanthor (1500 DR)')

        md_resp = self.client.get(reverse('export_markdown'), {'timeline': [tl_id]})
        self.assertEqual(md_resp.status_code, 200)
        md_text = md_resp.content.decode('utf-8')
        self.assertIn('Ches 15, 1500 DR', md_text)
        self.assertIn('Ches 15, 57 DR', md_text)  # -43 + 100 = 57 DR (March 15, 44 BCE)

        pdf_resp = self.client.get(reverse('export_pdf'), {'timeline': [tl_id]})
        self.assertEqual(pdf_resp.status_code, 200)
        pdf_bytes = b''.join(pdf_resp.streaming_content)
        self.assertTrue(pdf_bytes.startswith(b'%PDF'))

    def test_map_overlays_sorted_by_year_then_natural_title(self):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapOverlay

        self.client.force_login(self.staff_user)
        tl = Timeline.objects.create(name='Bisbee Maps', owner=self.staff_user)

        def make_ov(title, year_val, z_order=0):
            buf = io.BytesIO()
            Image.new('RGB', (8, 8), color='beige').save(buf, format='PNG')
            ov = MapOverlay(
                title=title,
                timeline=tl,
                z_order=z_order,
                owner=self.staff_user,
                map_date_granularity='year',
                corners={'tl': [31.45, -109.95], 'tr': [31.45, -109.90], 'bl': [31.40, -109.95]},
                image=SimpleUploadedFile(f'{title}.png', buf.getvalue(), content_type='image/png'),
            )
            if year_val is not None:
                ov.map_date = date(year_val, 1, 1)
            ov.save()
            return ov

        make_ov('Bisbee Sanborn - 10', 1901, z_order=1)
        make_ov('Bisbee - Erie', 1901, z_order=9)
        make_ov('Bisbee Sanborn - 3', 1901, z_order=5)
        make_ov('Bisbee Sanborn - 10', 1908, z_order=0)
        make_ov('Undated Survey', None, z_order=0)
        make_ov('Bisbee - Erie', 1906, z_order=2)
        make_ov('Bisbee Sanborn - 3', 1904, z_order=3)

        resp = self.client.get(reverse('map_overlays_json'), {'timeline': [tl.id]})
        self.assertEqual(resp.status_code, 200)
        got = [(o['map_date'][:4] if o['map_date'] else None, o['title']) for o in resp.json()['overlays']]
        expected = [
            ('1901', 'Bisbee - Erie'),
            ('1901', 'Bisbee Sanborn - 3'),
            ('1901', 'Bisbee Sanborn - 10'),
            ('1904', 'Bisbee Sanborn - 3'),
            ('1906', 'Bisbee - Erie'),
            ('1908', 'Bisbee Sanborn - 10'),
            (None, 'Undated Survey'),
        ]
        self.assertEqual(got, expected)

        opts_resp = self.client.get(reverse('editor_options_json'))
        self.assertEqual(opts_resp.status_code, 200)
        opt_names = [o['name'] for o in opts_resp.json()['map_overlays']]
        self.assertEqual(opt_names, [
            'Bisbee - Erie (1901)',
            'Bisbee Sanborn - 3 (1901)',
            'Bisbee Sanborn - 10 (1901)',
            'Bisbee Sanborn - 3 (1904)',
            'Bisbee - Erie (1906)',
            'Bisbee Sanborn - 10 (1908)',
            'Undated Survey',
        ])

    def test_map_overlay_folder_path_normalization(self):
        import io
        import json
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapOverlay

        self.client.force_login(self.staff_user)
        tl = Timeline.objects.create(name='Bisbee Maps', owner=self.staff_user)

        buf = io.BytesIO()
        Image.new('RGB', (8, 8), color='beige').save(buf, format='PNG')
        ov = MapOverlay(
            title='Sheet 1',
            timeline=tl,
            owner=self.staff_user,
            folder_path=' /Bisbee// 1902 / ',
            corners={'tl': [31.45, -109.95], 'tr': [31.45, -109.90], 'bl': [31.40, -109.95]},
            image=SimpleUploadedFile('sheet1.png', buf.getvalue(), content_type='image/png'),
        )
        ov.full_clean()
        self.assertEqual(ov.folder_path, 'Bisbee/1902')
        ov.folder_path = '///'
        ov.save()
        ov.refresh_from_db()
        self.assertEqual(ov.folder_path, '')

        buf2 = io.BytesIO()
        Image.new('RGB', (8, 8), color='tan').save(buf2, format='PNG')
        resp = self.client.post(
            reverse('save_map_overlay_json'),
            data={
                'payload': json.dumps({
                    'title': 'Sheet 2',
                    'timeline_id': tl.id,
                    'folder_path': '//Bisbee\\1906//',
                    'corners': {'tl': [31.45, -109.95], 'tr': [31.45, -109.90], 'bl': [31.40, -109.95]},
                }),
                'image': SimpleUploadedFile('sheet2.png', buf2.getvalue(), content_type='image/png'),
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['overlay']['folder_path'], 'Bisbee/1906')

        list_resp = self.client.get(reverse('map_overlays_json'), {'timeline': [tl.id]})
        self.assertEqual(list_resp.status_code, 200)
        by_title = {o['title']: o for o in list_resp.json()['overlays']}
        self.assertEqual(by_title['Sheet 1']['folder_path'], '')
        self.assertEqual(by_title['Sheet 2']['folder_path'], 'Bisbee/1906')

    def test_map_overlay_bulk_move_endpoint_permissions_and_persistence(self):
        import io
        import json
        from PIL import Image
        from django.core.cache import cache
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapOverlay

        tl = Timeline.objects.create(name='Tombstone Maps', owner=self.staff_user)

        def make_ov(title, owner_user):
            buf = io.BytesIO()
            Image.new('RGB', (8, 8), color='ivory').save(buf, format='PNG')
            return MapOverlay.objects.create(
                title=title,
                timeline=tl,
                owner=owner_user,
                folder_path='Old/Path',
                corners={'tl': [31.72, -110.07], 'tr': [31.72, -110.05], 'bl': [31.70, -110.07]},
                image=SimpleUploadedFile(f'{title}.png', buf.getvalue(), content_type='image/png'),
            )

        ov1 = make_ov('Tombstone 1882 Sheet 1', self.staff_user)
        ov2 = make_ov('Tombstone 1882 Sheet 2', self.staff_user)
        other_ov = make_ov('Other User Sheet', self.other_user)
        orig_img_name = ov1.image.name
        orig_corners = dict(ov1.corners)

        # GET rejected
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get(reverse('move_map_overlays_json')).status_code, 405)

        # Unauthenticated / non-editor rejected
        self.client.logout()
        self.assertEqual(
            self.client.post(
                reverse('move_map_overlays_json'),
                data=json.dumps({'overlay_ids': [ov1.id], 'folder_path': 'Tombstone/1882'}),
                content_type='application/json',
            ).status_code,
            403,
        )

        # Non-staff user without edit permission on staff_user's overlay is rejected atomically
        self.client.force_login(self.other_user)
        deny_resp = self.client.post(
            reverse('move_map_overlays_json'),
            data=json.dumps({'overlay_ids': [ov1.id, other_ov.id], 'folder_path': 'Tombstone/1882'}),
            content_type='application/json',
        )
        self.assertEqual(deny_resp.status_code, 403)
        other_ov.refresh_from_db()
        self.assertEqual(other_ov.folder_path, 'Old/Path')

        # Staff user: empty overlay_ids -> 400
        self.client.force_login(self.staff_user)
        self.assertEqual(
            self.client.post(
                reverse('move_map_overlays_json'),
                data=json.dumps({'overlay_ids': [], 'folder_path': 'Tombstone'}),
                content_type='application/json',
            ).status_code,
            400,
        )

        # Staff user: bulk move preserves image & corners and clears cache
        cache.set('overlay_drawer_sentinel', '1', 60)
        resp = self.client.post(
            reverse('move_map_overlays_json'),
            data=json.dumps({'overlay_ids': [ov1.id, ov2.id], 'folder_path': '/Tombstone//1882/'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body['moved_count'], 2)
        self.assertEqual(body['folder_path'], 'Tombstone/1882')
        self.assertIsNone(cache.get('overlay_drawer_sentinel'))

        ov1.refresh_from_db()
        ov2.refresh_from_db()
        self.assertEqual(ov1.folder_path, 'Tombstone/1882')
        self.assertEqual(ov2.folder_path, 'Tombstone/1882')
        self.assertEqual(ov1.image.name, orig_img_name)
        self.assertEqual(ov1.corners, orig_corners)

        # Single move back to unfiled ("")
        resp2 = self.client.post(
            reverse('move_map_overlays_json'),
            data=json.dumps({'overlay_ids': [ov1.id], 'folder_path': '  '}),
            content_type='application/json',
        )
        self.assertEqual(resp2.status_code, 200)
        ov1.refresh_from_db()
        self.assertEqual(ov1.folder_path, '')

    def test_map_overlay_folder_path_v2_interchange_roundtrip(self):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle
        from .models import MapOverlay

        tl = Timeline.objects.create(name='Drawer Interchange TL', owner=self.staff_user)
        buf = io.BytesIO()
        Image.new('RGB', (8, 8), color='beige').save(buf, format='PNG')
        ov = MapOverlay.objects.create(
            title='Sanborn Sheet A',
            timeline=tl,
            owner=self.staff_user,
            folder_path='Bisbee/1902',
            corners={'tl': [31.45, -109.95], 'tr': [31.45, -109.90], 'bl': [31.40, -109.95]},
            image=SimpleUploadedFile('sanborn_a.png', buf.getvalue(), content_type='image/png'),
        )

        bundle = export_workspace_bundle(user=self.staff_user, timeline_ids=[tl.id])
        self.assertEqual(bundle['schema_version'], '2.0')
        exported_ovs = {item['title']: item for item in bundle['map_overlays']}
        self.assertEqual(exported_ovs['Sanborn Sheet A']['folder_path'], 'Bisbee/1902')

        # Mutate folder_path locally and re-import to verify lossless round-trip
        ov.folder_path = 'Wrong/Folder'
        ov.save()
        importer = JsonEventImporter(user=self.staff_user)
        result = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(result['ok'], result.get('errors'))
        ov.refresh_from_db()
        self.assertEqual(ov.folder_path, 'Bisbee/1902')

    def test_map_annotation_folder_path_normalization_and_multi_map_save(self):
        import io
        import json
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapAnnotation, MapOverlay

        self.client.force_login(self.staff_user)
        tl = Timeline.objects.create(name='Bisbee Markup TL', owner=self.staff_user)

        def make_ov(title, folder_path):
            buf = io.BytesIO()
            Image.new('RGB', (8, 8), color='beige').save(buf, format='PNG')
            return MapOverlay.objects.create(
                title=title,
                timeline=tl,
                owner=self.staff_user,
                folder_path=folder_path,
                corners={'tl': [31.45, -109.95], 'tr': [31.45, -109.90], 'bl': [31.40, -109.95]},
                image=SimpleUploadedFile(f'{title}.png', buf.getvalue(), content_type='image/png'),
            )

        ov1 = make_ov('Sanborn 1902', 'Bisbee/1902')
        ov2 = make_ov('Sanborn 1906', 'Bisbee/1906')

        ann = MapAnnotation(
            timeline=tl,
            owner=self.staff_user,
            kind='pin',
            label='Copper Queen Hotel',
            folder_path=' /Bisbee// 1902 / ',
            geometry={'point': [31.44, -109.92]},
        )
        ann.full_clean()
        self.assertEqual(ann.folder_path, 'Bisbee/1902')
        ann.folder_path = '///'
        ann.save()
        ann.refresh_from_db()
        self.assertEqual(ann.folder_path, '')

        # Create via save_map_annotation_json with folder_path + multi-map map_overlay_ids
        resp = self.client.post(
            reverse('save_map_annotation_json'),
            data=json.dumps({
                'timeline_id': tl.id,
                'kind': 'pin',
                'label': 'Brewery Gulch',
                'folder_path': '//Bisbee\\Routes//',
                'geometry': {'point': [31.441, -109.918]},
                'map_overlay_ids': [ov1.id, ov2.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        created_ann = resp.json()['annotation']
        self.assertEqual(created_ann['folder_path'], 'Bisbee/Routes')
        self.assertEqual(
            [o['id'] for o in created_ann['map_overlays']],
            [ov1.id, ov2.id],
        )
        self.assertEqual(created_ann['map_overlays'][0]['folder_path'], 'Bisbee/1902')

        # Update to clear map_overlay_ids -> empty list
        upd_resp = self.client.post(
            reverse('save_map_annotation_json'),
            data=json.dumps({
                'id': created_ann['id'],
                'map_overlay_ids': [],
            }),
            content_type='application/json',
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertEqual(upd_resp.json()['annotation']['map_overlays'], [])

        # Legacy overlay_id still populates map_overlays
        legacy_resp = self.client.post(
            reverse('save_map_annotation_json'),
            data=json.dumps({
                'timeline_id': tl.id,
                'kind': 'pin',
                'label': 'Legacy Pin',
                'geometry': {'point': [31.442, -109.919]},
                'overlay_id': ov1.id,
            }),
            content_type='application/json',
        )
        self.assertEqual(legacy_resp.status_code, 200)
        self.assertEqual([o['id'] for o in legacy_resp.json()['annotation']['map_overlays']], [ov1.id])

        # List endpoint includes folder_path & map_overlays
        list_resp = self.client.get(reverse('map_annotations_json'), {'timeline': [tl.id]})
        self.assertEqual(list_resp.status_code, 200)
        by_label = {a['label']: a for a in list_resp.json()['annotations']}
        self.assertEqual(by_label['Brewery Gulch']['folder_path'], 'Bisbee/Routes')
        self.assertEqual([o['id'] for o in by_label['Legacy Pin']['map_overlays']], [ov1.id])

    def test_map_annotation_organize_endpoint_permissions_and_persistence(self):
        import io
        import json
        from PIL import Image
        from django.core.cache import cache
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapAnnotation, MapOverlay

        tl = Timeline.objects.create(name='Tombstone Markup TL', owner=self.staff_user)

        def make_ov(title):
            buf = io.BytesIO()
            Image.new('RGB', (8, 8), color='ivory').save(buf, format='PNG')
            return MapOverlay.objects.create(
                title=title,
                timeline=tl,
                owner=self.staff_user,
                folder_path='Tombstone/1882',
                corners={'tl': [31.72, -110.07], 'tr': [31.72, -110.05], 'bl': [31.70, -110.07]},
                image=SimpleUploadedFile(f'{title}.png', buf.getvalue(), content_type='image/png'),
            )

        ov1 = make_ov('Sanborn 1882')
        ov2 = make_ov('Sanborn 1886')

        ann1 = MapAnnotation.objects.create(
            timeline=tl, owner=self.staff_user, kind='pin', label='Pin 1',
            folder_path='Old/Path', geometry={'point': [31.71, -110.06]},
        )
        ann2 = MapAnnotation.objects.create(
            timeline=tl, owner=self.staff_user, kind='pin', label='Pin 2',
            folder_path='Old/Path', geometry={'point': [31.711, -110.061]},
        )
        other_ann = MapAnnotation.objects.create(
            timeline=tl, owner=self.other_user, kind='pin', label='Other Pin',
            folder_path='Old/Path', geometry={'point': [31.712, -110.062]},
        )

        # GET rejected
        self.client.force_login(self.staff_user)
        self.assertEqual(self.client.get(reverse('organize_map_annotations_json')).status_code, 405)

        # Unauthenticated rejected
        self.client.logout()
        self.assertEqual(
            self.client.post(
                reverse('organize_map_annotations_json'),
                data=json.dumps({'annotation_ids': [ann1.id], 'folder_path': 'Tombstone/1882'}),
                content_type='application/json',
            ).status_code,
            403,
        )

        # Non-staff user without edit permission on staff_user's annotation is rejected atomically
        self.client.force_login(self.other_user)
        deny_resp = self.client.post(
            reverse('organize_map_annotations_json'),
            data=json.dumps({'annotation_ids': [ann1.id, other_ann.id], 'folder_path': 'Tombstone/1882'}),
            content_type='application/json',
        )
        self.assertEqual(deny_resp.status_code, 403)
        other_ann.refresh_from_db()
        self.assertEqual(other_ann.folder_path, 'Old/Path')

        # Staff user: empty annotation_ids or missing operations -> 400
        self.client.force_login(self.staff_user)
        self.assertEqual(
            self.client.post(
                reverse('organize_map_annotations_json'),
                data=json.dumps({'annotation_ids': [], 'folder_path': 'Tombstone'}),
                content_type='application/json',
            ).status_code,
            400,
        )
        self.assertEqual(
            self.client.post(
                reverse('organize_map_annotations_json'),
                data=json.dumps({'annotation_ids': [ann1.id]}),
                content_type='application/json',
            ).status_code,
            400,
        )

        # Staff user: bulk move + set_map_overlay_ids clears cache and persists
        cache.set('markup_drawer_sentinel', '1', 60)
        resp = self.client.post(
            reverse('organize_map_annotations_json'),
            data=json.dumps({
                'annotation_ids': [ann1.id, ann2.id],
                'folder_path': '/Tombstone//OK Corral/',
                'set_map_overlay_ids': [ov1.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body['updated_count'], 2)
        self.assertEqual(body['folder_path'], 'Tombstone/OK Corral')
        self.assertIsNone(cache.get('markup_drawer_sentinel'))

        ann1.refresh_from_db()
        ann2.refresh_from_db()
        self.assertEqual(ann1.folder_path, 'Tombstone/OK Corral')
        self.assertEqual(list(ann1.map_overlays.values_list('id', flat=True)), [ov1.id])
        self.assertEqual(list(ann2.map_overlays.values_list('id', flat=True)), [ov1.id])

        # Add ov2 and remove ov1
        resp2 = self.client.post(
            reverse('organize_map_annotations_json'),
            data=json.dumps({
                'annotation_ids': [ann1.id],
                'add_map_overlay_ids': [ov2.id],
                'remove_map_overlay_ids': [ov1.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(
            [o['id'] for o in resp2.json()['annotations'][0]['map_overlays']],
            [ov2.id],
        )

    def test_map_annotation_v2_interchange_roundtrip(self):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle
        from .models import MapAnnotation, MapOverlay

        tl = Timeline.objects.create(name='Markup Interchange TL', owner=self.staff_user)

        def make_ov(title):
            buf = io.BytesIO()
            Image.new('RGB', (8, 8), color='beige').save(buf, format='PNG')
            return MapOverlay.objects.create(
                title=title,
                timeline=tl,
                owner=self.staff_user,
                folder_path='Bisbee/1902',
                corners={'tl': [31.45, -109.95], 'tr': [31.45, -109.90], 'bl': [31.40, -109.95]},
                image=SimpleUploadedFile(f'{title}.png', buf.getvalue(), content_type='image/png'),
            )

        ov1 = make_ov('Sanborn A')
        ov2 = make_ov('Sanborn B')
        ann = MapAnnotation.objects.create(
            timeline=tl,
            owner=self.staff_user,
            overlay=ov1,
            folder_path='Bisbee/1902',
            kind='pin',
            label='Main Street Marker',
            geometry={'point': [31.44, -109.92]},
        )
        ann.map_overlays.set([ov1, ov2])

        bundle = export_workspace_bundle(user=self.staff_user, timeline_ids=[tl.id])
        self.assertEqual(bundle['schema_version'], '2.0')
        exported_anns = {item['label']: item for item in bundle['map_annotations']}
        self.assertEqual(exported_anns['Main Street Marker']['folder_path'], 'Bisbee/1902')
        self.assertEqual(len(exported_anns['Main Street Marker']['map_overlay_export_uids']), 2)

        # Mutate locally and re-import to verify lossless round-trip
        ann.folder_path = 'Wrong/Folder'
        ann.overlay = None
        ann.save()
        ann.map_overlays.clear()

        importer = JsonEventImporter(user=self.staff_user)
        result = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(result['ok'], result.get('errors'))
        ann.refresh_from_db()
        self.assertEqual(ann.folder_path, 'Bisbee/1902')
        self.assertEqual(set(ann.map_overlays.values_list('id', flat=True)), {ov1.id, ov2.id})

    def test_timeline_default_window_validation_and_serialization(self):
        import json
        from .serializers import serialize_timeline

        self.client.force_login(self.staff_user)

        # 1. Create a timeline with an explicit default viewport window
        resp = self.client.post(
            reverse('create_timeline_json'),
            data=json.dumps({
                'name': 'Tombstone 1880-81',
                'default_window_start': '1880-01-01',
                'default_window_end': '1881-12-31',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        tl_data = resp.json()['timeline']
        self.assertEqual(tl_data['default_window_start'], '1880-01-01')
        self.assertEqual(tl_data['default_window_end'], '1881-12-31')
        tl_id = tl_data['id']

        tl = Timeline.objects.get(pk=tl_id)
        self.assertEqual(tl.default_window_start, '1880-01-01')
        self.assertEqual(tl.default_window_end, '1881-12-31')
        serialized = serialize_timeline(tl)
        self.assertEqual(serialized['default_window_start'], '1880-01-01')
        self.assertEqual(serialized['default_window_end'], '1881-12-31')

        # 2. Exposed inside index() timelines_meta_json
        idx = self.client.get(reverse('index'))
        self.assertEqual(idx.status_code, 200)
        meta_by_id = {m['id']: m for m in idx.context['timelines_meta']}
        self.assertEqual(meta_by_id[tl_id]['default_window_start'], '1880-01-01')
        self.assertEqual(meta_by_id[tl_id]['default_window_end'], '1881-12-31')

        # 3. Year-only shorthand expands start to Jan 1 and end to Dec 31
        yr_resp = self.client.post(
            reverse('save_timeline_json', args=[tl_id]),
            data=json.dumps({
                'name': tl.name,
                'default_window_start': '1880',
                'default_window_end': '1881',
            }),
            content_type='application/json',
        )
        self.assertEqual(yr_resp.status_code, 200)
        self.assertEqual(yr_resp.json()['timeline']['default_window_start'], '1880-01-01')
        self.assertEqual(yr_resp.json()['timeline']['default_window_end'], '1881-12-31')

        # 4. BCE date ranges normalize properly to astronomical ISO dates
        bce_resp = self.client.post(
            reverse('save_timeline_json', args=[tl_id]),
            data=json.dumps({
                'name': tl.name,
                'default_window_start': '50 BCE',
                'default_window_end': '44 BCE',
            }),
            content_type='application/json',
        )
        self.assertEqual(bce_resp.status_code, 200)
        self.assertEqual(bce_resp.json()['timeline']['default_window_start'], '-0049-01-01')
        self.assertEqual(bce_resp.json()['timeline']['default_window_end'], '-0043-12-31')

        # 5. Half-filled, reversed, and invalid ranges return HTTP 400
        for bad_start, bad_end in [
            ('1880-01-01', ''),
            ('', '1881-12-31'),
            ('1882-01-01', '1880-01-01'),
            ('not-a-date', '1881-12-31'),
        ]:
            bad_resp = self.client.post(
                reverse('save_timeline_json', args=[tl_id]),
                data=json.dumps({
                    'name': tl.name,
                    'default_window_start': bad_start,
                    'default_window_end': bad_end,
                }),
                content_type='application/json',
            )
            self.assertEqual(bad_resp.status_code, 400)

        # 6. Clearing both fields reverts to blank (auto-fit)
        clr_resp = self.client.post(
            reverse('save_timeline_json', args=[tl_id]),
            data=json.dumps({
                'name': tl.name,
                'default_window_start': '',
                'default_window_end': '',
            }),
            content_type='application/json',
        )
        self.assertEqual(clr_resp.status_code, 200)
        self.assertEqual(clr_resp.json()['timeline']['default_window_start'], '')
        self.assertEqual(clr_resp.json()['timeline']['default_window_end'], '')

    def test_source_original_date_jdn_sync_and_archive_reference(self):
        from .dates import astro_to_jdn, date_to_jdn
        from .models import Source
        from .serializers import serialize_source

        src_ce = Source.objects.create(
            title='Spicer Hearing Transcript (Reprint)',
            archive_reference='Cochise County Court, Box 4, Folder 12',
            publication_date='1998',
            original_date=date(1881, 11, 2),
            original_date_precision='exact',
            original_date_granularity='day',
            owner=self.staff_user,
        )
        self.assertEqual(src_ce.original_date_jdn, date_to_jdn(date(1881, 11, 2)))
        self.assertEqual(src_ce.get_historical_iso('original_date'), '1881-11-02')

        cache = {}
        serialize_source(src_ce, cache, include_private=True)
        self.assertEqual(cache[src_ce.id]['archive_reference'], 'Cochise County Court, Box 4, Folder 12')
        self.assertEqual(cache[src_ce.id]['original_date'], '1881-11-02')

        # BCE original_date via JDN sync clears DateField cleanly while preserving JDN
        bce_jdn = astro_to_jdn(-43, 3, 15)  # March 15, 44 BCE
        src_bce = Source(title='Caesar Dispatch', owner=self.staff_user)
        src_bce.set_historical_date('original_date', bce_jdn)
        src_bce.save()
        src_bce.refresh_from_db()
        self.assertIsNone(src_bce.original_date)
        self.assertEqual(src_bce.original_date_jdn, bce_jdn)
        self.assertEqual(src_bce.get_historical_iso('original_date'), '-0043-03-15')

    def test_entity_citation_disputed_fact_and_story_additions(self):
        import datetime as dt
        from django.contrib.contenttypes.models import ContentType
        from django.db import IntegrityError, transaction
        from .models import DisputedFact, EntityCitation, Source, SourcedNote, Story
        from .serializers import serialize_event, serialize_story

        book = Source.objects.create(title='The Last Gunfight', author='Jeff Guinn', owner=self.staff_user)
        loc = Location.objects.create(name='O.K. Corral', owner=self.staff_user)
        person = Person.objects.create(name='Virgil Earp', owner=self.staff_user)
        ev = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            start_date=date(1881, 10, 26),
            start_time=dt.time(15, 0),
            day_order=2,
            is_era_band=False,
            location=loc,
            owner=self.staff_user,
        )
        ev_earlier = TimelineEvent.objects.create(
            title='Morning Confrontation',
            start_date=date(1881, 10, 26),
            start_time=dt.time(9, 15),
            day_order=1,
            owner=self.staff_user,
        )
        ev_untimed = TimelineEvent.objects.create(
            title='Evening Aftermath',
            start_date=date(1881, 10, 26),
            day_order=5,
            owner=self.staff_user,
        )

        # Sub-day ordering: timed events in chronological order before untimed day_order events
        ordered_titles = list(
            TimelineEvent.objects.filter(pk__in=[ev.pk, ev_earlier.pk, ev_untimed.pk]).values_list('title', flat=True)
        )
        self.assertEqual(ordered_titles, ['Morning Confrontation', 'Gunfight at the O.K. Corral', 'Evening Aftermath'])

        # Per-citation pinpoint storage: one unified book Source cited at different pages
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        p_ct = ContentType.objects.get_for_model(Person)
        l_ct = ContentType.objects.get_for_model(Location)
        EntityCitation.objects.create(content_type=ev_ct, object_id=ev.pk, field_name='description', source=book, citation_detail='p. 214')
        EntityCitation.objects.create(content_type=p_ct, object_id=person.pk, field_name='description', source=book, citation_detail='p. 88')
        EntityCitation.objects.create(content_type=l_ct, object_id=loc.pk, field_name='description', source=book, citation_detail='p. 112')

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EntityCitation.objects.create(content_type=ev_ct, object_id=ev.pk, field_name='description', source=book, citation_detail='p. 999')

        DisputedFact.objects.create(
            content_type=ev_ct,
            object_id=ev.pk,
            field_name='start_date',
            alternative_value='October 27, 1881',
            source=book,
            citation_detail='p. 219, fn. 4',
            owner=self.staff_user,
        )

        story = Story.objects.create(
            title='Thirty Seconds in Tombstone',
            subtitle='Eyewitnesses vs. Later Myth',
            owner=self.staff_user,
        )
        story_ct = ContentType.objects.get_for_model(Story)
        SourcedNote.objects.create(
            content_type=story_ct,
            object_id=story.pk,
            note_type='quote',
            text='Thirty seconds of gunfire reshaped the legend.',
            source=book,
            citation_detail='p. 3',
            owner=self.staff_user,
        )

        ev_data = serialize_event(ev, sources_cache={}, request_user=self.staff_user, include_private=True)
        self.assertEqual(ev_data['start_time'], '15:00:00')
        self.assertEqual(ev_data['day_order'], 2)
        self.assertFalse(ev_data['is_era_band'])
        self.assertEqual(ev_data['citations'][0]['citation_detail'], 'p. 214')
        self.assertEqual(ev_data['disputed_facts']['start_date'][0]['citation_detail'], 'p. 219, fn. 4')

        story_data = serialize_story(story, request_user=self.staff_user, include_private=True, sources_cache={})
        self.assertEqual(story_data['subtitle'], 'Eyewitnesses vs. Later Myth')
        self.assertEqual(len(story_data['sourced_notes']), 1)
        self.assertEqual(story_data['sourced_notes'][0]['citation_detail'], 'p. 3')

    def test_event_participant_through_model_and_migration(self):
        import importlib
        from types import SimpleNamespace
        from django.db import IntegrityError, transaction
        from .models import EventParticipant, Source
        from .serializers import serialize_event

        src = Source.objects.create(title='Court Docket', owner=self.staff_user)
        wyatt = Person.objects.create(name='Wyatt Earp', owner=self.staff_user)
        ike = Person.objects.create(name='Ike Clanton', owner=self.staff_user)
        ev = TimelineEvent.objects.create(title='Spicer Hearing', start_date=date(1881, 11, 2), owner=self.staff_user)

        EventParticipant.objects.create(event=ev, person=wyatt, role='Defendant', source=src)
        ev.people.add(ike)

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                EventParticipant.objects.create(event=ev, person=wyatt, role='Duplicate')

        ev_data = serialize_event(ev, sources_cache={}, request_user=self.staff_user, include_private=True)
        self.assertEqual(ev_data['people'], ['Ike Clanton', 'Wyatt Earp'])
        self.assertEqual(len(ev_data['participants']), 2)
        self.assertEqual(ev_data['participants'][0]['role'], 'Defendant')
        self.assertEqual(ev_data['participants'][0]['source_id'], src.id)
        self.assertEqual(ev_data['participants'][1]['role'], '')

        # Exercise 0062 migration helper logic against simulated legacy M2M rows
        mig_mod = importlib.import_module('timeline.migrations.0062_migrate_event_participants')
        created_rows = []
        legacy_rows = [
            SimpleNamespace(timelineevent_id=10, person_id=101),
            SimpleNamespace(timelineevent_id=10, person_id=102),
        ]

        class FakeQS:
            def __init__(self, rows):
                self._rows = rows
            def all(self):
                return self._rows

        class FakeManager:
            def __init__(self, rows, sink=None):
                self._rows = rows
                self._sink = sink
            def using(self, _alias):
                return self
            def all(self):
                return self._rows
            def bulk_create(self, objs, ignore_conflicts=False):
                self._sink.extend(objs)

        FakeThrough = SimpleNamespace(objects=FakeManager(legacy_rows))
        FakeTimelineEvent = SimpleNamespace(people=SimpleNamespace(through=FakeThrough))

        def fake_ep_ctor(**kwargs):
            return SimpleNamespace(**kwargs)
        FakeEP = fake_ep_ctor
        FakeEP.objects = FakeManager([], created_rows)

        fake_apps = SimpleNamespace(
            get_model=lambda app, name: FakeTimelineEvent if name == 'TimelineEvent' else FakeEP
        )
        fake_schema = SimpleNamespace(connection=SimpleNamespace(alias='default'))

        mig_mod.copy_people_to_event_participants(fake_apps, fake_schema)
        self.assertEqual(len(created_rows), 2)
        self.assertEqual((created_rows[0].event_id, created_rows[0].person_id, created_rows[0].role), (10, 101, ''))
        self.assertEqual((created_rows[1].event_id, created_rows[1].person_id, created_rows[1].role), (10, 102, ''))

    def test_location_name_at_jdn_and_query_efficiency(self):
        from .dates import astro_to_jdn, date_to_jdn
        from .models import LocationAlias

        loc = Location.objects.create(name='Tombstone', owner=self.staff_user)
        LocationAlias.objects.create(
            location=loc,
            name='Goose Flats',
            valid_from=date(1877, 1, 1),
            valid_to=date(1879, 3, 4),
        )
        bce_alias = LocationAlias(location=loc, name='Ancient Camp')
        bce_alias.set_historical_date('valid_from', astro_to_jdn(-99, 1, 1))
        bce_alias.set_historical_date('valid_to', astro_to_jdn(-49, 12, 31))
        bce_alias.save()

        self.assertEqual(loc.name_at_jdn(date_to_jdn(date(1878, 6, 1))), 'Goose Flats')
        self.assertEqual(loc.name_at_jdn(date_to_jdn(date(1881, 10, 26))), 'Tombstone')
        self.assertEqual(loc.name_at_jdn(astro_to_jdn(-75, 5, 1)), 'Ancient Camp')
        self.assertEqual(loc.name_at_jdn(None), 'Tombstone')

        # Prefetched aliases require zero extra queries
        prefetched_loc = Location.objects.prefetch_related('aliases').get(pk=loc.pk)
        with self.assertNumQueries(0):
            self.assertEqual(prefetched_loc.name_at_jdn(date_to_jdn(date(1878, 6, 1))), 'Goose Flats')
            self.assertEqual(prefetched_loc.name_at_jdn(date_to_jdn(date(1881, 10, 26))), 'Tombstone')

        # Explicit aliases iterable requires zero queries
        cached_aliases = list(loc.aliases.all())
        with self.assertNumQueries(0):
            self.assertEqual(loc.name_at_jdn(date_to_jdn(date(1878, 6, 1)), aliases=cached_aliases), 'Goose Flats')

    def test_subclaim_disputes_dispute_group_and_backup_roundtrip(self):
        import json
        from .importers.json_importer import JsonEventImporter
        from .models import DisputedFact, Source, SourcedNote

        self.client.force_login(self.super_user)
        src1 = Source.objects.create(title='Spicer Hearing — Behan', source_tier='primary', owner=self.super_user)
        src2 = Source.objects.create(title='Spicer Hearing — Wyatt Earp', source_tier='primary', owner=self.super_user)
        ev = TimelineEvent.objects.create(title='Gunfight at O.K. Corral', start_date=date(1881, 10, 26), owner=self.super_user)
        other_ev = TimelineEvent.objects.create(title='Other Event', start_date=date(1881, 10, 27), owner=self.super_user)

        # 1. Create two conflicting SourcedNote quotes sharing a dispute_group via API
        n1_resp = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'note_type': 'quote',
                'label': 'First Shot',
                'text': 'Frank McLaury or Billy Clanton fired first.',
                'source_id': src2.id,
                'citation_detail': 'p. 14',
                'dispute_group': 'who-fired-first',
            }),
            content_type='application/json',
        )
        self.assertEqual(n1_resp.status_code, 200)
        self.assertEqual(n1_resp.json()['dispute_group'], 'who-fired-first')
        note1_id = n1_resp.json()['id']

        n2_resp = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'note_type': 'quote',
                'label': 'First Shot',
                'text': 'The Earp party fired first.',
                'source_id': src1.id,
                'citation_detail': 'p. 9',
                'dispute_group': 'who-fired-first',
            }),
            content_type='application/json',
        )
        self.assertEqual(n2_resp.status_code, 200)
        note2_id = n2_resp.json()['id']

        # 2. Create a sub-claim DisputedFact contesting note2 with claim_label & citation_detail
        df_resp = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'field_name': 'claim',
                'claim_label': 'Who fired first?',
                'disputed_note_id': note2_id,
                'alternative_value': 'Wyatt Earp testified he fired in response to McLaury.',
                'source_id': src2.id,
                'citation_detail': 'p. 214',
                'notes': 'Conflicting eyewitness testimony at the Spicer hearing.',
            }),
            content_type='application/json',
        )
        self.assertEqual(df_resp.status_code, 200)
        self.assertEqual(df_resp.json()['claim_label'], 'Who fired first?')
        self.assertEqual(df_resp.json()['disputed_note_id'], note2_id)
        self.assertEqual(df_resp.json()['citation_detail'], 'p. 214')

        # Cross-entity disputed_note_id must be rejected with 400
        bad_df = self.client.post(
            reverse('save_disputed_fact_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': other_ev.id,
                'field_name': 'claim',
                'claim_label': 'Who fired first?',
                'disputed_note_id': note2_id,
                'alternative_value': 'Wrong entity note link',
            }),
            content_type='application/json',
        )
        self.assertEqual(bad_df.status_code, 400)

        # 3. Verify event_detail_json serialization includes sub-claim fields and linked disputes
        det_resp = self.client.get(reverse('event_detail_json', args=[ev.id]))
        self.assertEqual(det_resp.status_code, 200)
        ev_json = det_resp.json()['event']
        claim_disputes = ev_json['disputed_facts']['claim']
        self.assertEqual(len(claim_disputes), 1)
        self.assertEqual(claim_disputes[0]['claim_label'], 'Who fired first?')
        self.assertEqual(claim_disputes[0]['disputed_note_id'], note2_id)
        self.assertEqual(claim_disputes[0]['citation_detail'], 'p. 214')

        notes_by_id = {n['id']: n for n in ev_json['sourced_notes']}
        self.assertEqual(notes_by_id[note1_id]['dispute_group'], 'who-fired-first')
        self.assertEqual(notes_by_id[note2_id]['dispute_group'], 'who-fired-first')
        self.assertEqual(len(notes_by_id[note2_id]['disputes']), 1)
        self.assertEqual(notes_by_id[note2_id]['disputes'][0]['claim_label'], 'Who fired first?')

        # 4. Full backup_all_json -> wipe -> JsonEventImporter round-trip
        backup_resp = self.client.get(reverse('backup_json'))
        self.assertEqual(backup_resp.status_code, 200)
        archive_payload = backup_resp.content.decode('utf-8')

        DisputedFact.objects.all().delete()
        SourcedNote.objects.all().delete()
        TimelineEvent.objects.all().delete()

        importer = JsonEventImporter(user=self.super_user)
        created_count, errs = importer.import_data(archive_payload)
        self.assertGreaterEqual(created_count, 1)

        restored_ev = TimelineEvent.objects.get(title='Gunfight at O.K. Corral', owner=self.super_user)
        restored_notes = list(restored_ev.sourced_notes.all())
        self.assertEqual(len(restored_notes), 2)
        self.assertTrue(all(n.dispute_group == 'who-fired-first' for n in restored_notes))

        restored_df = restored_ev.disputed_facts.get(field_name='claim')
        self.assertEqual(restored_df.claim_label, 'Who fired first?')
        self.assertEqual(restored_df.citation_detail, 'p. 214')
        self.assertIsNotNone(restored_df.disputed_note)
        self.assertEqual(restored_df.disputed_note.text, 'The Earp party fired first.')
        self.assertEqual(restored_df.disputed_note.dispute_group, 'who-fired-first')

    def test_phase2_ui_apis_citations_participants_times_and_source_detail(self):
        import json
        from .models import EntityCitation, EventParticipant, Source

        self.client.force_login(self.staff_user)

        # 1. Source modal API: archive_reference & original_date (CE & BCE)
        src_resp = self.client.post(
            reverse('save_source_json'),
            data=json.dumps({
                'title': 'The Last Gunfight',
                'author': 'Jeff Guinn',
                'publication_date': '2011',
                'archive_reference': 'Cochise County Archives, Box 2',
                'original_date': '1881-11-02',
                'original_date_precision': 'exact',
                'original_date_granularity': 'day',
                'source_tier': 'secondary',
            }),
            content_type='application/json',
        )
        self.assertEqual(src_resp.status_code, 200)
        src_id = src_resp.json()['source']['id']

        det_src = self.client.get(reverse('source_detail_json', args=[src_id])).json()['source']
        self.assertEqual(det_src['archive_reference'], 'Cochise County Archives, Box 2')
        self.assertEqual(det_src['original_date'], '1881-11-02')

        # 2. Event Editor API: citations (EntityCitation), participants (EventParticipant), sub-day & era band
        wyatt = Person.objects.create(name='Wyatt Earp', owner=self.staff_user)
        ev_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'O.K. Corral Street Confrontation',
                'start_date': '1881-10-26',
                'start_time': '15:00',
                'end_time': '15:05',
                'day_order': 3,
                'is_era_band': True,
                'description': 'Thirty-second gunfight on Fremont Street.',
                'description_source_ids': [src_id],
                'citations': [
                    {'field_name': 'description', 'source_id': src_id, 'citation_detail': 'p. 214'},
                ],
                'participants': [
                    {'person_id': wyatt.id, 'role': 'Deputy Marshal', 'source_id': src_id},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(ev_resp.status_code, 200)
        ev_id = ev_resp.json()['id']

        ev = TimelineEvent.objects.get(pk=ev_id)
        self.assertEqual(str(ev.start_time)[:5], '15:00')
        self.assertEqual(str(ev.end_time)[:5], '15:05')
        self.assertEqual(ev.day_order, 3)
        self.assertTrue(ev.is_era_band)

        ep = EventParticipant.objects.get(event=ev, person=wyatt)
        self.assertEqual(ep.role, 'Deputy Marshal')
        self.assertEqual(ep.source_id, src_id)

        cit = EntityCitation.objects.get(object_id=ev.id, source_id=src_id)
        self.assertEqual(cit.citation_detail, 'p. 214')

        # 3. Source detail page shows pinpoint citation in Cross-Examination Chronology & concise tier tooltip
        page_resp = self.client.get(reverse('source_detail', args=[src_id]))
        self.assertEqual(page_resp.status_code, 200)
        html = page_resp.content.decode('utf-8')
        self.assertIn('p. 214', html)
        self.assertIn('Indicates proximity to the event, not guaranteed truth.', html)
        self.assertIn('Cochise County Archives, Box 2', html)


class Batch1SchemaCompletenessTests(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        from .models import Timeline
        User = get_user_model()
        self.super_user = User.objects.create_superuser(
            username='batch1_admin', password='pw', email='batch1@example.com'
        )
        self.tl = Timeline.objects.create(name='Batch 1 TL', owner=self.super_user, is_default=True)
        self.client.login(username='batch1_admin', password='pw')

    def test_person_alias_jdn_sync_and_name_at_jdn_zero_queries(self):
        import json
        from datetime import date
        from .dates import astro_to_jdn
        from .models import PersonAlias

        p = Person.objects.create(name='Samuel Langhorne Clemens', owner=self.super_user)
        PersonAlias.objects.create(
            person=p,
            name='Mark Twain',
            alias_type='nickname',
            valid_from=date(1863, 2, 3),
            valid_to=date(1910, 4, 21),
        )
        PersonAlias.objects.create(
            person=p,
            name='Sam Clemens',
            alias_type='birth_name',
            valid_from=date(1835, 11, 30),
            valid_to=date(1863, 2, 2),
        )

        prefetched = Person.objects.prefetch_related('aliases').get(pk=p.pk)
        jdn_1850 = astro_to_jdn(1850, 1, 1)
        jdn_1880 = astro_to_jdn(1880, 1, 1)
        jdn_1920 = astro_to_jdn(1920, 1, 1)

        with self.assertNumQueries(0):
            self.assertEqual(prefetched.name_at_jdn(jdn_1850), 'Sam Clemens')
            self.assertEqual(prefetched.name_at_jdn(jdn_1880), 'Mark Twain')
            self.assertEqual(prefetched.name_at_jdn(jdn_1920), 'Samuel Langhorne Clemens')

        # Inline save_person_json syncs aliases
        resp = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'id': p.id,
                'name': p.name,
                'aliases': [
                    {'name': 'Mark Twain', 'alias_type': 'nickname', 'valid_from': '1863-02-03', 'valid_to': '1910-04-21'},
                    {'name': 'Thomas Jefferson Snodgrass', 'alias_type': 'variant', 'valid_from': '1856-01-01', 'valid_to': '1857-12-31'},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(p.aliases.count(), 2)
        det = self.client.get(reverse('person_detail_json', args=[p.id])).json()['person']
        self.assertEqual(len(det['aliases']), 2)
        self.assertEqual({a['name'] for a in det['aliases']}, {'Mark Twain', 'Thomas Jefferson Snodgrass'})

    def test_relationship_citation_detail_and_event_route_display_names(self):
        import json
        from datetime import date
        from .models import LocationAlias, Source

        p1 = Person.objects.create(name='Wyatt Earp', owner=self.super_user)
        p2 = Person.objects.create(name='Virgil Earp', owner=self.super_user)
        src = Source.objects.create(title='Tombstone Epitaph', source_tier='primary', owner=self.super_user)

        rel_resp = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': p1.id,
                'to_person_id': p2.id,
                'relationship_type': 'sibling',
                'source_id': src.id,
                'citation_detail': 'col. 3, p. 2',
            }),
            content_type='application/json',
        )
        self.assertEqual(rel_resp.status_code, 200)
        p1_json = self.client.get(reverse('person_detail_json', args=[p1.id])).json()['person']
        self.assertEqual(p1_json['relationships'][0]['citation_detail'], 'col. 3, p. 2')

        # Era-aware Origin -> Destination display_name on TimelineEvent
        orig = Location.objects.create(name='Constantinople', owner=self.super_user)
        LocationAlias.objects.create(location=orig, name='Byzantium', valid_from=date(100, 1, 1), valid_to=date(330, 5, 10))
        dest = Location.objects.create(name='Alexandria', owner=self.super_user)
        LocationAlias.objects.create(location=dest, name='Rhakotis', valid_from=date(100, 1, 1), valid_to=date(330, 5, 10))

        ev = TimelineEvent.objects.create(
            title='Voyage South',
            start_date=date(250, 6, 1),
            location=orig,
            end_location=dest,
            owner=self.super_user,
        )
        ev.timelines.add(self.tl)
        ev_json = self.client.get(reverse('event_detail_json', args=[ev.id])).json()['event']
        self.assertEqual(ev_json['location']['name'], 'Constantinople')
        self.assertEqual(ev_json['location']['display_name'], 'Byzantium')
        self.assertEqual(ev_json['end_location']['name'], 'Alexandria')
        self.assertEqual(ev_json['end_location']['display_name'], 'Rhakotis')

    def test_sourced_note_is_private_filtering_and_round_trip(self):
        import json
        from datetime import date
        from .models import PersonAlias, PersonRelationship, SourcedNote, Source
        from .importers.json_importer import JsonEventImporter
        from .views import _sourced_notes_by_entity

        src = Source.objects.create(title='Private Diary', source_tier='primary', owner=self.super_user)
        p1 = Person.objects.create(name='Alice Vance', owner=self.super_user)
        p2 = Person.objects.create(name='Bob Vance', owner=self.super_user)
        PersonAlias.objects.create(person=p1, name='Alice Smith', alias_type='birth_name', valid_to=date(1880, 1, 1))
        PersonRelationship.objects.create(
            from_person=p1,
            to_person=p2,
            relationship_type='spouse',
            source=src,
            citation_detail='p. 19',
        )
        ev = TimelineEvent.objects.create(
            title='Town Meeting',
            start_date=date(1881, 4, 10),
            owner=self.super_user,
        )
        ev.timelines.add(self.tl)

        # Save one public note and one private note via save_sourced_note_json
        r_pub = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'note_type': 'fact',
                'label': 'Attendance',
                'text': 'Publicly visible attendance record.',
                'source_id': src.id,
                'citation_detail': 'p. 10',
                'is_private': False,
            }),
            content_type='application/json',
        )
        self.assertEqual(r_pub.status_code, 200)

        r_priv = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'note_type': 'note',
                'label': 'Hypothesis',
                'text': 'Private researcher hypothesis.',
                'source_id': src.id,
                'citation_detail': 'p. 11',
                'is_private': True,
            }),
            content_type='application/json',
        )
        self.assertEqual(r_priv.status_code, 200)

        # Authorized staff sees both notes with is_private flag
        auth_notes = self.client.get(reverse('event_detail_json', args=[ev.id])).json()['event']['sourced_notes']
        self.assertEqual(len(auth_notes), 2)
        self.assertTrue(any(n['is_private'] and n['text'] == 'Private researcher hypothesis.' for n in auth_notes))

        # Export helper excludes private note when is_public=True
        pub_grouped = _sourced_notes_by_entity(TimelineEvent, [ev.id], is_public=True)
        self.assertEqual([n.text for n in pub_grouped[ev.id]], ['Publicly visible attendance record.'])

        # Backup -> wipe -> restore round-trip before logging out
        backup_resp = self.client.get(reverse('backup_json'))
        self.assertEqual(backup_resp.status_code, 200)
        archive_payload = backup_resp.content.decode('utf-8')

        # Anonymous/public user must NOT see private SourcedNote in event_detail_json or source_detail_view
        self.client.logout()
        anon_notes = self.client.get(reverse('event_detail_json', args=[ev.id])).json()['event']['sourced_notes']
        self.assertEqual([n['text'] for n in anon_notes], ['Publicly visible attendance record.'])

        src_resp = self.client.get(reverse('source_detail', args=[src.id]))
        self.assertEqual(src_resp.status_code, 200)
        self.assertContains(src_resp, 'Publicly visible attendance record.')
        self.assertNotContains(src_resp, 'Private researcher hypothesis.')

        # Wipe and restore via JsonEventImporter
        SourcedNote.objects.all().delete()
        PersonRelationship.objects.all().delete()
        PersonAlias.objects.all().delete()
        TimelineEvent.objects.all().delete()
        Person.objects.all().delete()

        importer = JsonEventImporter(user=self.super_user)
        created_count, _ = importer.import_data(archive_payload)
        self.assertGreaterEqual(created_count, 1)

        restored_p1 = Person.objects.get(name='Alice Vance', owner=self.super_user)
        self.assertEqual(restored_p1.aliases.count(), 1)
        self.assertEqual(restored_p1.aliases.first().name, 'Alice Smith')
        self.assertEqual(restored_p1.aliases.first().alias_type, 'birth_name')

        restored_rel = PersonRelationship.objects.get(from_person=restored_p1)
        self.assertEqual(restored_rel.citation_detail, 'p. 19')
        self.assertEqual(restored_rel.source.title, 'Private Diary')

        restored_ev = TimelineEvent.objects.get(title='Town Meeting', owner=self.super_user)
        notes_by_text = {n.text: n for n in restored_ev.sourced_notes.all()}
        self.assertFalse(notes_by_text['Publicly visible attendance record.'].is_private)
        self.assertTrue(notes_by_text['Private researcher hypothesis.'].is_private)


class CitationsNotesAndStatusConsolidationTests(TestCase):
    """Verifies Cleanup PR B: EntityCitation-only field citations, private SourcedNote replacement, and JSON backup parity."""

    def setUp(self):
        from django.contrib.auth import get_user_model
        User = get_user_model()
        self.user = User.objects.create_user(username='prb_staff', password='pw', is_staff=True)
        self.super_user = User.objects.create_superuser(username='prb_admin', password='pw', email='prb@example.com')

    def test_entity_citations_without_pinpoint_and_private_source_filtering(self):
        from .models import EntityCitation, Source
        self.client.force_login(self.user)
        pub_src = Source.objects.create(title='Public Gazette', source_tier='contemporary', owner=self.user)
        priv_src = Source.objects.create(title='Private Ledger', source_tier='primary', is_private=True, owner=self.user)

        loc_resp = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'name': 'Tombstone Depot',
                'citations': [
                    {'field_name': 'coordinates', 'source_id': pub_src.id, 'citation_detail': ''},
                    {'field_name': 'description', 'source_id': priv_src.id, 'citation_detail': ''},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(loc_resp.status_code, 200)
        loc_id = loc_resp.json()['id']

        p_resp = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Morgan Earp',
                'birth_date': '1851-04-24',
                'citations': [
                    {'field_name': 'birth_date', 'source_id': pub_src.id, 'citation_detail': ''},
                    {'field_name': 'description', 'source_id': priv_src.id, 'citation_detail': 'fol. 2'},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(p_resp.status_code, 200)
        person_id = p_resp.json()['id']

        tl = Timeline.objects.create(name='PR B TL', owner=self.user)
        ev_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Depot Arrival',
                'start_date': '1881-05-01',
                'location_id': loc_id,
                'timeline_ids': [tl.id],
                'person_ids': [person_id],
                'citations': [
                    {'field_name': 'start_date', 'source_id': pub_src.id, 'citation_detail': ''},
                    {'field_name': 'location', 'source_id': priv_src.id, 'citation_detail': ''},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(ev_resp.status_code, 200)
        ev_id = ev_resp.json()['id']

        # Authenticated editor sees all citations (including empty citation_detail and private sources)
        ev_detail = self.client.get(reverse('event_detail_json', args=[ev_id])).json()['event']
        self.assertEqual(len(ev_detail['citations']), 2)
        self.assertNotIn('status', ev_detail)
        self.assertNotIn('researcher_notes', ev_detail)

        # Public visitor sees only public-source citations
        self.client.logout()
        pub_ev = self.client.get(reverse('event_detail_json', args=[ev_id])).json()['event']
        self.assertEqual([c['source_id'] for c in pub_ev['citations']], [pub_src.id])
        pub_person = self.client.get(reverse('person_detail_json', args=[person_id])).json()['person']
        self.assertEqual([c['source_id'] for c in pub_person['citations']], [pub_src.id])
        pub_loc = self.client.get(reverse('location_detail_json', args=[loc_id])).json()['location']
        self.assertEqual([c['source_id'] for c in pub_loc['citations']], [pub_src.id])

    def test_private_sourced_notes_and_json_backup_restore_across_all_entities(self):
        from django.contrib.contenttypes.models import ContentType
        from .importers.json_importer import JsonEventImporter
        from .models import EntityCitation, Source, SourcedNote, Story

        self.client.force_login(self.super_user)
        src = Source.objects.create(title='County Register', source_tier='primary', owner=self.super_user)
        tl = Timeline.objects.create(name='Archive TL', owner=self.super_user)
        loc = Location.objects.create(name='Courthouse', owner=self.super_user)
        person = Person.objects.create(name='Judge Wells', owner=self.super_user)
        story = Story.objects.create(title='Courthouse Story', timeline=tl, owner=self.super_user)
        ev = TimelineEvent.objects.create(title='Hearing', start_date=date(1881, 11, 1), location=loc, owner=self.super_user)
        ev.timelines.add(tl)

        for model_cls, obj, txt in (
            (TimelineEvent, ev, 'Event private note'),
            (Person, person, 'Person private note'),
            (Location, loc, 'Location private note'),
            (Source, src, 'Source private note'),
            (Timeline, tl, 'Timeline private note'),
            (Story, story, 'Story private note'),
        ):
            ct = ContentType.objects.get_for_model(model_cls)
            SourcedNote.objects.create(
                content_type=ct,
                object_id=obj.pk,
                note_type='note',
                label='Researcher Note',
                text=txt,
                is_private=True,
                owner=self.super_user,
            )

        EntityCitation.objects.create(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=ev.pk,
            field_name='start_date',
            source=src,
            citation_detail='p. 12',
        )

        # Verify public visitor cannot see private SourcedNote on Source or Timeline
        self.client.logout()
        src_pub = self.client.get(reverse('source_detail_json', args=[src.id])).json()['source']
        self.assertEqual(src_pub['sourced_notes'], [])
        idx_pub = self.client.get(reverse('index'))
        pub_tls = {t['id']: t for t in idx_pub.context['timelines_meta']}
        self.assertEqual(pub_tls[tl.id]['sourced_notes'], [])

        # Backup -> wipe -> restore round-trip
        self.client.force_login(self.super_user)
        backup_resp = self.client.get(reverse('backup_json'))
        self.assertEqual(backup_resp.status_code, 200)
        archive_payload = backup_resp.content.decode('utf-8')

        SourcedNote.objects.all().delete()
        EntityCitation.objects.all().delete()
        TimelineEvent.objects.all().delete()
        Story.objects.all().delete()
        Person.objects.all().delete()
        Location.objects.all().delete()
        Timeline.objects.all().delete()
        Source.objects.all().delete()

        importer = JsonEventImporter(user=self.super_user)
        created_count, _ = importer.import_data(archive_payload)
        self.assertEqual(created_count, 1)

        r_ev = TimelineEvent.objects.get(title='Hearing', owner=self.super_user)
        r_src = Source.objects.get(title='County Register', owner=self.super_user)
        r_tl = Timeline.objects.get(name='Archive TL', owner=self.super_user)
        r_story = Story.objects.get(title='Courthouse Story', owner=self.super_user)

        self.assertTrue(r_ev.citations.filter(field_name='start_date', source=r_src, citation_detail='p. 12').exists())
        self.assertTrue(r_ev.sourced_notes.filter(text='Event private note', is_private=True).exists())
        self.assertTrue(r_src.sourced_notes.filter(text='Source private note', is_private=True).exists())
        self.assertTrue(r_tl.sourced_notes.filter(text='Timeline private note', is_private=True).exists())
        self.assertTrue(r_story.sourced_notes.filter(text='Story private note', is_private=True).exists())


class EntityMergeTestCase(TestCase):
    def setUp(self):
        from django.contrib.auth.models import Group, User
        from .models import Source, Tag

        self.owner = User.objects.create_user(username='merge_owner', password='pw')
        self.other = User.objects.create_user(username='merge_other', password='pw')
        self.researcher = User.objects.create_user(username='merge_researcher', password='pw')
        group, _ = Group.objects.get_or_create(name='Researchers')
        self.researcher.groups.add(group)

        self.tl = Timeline.objects.create(name='Merge TL', owner=self.owner)
        self.src1 = Source.objects.create(title='Source One', owner=self.owner)
        self.src2 = Source.objects.create(title='Source Two', owner=self.owner)
        self.tag1 = Tag.objects.create(name='Lawmen', color='#2563EB')
        self.tag2 = Tag.objects.create(name='Sheriffs', color='#10B981')

    def test_person_merge_transfers_all_relations_and_handles_collisions(self):
        from .merge import preview_merge, execute_merge
        from .dates import astro_to_jdn
        from .models import DisputedFact, EventParticipant, PersonAlias, PersonRelationship, ResearchQuestion, SourcedNote

        loc_birth = Location.objects.create(name='Monmouth, IL', owner=self.owner)
        p_surv = Person.objects.create(
            name='Wyatt Earp',
            description='Marshal',
            owner=self.owner,
        )
        p_abs = Person.objects.create(
            name='Wyatt Berry Stapp Earp',
            description='Should not overwrite survivor description',
            birth_location=loc_birth,
            wikipedia_url='https://en.wikipedia.org/wiki/Wyatt_Earp',
            owner=self.owner,
        )
        p_abs.set_historical_date('birth_date', astro_to_jdn(1848, 3, 19))
        p_abs.save()
        p_abs.tags.add(self.tag1)

        PersonAlias.objects.create(person=p_surv, name='Wyatt', alias_type='nickname')
        PersonAlias.objects.create(person=p_abs, name='wyatt', alias_type='variant')  # duplicate
        PersonAlias.objects.create(person=p_abs, name='Lion of Tombstone', alias_type='nickname')

        ev_shared = TimelineEvent.objects.create(title='OK Corral', start_date=date(1881, 10, 26), owner=self.owner)
        ev_shared.timelines.add(self.tl)
        ev_only_abs = TimelineEvent.objects.create(title='Dodge City', start_date=date(1876, 5, 1), owner=self.owner)
        ev_only_abs.timelines.add(self.tl)

        # Colliding EventParticipant: survivor has blank role & null source
        EventParticipant.objects.create(event=ev_shared, person=p_surv, role='', source=None)
        EventParticipant.objects.create(event=ev_shared, person=p_abs, role='Deputy Marshal', source=self.src1)
        EventParticipant.objects.create(event=ev_only_abs, person=p_abs, role='Assistant Marshal', source=self.src2)

        # Relationships: self-loop + duplicate + unique
        p_third = Person.objects.create(name='Doc Holliday', owner=self.owner)
        PersonRelationship.objects.create(from_person=p_surv, to_person=p_abs, relationship_type='other')  # self-loop
        PersonRelationship.objects.create(from_person=p_surv, to_person=p_third, relationship_type='friend')
        PersonRelationship.objects.create(from_person=p_abs, to_person=p_third, relationship_type='friend')  # dup
        PersonRelationship.objects.create(from_person=p_abs, to_person=p_third, relationship_type='ally')  # unique

        # EntityCitation collision
        ct_person = ContentType.objects.get_for_model(Person)
        EntityCitation.objects.create(content_type=ct_person, object_id=p_surv.id, field_name='description', source=self.src1, citation_detail='')
        EntityCitation.objects.create(content_type=ct_person, object_id=p_abs.id, field_name='description', source=self.src1, citation_detail='p. 42')
        EntityCitation.objects.create(content_type=ct_person, object_id=p_abs.id, field_name='birth_date', source=self.src2, citation_detail='p. 9')

        # SourcedNote + linked DisputedFact + ResearchQuestion
        note = SourcedNote.objects.create(content_type=ct_person, object_id=p_abs.id, text='Born in Illinois', source=self.src1, owner=self.owner)
        df = DisputedFact.objects.create(content_type=ct_person, object_id=p_abs.id, field_name='birth_date', alternative_value='1849', disputed_note=note, source=self.src2, owner=self.owner)
        rq = ResearchQuestion.objects.create(content_type=ct_person, object_id=p_abs.id, question='Check census?', owner=self.owner)

        preview = preview_merge('person', p_surv, p_abs, user=self.owner)
        self.assertEqual(preview['summary']['events'], 2)
        self.assertEqual(preview['summary']['aliases'], 2)  # 'Wyatt Berry Stapp Earp' + 'Lion of Tombstone'
        self.assertEqual(preview['summary']['relationships'], 2)
        self.assertIn('birth_date', preview['fields_to_fill'])
        self.assertNotIn('description', preview['fields_to_fill'])

        abs_id = p_abs.id
        survivor, log = execute_merge('person', p_surv, p_abs, user=self.owner)
        self.assertFalse(Person.objects.filter(pk=abs_id).exists())
        survivor.refresh_from_db()

        self.assertEqual(survivor.description, 'Marshal')
        self.assertEqual(survivor.birth_location_id, loc_birth.id)
        self.assertEqual(survivor.get_historical_iso('birth_date'), '1848-03-19')
        self.assertEqual(survivor.wikipedia_url, 'https://en.wikipedia.org/wiki/Wyatt_Earp')
        self.assertTrue(survivor.tags.filter(pk=self.tag1.pk).exists())

        alias_names = set(survivor.aliases.values_list('name', flat=True))
        self.assertIn('Wyatt Berry Stapp Earp', alias_names)
        self.assertIn('Lion of Tombstone', alias_names)
        self.assertEqual(survivor.aliases.filter(name__iexact='Wyatt').count(), 1)

        ep_shared = EventParticipant.objects.get(event=ev_shared, person=survivor)
        self.assertEqual(ep_shared.role, 'Deputy Marshal')
        self.assertEqual(ep_shared.source_id, self.src1.id)
        self.assertTrue(EventParticipant.objects.filter(event=ev_only_abs, person=survivor).exists())

        # No self-loops, duplicate 'friend' dropped, 'ally' kept
        self.assertFalse(PersonRelationship.objects.filter(from_person=survivor, to_person=survivor).exists())
        self.assertEqual(PersonRelationship.objects.filter(from_person=survivor, to_person=p_third, relationship_type='friend').count(), 1)
        self.assertTrue(PersonRelationship.objects.filter(from_person=survivor, to_person=p_third, relationship_type='ally').exists())

        # Citations & GenericRelations
        cit_desc = EntityCitation.objects.get(content_type=ct_person, object_id=survivor.id, field_name='description', source=self.src1)
        self.assertEqual(cit_desc.citation_detail, 'p. 42')
        self.assertTrue(EntityCitation.objects.filter(content_type=ct_person, object_id=survivor.id, field_name='birth_date', source=self.src2).exists())
        note.refresh_from_db()
        df.refresh_from_db()
        rq.refresh_from_db()
        self.assertEqual(note.object_id, survivor.id)
        self.assertEqual(df.object_id, survivor.id)
        self.assertEqual(df.disputed_note_id, note.id)
        self.assertEqual(rq.object_id, survivor.id)

        self.assertEqual(log.entity_type, 'person')
        self.assertEqual(log.survivor_id, survivor.id)
        self.assertEqual(log.absorbed_id, abs_id)
        self.assertEqual(log.merged_by_id, self.owner.id)

    def test_location_merge_preserves_aliases_hierarchy_and_events(self):
        from .merge import execute_merge
        from .models import LocationAlias

        region = Location.objects.create(name='Arizona Territory', owner=self.owner)
        loc_abs = Location.objects.create(name='Tombstone, AZ', parent=region, coordinates='31.7129,-110.0676', owner=self.owner)
        loc_surv = Location.objects.create(name='Tombstone', parent=loc_abs, owner=self.owner)
        child_site = Location.objects.create(name='Crystal Palace Saloon', parent=loc_abs, owner=self.owner)

        LocationAlias.objects.create(location=loc_abs, name='Goose Flats')
        ev = TimelineEvent.objects.create(title='Fire', start_date=date(1882, 5, 25), location=loc_abs, end_location=loc_abs, owner=self.owner)
        p = Person.objects.create(name='Miner', birth_location=loc_abs, death_location=loc_abs, owner=self.owner)

        abs_id = loc_abs.id
        survivor, log = execute_merge('location', loc_surv, loc_abs, user=self.owner)
        self.assertFalse(Location.objects.filter(pk=abs_id).exists())
        survivor.refresh_from_db()
        child_site.refresh_from_db()
        ev.refresh_from_db()
        p.refresh_from_db()

        self.assertEqual(survivor.parent_id, region.id)
        self.assertEqual(child_site.parent_id, survivor.id)
        self.assertEqual(survivor.coordinates, '31.7129,-110.0676')
        self.assertEqual(ev.location_id, survivor.id)
        self.assertEqual(ev.end_location_id, survivor.id)
        self.assertEqual(p.birth_location_id, survivor.id)
        self.assertEqual(p.death_location_id, survivor.id)
        alias_names = set(survivor.aliases.values_list('name', flat=True))
        self.assertIn('Tombstone, AZ', alias_names)
        self.assertIn('Goose Flats', alias_names)
        self.assertEqual(log.entity_type, 'location')

    def test_source_merge_deduplicates_citations_and_repoints_fks(self):
        from .merge import execute_merge
        from .models import EventParticipant, MapAnnotation, MapOverlay, PersonRelationship, Source, SourcedNote

        s_surv = Source.objects.create(title='Tombstone Epitaph', owner=self.owner)
        s_abs = Source.objects.create(title='The Tombstone Epitaph', author='John Clum', publication_date='1881', owner=self.owner)
        s_child = Source.objects.create(title='Epitaph Oct 27', parent=s_abs, owner=self.owner)

        ev = TimelineEvent.objects.create(title='Shooting', start_date=date(1881, 10, 26), owner=self.owner)
        ct_ev = ContentType.objects.get_for_model(TimelineEvent)
        EntityCitation.objects.create(content_type=ct_ev, object_id=ev.id, field_name='description', source=s_surv, citation_detail='')
        EntityCitation.objects.create(content_type=ct_ev, object_id=ev.id, field_name='description', source=s_abs, citation_detail='p. 1')
        EntityCitation.objects.create(content_type=ct_ev, object_id=ev.id, field_name='start_date', source=s_abs, citation_detail='col. 2')

        note = SourcedNote.objects.create(content_type=ct_ev, object_id=ev.id, text='Quote', source=s_abs, owner=self.owner)
        p1 = Person.objects.create(name='A', owner=self.owner)
        p2 = Person.objects.create(name='B', owner=self.owner)
        rel = PersonRelationship.objects.create(from_person=p1, to_person=p2, relationship_type='ally', source=s_abs)
        ep = EventParticipant.objects.create(event=ev, person=p1, source=s_abs)
        ov = MapOverlay.objects.create(title='Sanborn 1882', source=s_abs, image='map_overlays/test.png', owner=self.owner)
        ann = MapAnnotation.objects.create(label='Pin', source=s_abs, geometry={'point': [31.7, -110.0]}, owner=self.owner)

        abs_id = s_abs.id
        survivor, log = execute_merge('source', s_surv, s_abs, user=self.owner)
        self.assertFalse(Source.objects.filter(pk=abs_id).exists())
        survivor.refresh_from_db()
        s_child.refresh_from_db()
        note.refresh_from_db()
        rel.refresh_from_db()
        ep.refresh_from_db()
        ov.refresh_from_db()
        ann.refresh_from_db()

        self.assertEqual(survivor.author, 'John Clum')
        self.assertEqual(s_child.parent_id, survivor.id)
        self.assertEqual(EntityCitation.objects.get(content_type=ct_ev, object_id=ev.id, field_name='description', source=survivor).citation_detail, 'p. 1')
        self.assertTrue(EntityCitation.objects.filter(content_type=ct_ev, object_id=ev.id, field_name='start_date', source=survivor).exists())
        self.assertEqual(note.source_id, survivor.id)
        self.assertEqual(rel.source_id, survivor.id)
        self.assertEqual(ep.source_id, survivor.id)
        self.assertEqual(ov.source_id, survivor.id)
        self.assertEqual(ann.source_id, survivor.id)
        self.assertEqual(log.entity_type, 'source')

    def test_tag_merge_unions_all_m2ms(self):
        from .merge import execute_merge
        from .models import Story, Tag

        ev = TimelineEvent.objects.create(title='Tagged Ev', start_date=date(1880, 1, 1), owner=self.owner)
        p = Person.objects.create(name='Tagged Person', owner=self.owner)
        loc = Location.objects.create(name='Tagged Loc', owner=self.owner)
        story = Story.objects.create(title='Tagged Story', owner=self.owner)

        self.tag2.tagged_events.add(ev)
        self.tag2.people.add(p)
        self.tag2.locations.add(loc)
        self.tag2.sources.add(self.src1)
        self.tag2.stories.add(story)

        abs_id = self.tag2.id
        survivor, log = execute_merge('tag', self.tag1, self.tag2, user=self.owner)
        self.assertFalse(Tag.objects.filter(pk=abs_id).exists())
        self.assertTrue(survivor.tagged_events.filter(pk=ev.pk).exists())
        self.assertTrue(survivor.people.filter(pk=p.pk).exists())
        self.assertTrue(survivor.locations.filter(pk=loc.pk).exists())
        self.assertTrue(survivor.sources.filter(pk=self.src1.pk).exists())
        self.assertTrue(survivor.stories.filter(pk=story.pk).exists())
        self.assertEqual(log.entity_type, 'tag')

    def test_merge_endpoints_and_permissions(self):
        from .models import MergeAuditLog

        p1 = Person.objects.create(name='Alice', owner=self.owner)
        p2 = Person.objects.create(name='Alice B', owner=self.owner)
        p_other = Person.objects.create(name='Bob', owner=self.other)

        # Unauthenticated -> 403
        resp = self.client.post(
            '/api/merge/preview/',
            data=json.dumps({'entity_type': 'person', 'survivor_id': p1.id, 'absorbed_id': p2.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)

        # User without edit rights -> 403
        self.client.force_login(self.other)
        resp = self.client.post(
            '/api/merge/preview/',
            data=json.dumps({'entity_type': 'person', 'survivor_id': p1.id, 'absorbed_id': p2.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)

        # Owner cannot merge someone else's unshared record -> 403
        self.client.force_login(self.owner)
        resp = self.client.post(
            '/api/merge/execute/',
            data=json.dumps({'entity_type': 'person', 'survivor_id': p1.id, 'absorbed_id': p_other.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)

        # Self-merge -> 400
        resp = self.client.post(
            '/api/merge/preview/',
            data=json.dumps({'entity_type': 'person', 'survivor_id': p1.id, 'absorbed_id': p1.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

        # Preview succeeds without deleting p2
        resp = self.client.post(
            '/api/merge/preview/',
            data=json.dumps({'entity_type': 'person', 'survivor_id': p1.id, 'absorbed_id': p2.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(Person.objects.filter(pk=p2.id).exists())

        # Execute succeeds and returns serialized survivor + audit log
        resp = self.client.post(
            '/api/merge/execute/',
            data=json.dumps({'entity_type': 'person', 'survivor_id': p1.id, 'absorbed_id': p2.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['survivor_id'], p1.id)
        self.assertEqual(data['audit_log']['absorbed_id'], p2.id)
        self.assertFalse(Person.objects.filter(pk=p2.id).exists())
        self.assertTrue(MergeAuditLog.objects.filter(survivor_id=p1.id, absorbed_id=p2.id).exists())

    def test_event_merge_transfers_all_relations_and_audit_log(self):
        from django.contrib.contenttypes.models import ContentType
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .merge import preview_merge
        from .models import (
            DisputedFact,
            EntityCitation,
            EventImage,
            EventParticipant,
            MapAnnotation,
            MergeAuditLog,
            ResearchQuestion,
            SourcedNote,
            Story,
            StoryEvent,
            TimelineCollaborator,
        )

        tl2 = Timeline.objects.create(name='Secondary Merge TL', owner=self.owner)
        loc_start = Location.objects.create(name='Tombstone', owner=self.owner)
        loc_end = Location.objects.create(name='Tucson', owner=self.owner)

        p_shared = Person.objects.create(name='Wyatt Earp', owner=self.owner)
        p_extra = Person.objects.create(name='Doc Holliday', owner=self.owner)

        ev_surv = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            description='Primary shootout description.',
            start_date_jdn=2408380,
            owner=self.owner,
        )
        ev_surv.timelines.add(self.tl)
        ev_surv.tags.add(self.tag1)

        ev_abs = TimelineEvent.objects.create(
            title='O.K. Corral Street Fight',
            description='Alternate account of the Fremont Street shootout.',
            start_date_jdn=2408380,
            location=loc_start,
            end_location=loc_end,
            link='https://example.com/ok-corral',
            wikipedia_url='https://en.wikipedia.org/wiki/Gunfight_at_the_O.K._Corral',
            image=SimpleUploadedFile('abs_ev.png', b'PNGDATA', content_type='image/png'),
            owner=self.owner,
        )
        ev_abs.timelines.add(self.tl, tl2)
        ev_abs.tags.add(self.tag1, self.tag2)

        ev_child = TimelineEvent.objects.create(
            title='Aftermath Inquest',
            parent=ev_abs,
            start_date_jdn=2408381,
            owner=self.owner,
        )
        ev_child.timelines.add(self.tl)

        # Participants: shared person + distinct person
        EventParticipant.objects.create(event=ev_surv, person=p_shared, role='Deputy')
        EventParticipant.objects.create(event=ev_abs, person=p_shared, role='Eyewitness', source=self.src1)
        EventParticipant.objects.create(event=ev_abs, person=p_extra, role='Participant', source=self.src2)

        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        SourcedNote.objects.create(
            content_type=ev_ct,
            object_id=ev_abs.id,
            note_type='quote',
            text='Thirty seconds of gunfire.',
            source=self.src1,
            owner=self.owner,
        )
        EntityCitation.objects.create(
            content_type=ev_ct,
            object_id=ev_surv.id,
            field_name='description',
            source=self.src1,
            citation_detail='',
        )
        EntityCitation.objects.create(
            content_type=ev_ct,
            object_id=ev_abs.id,
            field_name='description',
            source=self.src1,
            citation_detail='p. 12',
        )
        EntityCitation.objects.create(
            content_type=ev_ct,
            object_id=ev_abs.id,
            field_name='start_date',
            source=self.src2,
            citation_detail='col. 2',
        )
        DisputedFact.objects.create(
            content_type=ev_ct,
            object_id=ev_abs.id,
            field_name='start_date',
            alternative_value='Oct 26, 1881',
            source=self.src2,
        )
        ResearchQuestion.objects.create(
            content_type=ev_ct,
            object_id=ev_abs.id,
            question='Who fired the first shot?',
            owner=self.owner,
        )
        EventImage.objects.create(
            event=ev_abs,
            image=SimpleUploadedFile('gallery.png', b'PNGDATA2', content_type='image/png'),
            caption='Fremont Street',
        )
        story = Story.objects.create(title='Tombstone Tour', timeline=self.tl, owner=self.owner)
        StoryEvent.objects.create(story=story, event=ev_abs, sequence=1)
        ann = MapAnnotation.objects.create(
            label='Corral Marker',
            timeline=self.tl,
            event=ev_abs,
            geometry={'point': [31.713, -110.067]},
            owner=self.owner,
        )

        # Preview check
        preview = preview_merge('event', ev_surv, ev_abs, user=self.owner)
        self.assertEqual(preview['summary']['participants'], 2)
        self.assertEqual(preview['summary']['notes'], 1)
        self.assertEqual(preview['summary']['citations'], 2)
        self.assertEqual(preview['summary']['disputes'], 1)
        self.assertEqual(preview['summary']['research_questions'], 1)

        # Execute via dedicated /api/events/<survivor_id>/merge/ endpoint
        self.client.force_login(self.owner)
        resp = self.client.post(
            f'/api/events/{ev_surv.id}/merge/',
            data=json.dumps({'absorbed_id': ev_abs.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['status'], 'ok')
        self.assertEqual(data['entity_type'], 'event')
        self.assertEqual(data['survivor_id'], ev_surv.id)
        self.assertEqual(data['audit_log']['entity_type'], 'event')

        self.assertFalse(TimelineEvent.objects.filter(pk=ev_abs.id).exists())
        ev_surv.refresh_from_db()
        self.assertEqual(ev_surv.description, 'Primary shootout description.')
        self.assertEqual(ev_surv.location_id, loc_start.id)
        self.assertEqual(ev_surv.end_location_id, loc_end.id)
        self.assertEqual(ev_surv.link, 'https://example.com/ok-corral')
        self.assertEqual(ev_surv.wikipedia_url, 'https://en.wikipedia.org/wiki/Gunfight_at_the_O.K._Corral')
        self.assertTrue(bool(ev_surv.image))

        # Participants merged cleanly without duplicating (event, person)
        eps = {ep.person_id: ep for ep in EventParticipant.objects.filter(event=ev_surv)}
        self.assertEqual(set(eps.keys()), {p_shared.id, p_extra.id})
        self.assertIn('Deputy', eps[p_shared.id].role)
        self.assertIn('Eyewitness', eps[p_shared.id].role)
        self.assertEqual(eps[p_shared.id].source_id, self.src1.id)

        # Generic relations, tags, timelines, images, children, stories, map annotations
        notes = list(SourcedNote.objects.filter(content_type=ev_ct, object_id=ev_surv.id))
        self.assertEqual(len(notes), 2)
        self.assertTrue(any('Thirty seconds of gunfire.' in n.text for n in notes))
        self.assertTrue(any('O.K. Corral Street Fight' in n.text and n.is_private for n in notes))
        self.assertEqual(EntityCitation.objects.filter(content_type=ev_ct, object_id=ev_surv.id).count(), 2)
        self.assertEqual(DisputedFact.objects.filter(content_type=ev_ct, object_id=ev_surv.id).count(), 1)
        self.assertEqual(ResearchQuestion.objects.filter(content_type=ev_ct, object_id=ev_surv.id).count(), 1)
        self.assertEqual(set(ev_surv.tags.values_list('id', flat=True)), {self.tag1.id, self.tag2.id})
        self.assertEqual(set(ev_surv.timelines.values_list('id', flat=True)), {self.tl.id, tl2.id})
        self.assertEqual(EventImage.objects.filter(event=ev_surv).count(), 1)
        self.assertEqual(StoryEvent.objects.filter(story=story, event=ev_surv).count(), 1)

        ev_child.refresh_from_db()
        self.assertEqual(ev_child.parent_id, ev_surv.id)
        ann.refresh_from_db()
        self.assertEqual(ann.event_id, ev_surv.id)

        log = MergeAuditLog.objects.filter(entity_type='event', survivor_id=ev_surv.id, absorbed_id=ev_abs.id).first()
        self.assertIsNotNone(log)

        # History endpoint interleaves event merge audit log
        hist_resp = self.client.get(f'/api/history/event/{ev_surv.id}/')
        self.assertEqual(hist_resp.status_code, 200)
        hist_items = hist_resp.json().get('history', [])
        self.assertTrue(any(item.get('change_type') == 'merge' for item in hist_items))

        # Permissions & self-merge checks
        ev_other = TimelineEvent.objects.create(title='Other Event', start_date_jdn=2408390, owner=self.other)
        other_tl = Timeline.objects.create(name='Other TL', owner=self.other)
        ev_other.timelines.add(other_tl)

        # Self-merge -> 400
        self_resp = self.client.post(
            f'/api/events/{ev_surv.id}/merge/',
            data=json.dumps({'absorbed_id': ev_surv.id}),
            content_type='application/json',
        )
        self.assertEqual(self_resp.status_code, 400)

        # Unrelated event -> 403
        perm_resp = self.client.post(
            f'/api/events/{ev_surv.id}/merge/',
            data=json.dumps({'absorbed_id': ev_other.id}),
            content_type='application/json',
        )
        self.assertEqual(perm_resp.status_code, 403)

        # Timeline editor collaborator can merge via form POST
        collab_user = self.other
        TimelineCollaborator.objects.create(timeline=self.tl, user=collab_user, role='editor')
        ev_dup2 = TimelineEvent.objects.create(title='Dup Two', start_date_jdn=2408382, owner=self.owner)
        ev_dup2.timelines.add(self.tl)
        self.client.force_login(collab_user)
        form_resp = self.client.post(f'/api/events/{ev_surv.id}/merge/', data={'absorbed_id': ev_dup2.id})
        self.assertEqual(form_resp.status_code, 200)
        self.assertFalse(TimelineEvent.objects.filter(pk=ev_dup2.id).exists())


class DuplicateDetectionTestCase(TestCase):
    def setUp(self):
        from django.contrib.auth.models import Group, User
        self.owner = User.objects.create_user(username='dup_owner', password='pw')
        self.other = User.objects.create_user(username='dup_other', password='pw')
        self.researcher = User.objects.create_user(username='dup_researcher', password='pw')
        group, _ = Group.objects.get_or_create(name='Researchers')
        self.researcher.groups.add(group)

        self.tl = Timeline.objects.create(name='Dup TL', owner=self.owner)
        self.other_tl = Timeline.objects.create(name='Other Dup TL', owner=self.other)

    def test_person_scoring_tiers_and_contradictions(self):
        from .dates import astro_to_jdn
        from .duplicates import find_duplicates
        from .models import EventParticipant, PersonAlias

        tombstone = Location.objects.create(name='Tombstone', owner=self.owner)

        # 1. Definite: honorific + middle initial stripped + compatible birth year
        p_def_a = Person.objects.create(
            name='Capt. John H. Holliday',
            birth_date_jdn=astro_to_jdn(1851, 8, 14),
            owner=self.owner,
        )
        p_def_b = Person.objects.create(
            name='John Holliday',
            birth_date_jdn=astro_to_jdn(1851, 1, 1),
            owner=self.owner,
        )

        # 2. Definite via alias + shared location
        p_alias_a = Person.objects.create(name='Morgan Earp', birth_location=tombstone, owner=self.owner)
        PersonAlias.objects.create(person=p_alias_a, name='Doc', alias_type='nickname')
        p_alias_b = Person.objects.create(name='Doc', birth_location=tombstone, owner=self.owner)

        # 3. Probable: J. Smith vs John A. Smith with compatible birth year
        p_prob_a = Person.objects.create(
            name='J. Smith',
            birth_date_jdn=astro_to_jdn(1840, 1, 1),
            owner=self.owner,
        )
        p_prob_b = Person.objects.create(
            name='John A. Smith',
            birth_date_jdn=astro_to_jdn(1841, 1, 1),
            owner=self.owner,
        )

        # 4. Possible: moderate similarity (0.68-0.81) without contradictions
        p_poss_a = Person.objects.create(name='William Wallace', owner=self.owner)
        p_poss_b = Person.objects.create(name='Willem Wallas', owner=self.owner)

        # 5. Hard-excluded: contradictory exact birth years (> 2 years apart)
        p_contra_b_a = Person.objects.create(
            name='William Clanton',
            birth_date_jdn=astro_to_jdn(1862, 1, 1),
            birth_date_precision='exact',
            owner=self.owner,
        )
        p_contra_b_b = Person.objects.create(
            name='William Clanton',
            birth_date_jdn=astro_to_jdn(1870, 1, 1),
            birth_date_precision='exact',
            owner=self.owner,
        )

        # 6. Hard-excluded: contradictory exact death years (> 2 years apart)
        p_contra_d_a = Person.objects.create(
            name='Robert McLaury',
            death_date_jdn=astro_to_jdn(1881, 10, 26),
            death_date_precision='exact',
            owner=self.owner,
        )
        p_contra_d_b = Person.objects.create(
            name='Robert McLaury',
            death_date_jdn=astro_to_jdn(1895, 1, 1),
            death_date_precision='exact',
            owner=self.owner,
        )

        # 7. Circa birth years > 2 years apart should NOT be hard-excluded
        p_circa_a = Person.objects.create(
            name='Frank Leslie',
            birth_date_jdn=astro_to_jdn(1842, 1, 1),
            birth_date_precision='circa',
            owner=self.owner,
        )
        p_circa_b = Person.objects.create(
            name='Frank Leslie',
            birth_date_jdn=astro_to_jdn(1848, 1, 1),
            birth_date_precision='circa',
            owner=self.owner,
        )

        ev = TimelineEvent.objects.create(
            title='O.K. Corral',
            start_date_jdn=astro_to_jdn(1881, 10, 26),
            owner=self.owner,
        )
        ev.timelines.add(self.tl)
        EventParticipant.objects.create(event=ev, person=p_def_a)

        res = find_duplicates('person', self.owner)
        def_pairs = {frozenset((c['left']['id'], c['right']['id'])): c for c in res['definite']}
        prob_pairs = {frozenset((c['left']['id'], c['right']['id'])): c for c in res['probable']}
        poss_pairs = {frozenset((c['left']['id'], c['right']['id'])): c for c in res['possible']}
        all_pairs = set(def_pairs) | set(prob_pairs) | set(poss_pairs)

        self.assertIn(frozenset((p_def_a.id, p_def_b.id)), def_pairs)
        self.assertIn(frozenset((p_alias_a.id, p_alias_b.id)), def_pairs)
        alias_reasons = ' '.join(def_pairs[frozenset((p_alias_a.id, p_alias_b.id))]['reasons'])
        self.assertIn("Matches alias 'Doc'", alias_reasons)
        self.assertIn('Both linked to Tombstone', alias_reasons)

        self.assertIn(frozenset((p_prob_a.id, p_prob_b.id)), prob_pairs)
        self.assertIn(frozenset((p_poss_a.id, p_poss_b.id)), poss_pairs)
        self.assertIn(frozenset((p_circa_a.id, p_circa_b.id)), all_pairs)

        self.assertNotIn(frozenset((p_contra_b_a.id, p_contra_b_b.id)), all_pairs)
        self.assertNotIn(frozenset((p_contra_d_a.id, p_contra_d_b.id)), all_pairs)

    def test_location_close_vs_distant_coordinates(self):
        from .duplicates import find_duplicates

        # Close (< 5 km): ~0.3 km apart -> Definite
        loc_a = Location.objects.create(name='St. Louis', coordinates='38.6270, -90.1994', owner=self.owner)
        loc_b = Location.objects.create(name='St Louis', coordinates='38.6285, -90.1970', owner=self.owner)

        # Distant (> 5 km): Tombstone vs Tucson (~100 km apart) -> Excluded
        loc_far_a = Location.objects.create(name='Silver City', coordinates='31.7126, -110.0676', owner=self.owner)
        loc_far_b = Location.objects.create(name='Silver City', coordinates='32.7701, -108.2803', owner=self.owner)

        res = find_duplicates('location', self.owner)
        def_pairs = {frozenset((c['left']['id'], c['right']['id'])) for c in res['definite']}
        all_pairs = (
            def_pairs
            | {frozenset((c['left']['id'], c['right']['id'])) for c in res['probable']}
            | {frozenset((c['left']['id'], c['right']['id'])) for c in res['possible']}
        )
        self.assertIn(frozenset((loc_a.id, loc_b.id)), def_pairs)
        self.assertNotIn(frozenset((loc_far_a.id, loc_far_b.id)), all_pairs)

    def test_source_matching_author_and_year(self):
        from .duplicates import find_duplicates
        from .models import Source

        s_a = Source.objects.create(
            title='The Tombstone Epitaph',
            author='John P. Clum',
            publication_date='1881',
            owner=self.owner,
        )
        s_b = Source.objects.create(
            title='Tombstone Epitaph',
            author='John P. Clum',
            publication_date='October 1881',
            owner=self.owner,
        )

        res = find_duplicates('source', self.owner)
        def_pairs = {frozenset((c['left']['id'], c['right']['id'])): c for c in res['definite']}
        self.assertIn(frozenset((s_a.id, s_b.id)), def_pairs)
        reasons_txt = ' '.join(def_pairs[frozenset((s_a.id, s_b.id))]['reasons'])
        self.assertIn('Matching author', reasons_txt)
        self.assertIn('Matching year', reasons_txt)

    def test_api_permissions_scoping_and_session_dismissal(self):
        import json
        from .dates import astro_to_jdn
        from .models import EventParticipant

        p1 = Person.objects.create(name='Wyatt Earp', birth_date_jdn=astro_to_jdn(1848, 3, 19), owner=self.owner)
        p2 = Person.objects.create(name='Wyatt Earp', birth_date_jdn=astro_to_jdn(1848, 3, 19), owner=self.owner)
        p_other_1 = Person.objects.create(name='Ike Clanton', owner=self.other)
        p_other_2 = Person.objects.create(name='Ike Clanton', owner=self.other)

        ev = TimelineEvent.objects.create(title='Scoped Event', start_date_jdn=astro_to_jdn(1881, 10, 26), owner=self.owner)
        ev.timelines.add(self.tl)
        EventParticipant.objects.create(event=ev, person=p1)
        EventParticipant.objects.create(event=ev, person=p2)

        # Anonymous user rejected
        resp = self.client.get('/api/duplicates/?type=person')
        self.assertEqual(resp.status_code, 403)

        # Non-editor user (no owned/collab timelines) rejected
        self.client.force_login(self.other)
        resp = self.client.get(f'/api/duplicates/?type=person&timeline_id={self.tl.id}')
        self.assertEqual(resp.status_code, 403)

        # Owner sees only own/editable pairs, not other user's pairs
        self.client.force_login(self.owner)
        resp = self.client.get(f'/api/duplicates/?type=person&timeline_id={self.tl.id}')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['counts']['definite'], 1)
        pair_ids = {data['definite'][0]['left']['id'], data['definite'][0]['right']['id']}
        self.assertEqual(pair_ids, {p1.id, p2.id})

        # Researcher sees all
        self.client.force_login(self.researcher)
        resp = self.client.get('/api/duplicates/?type=person')
        self.assertEqual(resp.status_code, 200)
        all_pair_sets = {
            frozenset((c['left']['id'], c['right']['id']))
            for tier in ('definite', 'probable', 'possible')
            for c in resp.json()[tier]
        }
        self.assertIn(frozenset((p_other_1.id, p_other_2.id)), all_pair_sets)

        # Dismiss pair in session as owner
        self.client.force_login(self.owner)
        resp = self.client.post(
            '/api/duplicates/dismiss/',
            data=json.dumps({'entity_type': 'person', 'left_id': p1.id, 'right_id': p2.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['pair_key'], f'person:{min(p1.id, p2.id)}:{max(p1.id, p2.id)}')

        # Subsequent scan omits dismissed pair
        resp = self.client.get(f'/api/duplicates/?type=person&timeline_id={self.tl.id}')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['counts']['total'], 0)


class StagingWorkflowTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from .models import Source
        self.user = User.objects.create_user(username='staging_editor', password='pw', is_staff=True)
        self.other = User.objects.create_user(username='staging_other', password='pw', is_staff=True)
        self.viewer = User.objects.create_user(username='staging_viewer', password='pw', is_staff=False)
        self.tl = Timeline.objects.create(name='Tombstone 1881', owner=self.user)
        self.other_tl = Timeline.objects.create(name='Other TL', owner=self.other)
        self.source = Source.objects.create(title='Tombstone Epitaph', owner=self.user)

    def test_schema_endpoint_requires_editor_and_returns_passage_schema(self):
        self.client.force_login(self.viewer)
        resp = self.client.get('/api/staging/schema/')
        self.assertEqual(resp.status_code, 403)

        self.client.force_login(self.user)
        resp = self.client.get('/api/staging/schema/')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertNotIn('prompt', data)
        self.assertIn('schema', data)
        self.assertEqual(data['schema']['title'], 'TimeWritPassageIngestionBatch')
        self.assertEqual(data['relevance_levels'], ['high', 'medium', 'low'])

    def test_batch_creation_validation_and_permissions(self):
        self.client.force_login(self.user)

        # Empty records list rejected
        resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({'title': 'Bad', 'records': []}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

        # Invalid record_type rejected
        resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({'records': [{'record_type': 'bogus', 'payload': {'name': 'X'}}]}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

        # Missing required payload field rejected
        resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({'records': [{'record_type': 'person', 'payload': {}}]}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 400)

        # Unauthorized timeline rejected
        resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({
                'timeline_id': self.other_tl.id,
                'records': [{'record_type': 'person', 'payload': {'name': 'Virgil Earp'}}],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 403)

    def test_auto_matching_incremental_patch_and_inferred_preservation(self):
        import datetime
        existing_person = Person.objects.create(
            name='Wyatt Earp',
            birth_date=datetime.date(1848, 3, 19),
            description='Curated bio.',
            owner=self.user,
        )
        existing_loc = Location.objects.create(
            name='Tombstone, Arizona',
            owner=self.user,
        )
        existing_event = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            start_date=datetime.date(1881, 10, 26),
            location=existing_loc,
            owner=self.user,
        )
        existing_event.timelines.add(self.tl)

        self.client.force_login(self.user)
        payload = {
            'title': 'Epitaph Oct 27',
            'timeline_id': self.tl.id,
            'source_id': self.source.id,
            'raw_json': {
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Wyatt Earp was unhurt.',
                        'citation_detail': 'p. 2, col. 1',
                        'is_inferred': False,
                        'payload': {'name': 'Wyatt Earp', 'aliases': ['W. S. Earp']},
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'In Tombstone, Arizona...',
                        'citation_detail': 'p. 2',
                        'is_inferred': False,
                        'payload': {'name': 'Tombstone, Arizona'},
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'The shooting took place near the corral.',
                        'citation_detail': 'p. 2, col. 2',
                        'is_inferred': True,
                        'payload': {
                            'title': 'Gunfight at the O.K. Corral',
                            'start_date': '1881-10-26',
                        },
                    },
                ],
            },
        }
        resp = self.client.post('/api/staging/batches/', data=json.dumps(payload), content_type='application/json')
        self.assertEqual(resp.status_code, 201)
        batch_data = resp.json()['batch']
        recs = batch_data['records']
        self.assertEqual(recs[0]['matched_entity_id'], existing_person.id)
        self.assertEqual(recs[1]['matched_entity_id'], existing_loc.id)
        self.assertEqual(recs[2]['matched_entity_id'], existing_event.id)
        self.assertTrue(recs[2]['is_inferred'])

        # Incremental patch: edit payload, reviewer_notes, and approve record 0
        rec0_id = recs[0]['id']
        patch_resp = self.client.patch(
            f'/api/staging/records/{rec0_id}/',
            data=json.dumps({
                'review_status': 'approved',
                'reviewer_notes': 'Confirmed against 1880 census.',
                'payload': {'name': 'Wyatt Earp', 'aliases': ['W. S. Earp', 'Marshal Earp']},
            }),
            content_type='application/json',
        )
        self.assertEqual(patch_resp.status_code, 200)
        self.assertEqual(patch_resp.json()['record']['review_status'], 'approved')
        self.assertEqual(patch_resp.json()['counts']['approved'], 1)

        # Bulk approve via records/bulk-action approves record 1 while leaving record 2 (is_inferred=True) pending
        bulk_resp = self.client.post(
            f"/api/staging/batches/{batch_data['id']}/records/bulk-action/",
            data=json.dumps({'action': 'approve', 'record_ids': [recs[1]['id']]}),
            content_type='application/json',
        )
        self.assertEqual(bulk_resp.status_code, 200)
        self.assertEqual(bulk_resp.json()['updated_count'], 1)
        updated_recs = {r['id']: r for r in bulk_resp.json()['batch']['records']}
        self.assertEqual(updated_recs[recs[1]['id']]['review_status'], 'approved')
        self.assertEqual(updated_recs[recs[2]['id']]['review_status'], 'pending')

    def test_atomic_commit_enriches_matched_creates_new_and_attaches_quote_notes(self):
        from .models import EventParticipant, PersonAlias, SourcedNote
        existing_person = Person.objects.create(
            name='Doc Holliday',
            description='Existing curated description.',
            owner=self.user,
        )
        self.client.force_login(self.user)

        resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({
                'title': 'Atomic Commit Test',
                'timeline_id': self.tl.id,
                'source_id': self.source.id,
                'raw_json': {
                    'records': [
                        {
                            'record_type': 'person',
                            'verbatim_quote': 'Dr. John H. Holliday was present.',
                            'citation_detail': 'p. 3, col. 1',
                            'is_inferred': False,
                            'payload': {'name': 'Doc Holliday', 'description': 'Should not overwrite', 'aliases': ['John H. Holliday']},
                        },
                        {
                            'record_type': 'event',
                            'verbatim_quote': 'On March 15, 44 BCE, Caesar was slain.',
                            'citation_detail': 'fol. 4',
                            'is_inferred': False,
                            'payload': {
                                'title': 'Assassination of Caesar',
                                'start_date': '44 BCE',
                                'participants': [{'name': 'Doc Holliday', 'role': 'Anachronistic Witness'}],
                            },
                        },
                        {
                            'record_type': 'sourced_note',
                            'verbatim_quote': 'Direct quote note text.',
                            'citation_detail': 'p. 5',
                            'is_inferred': False,
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Doc Holliday',
                                'note_type': 'quote',
                                'label': 'Testimony',
                                'text': 'Direct quote note text.',
                            },
                        },
                        {
                            'record_type': 'person',
                            'verbatim_quote': 'Rejected person quote.',
                            'citation_detail': 'p. 9',
                            'is_inferred': True,
                            'payload': {'name': 'Rejected Person'},
                        },
                        {
                            'record_type': 'location',
                            'verbatim_quote': 'Pending location quote.',
                            'citation_detail': 'p. 10',
                            'is_inferred': True,
                            'payload': {'name': 'Pending Location'},
                        },
                    ],
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 201)
        batch = resp.json()['batch']
        recs = batch['records']

        # Approve first 3, reject 4th, leave 5th pending
        for idx in range(3):
            self.client.patch(
                f"/api/staging/records/{recs[idx]['id']}/",
                data=json.dumps({'review_status': 'approved'}),
                content_type='application/json',
            )
        self.client.patch(
            f"/api/staging/records/{recs[3]['id']}/",
            data=json.dumps({'review_status': 'rejected'}),
            content_type='application/json',
        )

        commit_resp = self.client.post(
            f"/api/staging/batches/{batch['id']}/commit/",
            data=json.dumps({}),
            content_type='application/json',
        )
        self.assertEqual(commit_resp.status_code, 200)
        summary = commit_resp.json()['summary']
        self.assertEqual(summary['committed_count'], 3)
        self.assertEqual(summary['skipped_count'], 2)
        self.assertEqual(summary['sourced_notes_attached'], 2)  # person + event; sourced_note doesn't duplicate itself
        self.assertEqual(summary['batch_status'], 'draft')  # pending location remains

        # Existing curated description was NOT overwritten, alias was added
        existing_person.refresh_from_db()
        self.assertEqual(existing_person.description, 'Existing curated description.')
        self.assertTrue(PersonAlias.objects.filter(person=existing_person, name='John H. Holliday').exists())

        # New BCE event created with JDN and linked to timeline + participant
        ev = TimelineEvent.objects.get(title='Assassination of Caesar')
        self.assertIsNotNone(ev.start_date_jdn)
        self.assertTrue(ev.timelines.filter(pk=self.tl.id).exists())
        self.assertTrue(EventParticipant.objects.filter(event=ev, person=existing_person, role='Anachronistic Witness').exists())

        # Verbatim quote SourcedNotes attached to both matched person and new event
        person_ct = ContentType.objects.get_for_model(Person)
        event_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=person_ct,
                object_id=existing_person.id,
                note_type='quote',
                text='Dr. John H. Holliday was present.',
                source=self.source,
                citation_detail='p. 3, col. 1',
            ).exists()
        )
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=event_ct,
                object_id=ev.id,
                note_type='quote',
                text='On March 15, 44 BCE, Caesar was slain.',
                source=self.source,
            ).exists()
        )

        # Rejected and pending records were NOT created
        self.assertFalse(Person.objects.filter(name='Rejected Person').exists())
        self.assertFalse(Location.objects.filter(name='Pending Location').exists())

        # Committed record cannot be patched
        locked_resp = self.client.patch(
            f"/api/staging/records/{recs[0]['id']}/",
            data=json.dumps({'review_status': 'rejected'}),
            content_type='application/json',
        )
        self.assertEqual(locked_resp.status_code, 400)

    def test_legacy_extract_route_removed_and_reconcile_never_stores_key(self):
        from unittest.mock import MagicMock, patch
        from .staging import create_staging_batch

        self.client.force_login(self.user)
        # Legacy /api/staging/extract/ endpoint has been removed
        legacy_resp = self.client.post('/api/staging/extract/', data='{}', content_type='application/json')
        self.assertEqual(legacy_resp.status_code, 404)

        batch = create_staging_batch(
            self.user,
            {
                'theme': 'Key Hygiene Check',
                'passages': [
                    {
                        'passage_id': 'P1',
                        'quote': 'Ike Clanton fled the scene.',
                        'citation_detail': 'p. 1',
                        'relevance': 'high',
                        'extractions': [
                            {'record_type': 'person', 'payload': {'name': 'Ike Clanton'}}
                        ],
                    }
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        rec = batch.records.first()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': json.dumps({
                'recommendations': [
                    {'record_id': rec.id, 'reconcile_action': 'create_new', 'confidence': 0.9, 'reason': 'New person.'}
                ]
            })}]}}]
        }

        secret_key = 'AIza-test-user-byok-key-12345'
        with patch('timeline.staging.requests.post', return_value=mock_resp) as mock_post:
            resp = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': secret_key}),
                content_type='application/json',
            )

        self.assertEqual(resp.status_code, 200)
        mock_post.assert_called_once()
        _, kwargs = mock_post.call_args
        self.assertEqual(kwargs['headers']['x-goog-api-key'], secret_key)
        self.assertNotIn(secret_key, mock_post.call_args[0][0])
        self.assertNotIn(secret_key, json.dumps(resp.json()))

        batch.refresh_from_db()
        self.assertNotIn(secret_key, json.dumps(batch.raw_json))
        self.assertNotIn(secret_key, json.dumps(batch.reconcile_meta))

    def test_legacy_import_page_replaces_csv_prompt_with_staging_prompt(self):
        self.client.force_login(self.user)
        resp = self.client.get(reverse('import_data'))
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(resp.url, f"{reverse('index')}?open_staging=1")

    def test_topbar_add_links_deep_link_on_non_workspace_pages(self):
        self.client.force_login(self.user)
        for url_name in ('sources_library', 'help_index'):
            resp = self.client.get(reverse(url_name))
            self.assertEqual(resp.status_code, 200)
            html = resp.content.decode('utf-8')
            self.assertIn(f'href="{reverse("index")}?open_bulk=1"', html)
            self.assertIn(f'href="{reverse("index")}?open_staging=1"', html)
            self.assertIn(f'href="{reverse("index")}?view=map"', html)
            self.assertNotIn('href="#" data-quick-add="bulk"', html)
            self.assertNotIn('href="#" data-quick-add="staging"', html)
            self.assertNotIn('href="#" data-quick-add="map_overlay"', html)

    def test_ingestion_batch_registered_in_admin(self):
        from django.contrib import admin
        self.assertIn(IngestionBatch, admin.site._registry)

    def test_delete_draft_batch_permissions_and_committed_protection(self):
        from django.contrib.auth.models import User
        from .models import StagedRecord, TimelineCollaborator
        from .staging import commit_batch, create_staging_batch

        collab_user = User.objects.create_user(username='staging_collab', password='pw', is_staff=False)
        TimelineCollaborator.objects.create(timeline=self.tl, user=collab_user, role='editor')
        superuser = User.objects.create_superuser(username='staging_super', password='pw', email='s@example.com')

        raw = {
            'title': 'Draft To Delete',
            'records': [{'record_type': 'person', 'verbatim_quote': 'A', 'citation_detail': '', 'is_inferred': False, 'payload': {'name': 'Person One'}}],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id)
        rec_id = batch.records.first().id

        # Viewer and unrelated staff cannot delete
        self.client.force_login(self.viewer)
        self.assertEqual(self.client.post(f'/api/staging/batches/{batch.id}/delete/', data='{}', content_type='application/json').status_code, 403)
        self.client.force_login(self.other)
        self.assertEqual(self.client.post(f'/api/staging/batches/{batch.id}/delete/', data='{}', content_type='application/json').status_code, 403)
        self.assertTrue(IngestionBatch.objects.filter(pk=batch.id).exists())

        # Timeline editor collaborator can delete
        self.client.force_login(collab_user)
        resp = self.client.post(f'/api/staging/batches/{batch.id}/delete/', data='{}', content_type='application/json')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['deleted_records'], 1)
        self.assertFalse(IngestionBatch.objects.filter(pk=batch.id).exists())
        self.assertFalse(StagedRecord.objects.filter(pk=rec_id).exists())

        # Owner can delete
        batch2 = create_staging_batch(self.user, raw, timeline_id=self.tl.id)
        self.client.force_login(self.user)
        self.assertEqual(self.client.post(f'/api/staging/batches/{batch2.id}/delete/', data='{}', content_type='application/json').status_code, 200)
        self.assertFalse(IngestionBatch.objects.filter(pk=batch2.id).exists())

        # Global researcher (superuser) can delete
        batch3 = create_staging_batch(self.user, raw, timeline_id=self.tl.id)
        self.client.force_login(superuser)
        self.assertEqual(self.client.post(f'/api/staging/batches/{batch3.id}/delete/', data='{}', content_type='application/json').status_code, 200)
        self.assertFalse(IngestionBatch.objects.filter(pk=batch3.id).exists())

        # Committed batch cannot be deleted
        committed_batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id)
        committed_batch.records.update(review_status='approved')
        commit_batch(committed_batch, self.user)
        committed_batch.refresh_from_db()
        self.assertEqual(committed_batch.status, 'committed')

        self.client.force_login(self.user)
        del_resp = self.client.post(f'/api/staging/batches/{committed_batch.id}/delete/', data='{}', content_type='application/json')
        self.assertEqual(del_resp.status_code, 400)
        self.assertIn('Committed batches cannot be deleted', del_resp.json()['error'])
        self.assertTrue(IngestionBatch.objects.filter(pk=committed_batch.id).exists())

        # Partially committed batch (draft with a committed record) also cannot be deleted
        partial_raw = {
            'title': 'Partial Committed Batch',
            'records': [
                {'record_type': 'person', 'verbatim_quote': 'A', 'citation_detail': '', 'is_inferred': False, 'payload': {'name': 'Person Two'}},
                {'record_type': 'person', 'verbatim_quote': 'B', 'citation_detail': '', 'is_inferred': True, 'payload': {'name': 'Person Three'}},
            ],
        }
        partial_batch = create_staging_batch(self.user, partial_raw, timeline_id=self.tl.id)
        first_rec = partial_batch.records.first()
        first_rec.review_status = 'approved'
        first_rec.save()
        commit_batch(partial_batch, self.user)
        partial_batch.refresh_from_db()
        self.assertEqual(partial_batch.status, 'draft')
        partial_del = self.client.post(f'/api/staging/batches/{partial_batch.id}/delete/', data='{}', content_type='application/json')
        self.assertEqual(partial_del.status_code, 400)
        self.assertTrue(IngestionBatch.objects.filter(pk=partial_batch.id).exists())

    def test_update_draft_batch_metadata(self):
        from .models import Source
        from .staging import commit_batch, create_staging_batch

        src2 = Source.objects.create(title='Cochise County Records', owner=self.user)
        batch = create_staging_batch(
            self.user,
            {'title': 'Initial Title', 'records': [{'record_type': 'person', 'verbatim_quote': '', 'citation_detail': '', 'is_inferred': False, 'payload': {'name': 'Morgan Earp'}}]},
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )

        # Unauthorized user blocked
        self.client.force_login(self.other)
        self.assertEqual(
            self.client.post(f'/api/staging/batches/{batch.id}/update/', data=json.dumps({'title': 'Hacked'}), content_type='application/json').status_code,
            403,
        )

        # Owner updates title and source_id
        self.client.force_login(self.user)
        resp = self.client.post(
            f'/api/staging/batches/{batch.id}/update/',
            data=json.dumps({'title': 'Updated Epitaph Batch', 'source_id': src2.id}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        batch.refresh_from_db()
        self.assertEqual(batch.title, 'Updated Epitaph Batch')
        self.assertEqual(batch.source_id, src2.id)

        # Clearing source_id works
        resp_clear = self.client.post(
            f'/api/staging/batches/{batch.id}/update/',
            data=json.dumps({'source_id': None}),
            content_type='application/json',
        )
        self.assertEqual(resp_clear.status_code, 200)
        batch.refresh_from_db()
        self.assertIsNone(batch.source_id)

        # Empty title rejected
        resp_empty = self.client.post(
            f'/api/staging/batches/{batch.id}/update/',
            data=json.dumps({'title': '   '}),
            content_type='application/json',
        )
        self.assertEqual(resp_empty.status_code, 400)

        # Committed batch cannot be updated
        batch.records.update(review_status='approved')
        commit_batch(batch, self.user)
        self.assertEqual(
            self.client.post(f'/api/staging/batches/{batch.id}/update/', data=json.dumps({'title': 'Too Late'}), content_type='application/json').status_code,
            400,
        )

    def test_bulk_record_triage_and_commit_skips_rejected(self):
        from .models import StagedRecord
        from .staging import create_staging_batch

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Bulk Triage Batch',
                'records': [
                    {'record_type': 'person', 'verbatim_quote': 'Keep', 'citation_detail': 'p. 1', 'is_inferred': False, 'payload': {'name': 'Keep Person'}},
                    {'record_type': 'person', 'verbatim_quote': 'Reject', 'citation_detail': 'p. 2', 'is_inferred': True, 'payload': {'name': 'Reject Person'}},
                    {'record_type': 'person', 'verbatim_quote': 'Delete', 'citation_detail': 'p. 3', 'is_inferred': True, 'payload': {'name': 'Delete Person'}},
                ],
            },
            timeline_id=self.tl.id,
        )
        r_keep, r_reject, r_delete = list(batch.records.order_by('id'))

        self.client.force_login(self.user)
        # Bulk approve
        resp = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'approve', 'record_ids': [r_keep.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['updated_count'], 1)

        # Bulk reject then restore then reject again
        resp_rej = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'reject', 'record_ids': [r_reject.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp_rej.status_code, 200)
        r_reject.refresh_from_db()
        self.assertEqual(r_reject.review_status, 'rejected')

        resp_res = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'restore', 'record_ids': [r_reject.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp_res.status_code, 200)
        r_reject.refresh_from_db()
        self.assertEqual(r_reject.review_status, 'pending')

        self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'reject', 'record_ids': [r_reject.id]}),
            content_type='application/json',
        )

        # Bulk delete
        resp_del = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'delete', 'record_ids': [r_delete.id]}),
            content_type='application/json',
        )
        self.assertEqual(resp_del.status_code, 200)
        self.assertFalse(StagedRecord.objects.filter(pk=r_delete.id).exists())

        # Commit skips rejected row and reports counts
        commit_resp = self.client.post(
            f'/api/staging/batches/{batch.id}/commit/',
            data=json.dumps({}),
            content_type='application/json',
        )
        self.assertEqual(commit_resp.status_code, 200)
        summary = commit_resp.json()['summary']
        self.assertEqual(summary['committed_count'], 1)
        self.assertEqual(summary['rejected_count'], 1)
        self.assertEqual(summary['skipped_count'], 1)
        self.assertTrue(Person.objects.filter(name='Keep Person').exists())
        self.assertFalse(Person.objects.filter(name='Reject Person').exists())

    def test_bulk_recheck_matches_detects_new_canonical_entities(self):
        import datetime
        from .staging import create_staging_batch

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Stale Draft Batch',
                'records': [
                    {'record_type': 'person', 'verbatim_quote': 'P', 'citation_detail': '', 'is_inferred': False, 'payload': {'name': 'Virgil Earp'}},
                    {'record_type': 'location', 'verbatim_quote': 'L', 'citation_detail': '', 'is_inferred': False, 'payload': {'name': 'Oriental Saloon'}},
                    {'record_type': 'event', 'verbatim_quote': 'E', 'citation_detail': '', 'is_inferred': False, 'payload': {'title': 'Fremont Street Ambush', 'start_date': '1881-12-28'}},
                ],
            },
            timeline_id=self.tl.id,
        )
        recs = list(batch.records.order_by('id'))
        self.assertTrue(all(r.matched_entity_id is None for r in recs))

        # Canonical entities are created later (e.g. from another committed batch)
        p = Person.objects.create(name='Virgil Earp', owner=self.user)
        loc = Location.objects.create(name='Oriental Saloon', owner=self.user)
        ev = TimelineEvent.objects.create(title='Fremont Street Ambush', start_date=datetime.date(1881, 12, 28), owner=self.user)
        ev.timelines.add(self.tl)

        self.client.force_login(self.user)
        resp = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'recheck_matches'}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['updated_count'], 3)
        for r in recs:
            r.refresh_from_db()
        self.assertEqual(recs[0].matched_entity_id, p.id)
        self.assertEqual(recs[1].matched_entity_id, loc.id)
        self.assertEqual(recs[2].matched_entity_id, ev.id)

    def test_staging_alias_hygiene_and_canonical_event_serialization(self):
        import datetime
        from .dates import date_to_jdn
        from .models import EventParticipant, LocationAlias, PersonAlias, SourcedNote
        from .staging import _build_entity_pool, commit_batch, create_staging_batch, find_match_candidates

        # 1. Existing person with a bare given-name alias should NOT false-match a different person
        other_wyatt = Person.objects.create(name='Wyatt Berry', owner=self.user)
        PersonAlias.objects.create(person=other_wyatt, name='Wyatt', alias_type='nickname')
        pool = _build_entity_pool(self.user)
        cands = find_match_candidates(
            'person',
            {'name': 'Wyatt Norton', 'aliases': ['Wyatt', 'Norton']},
            pool,
            limit=5,
        )
        self.assertFalse(any(c['id'] == other_wyatt.id for c in cands))

        # 2. Stage records with bare aliases, phonetic misspellings, and legitimate aliases
        raw = {
            'title': 'Wichita Dispatch',
            'records': [
                {
                    'record_type': 'person',
                    'verbatim_quote': 'Wiat Erp served as deputy in Wichita.',
                    'citation_detail': 'p. 1, col. 2',
                    'is_inferred': False,
                    'payload': {
                        'name': 'Wyatt Earp',
                        'aliases': ['Wyatt', 'Wiat Erp', 'W. S. Earp', 'Marshal Earp'],
                    },
                },
                {
                    'record_type': 'person',
                    'verbatim_quote': 'Bessie Earp arrived by train.',
                    'citation_detail': 'p. 1, col. 3',
                    'is_inferred': False,
                    'payload': {
                        'name': 'Betsy Earp',
                        'aliases': ['Sally', 'James', 'Betsey Erp'],
                    },
                },
                {
                    'record_type': 'location',
                    'verbatim_quote': 'In Witchita, Kansas, the marshal patrolled.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {
                        'name': 'Wichita, Kansas',
                        'aliases': ['Wichita', 'Kansas', 'Witchita, Kansas', 'Cowtown Capital'],
                    },
                },
                {
                    'record_type': 'event',
                    'verbatim_quote': 'Wyatt Earp patrolled Wichita, Kansas.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {
                        'title': 'Wichita Patrol',
                        'start_date': '1875-05-01',
                        'location': 'Wichita, Kansas',
                        'participants': [{'name': 'Wyatt Earp', 'role': 'Marshal'}],
                    },
                },
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.source.id)
        recs = list(batch.records.order_by('id'))
        # Bare aliases were stripped during staging normalization
        self.assertEqual(recs[0].payload['aliases'], ['Wiat Erp', 'W. S. Earp', 'Marshal Earp'])
        self.assertEqual(recs[1].payload['aliases'], ['Betsey Erp'])
        self.assertEqual(recs[2].payload['aliases'], ['Witchita, Kansas', 'Cowtown Capital'])

        batch.records.update(review_status='approved')
        commit_batch(batch, self.user)

        wyatt = Person.objects.get(name='Wyatt Earp', owner=self.user)
        betsy = Person.objects.get(name='Betsy Earp', owner=self.user)
        wichita = Location.objects.get(name='Wichita, Kansas', owner=self.user)
        ev = TimelineEvent.objects.get(title='Wichita Patrol', owner=self.user)

        # Bare & phonetic misspelling aliases were NOT created as PersonAlias/LocationAlias rows
        self.assertEqual(
            set(PersonAlias.objects.filter(person=wyatt).values_list('name', flat=True)),
            {'W. S. Earp', 'Marshal Earp'},
        )
        self.assertEqual(list(PersonAlias.objects.filter(person=betsy).values_list('name', flat=True)), [])
        self.assertEqual(
            set(LocationAlias.objects.filter(location=wichita).values_list('name', flat=True)),
            {'Cowtown Capital'},
        )

        # Phonetic misspellings not in verbatim_quote were preserved as SourcedNote quotes
        betsy_ct = ContentType.objects.get_for_model(Person)
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=betsy_ct,
                object_id=betsy.id,
                note_type='quote',
                text__icontains='Betsey Erp',
            ).exists()
        )
        # Wiat Erp was already in verbatim_quote (saved as a SourcedNote quote)
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=betsy_ct,
                object_id=wyatt.id,
                note_type='quote',
                text__icontains='Wiat Erp',
            ).exists()
        )

        # Committed entities with unbounded aliases still resolve & serialize with canonical name primary
        jdn_1875 = date_to_jdn(datetime.date(1875, 5, 1))
        self.assertEqual(wyatt.name_at_jdn(jdn_1875), 'Wyatt Earp')
        self.assertEqual(wichita.name_at_jdn(jdn_1875), 'Wichita, Kansas')

        self.client.force_login(self.user)
        list_resp = self.client.get(reverse('events_json'), {'timeline': str(self.tl.id)})
        self.assertEqual(list_resp.status_code, 200)
        ev_list_item = next(e for e in list_resp.json()['events'] if e['id'] == ev.id)
        self.assertEqual(ev_list_item['location']['name'], 'Wichita, Kansas')
        self.assertEqual(ev_list_item['location']['display_name'], 'Wichita, Kansas')
        self.assertEqual(ev_list_item['participants'][0]['name'], 'Wyatt Earp')
        self.assertEqual(ev_list_item['participants'][0]['display_name'], 'Wyatt Earp')

        det_resp = self.client.get(reverse('event_detail_json', args=[ev.id]))
        self.assertEqual(det_resp.status_code, 200)
        ev_det = det_resp.json()['event']
        self.assertEqual(ev_det['location']['name'], 'Wichita, Kansas')
        self.assertEqual(ev_det['location']['display_name'], 'Wichita, Kansas')
        self.assertEqual(ev_det['participants'][0]['name'], 'Wyatt Earp')
        self.assertEqual(ev_det['participants'][0]['display_name'], 'Wyatt Earp')

    def test_reconcile_endpoint_permissions_and_missing_key(self):
        from unittest.mock import patch
        from .staging import create_staging_batch

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Reconcile Auth Test',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Bessie Earp arrived.',
                        'citation_detail': 'p. 1',
                        'is_inferred': False,
                        'payload': {'name': 'Bessie Earp'},
                    }
                ],
            },
            timeline_id=self.tl.id,
        )

        # Viewer gets 403
        self.client.force_login(self.viewer)
        resp_viewer = self.client.post(
            f'/api/staging/batches/{batch.id}/reconcile/',
            data='{}',
            content_type='application/json',
        )
        self.assertEqual(resp_viewer.status_code, 403)

        # Unrelated editor gets 403
        self.client.force_login(self.other)
        resp_other = self.client.post(
            f'/api/staging/batches/{batch.id}/reconcile/',
            data='{}',
            content_type='application/json',
        )
        self.assertEqual(resp_other.status_code, 403)

        # Missing API key returns clean 400 with setup guidance
        self.client.force_login(self.user)
        with patch.dict('os.environ', {}, clear=False):
            import os
            os.environ.pop('GEMINI_API_KEY', None)
            with self.settings(GEMINI_API_KEY=''):
                resp_nokey = self.client.post(
                    f'/api/staging/batches/{batch.id}/reconcile/',
                    data='{}',
                    content_type='application/json',
                )
        self.assertEqual(resp_nokey.status_code, 400)
        self.assertIn('API key', resp_nokey.json()['error'])

    def test_reconcile_endpoint_context_and_recommendations(self):
        import datetime
        from unittest.mock import MagicMock, patch
        from .models import PersonRelationship
        from .staging import create_staging_batch

        parent_tl = Timeline.objects.create(name='Southwest Frontier', owner=self.user)
        self.tl.parent = parent_tl
        self.tl.save(update_fields=['parent'])
        child_tl = Timeline.objects.create(name='O.K. Corral Sub-Timeline', parent=self.tl, owner=self.user)

        nellie = Person.objects.create(
            name='Nellie Catchim',
            birth_date=datetime.date(1855, 1, 1),
            owner=self.user,
        )
        fremont = Location.objects.create(name='Fremont Street, Tombstone', owner=self.user)
        gunfight = TimelineEvent.objects.create(
            title='Gunfight on Fremont St.',
            start_date=datetime.date(1881, 10, 26),
            location=fremont,
            owner=self.user,
        )
        gunfight.timelines.add(child_tl)

        parent_ev = TimelineEvent.objects.create(
            title='Territorial Incorporation',
            start_date=datetime.date(1881, 5, 1),
            owner=self.user,
        )
        parent_ev.timelines.add(parent_tl)

        PersonRelationship.objects.create(
            from_person=nellie,
            to_person=nellie,
            relationship_type='other',
            notes='Self placeholder',
        )

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Reconcile Context Test',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Bessie Earp was in Tombstone.',
                        'citation_detail': 'p. 4',
                        'is_inferred': False,
                        'payload': {'name': 'Bessie Earp'},
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'Shooting near Fremont Street on Oct. 26, 1881.',
                        'citation_detail': 'p. 5',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Shooting near Fremont Street',
                            'start_date': '1881-10-26',
                            'location': 'Fremont Street, Tombstone',
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': 'Nellie Catchim...',
                        'citation_detail': 'p. 6',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Nellie Catchim',
                            'to_person': 'Wyatt Earp',
                            'relationship_type': 'other',
                        },
                    },
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'John Behan was sheriff.',
                        'citation_detail': 'p. 7',
                        'is_inferred': False,
                        'payload': {'name': 'Sheriff John Behan'},
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        recs = list(batch.records.order_by('id'))

        llm_recommendations = {
            'recommendations': [
                {
                    'record_id': recs[0].id,
                    'reconcile_action': 'link_existing',
                    'target_id': nellie.id,
                    'confidence': 0.94,
                    'reason': 'Bessie Earp is a known name for Nellie Catchim.',
                },
                {
                    'record_id': recs[1].id,
                    'reconcile_action': 'enrich_existing_event',
                    'target_id': gunfight.id,
                    'enrich_as': 'sourced_note',
                    'confidence': 0.91,
                    'reason': 'Describes the same 1881-10-26 Fremont Street gunfight.',
                },
                {
                    'record_id': recs[2].id,
                    'reconcile_action': 'skip_duplicate',
                    'target_id': None,
                    'confidence': 0.88,
                    'reason': 'Relationship already exists.',
                },
                {
                    'record_id': recs[3].id,
                    'reconcile_action': 'create_new',
                    'target_id': None,
                    'suggested_name': 'John Behan',
                    'confidence': 0.85,
                    'reason': 'New person; normalize without title prefix.',
                },
            ]
        }

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': json.dumps(llm_recommendations)}]}}]
        }

        self.client.force_login(self.user)
        with patch('timeline.staging.requests.post', return_value=mock_resp) as mock_post:
            resp = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': 'AIza-reconcile-key'}),
                content_type='application/json',
            )

        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        self.assertEqual(data['summary']['reconciled_count'], 4)
        self.assertEqual(data['summary']['link_existing'], 1)
        self.assertEqual(data['summary']['enrich_existing_event'], 1)
        self.assertEqual(data['summary']['skip_duplicate'], 1)
        self.assertEqual(data['summary']['create_new'], 1)

        # Verify compact context sent to LLM includes ancestor + descendant timeline events
        sent_body = mock_post.call_args[1]['json']
        sent_context = json.loads(sent_body['contents'][0]['parts'][0]['text'])
        event_ids = {e['id'] for e in sent_context['existing_events']}
        self.assertIn(gunfight.id, event_ids)
        self.assertIn(parent_ev.id, event_ids)
        self.assertIn('existing_relationships', sent_context)

        # Verify StagedRecords updated without auto-committing
        recs[0].refresh_from_db()
        recs[1].refresh_from_db()
        recs[2].refresh_from_db()
        recs[3].refresh_from_db()
        self.assertEqual(recs[0].matched_entity_id, nellie.id)
        self.assertEqual(recs[0].reconcile_meta['action'], 'link_existing')
        self.assertEqual(recs[0].review_status, 'pending')

        self.assertEqual(recs[1].matched_entity_id, gunfight.id)
        self.assertEqual(recs[1].reconcile_meta['action'], 'enrich_existing_event')
        self.assertEqual(recs[1].reconcile_meta['enrich_as'], 'sourced_note')
        self.assertEqual(recs[1].review_status, 'pending')

        self.assertIsNone(recs[2].matched_entity_id)
        self.assertEqual(recs[2].reconcile_meta['action'], 'skip_duplicate')
        self.assertEqual(recs[3].reconcile_meta['suggested_name'], 'John Behan')

    def test_commit_enrich_existing_event_as_note_and_dispute(self):
        import datetime
        from django.contrib.contenttypes.models import ContentType
        from .models import DisputedFact, SourcedNote
        from .staging import commit_batch, create_staging_batch

        nellie = Person.objects.create(name='Nellie Catchim', owner=self.user)
        existing_ev = TimelineEvent.objects.create(
            title='Gunfight on Fremont St.',
            start_date=datetime.date(1881, 10, 26),
            owner=self.user,
        )
        existing_ev.timelines.add(self.tl)

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Enrich Commit Test',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Bessie Earp testified.',
                        'citation_detail': 'p. 10',
                        'is_inferred': False,
                        'payload': {'name': 'Bessie Earp'},
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'The shooting lasted thirty seconds near Fremont Street.',
                        'citation_detail': 'p. 11',
                        'is_inferred': False,
                        'payload': {'title': 'Fremont Street Shooting', 'start_date': '1881-10-26'},
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'A later account claimed the shooting occurred on October 27.',
                        'citation_detail': 'p. 12',
                        'is_inferred': False,
                        'payload': {'title': 'Fremont Street Shooting Alt Date', 'start_date': '1881-10-27'},
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        recs = list(batch.records.order_by('id'))

        # Configure reconciled actions
        recs[0].matched_entity_id = nellie.id
        recs[0].reconcile_meta = {'action': 'link_existing', 'target_id': nellie.id}
        recs[0].review_status = 'approved'
        recs[0].save()

        recs[1].matched_entity_id = existing_ev.id
        recs[1].reconcile_meta = {
            'action': 'enrich_existing_event',
            'target_id': existing_ev.id,
            'enrich_as': 'sourced_note',
        }
        recs[1].review_status = 'approved'
        recs[1].save()

        recs[2].matched_entity_id = existing_ev.id
        recs[2].reconcile_meta = {
            'action': 'enrich_existing_event',
            'target_id': existing_ev.id,
            'enrich_as': 'dispute',
            'dispute_field': 'start_date',
            'dispute_alternative_value': '1881-10-27',
        }
        recs[2].review_status = 'approved'
        recs[2].save()

        summary = commit_batch(batch, self.user)
        self.assertEqual(summary['committed_count'], 3)
        self.assertEqual(summary['created'], 0)
        self.assertEqual(summary['enriched'], 3)

        # No duplicate Person or TimelineEvent created
        self.assertEqual(Person.objects.filter(name='Bessie Earp').count(), 0)
        self.assertEqual(TimelineEvent.objects.filter(title__icontains='Fremont').count(), 1)

        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=ev_ct,
                object_id=existing_ev.id,
                text='The shooting lasted thirty seconds near Fremont Street.',
                source=self.source,
                citation_detail='p. 11',
            ).exists()
        )
        self.assertTrue(
            DisputedFact.objects.filter(
                content_type=ev_ct,
                object_id=existing_ev.id,
                field_name='start_date',
                alternative_value='1881-10-27',
                source=self.source,
                citation_detail='p. 12',
            ).exists()
        )

    def test_non_llm_staging_and_commit_works_without_api_key(self):
        import os
        from unittest.mock import patch

        self.client.force_login(self.user)
        with patch.dict('os.environ', {}, clear=False):
            os.environ.pop('GEMINI_API_KEY', None)
            with self.settings(GEMINI_API_KEY=''):
                with patch('timeline.staging.requests.post') as mock_post:
                    create_resp = self.client.post(
                        '/api/staging/batches/',
                        data=json.dumps({
                            'title': 'Manual Non-LLM Batch',
                            'timeline_id': self.tl.id,
                            'source_id': self.source.id,
                            'raw_json': {
                                'records': [
                                    {
                                        'record_type': 'person',
                                        'verbatim_quote': 'Morgan Earp served as deputy.',
                                        'citation_detail': 'p. 2',
                                        'is_inferred': False,
                                        'payload': {'name': 'Morgan Earp'},
                                    }
                                ]
                            },
                        }),
                        content_type='application/json',
                    )
                    self.assertEqual(create_resp.status_code, 201)
                    batch = create_resp.json()['batch']
                    rec_id = batch['records'][0]['id']

                    patch_resp = self.client.patch(
                        f'/api/staging/records/{rec_id}/',
                        data=json.dumps({'review_status': 'approved'}),
                        content_type='application/json',
                    )
                    self.assertEqual(patch_resp.status_code, 200)

                    commit_resp = self.client.post(
                        f"/api/staging/batches/{batch['id']}/commit/",
                        data='{}',
                        content_type='application/json',
                    )
                    self.assertEqual(commit_resp.status_code, 200)
                    self.assertEqual(commit_resp.json()['summary']['committed_count'], 1)
                    mock_post.assert_not_called()

        self.assertTrue(Person.objects.filter(name='Morgan Earp').exists())

    def test_reconcile_token_and_cost_telemetry(self):
        from unittest.mock import MagicMock, patch
        from .staging import _call_gemini_json, create_staging_batch

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Telemetry Batch',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Virgil Earp was city marshal.',
                        'citation_detail': 'p. 3',
                        'is_inferred': False,
                        'payload': {'name': 'Virgil Earp'},
                    }
                ],
            },
            timeline_id=self.tl.id,
        )
        rec = batch.records.first()

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{
                'content': {
                    'parts': [{
                        'text': json.dumps({
                            'recommendations': [{
                                'record_id': rec.id,
                                'reconcile_action': 'create_new',
                                'confidence': 0.9,
                                'reason': 'New canonical person.',
                            }]
                        })
                    }]
                }
            }],
            'usageMetadata': {
                'promptTokenCount': 9420,
                'candidatesTokenCount': 1850,
                'thoughtsTokenCount': 200,
                'totalTokenCount': 11470,
            },
        }

        with patch('timeline.staging.requests.post', return_value=mock_resp):
            parsed, direct_usage = _call_gemini_json(
                api_key='AIza-telemetry-test',
                model='gemini-3.5-flash-lite',
                system_prompt='sys',
                user_text='usr',
            )
            self.assertIn('recommendations', parsed)
            self.assertEqual(direct_usage['input_tokens'], 9420)
            self.assertEqual(direct_usage['output_tokens'], 1850)
            self.assertEqual(direct_usage['thinking_tokens'], 200)
            self.assertEqual(direct_usage['total_tokens'], 11470)
            # 9420/1e6 * 0.30 + (1850+200)/1e6 * 2.50 = 0.002826 + 0.005125 = 0.007951
            self.assertEqual(direct_usage['estimated_cost_usd'], 0.007951)

            self.client.force_login(self.user)
            resp = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': 'AIza-telemetry-test', 'model': 'gemini-3.5-flash-lite'}),
                content_type='application/json',
            )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body['usage']['input_tokens'], 9420)
        self.assertEqual(body['usage']['output_tokens'], 1850)
        self.assertEqual(body['usage']['estimated_cost_usd'], 0.007951)

    def test_gemini_model_defaults_deprecated_mapping_and_pricing(self):
        from unittest.mock import MagicMock, patch
        from .staging import _resolve_llm_credentials, estimate_gemini_usage

        _, default_model = _resolve_llm_credentials(api_key='AIza-test', model=None)
        self.assertEqual(default_model, 'gemini-3.5-flash-lite')

        _, mapped_flash = _resolve_llm_credentials(api_key='AIza-test', model='gemini-2.5-flash')
        self.assertEqual(mapped_flash, 'gemini-3.5-flash-lite')

        _, mapped_pro = _resolve_llm_credentials(api_key='AIza-test', model='gemini-2.5-pro')
        self.assertEqual(mapped_pro, 'gemini-3.8-flash')

        usage_lite = estimate_gemini_usage(
            'gemini-3.5-flash-lite',
            {'promptTokenCount': 1_000_000, 'candidatesTokenCount': 1_000_000},
        )
        self.assertEqual(usage_lite['estimated_cost_usd'], 2.8)

        usage_flash = estimate_gemini_usage(
            'gemini-3.8-flash',
            {'promptTokenCount': 1_000_000, 'candidatesTokenCount': 1_000_000},
        )
        self.assertEqual(usage_flash['estimated_cost_usd'], 4.5)

        usage_hydrogen = estimate_gemini_usage(
            'gemini-4-hydrogen',
            {'promptTokenCount': 1_000_000, 'candidatesTokenCount': 1_000_000},
        )
        self.assertEqual(usage_hydrogen['estimated_cost_usd'], 4.5)

        from .staging import create_staging_batch
        batch = create_staging_batch(
            self.user,
            {'records': [{'record_type': 'person', 'verbatim_quote': 'Wyatt Earp.', 'citation_detail': 'p. 1', 'payload': {'name': 'Wyatt Earp'}}]},
            timeline_id=self.tl.id,
        )
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': json.dumps({'recommendations': []})}]}}]
        }

        self.client.force_login(self.user)
        with patch('timeline.staging.requests.post', return_value=mock_resp) as mock_post:
            resp_default = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': 'AIza-test-model-map'}),
                content_type='application/json',
            )
            self.assertEqual(resp_default.status_code, 200)
            self.assertIn('/models/gemini-3.5-flash-lite:generateContent', mock_post.call_args[0][0])

            resp_deprecated = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': 'AIza-test-model-map', 'model': 'gemini-2.5-flash'}),
                content_type='application/json',
            )
            self.assertEqual(resp_deprecated.status_code, 200)
            self.assertIn('/models/gemini-3.5-flash-lite:generateContent', mock_post.call_args[0][0])

    def test_commit_graph_aware_enrichment_aliases_parent_and_relationship_upgrade(self):
        from unittest.mock import MagicMock, patch
        from .models import LocationAlias, PersonAlias, PersonRelationship
        from .staging import commit_batch, create_staging_batch

        existing_person = Person.objects.create(
            name='Nellie Catchim',
            description='Curated canonical bio.',
            owner=self.user,
        )
        tombstone = Location.objects.create(name='Tombstone, Arizona', owner=self.user)
        oriental = Location.objects.create(name='Oriental Saloon', owner=self.user)
        wyatt = Person.objects.create(name='Wyatt Earp', owner=self.user)
        ike = Person.objects.create(name='Ike Clanton', owner=self.user)
        rel = PersonRelationship.objects.create(
            from_person=wyatt,
            to_person=ike,
            relationship_type='associate',
        )

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Enrichment Commit Batch',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Bessie Earp was born in 1855.',
                        'citation_detail': 'p. 1',
                        'is_inferred': False,
                        'payload': {'name': 'Bessie Earp', 'birth_date': '1855'},
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'At the Oriental Saloon in Tombstone, Arizona.',
                        'citation_detail': 'p. 2',
                        'is_inferred': False,
                        'payload': {'name': 'Oriental Saloon', 'coordinates': '31.7128,-110.0675'},
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': 'Wyatt Earp and Ike Clanton were bitter rivals in 1881.',
                        'citation_detail': 'p. 3',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Wyatt Earp',
                            'to_person': 'Ike Clanton',
                            'relationship_type': 'rival',
                            'start_date': '1881',
                        },
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        recs = list(batch.records.order_by('id'))

        llm_recs = {
            'recommendations': [
                {
                    'record_id': recs[0].id,
                    'reconcile_action': 'link_existing',
                    'target_id': existing_person.id,
                    'enrich_fields': {'birth_date': '1855', 'description': 'Should not clobber'},
                    'add_aliases': ['Bessie Earp', 'Bessie'],
                    'confidence': 0.95,
                    'reason': 'Link Bessie Earp to Nellie Catchim and fill birth_date.',
                },
                {
                    'record_id': recs[1].id,
                    'reconcile_action': 'link_existing',
                    'target_id': oriental.id,
                    'enrich_fields': {'coordinates': '31.7128,-110.0675'},
                    'parent_location_id': tombstone.id,
                    'confidence': 0.92,
                    'reason': 'Oriental Saloon is a venue inside Tombstone, Arizona.',
                },
                {
                    'record_id': recs[2].id,
                    'reconcile_action': 'upgrade_relationship',
                    'target_id': rel.id,
                    'upgraded_relationship_type': 'rival',
                    'enrich_fields': {'start_date': '1881'},
                    'confidence': 0.9,
                    'reason': 'Upgrade associate to rival with 1881 start date.',
                },
            ]
        }

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': json.dumps(llm_recs)}]}}]
        }

        self.client.force_login(self.user)
        with patch('timeline.staging.requests.post', return_value=mock_resp):
            rec_resp = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': 'AIza-enrich-test'}),
                content_type='application/json',
            )
        self.assertEqual(rec_resp.status_code, 200)
        self.assertEqual(rec_resp.json()['summary']['upgrade_relationship'], 1)

        # Bare single-name 'Bessie' filtered out, 'description' not in enrich_fields because already populated
        recs[0].refresh_from_db()
        self.assertEqual(recs[0].reconcile_meta['add_aliases'], ['Bessie Earp'])
        self.assertNotIn('description', recs[0].reconcile_meta['enrich_fields'])
        self.assertEqual(recs[0].reconcile_meta['enrich_fields'].get('birth_date'), '1855')

        batch.records.update(review_status='approved')
        commit_summary = commit_batch(batch, self.user)
        self.assertEqual(commit_summary['committed_count'], 3)
        self.assertEqual(commit_summary['enriched'], 3)

        existing_person.refresh_from_db()
        self.assertEqual(existing_person.description, 'Curated canonical bio.')
        self.assertIsNotNone(existing_person.birth_date_jdn)
        self.assertTrue(PersonAlias.objects.filter(person=existing_person, name='Bessie Earp').exists())
        self.assertFalse(PersonAlias.objects.filter(person=existing_person, name='Bessie').exists())

        oriental.refresh_from_db()
        self.assertEqual(oriental.coordinates, '31.7128,-110.0675')
        self.assertEqual(oriental.parent_id, tombstone.id)

        rel.refresh_from_db()
        self.assertEqual(rel.relationship_type, 'rival')
        self.assertIsNotNone(rel.start_date_jdn)
        self.assertEqual(PersonRelationship.objects.filter(from_person=wyatt, to_person=ike).count(), 1)

    def test_commit_event_normalizes_same_end_date_and_aligns_precision(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Date Normalization & Precision Alignment',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Nicholas Earp was born in 1813.',
                        'citation_detail': 'p. 10',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Nicholas Porter Earp',
                            'birth_date': '1813',
                            'birth_date_precision': 'exact',
                            'death_date': '1907-02',
                            'death_date_precision': 'exact',
                        },
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'Van Buren was settled in 1818.',
                        'citation_detail': 'p. 11',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Van Buren, Arkansas',
                            'established_date': '1818',
                            'established_date_precision': 'exact',
                        },
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'In September 1875 he served in Wichita.',
                        'citation_detail': 'p. 12',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Wichita Appointment',
                            'start_date': '1875-09',
                            'start_date_precision': 'exact',
                            'end_date': '1875-09',
                            'end_date_precision': 'exact',
                        },
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'In 1870 he moved west.',
                        'citation_detail': 'p. 13',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Move West',
                            'start_date': '1870',
                            'start_date_precision': 'exact',
                            'end_date': '1870',
                        },
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'Around 1869 he visited Lamar.',
                        'citation_detail': 'p. 14',
                        'is_inferred': True,
                        'payload': {
                            'title': 'Visit To Lamar',
                            'start_date': '1869',
                            'start_date_precision': 'circa',
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': 'They married in 1840.',
                        'citation_detail': 'p. 15',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Nicholas Porter Earp',
                            'to_person': 'Virginia Ann Cooksey',
                            'relationship_type': 'spouse',
                            'start_date': '1840',
                            'start_date_precision': 'exact',
                        },
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        batch.records.update(review_status='approved')
        commit_batch(batch, self.user)

        ev_month = TimelineEvent.objects.get(title='Wichita Appointment', owner=self.user)
        self.assertIsNone(ev_month.end_date)
        self.assertIsNone(ev_month.end_date_jdn)
        self.assertEqual(ev_month.start_date_granularity, 'month')
        self.assertEqual(ev_month.start_date_precision, 'month')

        ev_year = TimelineEvent.objects.get(title='Move West', owner=self.user)
        self.assertIsNone(ev_year.end_date)
        self.assertIsNone(ev_year.end_date_jdn)
        self.assertEqual(ev_year.start_date_granularity, 'year')
        self.assertEqual(ev_year.start_date_precision, 'circa')

        ev_circa = TimelineEvent.objects.get(title='Visit To Lamar', owner=self.user)
        self.assertEqual(ev_circa.start_date_granularity, 'year')
        self.assertEqual(ev_circa.start_date_precision, 'circa')

        nicholas = Person.objects.get(name='Nicholas Porter Earp', owner=self.user)
        self.assertEqual(nicholas.birth_date_granularity, 'year')
        self.assertEqual(nicholas.birth_date_precision, 'circa')
        self.assertEqual(nicholas.death_date_granularity, 'month')
        self.assertEqual(nicholas.death_date_precision, 'month')

        loc = Location.objects.get(name='Van Buren, Arkansas', owner=self.user)
        self.assertEqual(loc.established_date_granularity, 'year')
        self.assertEqual(loc.established_date_precision, 'circa')

        rel = PersonRelationship.objects.get(from_person=nicholas, relationship_type='spouse')
        self.assertEqual(rel.start_date_granularity, 'year')
        self.assertEqual(rel.start_date_precision, 'circa')

    def test_alias_hygiene_cross_person_dedup_and_relationship_note_dedup(self):
        from .models import EventParticipant, PersonAlias, PersonRelationship, SourcedNote
        from .staging import _build_reconcile_context, commit_batch, create_staging_batch, update_staged_record

        walter = Person.objects.create(name='Walter Earp', owner=self.user)
        PersonAlias.objects.create(person=walter, name='Judge Earp', alias_type='title')
        nicholas = Person.objects.create(name='Nicholas Earp', owner=self.user)
        virginia = Person.objects.create(name='Virginia Earp', owner=self.user)
        van_buren = Location.objects.create(name='Van Buren, Arkansas', owner=self.user)
        anchor_ev = TimelineEvent.objects.create(title='Van Buren Anchor', location=van_buren, owner=self.user)
        anchor_ev.timelines.add(self.tl)
        EventParticipant.objects.create(event=anchor_ev, person=walter, role='Resident')
        EventParticipant.objects.create(event=anchor_ev, person=nicholas, role='Resident')
        EventParticipant.objects.create(event=anchor_ev, person=virginia, role='Resident')

        # Existing spouse link in reverse direction (Virginia -> Nicholas)
        PersonRelationship.objects.create(
            from_person=virginia,
            to_person=nicholas,
            relationship_type='spouse',
        )

        # 1. Cross-person duplicate alias, bare single-token alias, moniker alias, and multi-child relationship notes
        shared_quote = 'Nicholas and Virginia had children James, Virgil, and Wyatt.'
        batch = create_staging_batch(
            self.user,
            {
                'title': 'Hygiene & Deduplication Batch',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Nicholas Earp was called Judge Earp and Curly.',
                        'citation_detail': 'p. 20',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Nicholas Earp',
                            'aliases': [
                                'Wyatt',
                                'James',
                                'Sally',
                                'Norton',
                                'Judge Earp',
                                {'name': 'Curly', 'is_moniker': True},
                            ],
                        },
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'He worked at the Van Buren jail.',
                        'citation_detail': 'p. 21',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Van Buren jail',
                            'description': 'County jail in Van Buren, Arkansas.',
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': shared_quote,
                        'citation_detail': 'p. 22',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Nicholas Earp',
                            'to_person': 'Virginia Earp',
                            'relationship_type': 'spouse',
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': shared_quote,
                        'citation_detail': 'p. 22',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Nicholas Earp',
                            'to_person': 'James Earp',
                            'relationship_type': 'parent',
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': shared_quote,
                        'citation_detail': 'p. 22',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Nicholas Earp',
                            'to_person': 'Virgil Earp',
                            'relationship_type': 'parent',
                        },
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        recs = list(batch.records.order_by('id'))
        # Bare single-token aliases dropped on ingest, moniker preserved
        self.assertEqual(
            recs[0].payload['aliases'],
            ['Judge Earp', {'name': 'Curly', 'is_moniker': True}],
        )

        # update_staged_record also filters out bare and cross-person duplicate aliases in add_aliases
        update_staged_record(
            recs[0],
            self.user,
            {
                'matched_entity_id': nicholas.id,
                'reconcile_meta': {
                    'action': 'link_existing',
                    'target_id': nicholas.id,
                    'add_aliases': ['Wyatt', 'Judge Earp', 'Nicholas P. Earp'],
                },
            },
        )
        recs[0].refresh_from_db()
        self.assertEqual(recs[0].reconcile_meta['add_aliases'], ['Nicholas P. Earp'])

        # Check _build_reconcile_context bidirectional symmetric match & sub-venue parent hint
        ctx, _ = _build_reconcile_context(batch, self.user, recs)
        ctx_by_id = {item['id']: item for item in ctx['staged_records']}
        self.assertEqual(ctx_by_id[recs[1].id]['suggested_parent_location']['id'], van_buren.id)
        self.assertTrue(ctx_by_id[recs[2].id]['existing_relationship_match']['reversed'])
        self.assertEqual(ctx_by_id[recs[2].id]['existing_relationship_match']['type'], 'spouse')

        # Commit and verify cross-person alias rejection, moniker preservation, and SourcedNote dedup
        batch.records.update(review_status='approved')
        commit_batch(batch, self.user)

        nicholas_aliases = set(PersonAlias.objects.filter(person=nicholas).values_list('name', flat=True))
        self.assertEqual(nicholas_aliases, {'Curly', 'Nicholas P. Earp'})
        self.assertNotIn('Judge Earp', nicholas_aliases)

        nicholas_ct = ContentType.objects.get_for_model(Person)
        rel_notes = SourcedNote.objects.filter(
            content_type=nicholas_ct,
            object_id=nicholas.id,
            source=self.source,
            text=shared_quote,
        )
        self.assertEqual(rel_notes.count(), 1)

    def test_staging_passage_review_ui_and_legacy_prompt_cleanup(self):
        from pathlib import Path
        from django.conf import settings

        self.client.force_login(self.user)
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('id="m-stg-passages-list"', html)
        self.assertIn('id="m-stg-edit-timeline"', html)
        self.assertIn('id="m-stg-search-input"', html)
        self.assertIn('Run AI Semantic Review', html)
        self.assertIn('Commit Selected', html)
        # Legacy two-pass prompt presets removed
        self.assertNotIn('m-stg-photo-prompt-text', html)
        self.assertNotIn('m-stg-reviewer-prompt-text', html)
        self.assertNotIn('timewrit-photo-extractor', html)

        js_path = Path(settings.BASE_DIR) / 'static' / 'timeline' / 'js' / 'modern' / 'staging.js'
        js_src = js_path.read_text(encoding='utf-8')
        for expected in (
            '_buildPassageCard',
            '_buildDerivationRow',
            '_patchPassage',
            'track_as_record',
            '_commitSelected',
            '_acceptAiSuggestions',
        ):
            self.assertIn(expected, js_src)

    def test_staging_location_parent_resolution_and_serialization(self):
        from .models import LocationAlias
        from .staging import commit_batch, create_staging_batch, serialize_batch, update_staged_record

        # 1. Stage child venue BEFORE parent municipality in the same batch (topological ordering)
        batch = create_staging_batch(
            self.user,
            {
                'title': 'Tombstone Venues',
                'records': [
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'The shooting happened near the O.K. Corral in Tombstone.',
                        'citation_detail': 'p. 10',
                        'is_inferred': False,
                        'payload': {
                            'name': 'O.K. Corral',
                            'parent_location': 'Tombstone, Arizona Territory',
                        },
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'Tombstone, Arizona Territory grew rapidly.',
                        'citation_detail': 'p. 9',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Tombstone, Arizona Territory',
                        },
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        serialized = serialize_batch(batch, self.user, include_candidates=False)
        corral_row = next(r for r in serialized['records'] if r['payload'].get('name') == 'O.K. Corral')
        self.assertEqual(corral_row['parent_location'], 'Tombstone, Arizona Territory')

        # Reviewers can inspect and edit parent_location before commit
        corral_rec = batch.records.get(id=corral_row['id'])
        update_staged_record(corral_rec, self.user, {'parent_location': 'Tombstone'})
        corral_rec.refresh_from_db()
        self.assertEqual(corral_rec.payload.get('parent_location'), 'Tombstone')
        update_staged_record(corral_rec, self.user, {'parent_location': 'Tombstone, Arizona Territory'})

        batch.records.update(review_status='approved')
        commit_batch(batch, self.user)

        tombstone = Location.objects.get(name='Tombstone, Arizona Territory')
        corral = Location.objects.get(name='O.K. Corral')
        self.assertEqual(corral.parent_id, tombstone.id)

        # 2. Match child venues to an existing nested '>' parent and via LocationAlias
        nested_parent = Location.objects.create(
            name='Arizona > Cochise County > Charleston',
            owner=self.user,
        )
        LocationAlias.objects.create(location=nested_parent, name='Charleston, A.T.')

        other_parent = Location.objects.create(name='Benson, Arizona Territory', owner=self.user)
        already_parented = Location.objects.create(name='Oriental Saloon', parent=tombstone, owner=self.user)

        batch2 = create_staging_batch(
            self.user,
            {
                'title': 'Nested & Existing Parent Resolution',
                'records': [
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'Charleston Mill stood near Charleston.',
                        'citation_detail': 'p. 20',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Charleston Mill',
                            'parent_location': 'Charleston, Arizona Territory',
                        },
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'San Pedro Crossing in Charleston, A.T.',
                        'citation_detail': 'p. 21',
                        'is_inferred': False,
                        'payload': {
                            'name': 'San Pedro Crossing',
                            'parent_location': 'Charleston, A.T.',
                        },
                    },
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'Oriental Saloon mentioned.',
                        'citation_detail': 'p. 22',
                        'is_inferred': False,
                        'payload': {
                            'name': 'Oriental Saloon',
                            'parent_location': 'Benson, Arizona Territory',
                        },
                    },
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        oriental_rec = next(r for r in batch2.records.all() if r.payload.get('name') == 'Oriental Saloon')
        update_staged_record(
            oriental_rec,
            self.user,
            {
                'matched_entity_id': already_parented.id,
                'reconcile_meta': {'action': 'link_existing', 'parent_location_id': other_parent.id},
            },
        )
        batch2.records.update(review_status='approved')
        commit_batch(batch2, self.user)

        self.assertEqual(Location.objects.get(name='Charleston Mill').parent_id, nested_parent.id)
        self.assertEqual(Location.objects.get(name='San Pedro Crossing').parent_id, nested_parent.id)
        # Existing parent is NOT overwritten without explicit overwrite_parent acceptance
        already_parented.refresh_from_db()
        self.assertEqual(already_parented.parent_id, tombstone.id)

        # Explicit overwrite_parent=True updates Location.parent when accepted
        batch3 = create_staging_batch(
            self.user,
            {
                'title': 'Explicit Parent Override',
                'records': [
                    {
                        'record_type': 'location',
                        'verbatim_quote': 'Oriental Saloon moved.',
                        'citation_detail': 'p. 23',
                        'is_inferred': False,
                        'payload': {'name': 'Oriental Saloon'},
                    }
                ],
            },
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        rec3 = batch3.records.first()
        update_staged_record(
            rec3,
            self.user,
            {
                'matched_entity_id': already_parented.id,
                'review_status': 'approved',
                'reconcile_meta': {
                    'action': 'link_existing',
                    'parent_location_id': other_parent.id,
                    'overwrite_parent': True,
                    'apply_enrichment': True,
                },
            },
        )
        commit_batch(batch3, self.user)
        already_parented.refresh_from_db()
        self.assertEqual(already_parented.parent_id, other_parent.id)

    def test_staging_modal_generic_format_reference_present(self):
        self.client.force_login(self.user)
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        body = resp.content.decode('utf-8')
        self.assertIn('id="m-stg-format-panel"', body)
        self.assertIn('"passages"', body)
        self.assertIn('"track_as_record"', body)



class Batch3BInterchangeTests(TestCase):
    def setUp(self):
        import datetime
        from django.contrib.auth.models import User
        from .models import (
            DisputedFact,
            EventParticipant,
            LocationAlias,
            MapAnnotation,
            MapOverlay,
            PersonAlias,
            PersonRelationship,
            ResearchQuestion,
            Source,
            SourcedNote,
            Story,
            StoryEvent,
            Tag,
        )
        self.editor = User.objects.create_user(username='b3b_editor', password='pw', is_staff=True)
        self.viewer = User.objects.create_user(username='b3b_viewer', password='pw', is_staff=False)
        self.tag = Tag.objects.create(name='Roman Republic', color='#DC2626')

        self.parent_tl = Timeline.objects.create(
            name='Ancient World',
            owner=self.editor,
            map_basemap='parchment',
            calendar_config={'enabled': True, 'preset': 'bc_ad'},
            default_window_start='-0050-01-01',
            default_window_end='0014-08-19',
        )
        self.child_tl = Timeline.objects.create(
            name='Fall of the Republic',
            parent=self.parent_tl,
            owner=self.editor,
            map_basemap='terrain',
        )

        self.parent_src = Source.objects.create(
            title='Roman Archives',
            source_tier='primary',
            archive_reference='Arch. Rom. Box 1',
            owner=self.editor,
        )
        self.src = Source.objects.create(
            title='Plutarch Life of Caesar',
            parent=self.parent_src,
            source_tier='secondary',
            author='Plutarch',
            archive_reference='Codex Parisinus 1671',
            original_date_precision='circa',
            original_date_granularity='year',
            owner=self.editor,
        )
        from .dates import parse_historical_date
        src_jdn, _ = parse_historical_date('0110-01-01')
        self.src.set_historical_date('original_date', src_jdn)
        self.src.save()

        self.rome = Location.objects.create(
            name='Rome',
            coordinates='41.9028,12.4964',
            owner=self.editor,
        )
        est_jdn, _ = parse_historical_date('-0752-04-21')
        self.rome.set_historical_date('established_date', est_jdn)
        self.rome.save()
        loc_alias = LocationAlias(location=self.rome, name='Roma')
        loc_alias.set_historical_date('valid_from', est_jdn)
        loc_alias.save()

        self.curia = Location.objects.create(
            name='Theatre of Pompey',
            parent=self.rome,
            coordinates='41.8954,12.4741',
            owner=self.editor,
        )

        self.caesar = Person(name='Julius Caesar', disambiguation='Dictator', owner=self.editor)
        b_jdn, _ = parse_historical_date('-0099-07-12')
        d_jdn, _ = parse_historical_date('-0043-03-15')
        self.caesar.set_historical_date('birth_date', b_jdn)
        self.caesar.set_historical_date('death_date', d_jdn)
        self.caesar.birth_location = self.rome
        self.caesar.save()
        p_alias = PersonAlias(person=self.caesar, name='Gaius Julius Caesar', alias_type='birth_name')
        p_alias.set_historical_date('valid_from', b_jdn)
        p_alias.set_historical_date('valid_to', d_jdn)
        p_alias.save()

        self.brutus = Person.objects.create(name='Marcus Junius Brutus', owner=self.editor)
        rel = PersonRelationship(
            from_person=self.brutus,
            to_person=self.caesar,
            relationship_type='ally',
            source=self.src,
            citation_detail='ch. 62',
            notes='Former ally turned conspirator',
        )
        rel.set_historical_date('start_date', parse_historical_date('-0048-08-09')[0])
        rel.save()

        self.event = TimelineEvent(
            title='Assassination of Julius Caesar',
            description='Ides of March in the Curia of Pompey.',
            start_time=datetime.time(11, 30, 0),
            end_time=datetime.time(12, 15, 0),
            day_order=2,
            is_era_band=False,
            location=self.rome,
            end_location=self.curia,
            owner=self.editor,
        )
        self.event.set_historical_date('start_date', d_jdn)
        self.event.set_historical_date('end_date', d_jdn)
        self.event.save()
        self.event.timelines.add(self.child_tl)
        self.event.tags.add(self.tag)
        EventParticipant.objects.create(
            event=self.event,
            person=self.caesar,
            role='Victim',
            source=self.src,
        )
        EventParticipant.objects.create(
            event=self.event,
            person=self.brutus,
            role='Conspirator',
            source=self.src,
        )

        # Generic relations: EntityCitation, SourcedNote (with dispute_group & is_private), DisputedFact, ResearchQuestion
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        EntityCitation.objects.create(
            content_type=ev_ct,
            object_id=self.event.id,
            field_name='start_date',
            source=self.src,
            citation_detail='ch. 66, sec. 4',
        )
        self.pub_note = SourcedNote.objects.create(
            content_type=ev_ct,
            object_id=self.event.id,
            note_type='quote',
            label='Last Words',
            text='Kai su, teknon?',
            source=self.src,
            citation_detail='ch. 66',
            dispute_group='last-words',
            sequence=1,
            is_private=False,
            owner=self.editor,
        )
        self.priv_note = SourcedNote.objects.create(
            content_type=ev_ct,
            object_id=self.event.id,
            note_type='note',
            label='Private Hypothesis',
            text='Secret researcher note.',
            is_private=True,
            sequence=2,
            owner=self.editor,
        )
        DisputedFact.objects.create(
            content_type=ev_ct,
            object_id=self.event.id,
            field_name='claim',
            claim_label='Last words spoken',
            disputed_note=self.pub_note,
            alternative_value='Spoke nothing at all',
            source=self.src,
            citation_detail='ch. 66.5',
            notes='Plutarch reports silence.',
            is_resolved=False,
            owner=self.editor,
        )
        ResearchQuestion.objects.create(
            content_type=ev_ct,
            object_id=self.event.id,
            question='Verify exact hour of Senate convening',
            status='open',
            priority='high',
            owner=self.editor,
        )

        # Private entity to verify privacy filtering
        self.private_person = Person.objects.create(
            name='Secret Informant',
            is_private=True,
            owner=self.editor,
        )
        EventParticipant.objects.create(event=self.event, person=self.private_person, role='Hidden')

        # MapOverlay, MapAnnotation, Story + Interlude
        self.overlay = MapOverlay.objects.create(
            title='Forma Urbis Romae',
            timeline=self.child_tl,
            source=self.src,
            map_type='survey',
            corners={'tl': [41.91, 12.46], 'tr': [41.91, 12.51], 'bl': [41.88, 12.46]},
            owner=self.editor,
        )
        self.annotation = MapAnnotation.objects.create(
            timeline=self.child_tl,
            overlay=self.overlay,
            kind='pin',
            label='Curia Entrance',
            geometry={'point': [41.8954, 12.4741]},
            event=self.event,
            location=self.curia,
            source=self.src,
            owner=self.editor,
        )
        self.annotation.people.add(self.caesar)

        self.story = Story.objects.create(
            title='Ides of March Tour',
            subtitle='Final Hours of the Republic',
            timeline=self.child_tl,
            conclusion='The Republic fell.',
            owner=self.editor,
        )
        StoryEvent.objects.create(
            story=self.story,
            event=None,
            sequence=0,
            heading='Prologue: The Morning',
            narrative='Omens were ignored.',
            map_overlay=self.overlay,
            map_zoom=16,
        )
        StoryEvent.objects.create(
            story=self.story,
            event=self.event,
            sequence=1,
            heading='The Deed',
            narrative='Twenty-three wounds.',
            replace_event_description=True,
        )

    def test_full_json_export_dry_run_and_clean_round_trip(self):
        import datetime
        from .models import (
            DisputedFact,
            EventParticipant,
            LocationAlias,
            MapAnnotation,
            MapOverlay,
            PersonAlias,
            PersonRelationship,
            ResearchQuestion,
            Source,
            SourcedNote,
            Story,
            StoryEvent,
            Tag,
        )
        self.client.force_login(self.editor)
        export_resp = self.client.get(reverse('export_full_json'), {'timeline_ids': str(self.child_tl.id)})
        self.assertEqual(export_resp.status_code, 200)
        bundle = json.loads(export_resp.content.decode('utf-8'))

        self.assertEqual(bundle['schema_version'], '2.0')
        self.assertEqual(len(bundle['timelines']), 2)  # child + parent
        self.assertEqual(len(bundle['events']), 1)
        self.assertEqual(bundle['events'][0]['start_date'], '-0043-03-15')
        self.assertIsNotNone(bundle['events'][0]['start_date_jdn'])
        self.assertEqual(bundle['events'][0]['start_time'], '11:30:00')
        self.assertEqual(bundle['events'][0]['day_order'], 2)
        self.assertEqual(bundle['events'][0]['end_location_name'], 'Theatre of Pompey')
        self.assertEqual(len(bundle['stories'][0]['stops']), 2)
        self.assertIsNone(bundle['stories'][0]['stops'][0]['event_export_uid'])
        self.assertEqual(bundle['stories'][0]['stops'][0]['map_zoom'], 16)

        # Wipe workspace completely
        MapAnnotation.objects.all().delete()
        StoryEvent.objects.all().delete()
        Story.objects.all().delete()
        MapOverlay.objects.all().delete()
        DisputedFact.objects.all().delete()
        SourcedNote.objects.all().delete()
        EntityCitation.objects.all().delete()
        ResearchQuestion.objects.all().delete()
        EventParticipant.objects.all().delete()
        TimelineEvent.objects.all().delete()
        PersonRelationship.objects.all().delete()
        PersonAlias.objects.all().delete()
        Person.objects.all().delete()
        LocationAlias.objects.all().delete()
        Location.objects.all().delete()
        Source.objects.all().delete()
        Timeline.objects.all().delete()
        Tag.objects.all().delete()

        # Dry-run preview must make 0 DB writes
        dry_resp = self.client.post(
            reverse('import_full_json'),
            data=json.dumps({'mode': 'dry_run', 'bundle': bundle}),
            content_type='application/json',
        )
        self.assertEqual(dry_resp.status_code, 200)
        dry_data = dry_resp.json()
        self.assertTrue(dry_data['ok'])
        self.assertEqual(dry_data['summary']['events']['created'], 1)
        self.assertEqual(TimelineEvent.objects.count(), 0)
        self.assertEqual(Person.objects.count(), 0)

        # Commit import into clean workspace
        commit_resp = self.client.post(
            reverse('import_full_json'),
            data=json.dumps({'mode': 'commit', 'bundle': bundle}),
            content_type='application/json',
        )
        self.assertEqual(commit_resp.status_code, 200)
        self.assertTrue(commit_resp.json()['ok'])

        # Verify full-fidelity restoration
        restored_tl = Timeline.objects.get(name='Fall of the Republic')
        self.assertEqual(restored_tl.parent.name, 'Ancient World')
        self.assertEqual(restored_tl.parent.default_window_start, '-0050-01-01')

        restored_caesar = Person.objects.get(name='Julius Caesar')
        self.assertIsNone(restored_caesar.birth_date)
        self.assertEqual(restored_caesar.get_historical_iso('birth_date'), '-0099-07-12')
        self.assertEqual(restored_caesar.get_historical_iso('death_date'), '-0043-03-15')
        self.assertEqual(restored_caesar.aliases.count(), 1)
        self.assertEqual(restored_caesar.aliases.first().alias_type, 'birth_name')

        restored_ev = TimelineEvent.objects.get(title='Assassination of Julius Caesar')
        self.assertIsNone(restored_ev.start_date)
        self.assertEqual(restored_ev.get_historical_iso('start_date'), '-0043-03-15')
        self.assertEqual(restored_ev.start_time, datetime.time(11, 30, 0))
        self.assertEqual(restored_ev.day_order, 2)
        self.assertEqual(restored_ev.end_location.name, 'Theatre of Pompey')

        parts = {ep.person.name: ep for ep in restored_ev.participants.all()}
        self.assertEqual(parts['Julius Caesar'].role, 'Victim')
        self.assertEqual(parts['Julius Caesar'].source.title, 'Plutarch Life of Caesar')

        self.assertEqual(restored_ev.citations.count(), 1)
        self.assertEqual(restored_ev.citations.first().citation_detail, 'ch. 66, sec. 4')
        self.assertEqual(restored_ev.sourced_notes.count(), 2)
        self.assertEqual(restored_ev.sourced_notes.get(is_private=False).dispute_group, 'last-words')
        self.assertEqual(restored_ev.disputed_facts.count(), 1)
        self.assertIsNotNone(restored_ev.disputed_facts.first().disputed_note)
        self.assertEqual(restored_ev.research_questions.count(), 1)

        restored_story = Story.objects.get(title='Ides of March Tour')
        stops = list(StoryEvent.objects.filter(story=restored_story).order_by('sequence'))
        self.assertEqual(len(stops), 2)
        self.assertIsNone(stops[0].event)
        self.assertEqual(stops[0].heading, 'Prologue: The Morning')
        self.assertEqual(stops[0].map_zoom, 16)
        self.assertEqual(stops[1].event, restored_ev)
        self.assertTrue(stops[1].replace_event_description)

    def test_non_editor_export_excludes_private_records(self):
        self.client.force_login(self.viewer)
        resp = self.client.get(reverse('export_full_json'))
        self.assertEqual(resp.status_code, 200)
        bundle = json.loads(resp.content.decode('utf-8'))

        person_names = [p['name'] for p in bundle['people']]
        self.assertIn('Julius Caesar', person_names)
        self.assertNotIn('Secret Informant', person_names)

        ev_notes = bundle['events'][0]['sourced_notes']
        self.assertEqual(len(ev_notes), 1)
        self.assertFalse(ev_notes[0]['is_private'])
        self.assertEqual(bundle['research_questions'], [])
        self.assertEqual(bundle['merge_audit_logs'], [])

    def test_import_rejects_cycles_and_bad_schema_version(self):
        import datetime
        from .models import (
            DisputedFact,
            EventParticipant,
            LocationAlias,
            MapAnnotation,
            MapOverlay,
            PersonAlias,
            PersonRelationship,
            ResearchQuestion,
            Source,
            SourcedNote,
            Story,
            StoryEvent,
            Tag,
        )
        self.client.force_login(self.editor)
        bad_ver = self.client.post(
            reverse('import_full_json'),
            data=json.dumps({'mode': 'dry_run', 'bundle': {'schema_version': '99.0'}}),
            content_type='application/json',
        )
        self.assertEqual(bad_ver.status_code, 400)

        cyclic_bundle = {
            'schema_version': '2.0',
            'timelines': [
                {'export_uid': 'tl:1', 'name': 'A', 'parent_export_uid': 'tl:2'},
                {'export_uid': 'tl:2', 'name': 'B', 'parent_export_uid': 'tl:1'},
            ],
        }
        cyc_resp = self.client.post(
            reverse('import_full_json'),
            data=json.dumps({'mode': 'commit', 'bundle': cyclic_bundle}),
            content_type='application/json',
        )
        self.assertEqual(cyc_resp.status_code, 400)
        self.assertFalse(Timeline.objects.filter(name='A').exists())

    def test_csv_export_and_import_batch1_parity(self):
        import datetime
        from .models import (
            DisputedFact,
            EventParticipant,
            LocationAlias,
            MapAnnotation,
            MapOverlay,
            PersonAlias,
            PersonRelationship,
            ResearchQuestion,
            Source,
            SourcedNote,
            Story,
            StoryEvent,
            Tag,
        )
        self.client.force_login(self.editor)
        csv_resp = self.client.get(reverse('export_csv'), {'timeline': str(self.child_tl.id)})
        self.assertEqual(csv_resp.status_code, 200)
        csv_text = csv_resp.content.decode('utf-8')
        self.assertIn('-0043-03-15', csv_text)
        self.assertIn('11:30:00', csv_text)
        self.assertIn('Theatre of Pompey', csv_text)
        self.assertIn('Julius Caesar:Victim', csv_text)

        TimelineEvent.objects.all().delete()
        importer = EventImporter(user=self.editor)
        count, errors = importer.import_data(io.BytesIO(csv_text.encode('utf-8')))
        self.assertEqual(count, 1)
        self.assertEqual(errors, [])

        reimported = TimelineEvent.objects.get(title='Assassination of Julius Caesar')
        self.assertEqual(reimported.get_historical_iso('start_date'), '-0043-03-15')
        self.assertEqual(reimported.start_time, datetime.time(11, 30, 0))
        self.assertEqual(reimported.day_order, 2)
        self.assertEqual(reimported.end_location.name, 'Theatre of Pompey')
        roles = {ep.person.name: ep.role for ep in reimported.participants.all()}
        self.assertEqual(roles.get('Julius Caesar'), 'Victim')
        self.assertEqual(roles.get('Marcus Junius Brutus'), 'Conspirator')


class Batch4AVizAndCompareTests(TestCase):
    def setUp(self):
        from django.contrib.auth.models import User
        from .models import LocationAlias
        self.editor = User.objects.create_user(username='b4editor', password='pw', is_staff=True)
        self.tl_a = Timeline.objects.create(
            name='Roman Republic',
            owner=self.editor,
            calendar_config={'enabled': True, 'preset': 'roman_auc', 'year_offset': 753, 'ce_label': 'AUC', 'show_ce_label': True},
        )
        self.tl_b = Timeline.objects.create(
            name='Standard Chronicles',
            owner=self.editor,
            calendar_config={'enabled': False},
        )
        from .dates import astro_to_jdn
        self.origin = Location.objects.create(name='Rome', coordinates='41.9028,12.4964', owner=self.editor)
        LocationAlias.objects.create(
            location=self.origin,
            name='Roma Antiqua',
            valid_from_jdn=astro_to_jdn(-752, 4, 21),
            valid_to_jdn=astro_to_jdn(476, 9, 4),
        )
        self.dest = Location.objects.create(name='Brundisium', coordinates='40.6327,17.9418', owner=self.editor)
        LocationAlias.objects.create(
            location=self.dest,
            name='Brundisium Portus',
            valid_from=datetime.date(1800, 1, 1),
            valid_to=datetime.date(1900, 12, 31),
        )

    def test_period_accurate_naming_age_and_no_n_plus_1(self):
        from django.core.cache import cache
        from django.db import connection
        from django.test.utils import CaptureQueriesContext
        from .dates import astro_to_jdn
        from .models import EventParticipant, PersonAlias

        p1 = Person.objects.create(name='Octavian', birth_date_precision='circa', owner=self.editor)
        p1.set_historical_date('birth_date', astro_to_jdn(-62, 9, 23))  # 63 BCE
        p1.save()
        PersonAlias.objects.create(
            person=p1,
            name='Gaius Octavius',
            alias_type='birth_name',
            valid_from_jdn=astro_to_jdn(-62, 9, 23),
            valid_to_jdn=astro_to_jdn(-43, 5, 1),
        )
        PersonAlias.objects.create(
            person=p1,
            name='Augustus',
            alias_type='title',
            valid_from_jdn=astro_to_jdn(-26, 1, 16),
            valid_to_jdn=astro_to_jdn(14, 8, 19),
        )

        ev1 = TimelineEvent.objects.create(title='Youth in Rome', location=self.origin, owner=self.editor)
        ev1.set_historical_date('start_date', astro_to_jdn(-43, 3, 15))  # 44 BCE (age 18, c. age 18)
        ev1.save()
        ev1.timelines.add(self.tl_a)
        EventParticipant.objects.create(event=ev1, person=p1, role='Heir')

        self.client.force_login(self.editor)
        cache.clear()
        with CaptureQueriesContext(connection) as ctx_small:
            resp = self.client.get(reverse('events_json'), {'timeline': str(self.tl_a.id)})
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ev_payload = data['events'][0]
        self.assertEqual(ev_payload['location']['name'], 'Rome')
        self.assertEqual(ev_payload['location']['display_name'], 'Roma Antiqua')
        part = ev_payload['participants'][0]
        self.assertEqual(part['name'], 'Octavian')
        self.assertEqual(part['display_name'], 'Gaius Octavius')
        self.assertEqual(part['age_at_event'], 18)
        self.assertEqual(part['birth_date_precision'], 'circa')
        self.assertEqual(part['age_at_event_label'], 'c. age 18')

        # Add 3 more people with aliases and 3 more events; query count must remain constant (zero N+1)
        for idx in range(3):
            px = Person.objects.create(name=f'Senator {idx}', owner=self.editor)
            px.set_historical_date('birth_date', astro_to_jdn(-80, 1, 1))
            px.save()
            PersonAlias.objects.create(person=px, name=f'Alias {idx}', alias_type='nickname')
            evx = TimelineEvent.objects.create(title=f'Session {idx}', location=self.origin, owner=self.editor)
            evx.set_historical_date('start_date', astro_to_jdn(-43, 3, 16 + idx))
            evx.save()
            evx.timelines.add(self.tl_a)
            EventParticipant.objects.create(event=evx, person=px, role='Senator')

        cache.clear()
        with CaptureQueriesContext(connection) as ctx_large:
            resp2 = self.client.get(reverse('events_json'), {'timeline': str(self.tl_a.id)})
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(len(ctx_small.captured_queries), len(ctx_large.captured_queries))

    def test_sub_day_ordering_and_era_band(self):
        from django.core.cache import cache

        ev_late = TimelineEvent.objects.create(
            title='Evening Speech',
            start_date=datetime.date(1881, 10, 26),
            start_time=datetime.time(19, 30),
            owner=self.editor,
        )
        ev_early = TimelineEvent.objects.create(
            title='Morning Assembly',
            start_date=datetime.date(1881, 10, 26),
            start_time=datetime.time(9, 0),
            owner=self.editor,
        )
        ev_ord1 = TimelineEvent.objects.create(
            title='Undated Slot 1',
            start_date=datetime.date(1881, 10, 26),
            day_order=1,
            owner=self.editor,
        )
        ev_ord2 = TimelineEvent.objects.create(
            title='Undated Slot 2',
            start_date=datetime.date(1881, 10, 26),
            day_order=2,
            owner=self.editor,
        )
        ev_era = TimelineEvent.objects.create(
            title='Autumn Crisis Era',
            start_date=datetime.date(1881, 10, 1),
            end_date=datetime.date(1881, 10, 31),
            is_era_band=True,
            owner=self.editor,
        )
        for ev in (ev_late, ev_early, ev_ord1, ev_ord2, ev_era):
            ev.timelines.add(self.tl_b)

        self.client.force_login(self.editor)
        cache.clear()
        resp = self.client.get(reverse('events_json'), {'timeline': str(self.tl_b.id)})
        self.assertEqual(resp.status_code, 200)
        titles = [e['event_title'] for e in resp.json()['events']]
        self.assertEqual(titles, [
            'Autumn Crisis Era',
            'Morning Assembly',
            'Evening Speech',
            'Undated Slot 1',
            'Undated Slot 2',
        ])
        era_payload = next(e for e in resp.json()['events'] if e['event_title'] == 'Autumn Crisis Era')
        self.assertTrue(era_payload['is_era_band'])

        ts_resp = self.client.get(reverse('timeslice_json'), {
            'timeline': str(self.tl_b.id),
            'date': '1881-10-26',
            'window_days': '1',
        })
        self.assertEqual(ts_resp.status_code, 200)
        ts_titles = [e['title'] for e in ts_resp.json()['events'] if e['start_date'] == '1881-10-26']
        self.assertEqual(ts_titles, ['Morning Assembly', 'Evening Speech', 'Undated Slot 1', 'Undated Slot 2'])

    def test_journey_route_save_and_v2_round_trip(self):
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle

        self.client.force_login(self.editor)
        save_resp = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'March to Brundisium',
                'start_date': '1881-05-01',
                'location_id': self.origin.id,
                'end_location_id': self.dest.id,
                'is_approximate_route': False,
                'is_era_band': False,
                'timeline_ids': [self.tl_b.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(save_resp.status_code, 200)
        ev_id = save_resp.json()['id']
        ev = TimelineEvent.objects.get(pk=ev_id)
        self.assertFalse(ev.is_approximate_route)

        bundle = export_workspace_bundle(user=self.editor, timeline_ids=[self.tl_b.id])
        ev_bundle = next(e for e in bundle['events'] if e['title'] == 'March to Brundisium')
        self.assertFalse(ev_bundle['is_approximate_route'])

        TimelineEvent.objects.all().delete()
        importer = JsonEventImporter(user=self.editor)
        res = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'])
        reimported = TimelineEvent.objects.get(title='March to Brundisium')
        self.assertFalse(reimported.is_approximate_route)
        self.assertEqual(reimported.end_location.name, 'Brundisium')

    def test_compare_mode_shared_event_and_timeslice_sources(self):
        from .models import EntityCitation, EventParticipant, Source

        src = Source.objects.create(title='Primary Letter', source_tier='primary', owner=self.editor)
        p = Person.objects.create(name='Cicero', owner=self.editor)
        shared_ev = TimelineEvent.objects.create(
            title='Treaty Signing',
            start_date=datetime.date(1881, 6, 1),
            owner=self.editor,
        )
        shared_ev.timelines.add(self.tl_a, self.tl_b)
        EventParticipant.objects.create(event=shared_ev, person=p, role='Envoy')
        EntityCitation.objects.create(content_object=shared_ev, field_name='description', source=src)

        self.client.force_login(self.editor)
        ts_resp = self.client.get(reverse('timeslice_json'), {
            'timeline': [str(self.tl_a.id), str(self.tl_b.id)],
            'date': '1881-06-01',
            'window_days': '5',
        })
        self.assertEqual(ts_resp.status_code, 200)
        ts_data = ts_resp.json()
        self.assertEqual(len(ts_data['events']), 1)
        ev_item = ts_data['events'][0]
        self.assertIn(self.tl_a.id, ev_item['timeline_ids'])
        self.assertIn(self.tl_b.id, ev_item['timeline_ids'])
        self.assertEqual(ev_item['source_ids'], [src.id])
        self.assertEqual(ev_item['participants'][0]['display_name'], 'Cicero')

    def test_map_overlay_and_annotation_jdn_payloads(self):
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapAnnotation, MapOverlay

        ov = MapOverlay.objects.create(
            title='1881 City Plat',
            timeline=self.tl_b,
            map_date=datetime.date(1881, 1, 1),
            map_date_granularity='year',
            image=SimpleUploadedFile('plat.png', b'fake', content_type='image/png'),
            corners={'tl': [31.7, -110.1], 'tr': [31.7, -110.0], 'bl': [31.6, -110.1]},
            owner=self.editor,
        )
        ev = TimelineEvent.objects.create(
            title='Survey Marker',
            start_date=datetime.date(1881, 6, 15),
            owner=self.editor,
        )
        ev.timelines.add(self.tl_b)
        MapAnnotation.objects.create(
            timeline=self.tl_b,
            overlay=ov,
            event=ev,
            kind='pin',
            label='Survey Pin',
            geometry={'point': [31.65, -110.05]},
            owner=self.editor,
        )

        self.client.force_login(self.editor)
        ov_resp = self.client.get(reverse('map_overlays_json'), {'timeline': str(self.tl_b.id)})
        self.assertEqual(ov_resp.status_code, 200)
        self.assertEqual(ov_resp.json()['overlays'][0]['map_date_jdn'], ov.get_historical_jdn('map_date'))

        ann_resp = self.client.get(reverse('map_annotations_json'), {'timeline': str(self.tl_b.id)})
        self.assertEqual(ann_resp.status_code, 200)
        ann_item = ann_resp.json()['annotations'][0]
        self.assertEqual(ann_item['event_start_date_jdn'], ev.get_historical_jdn('start_date'))
        self.assertEqual(ann_item['overlay_map_date_jdn'], ov.get_historical_jdn('map_date'))


from django.contrib.auth.models import User
from .models import (
    DisputedFact,
    EventParticipant,
    LocationAlias,
    PersonAlias,
    ResearchQuestion,
    Source,
    SourcedNote,
    Story,
    TimelineCollaborator,
)


class FinalStabilizationIntegrationTests(TestCase):
    def setUp(self):
        self.editor = User.objects.create_user(username='stab_editor', password='pw', is_staff=True)
        self.collab_editor = User.objects.create_user(username='stab_collab', password='pw')
        self.non_editor = User.objects.create_user(username='stab_viewer', password='pw')
        self.timeline = Timeline.objects.create(name='Roman Republic', owner=self.editor)
        TimelineCollaborator.objects.create(
            timeline=self.timeline,
            user=self.collab_editor,
            role='editor',
            added_by=self.editor,
        )

    def test_unified_cross_entity_search_and_strict_privacy(self):
        token = 'xylophone_archive_99'
        src_pub = Source.objects.create(
            title=f'Consular Fasti {token}',
            author=f'Livy {token}',
            archive_reference=f'Box 42 {token}',
            owner=self.editor,
            is_private=False,
        )
        src_priv = Source.objects.create(
            title=f'Private Dossier {token}',
            archive_reference=f'Vault 9 {token}',
            owner=self.editor,
            is_private=True,
        )
        loc = Location.objects.create(
            name='Rome',
            description=f'Civic center {token}',
            owner=self.editor,
            is_private=False,
        )
        LocationAlias.objects.create(location=loc, name=f'Roma Quadrata {token}')

        person = Person.objects.create(
            name='Marcus Tullius',
            disambiguation=f'Orator {token}',
            description=f'Statesman {token}',
            owner=self.editor,
            is_private=False,
        )
        PersonAlias.objects.create(person=person, name=f'Tullius {token}', alias_type='variant')

        ev = TimelineEvent.objects.create(
            title=f'Senate Debate {token}',
            description=f'Heated debate {token}',
            start_date=datetime.date(1880, 5, 1),
            location=loc,
            owner=self.editor,
            is_private=False,
        )
        ev.timelines.add(self.timeline)
        ev.people.add(person)

        priv_ev = TimelineEvent.objects.create(
            title=f'Secret Council {token}',
            start_date=datetime.date(1880, 5, 2),
            owner=self.editor,
            is_private=True,
        )
        priv_ev.timelines.add(self.timeline)

        pub_note = SourcedNote.objects.create(
            content_object=ev,
            note_type='quote',
            label=f'Oration {token}',
            text=f'Verbatim quote containing {token} in the senate.',
            source=src_pub,
            citation_detail=f'fol. 12r {token}',
            is_private=False,
            owner=self.editor,
        )
        priv_note = SourcedNote.objects.create(
            content_object=ev,
            note_type='note',
            label='Private',
            text=f'Secret researcher memo {token}',
            source=src_pub,
            is_private=True,
            owner=self.editor,
        )
        EntityCitation.objects.create(
            content_object=person,
            field_name='description',
            source=src_pub,
            citation_detail=f'p. 77 {token}',
        )
        DisputedFact.objects.create(
            content_object=ev,
            field_name='start_date',
            claim_label=f'Calendar dispute {token}',
            alternative_value=f'Ides {token}',
            source=src_pub,
            owner=self.editor,
        )
        story = Story.objects.create(
            title=f'Republic Arc {token}',
            subtitle=f'Crisis {token}',
            description=f'Narrative {token}',
            timeline=self.timeline,
            owner=self.editor,
            is_private=False,
        )
        ResearchQuestion.objects.create(
            content_object=ev,
            question=f'Verify date {token}?',
            owner=self.editor,
        )

        # 1. Anonymous user: finds all public categories, never private parent or private note or research questions
        anon_resp = self.client.get(reverse('global_search_json'), {'q': token})
        self.assertEqual(anon_resp.status_code, 200)
        anon_res = anon_resp.json()['results']
        self.assertEqual([x['id'] for x in anon_res['events']], [ev.id])
        self.assertEqual([x['id'] for x in anon_res['people']], [person.id])
        self.assertEqual([x['id'] for x in anon_res['locations']], [loc.id])
        self.assertEqual([x['id'] for x in anon_res['sources']], [src_pub.id])
        self.assertEqual([x['id'] for x in anon_res['stories']], [story.id])
        self.assertEqual([x['id'] for x in anon_res['notes']], [pub_note.id])
        self.assertEqual(len(anon_res['citations']), 1)
        self.assertEqual(len(anon_res['disputes']), 1)
        self.assertEqual(anon_res['questions'], [])

        # 2. Authenticated non-editor: still strictly excludes is_private=True parent & SourcedNote.is_private
        self.client.force_login(self.non_editor)
        viewer_res = self.client.get(reverse('global_search_json'), {'q': token}).json()['results']
        self.assertEqual([x['id'] for x in viewer_res['events']], [ev.id])
        self.assertEqual([x['id'] for x in viewer_res['sources']], [src_pub.id])
        self.assertEqual([x['id'] for x in viewer_res['notes']], [pub_note.id])
        self.assertEqual(len(viewer_res['questions']), 1)

        # 3. Editor: sees private entities and private SourcedNote
        self.client.force_login(self.editor)
        ed_res = self.client.get(reverse('global_search_json'), {'q': token}).json()['results']
        self.assertEqual({x['id'] for x in ed_res['events']}, {ev.id, priv_ev.id})
        self.assertEqual({x['id'] for x in ed_res['sources']}, {src_pub.id, src_priv.id})
        self.assertEqual({x['id'] for x in ed_res['notes']}, {pub_note.id, priv_note.id})

    def test_revision_history_all_five_models_merge_logs_and_permissions(self):
        from .merge import execute_merge

        src = Source.objects.create(title='Initial Chronicle', author='Tacitus', owner=self.editor)
        src.title = 'Revised Chronicle'
        src.save()

        loc = Location.objects.create(name='Old Forum', owner=self.editor)
        loc.name = 'Roman Forum'
        loc.save()

        p_surv = Person.objects.create(name='Gaius Marius', owner=self.editor)
        p_surv.disambiguation = 'Consul'
        p_surv.save()
        p_abs = Person.objects.create(name='C. Marius', owner=self.editor)

        ev = TimelineEvent.objects.create(title='Draft Event', start_date=datetime.date(1881, 1, 1), owner=self.editor)
        ev.timelines.add(self.timeline)
        ev.title = 'Final Event'
        ev.save()

        sn_pub = SourcedNote.objects.create(content_object=ev, text='First quote', is_private=False, owner=self.editor)
        sn_pub.text = 'Updated quote'
        sn_pub.save()

        sn_priv = SourcedNote.objects.create(content_object=ev, text='Private draft', is_private=True, owner=self.editor)

        execute_merge('person', p_surv, p_abs, user=self.editor)

        self.client.force_login(self.editor)
        for model_key, obj_id in [
            ('person', p_surv.id),
            ('location', loc.id),
            ('timelineevent', ev.id),
            ('source', src.id),
            ('sourcednote', sn_pub.id),
        ]:
            resp = self.client.get(reverse('get_history', args=[model_key, obj_id]))
            self.assertEqual(resp.status_code, 200, f"Failed history for {model_key}")
            hist = resp.json()['history']
            self.assertGreaterEqual(len(hist), 2)
            if model_key == 'person':
                self.assertTrue(any(h.get('change_type') == 'merge' for h in hist))

        # Non-editor cannot read private SourcedNote history
        self.client.force_login(self.non_editor)
        priv_resp = self.client.get(reverse('get_history', args=['sourcednote', sn_priv.id]))
        self.assertEqual(priv_resp.status_code, 403)

    def test_toolbar_tools_dropdown_smoke(self):
        self.client.force_login(self.editor)
        resp = self.client.get(reverse('index'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('id="m-tools-trigger"', html)
        self.assertIn('id="m-find-duplicates-btn"', html)
        self.assertIn('id="m-staging-btn"', html)
        self.assertIn('id="m-import-json-btn"', html)
        self.assertIn('id="m-export-full-json"', html)
        self.assertIn('<span>Stories</span>', html)
        self.assertIn('id="m-display-trigger"', html)

    def test_end_to_end_staging_merge_and_v2_interchange_workflow(self):
        from .dates import astro_to_jdn
        from .duplicates import find_duplicates
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle
        from .merge import execute_merge
        from .permissions import can_edit_timeline
        from .staging import commit_batch, create_staging_batch, update_staged_record

        src = Source.objects.create(
            title='Plutarch Lives',
            author='Plutarch',
            source_tier='secondary',
            owner=self.editor,
        )

        # 1. Stage an IngestionBatch with verbatim_quote and is_inferred=True -> approve & commit
        raw_payload = {
            'title': 'Rubicon Batch',
            'records': [
                {
                    'record_type': 'location',
                    'verbatim_quote': 'He halted at the Rubicon river.',
                    'citation_detail': 'Caes. 32.4',
                    'is_inferred': False,
                    'payload': {'name': 'Rubicon River', 'coordinates': '44.1422,12.4044'},
                },
                {
                    'record_type': 'person',
                    'verbatim_quote': 'Caesar addressed his officers.',
                    'citation_detail': 'Caes. 32.5',
                    'is_inferred': True,
                    'payload': {'name': 'Julius Caesar', 'disambiguation': 'Dictator'},
                },
                {
                    'record_type': 'event',
                    'verbatim_quote': 'Let the die be cast.',
                    'citation_detail': 'Caes. 32.8',
                    'is_inferred': False,
                    'payload': {
                        'title': 'Crossing the Rubicon',
                        'start_date': '1880-01-10',
                        'location_name': 'Rubicon River',
                        'participants': [{'name': 'Julius Caesar', 'role': 'General'}],
                    },
                },
            ],
        }
        batch = create_staging_batch(
            self.editor,
            raw_payload,
            title='Rubicon Batch',
            timeline_id=self.timeline.id,
            source_id=src.id,
        )
        for rec in batch.records.all():
            update_staged_record(rec, self.editor, {'review_status': 'approved'})
        commit_summary = commit_batch(batch, self.editor)
        self.assertEqual(commit_summary['committed_count'], 3)

        survivor = Person.objects.get(name='Julius Caesar', owner=self.editor)
        committed_ev = TimelineEvent.objects.get(title='Crossing the Rubicon', owner=self.editor)
        committed_loc = Location.objects.get(name='Rubicon River', owner=self.editor)
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=ContentType.objects.get_for_model(TimelineEvent),
                object_id=committed_ev.id,
                text__icontains='Let the die be cast.',
            ).exists()
        )
        self.assertTrue(
            EntityCitation.objects.filter(
                content_type=ContentType.objects.get_for_model(TimelineEvent),
                object_id=committed_ev.id,
                citation_detail='Caes. 32.8',
            ).exists()
        )

        # 2. Duplicate detection -> atomic merge -> verify MergeAuditLog, PersonAlias, EventParticipant, EntityCitation
        dup_ev = TimelineEvent.objects.create(
            title='Siege of Alesia',
            start_date=datetime.date(1880, 9, 1),
            location=committed_loc,
            owner=self.editor,
        )
        dup_ev.timelines.add(self.timeline)
        absorbed = Person.objects.create(name='Julius Ceasar', owner=self.editor)
        EventParticipant.objects.create(event=dup_ev, person=absorbed, role='Commander')
        EntityCitation.objects.create(
            content_object=absorbed,
            field_name='name',
            source=src,
            citation_detail='Caes. 1.1',
        )

        dups = find_duplicates('person', self.editor, timeline_id=self.timeline.id)
        all_pairs = dups['definite'] + dups['probable'] + dups['possible']
        self.assertTrue(
            any({p['left']['id'], p['right']['id']} == {survivor.id, absorbed.id} for p in all_pairs),
            'Expected duplicate detector to flag Julius Caesar & Julius Ceasar',
        )

        survivor, audit_log = execute_merge('person', survivor, absorbed, user=self.editor)
        self.assertEqual(audit_log.survivor_id, survivor.id)
        self.assertEqual(audit_log.absorbed_label, 'Julius Ceasar')
        self.assertTrue(PersonAlias.objects.filter(person=survivor, name='Julius Ceasar').exists())
        self.assertTrue(EventParticipant.objects.filter(event=dup_ev, person=survivor, role='Commander').exists())
        self.assertTrue(
            EntityCitation.objects.filter(
                content_type=ContentType.objects.get_for_model(Person),
                object_id=survivor.id,
                citation_detail='Caes. 1.1',
            ).exists()
        )

        # 3. Enrich with BCE *_jdn dates, dated aliases, SourcedNote (dispute_group + is_private),
        #    is_approximate_route=False, export schema_version "2.0", wipe, and re-import.
        bce_49_jdn = astro_to_jdn(-48, 1, 10)  # 49 BCE
        bce_100_jdn = astro_to_jdn(-99, 7, 12)  # 100 BCE
        committed_ev.set_historical_date('start_date', bce_49_jdn)
        committed_ev.is_approximate_route = False
        committed_ev.end_location = committed_loc
        committed_ev.save()

        survivor.set_historical_date('birth_date', bce_100_jdn)
        survivor.save()
        PersonAlias.objects.create(
            person=survivor,
            name='Imperator Caesar',
            alias_type='title',
            valid_from_jdn=astro_to_jdn(-48, 1, 1),
            valid_to_jdn=astro_to_jdn(-43, 3, 15),
        )
        LocationAlias.objects.create(
            location=committed_loc,
            name='Flumen Rubico',
            valid_from_jdn=astro_to_jdn(-100, 1, 1),
            valid_to_jdn=astro_to_jdn(0, 1, 1),
        )
        SourcedNote.objects.create(
            content_object=committed_ev,
            note_type='quote',
            label='Crossing',
            text='Private contested account',
            source=src,
            dispute_group='rubicon-wording',
            is_private=True,
            owner=self.editor,
        )

        bundle = export_workspace_bundle(user=self.editor, timeline_ids=[self.timeline.id])
        self.assertEqual(bundle['schema_version'], '2.0')

        # Wipe workspace entities & collaborations before re-import
        TimelineEvent.objects.all().delete()
        Person.objects.all().delete()
        Location.objects.all().delete()
        Source.objects.all().delete()
        Timeline.objects.all().delete()

        res = JsonEventImporter(user=self.editor).import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))

        restored_tl = Timeline.objects.get(name='Roman Republic', owner=self.editor)
        self.assertTrue(can_edit_timeline(self.collab_editor, restored_tl))

        restored_ev = TimelineEvent.objects.get(title='Crossing the Rubicon', owner=self.editor)
        self.assertEqual(restored_ev.start_date_jdn, bce_49_jdn)
        self.assertFalse(restored_ev.is_approximate_route)

        restored_person = Person.objects.get(name='Julius Caesar', owner=self.editor)
        self.assertEqual(restored_person.birth_date_jdn, bce_100_jdn)
        self.assertEqual(restored_person.name_at_jdn(bce_49_jdn), 'Imperator Caesar')

        restored_loc = Location.objects.get(name='Rubicon River', owner=self.editor)
        self.assertEqual(restored_loc.name_at_jdn(bce_49_jdn), 'Flumen Rubico')

        restored_priv_note = SourcedNote.objects.get(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=restored_ev.id,
            dispute_group='rubicon-wording',
        )
        self.assertTrue(restored_priv_note.is_private)
        self.assertEqual(restored_priv_note.text, 'Private contested account')


class WorkflowGuideModalSmokeTest(TestCase):
    """Smoke tests for the in-app Researcher & Author Workflow Guide modal and topbar link."""

    def test_workspace_renders_workflow_guide_modal_and_tabs(self):
        resp = self.client.get(reverse('index'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('id="m-guide-btn"', html)
        self.assertIn('id="m-guide-modal"', html)
        self.assertIn('data-guide-tab="research"', html)
        self.assertIn('data-guide-tab="writing"', html)
        self.assertIn('data-guide-tab="reference"', html)
        self.assertIn('js/modern/guide.js', html)

    def test_open_guide_deep_link_and_sources_topbar(self):
        resp_deep = self.client.get(reverse('index'), {'open_guide': '1'})
        self.assertEqual(resp_deep.status_code, 200)

        resp_sources = self.client.get(reverse('sources_library'))
        self.assertEqual(resp_sources.status_code, 200)
        self.assertIn('?open_guide=1', resp_sources.content.decode('utf-8'))


class PreReleasePolishTests(TestCase):
    """Tests for v1.0 pre-release backend hygiene and frontend polish markers."""

    def setUp(self):
        self.owner = User.objects.create_user('polish_owner', 'owner@example.com', 'pass1234', is_staff=True)
        self.other = User.objects.create_user('polish_other', 'other@example.com', 'pass1234')

    def test_staging_reconcile_marks_api_key_sensitive(self):
        from django.test import RequestFactory
        from .views import staging_batch_reconcile_json

        rf = RequestFactory()
        req = rf.post('/api/staging/batches/999999/reconcile/', data=b'{}', content_type='application/json')
        req.user = self.owner
        resp = staging_batch_reconcile_json(req, 999999)
        self.assertEqual(resp.status_code, 404)
        self.assertEqual(getattr(req, 'sensitive_post_parameters', None), ('api_key',))

    def test_get_history_sourced_note_enforces_parent_privacy(self):
        priv_person = Person.objects.create(name='Secret Agent', owner=self.owner, is_private=True)
        ct = ContentType.objects.get_for_model(Person)
        note = SourcedNote.objects.create(
            content_type=ct,
            object_id=priv_person.id,
            note_type='fact',
            text='Public-flagged note on a private person',
            is_private=False,
            owner=self.owner,
        )

        # Anonymous user -> 403
        resp_anon = self.client.get(reverse('get_history', args=['sourced_note', note.id]))
        self.assertEqual(resp_anon.status_code, 403)

        # Unrelated non-editor user -> 403
        self.client.force_login(self.other)
        resp_other = self.client.get(reverse('get_history', args=['sourced_note', note.id]))
        self.assertEqual(resp_other.status_code, 403)

        # Owner -> 200
        self.client.force_login(self.owner)
        resp_owner = self.client.get(reverse('get_history', args=['sourced_note', note.id]))
        self.assertEqual(resp_owner.status_code, 200)

    def test_commit_batch_clears_workspace_cache(self):
        from django.core.cache import cache
        from .models import IngestionBatch, StagedRecord
        from .staging import commit_batch

        tl = Timeline.objects.create(name='Staging Cache TL', owner=self.owner)
        batch = IngestionBatch.objects.create(title='Cache Test Batch', timeline=tl, owner=self.owner)
        StagedRecord.objects.create(
            batch=batch,
            record_type='person',
            payload={'name': 'Cache Invalidation Person'},
            review_status='approved',
        )

        cache.set('tw_polish_sentinel', 'stale', 60)
        self.assertEqual(cache.get('tw_polish_sentinel'), 'stale')

        summary = commit_batch(batch, self.owner)
        self.assertEqual(summary['committed_count'], 1)
        self.assertIsNone(cache.get('tw_polish_sentinel'))


class ReleaseAuditSecurityAndPerfTests(TestCase):
    def setUp(self):
        cache.clear()
        from django.contrib.auth import get_user_model
        from .models import Source, SourcedNote, DisputedFact, Story, StoryEvent, Tag, EventImage

        User = get_user_model()
        self.owner = User.objects.create_user(username='audit_owner', password='pw', is_staff=True)
        self.other = User.objects.create_user(username='audit_other', password='pw', is_staff=True)

        self.pub_tl = Timeline.objects.create(name='Audit Public TL', owner=self.owner, is_private=False)
        self.priv_tl = Timeline.objects.create(name='Audit Private TL', owner=self.owner, is_private=True)

        self.pub_loc = Location.objects.create(name='Public City', owner=self.owner, is_private=False)
        self.priv_loc = Location.objects.create(name='Secret Bunker', owner=self.owner, is_private=True)

        self.pub_person = Person.objects.create(
            name='Public Witness',
            birth_date=date(1850, 1, 1),
            birth_location=self.priv_loc,
            owner=self.owner,
            is_private=False,
        )
        self.priv_person = Person.objects.create(
            name='Secret Informant',
            birth_date=date(1852, 1, 1),
            owner=self.owner,
            is_private=True,
        )

        self.pub_src = Source.objects.create(title='Public Gazette', owner=self.owner, is_private=False)
        self.priv_src = Source.objects.create(title='Classified Dossier', owner=self.owner, is_private=True)

        self.pub_ev = TimelineEvent.objects.create(
            title='Public Hearing',
            description='Open session',
            start_date=date(1880, 5, 1),
            location=self.pub_loc,
            owner=self.owner,
            is_private=False,
        )
        self.pub_ev.timelines.add(self.pub_tl)
        self.pub_ev.people.add(self.pub_person, self.priv_person)

        self.priv_ev = TimelineEvent.objects.create(
            title='Classified Briefing',
            description='Eyes only',
            start_date=date(1880, 5, 2),
            location=self.priv_loc,
            owner=self.owner,
            is_private=True,
        )
        self.priv_ev.timelines.add(self.pub_tl)
        self.priv_ev.people.add(self.priv_person)

        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        EntityCitation.objects.create(content_type=ev_ct, object_id=self.pub_ev.id, field_name='title', source=self.priv_src)
        SourcedNote.objects.create(
            content_type=ev_ct,
            object_id=self.pub_ev.id,
            text='Secret researcher note text',
            source=self.priv_src,
            owner=self.owner,
            is_private=True,
        )
        DisputedFact.objects.create(
            content_type=ev_ct,
            object_id=self.pub_ev.id,
            field_name='start_date',
            alternative_value='1880-05-03',
            source=self.priv_src,
            owner=self.owner,
        )

        self.pub_story = Story.objects.create(title='Public Arc', owner=self.owner, is_private=False)
        StoryEvent.objects.create(story=self.pub_story, event=self.pub_ev, sequence=1)
        StoryEvent.objects.create(story=self.pub_story, event=self.priv_ev, sequence=2)

    def test_authenticated_non_collaborator_blocked_from_private_records(self):
        self.client.force_login(self.other)

        # timeslice_json
        ts_resp = self.client.get(reverse('timeslice_json') + f'?timeline={self.pub_tl.id}&date=1880-05-01&window_days=10')
        self.assertEqual(ts_resp.status_code, 200)
        ts_data = ts_resp.json()
        self.assertEqual([e['title'] for e in ts_data['events']], ['Public Hearing'])
        self.assertEqual([p['name'] for p in ts_data['people']], ['Public Witness'])
        self.assertNotIn(self.priv_src.id, ts_data['events'][0]['source_ids'])
        self.assertEqual([l['name'] for l in ts_data['locations']], ['Public City'])

        # sources_library & source_detail_view
        lib_resp = self.client.get(reverse('sources_library'))
        self.assertEqual(lib_resp.status_code, 200)
        self.assertNotContains(lib_resp, 'Classified Dossier')
        self.assertNotContains(lib_resp, 'Secret researcher note text')
        det_resp = self.client.get(reverse('source_detail', args=[self.priv_src.id]))
        self.assertEqual(det_resp.status_code, 403)

        # network_graph_api
        ng_resp = self.client.get(reverse('network_graph_api') + f'?timeline={self.pub_tl.id}')
        self.assertEqual(ng_resp.status_code, 200)
        ng_labels = {n['label'] for n in ng_resp.json()['nodes']}
        self.assertIn('Public Hearing', ng_labels)
        self.assertNotIn('Classified Briefing', ng_labels)
        self.assertNotIn('Secret Informant', ng_labels)
        self.assertNotIn('Secret Bunker', ng_labels)
        self.assertNotIn('Classified Dossier', ng_labels)

        # export_markdown & export_pdf
        md_resp = self.client.get(reverse('export_markdown') + f'?timeline={self.pub_tl.id}')
        self.assertEqual(md_resp.status_code, 200)
        md_text = md_resp.content.decode('utf-8')
        self.assertIn('Public Hearing', md_text)
        self.assertNotIn('Classified Briefing', md_text)
        self.assertNotIn('Secret Informant', md_text)
        self.assertNotIn('Secret Bunker', md_text)
        self.assertNotIn('Classified Dossier', md_text)
        self.assertNotIn('Secret researcher note text', md_text)

        pdf_resp = self.client.get(reverse('export_pdf') + f'?timeline={self.pub_tl.id}')
        self.assertEqual(pdf_resp.status_code, 200)

        # story_tour_json
        tour_resp = self.client.get(reverse('story_tour_json', args=[self.pub_story.id]))
        self.assertEqual(tour_resp.status_code, 200)
        tour_titles = [s['event']['event_title'] for s in tour_resp.json()['steps'] if s.get('event')]
        self.assertEqual(tour_titles, ['Public Hearing'])
        self.assertEqual(tour_resp.json()['sources'], [])

        # events_json available_entities
        ev_resp = self.client.get(reverse('events_json') + f'?timeline={self.pub_tl.id}')
        self.assertEqual(ev_resp.status_code, 200)
        avail = ev_resp.json()['available_entities']
        self.assertEqual([p['name'] for p in avail['people']], ['Public Witness'])
        self.assertEqual([l['name'] for l in avail['locations']], ['Public City'])

    def test_serialize_disputed_facts_omits_private_source_for_unauthorized_users(self):
        from .serializers import serialize_disputed_facts

        sources_cache = {}
        res_anon = serialize_disputed_facts(self.pub_ev.disputed_facts, sources_cache=sources_cache, request_user=None)
        self.assertEqual(len(res_anon['start_date']), 1)
        self.assertIsNone(res_anon['start_date'][0]['source'])
        self.assertIsNone(res_anon['start_date'][0]['source_id'])
        self.assertNotIn(self.priv_src.id, sources_cache)

        sources_cache_other = {}
        res_other = serialize_disputed_facts(self.pub_ev.disputed_facts, sources_cache=sources_cache_other, request_user=self.other)
        self.assertIsNone(res_other['start_date'][0]['source'])
        self.assertNotIn(self.priv_src.id, sources_cache_other)

        sources_cache_owner = {}
        res_owner = serialize_disputed_facts(self.pub_ev.disputed_facts, sources_cache=sources_cache_owner, request_user=self.owner)
        self.assertEqual(res_owner['start_date'][0]['source']['title'], 'Classified Dossier')
        self.assertIn(self.priv_src.id, sources_cache_owner)

    def test_index_escapes_script_breakout_via_json_script(self):
        Timeline.objects.create(
            name='XSS </script><script>alert(1)</script> TL',
            owner=self.owner,
            is_private=False,
        )
        resp = self.client.get(reverse('index'))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertNotIn('</script><script>alert(1)</script>', html)
        self.assertIn('id="tw-timelines-meta"', html)
        self.assertIn('id="tw-user-default-tls"', html)

    def test_upload_validation_rejects_oversized_json_and_invalid_images(self):
        from django.core.files.uploadedfile import SimpleUploadedFile

        self.client.force_login(self.owner)

        # Oversized JSON body (>10 MB)
        oversized = SimpleUploadedFile('big.json', b'{"schema_version":"2.0"}' + (b' ' * (10 * 1024 * 1024 + 10)), content_type='application/json')
        resp_big = self.client.post(reverse('import_full_json') + '?mode=dry_run', {'file': oversized})
        self.assertEqual(resp_big.status_code, 400)
        self.assertFalse(resp_big.json()['ok'])

        # Invalid image on save_event_json
        bad_img = SimpleUploadedFile('evil.png', b'not-a-real-image', content_type='image/png')
        resp_ev = self.client.post(
            reverse('save_event_json'),
            {
                'payload': json.dumps({'title': 'Bad Image Event', 'start_date': '1880-06-01', 'timeline_ids': [self.pub_tl.id]}),
                'image': bad_img,
            },
        )
        self.assertEqual(resp_ev.status_code, 400)

        # Invalid image on add_event_gallery_image_json
        bad_gal = SimpleUploadedFile('evil2.png', b'not-an-image', content_type='image/png')
        resp_gal = self.client.post(reverse('add_event_gallery_image_json', args=[self.pub_ev.id]), {'image': bad_gal})
        self.assertEqual(resp_gal.status_code, 400)

    def test_import_bundle_cache_clear_dedup_images_and_unscoped_story(self):
        from .importers.json_importer import JsonEventImporter
        from .models import EventImage, Story

        bundle = {
            'schema_version': '2.0',
            'tags': [],
            'timelines': [{'export_uid': 'tl:1', 'name': 'Audit Import TL'}],
            'sources': [],
            'locations': [],
            'people': [],
            'events': [
                {
                    'export_uid': 'ev:1',
                    'title': 'Imported Photo Event',
                    'start_date': '1881-01-01',
                    'timeline_export_uids': ['tl:1'],
                    'timelines': ['Audit Import TL'],
                    'image_path': 'event_images/hero.jpg',
                    'images': [
                        {'path': 'event_images/hero.jpg', 'caption': 'Duplicate primary'},
                        {'path': 'event_images/extra.jpg', 'caption': 'Extra photo'},
                    ],
                }
            ],
            'stories': [
                {
                    'export_uid': 'st:1',
                    'title': 'Unscoped Story',
                    'timeline_export_uid': None,
                    'timeline_name': None,
                    'stops': [],
                }
            ],
            'map_overlays': [],
            'map_annotations': [],
            'merge_audit_logs': [],
        }

        importer = JsonEventImporter(user=self.owner)
        cache.set('tw_import_sentinel', 'stale', 60)
        dry_res = importer.import_bundle(bundle, mode='dry_run')
        self.assertTrue(dry_res['ok'])
        self.assertEqual(cache.get('tw_import_sentinel'), 'stale')

        commit_res = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(commit_res['ok'])
        self.assertIsNone(cache.get('tw_import_sentinel'))

        imported_ev = TimelineEvent.objects.get(title='Imported Photo Event', owner=self.owner)
        self.assertEqual(list(EventImage.objects.filter(event=imported_ev).values_list('image', flat=True)), ['event_images/extra.jpg'])

        imported_story = Story.objects.get(title='Unscoped Story', owner=self.owner)
        self.assertIsNone(imported_story.timeline)

    def test_tag_and_story_color_hex_normalization(self):
        from .models import Tag, Story

        t = Tag(name='Audit Color Tag', color='#3B82F6bg-red-500')
        t.full_clean()
        t.save()
        self.assertEqual(t.color, '#3B82F6')

        s = Story.objects.create(title='Audit Color Story', color='#8B5CF6bg-purple-500', owner=self.owner)
        self.assertEqual(s.color, '#8B5CF6')


class ProvenanceCascadeAndAdminTests(TestCase):
    def _attach_provenance(self, obj, owner, ref_source):
        from django.contrib.contenttypes.models import ContentType
        from .models import DisputedFact, EntityCitation, ResearchQuestion, SourcedNote

        ct = ContentType.objects.get_for_model(obj)
        ec = EntityCitation.objects.create(
            content_type=ct,
            object_id=obj.pk,
            field_name='description',
            source=ref_source,
            citation_detail='p. 12',
        )
        sn = SourcedNote.objects.create(
            content_type=ct,
            object_id=obj.pk,
            note_type='fact',
            text=f'Note for {obj}',
            source=ref_source,
            owner=owner,
        )
        df = DisputedFact.objects.create(
            content_type=ct,
            object_id=obj.pk,
            field_name='description',
            alternative_value='Alternative claim',
            source=ref_source,
            owner=owner,
        )
        rq = ResearchQuestion.objects.create(
            content_type=ct,
            object_id=obj.pk,
            question='Verify date?',
            owner=owner,
        )
        return ct, obj.pk, (ec.pk, sn.pk, df.pk, rq.pk)

    def test_parent_deletion_cascades_all_provenance_records(self):
        from django.contrib.auth.models import User
        from .models import (
            DisputedFact,
            EntityCitation,
            Location,
            Person,
            ResearchQuestion,
            Source,
            SourcedNote,
            Timeline,
            TimelineEvent,
        )

        owner = User.objects.create_user(username='prov_owner', password='pw')
        ref_source = Source.objects.create(title='Reference Ledger', owner=owner)
        control_event = TimelineEvent.objects.create(title='Control Event', start_date='1880-01-01', owner=owner)
        _, _, control_pks = self._attach_provenance(control_event, owner, ref_source)

        parents = [
            TimelineEvent.objects.create(title='Delete Event', start_date='1881-01-01', owner=owner),
            Person.objects.create(name='Delete Person', owner=owner),
            Location.objects.create(name='Delete Location', owner=owner),
            Source.objects.create(title='Delete Source', owner=owner),
            Timeline.objects.create(name='Delete Timeline', owner=owner),
        ]

        for parent in parents:
            ct, parent_pk, _ = self._attach_provenance(parent, owner, ref_source)
            parent.delete()
            for model_cls in (EntityCitation, SourcedNote, DisputedFact, ResearchQuestion):
                self.assertFalse(
                    model_cls.objects.filter(content_type=ct, object_id=parent_pk).exists(),
                    f'{model_cls.__name__} orphan remained after deleting {ct.model}',
                )

        bulk_ev = TimelineEvent.objects.create(title='Bulk Delete Event', start_date='1882-01-01', owner=owner)
        bulk_ct, bulk_pk, _ = self._attach_provenance(bulk_ev, owner, ref_source)
        TimelineEvent.objects.filter(pk=bulk_ev.pk).delete()
        for model_cls in (EntityCitation, SourcedNote, DisputedFact, ResearchQuestion):
            self.assertFalse(
                model_cls.objects.filter(content_type=bulk_ct, object_id=bulk_pk).exists(),
                f'{model_cls.__name__} orphan remained after queryset bulk delete',
            )

        ec_pk, sn_pk, df_pk, rq_pk = control_pks
        self.assertTrue(EntityCitation.objects.filter(pk=ec_pk).exists())
        self.assertTrue(SourcedNote.objects.filter(pk=sn_pk).exists())
        self.assertTrue(DisputedFact.objects.filter(pk=df_pk).exists())
        self.assertTrue(ResearchQuestion.objects.filter(pk=rq_pk).exists())

    def test_provenance_models_registered_and_accessible_in_admin(self):
        from django.contrib import admin
        from django.contrib.auth.models import User
        from django.urls import reverse
        from .models import DisputedFact, EntityCitation, ResearchQuestion, SourcedNote

        for model_cls in (EntityCitation, SourcedNote, DisputedFact, ResearchQuestion):
            self.assertTrue(admin.site.is_registered(model_cls), f'{model_cls.__name__} not registered in admin')

        superuser = User.objects.create_superuser(
            username='prov_admin',
            email='prov_admin@example.com',
            password='pw',
        )
        self.client.force_login(superuser)

        ec_resp = self.client.get(reverse('admin:timeline_entitycitation_changelist'))
        self.assertEqual(ec_resp.status_code, 200)

        sn_resp = self.client.get(reverse('admin:timeline_sourcednote_changelist'))
        self.assertEqual(sn_resp.status_code, 200)


class TimelineHierarchyAndSelfServiceTests(TestCase):
    """Tests for self-service timeline creation/editing, hierarchy cycle guards, child-to-parent roll-ups, and v2 export/import."""

    def setUp(self):
        from django.contrib.auth.models import User

        self.owner = User.objects.create_user(username='tl_owner', password='pw', is_staff=False)
        self.collab = User.objects.create_user(username='tl_collab', password='pw', is_staff=False)
        self.viewer_user = User.objects.create_user(username='tl_viewer', password='pw', is_staff=False)
        self.outsider = User.objects.create_user(username='tl_outsider', password='pw', is_staff=False)

    def test_self_service_create_update_permissions_and_cycle_guard(self):
        import json
        from .models import TimelineCollaborator

        # Anonymous rejected with 403
        anon_resp = self.client.post(
            '/api/timelines/create/',
            data=json.dumps({'name': 'Anon TL'}),
            content_type='application/json',
        )
        self.assertEqual(anon_resp.status_code, 403)

        # Authenticated non-staff user can create top-level + child timeline with collaborators
        self.client.force_login(self.owner)
        parent_resp = self.client.post(
            '/api/timelines/create/',
            data=json.dumps({
                'name': 'Goshen, Indiana',
                'description': 'City history',
                'default_window_start': '1870-01-01',
                'default_window_end': '1920-12-31',
                'is_private': True,
                'collaborators': [{'username': 'tl_collab', 'role': 'editor'}],
            }),
            content_type='application/json',
        )
        self.assertEqual(parent_resp.status_code, 200)
        parent_tl = parent_resp.json()['timeline']
        self.assertEqual(parent_tl['raw_name'], 'Goshen, Indiana')
        self.assertIsNone(parent_tl['parent_id'])
        self.assertEqual(parent_tl['collaborator_count'], 1)
        self.assertTrue(
            TimelineCollaborator.objects.filter(
                timeline_id=parent_tl['id'], user=self.collab, role='editor'
            ).exists()
        )

        child_resp = self.client.post(
            '/api/timelines/create/',
            data=json.dumps({
                'name': '212 S. Main St.',
                'parent_id': parent_tl['id'],
            }),
            content_type='application/json',
        )
        self.assertEqual(child_resp.status_code, 200)
        child_tl = child_resp.json()['timeline']
        self.assertEqual(child_tl['parent_id'], parent_tl['id'])
        self.assertEqual(child_tl['parent_name'], 'Goshen, Indiana')

        grandchild_resp = self.client.post(
            '/api/timelines/create/',
            data=json.dumps({
                'name': 'Upstairs Parlor',
                'parent_id': child_tl['id'],
            }),
            content_type='application/json',
        )
        self.assertEqual(grandchild_resp.status_code, 200)
        grandchild_tl = grandchild_resp.json()['timeline']

        # Cycle rejection: self-parenting (A -> A) and ancestor cycle (A -> B -> C -> A)
        self_cycle = self.client.post(
            f"/api/timelines/{parent_tl['id']}/update/",
            data=json.dumps({'name': 'Goshen, Indiana', 'parent_id': parent_tl['id']}),
            content_type='application/json',
        )
        self.assertEqual(self_cycle.status_code, 400)

        anc_cycle = self.client.post(
            f"/api/timelines/{parent_tl['id']}/update/",
            data=json.dumps({'name': 'Goshen, Indiana', 'parent_id': grandchild_tl['id']}),
            content_type='application/json',
        )
        self.assertEqual(anc_cycle.status_code, 400)

        # Update collaborators & metadata via /api/timelines/<id>/update/
        upd_resp = self.client.post(
            f"/api/timelines/{parent_tl['id']}/update/",
            data=json.dumps({
                'name': 'Goshen, IN',
                'collaborators': [
                    {'username': 'tl_collab', 'role': 'editor'},
                    {'username': 'tl_viewer', 'role': 'viewer'},
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(upd_resp.status_code, 200)
        self.assertEqual(upd_resp.json()['timeline']['name'], 'Goshen, IN')
        self.assertEqual(upd_resp.json()['timeline']['collaborator_count'], 2)

        # Viewer and outsider cannot update
        self.client.force_login(self.viewer_user)
        self.assertEqual(
            self.client.post(
                f"/api/timelines/{parent_tl['id']}/update/",
                data=json.dumps({'name': 'Hacked'}),
                content_type='application/json',
            ).status_code,
            403,
        )
        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.post(
                f"/api/timelines/{parent_tl['id']}/update/",
                data=json.dumps({'name': 'Hacked'}),
                content_type='application/json',
            ).status_code,
            403,
        )

    def test_rollup_queries_include_children_toggle_and_staging_commit(self):
        import datetime
        from django.core.files.uploadedfile import SimpleUploadedFile
        from .models import MapAnnotation, MapOverlay
        from .staging import commit_batch, create_staging_batch

        parent_tl = Timeline.objects.create(name='Parent TL', owner=self.owner)
        child_a = Timeline.objects.create(name='Child A', parent=parent_tl, owner=self.owner)
        child_b = Timeline.objects.create(name='Child B', parent=parent_tl, owner=self.owner)
        grandchild = Timeline.objects.create(name='Grandchild A1', parent=child_a, owner=self.owner)

        ev_p = TimelineEvent.objects.create(title='Parent Event', start_date=datetime.date(1880, 1, 1), owner=self.owner)
        ev_p.timelines.add(parent_tl)
        ev_a = TimelineEvent.objects.create(title='Child A Event', start_date=datetime.date(1881, 1, 1), owner=self.owner)
        ev_a.timelines.add(child_a)
        ev_b = TimelineEvent.objects.create(title='Child B Event', start_date=datetime.date(1882, 1, 1), owner=self.owner)
        ev_b.timelines.add(child_b)
        ev_g = TimelineEvent.objects.create(title='Grandchild Event', start_date=datetime.date(1883, 1, 1), owner=self.owner)
        ev_g.timelines.add(grandchild)

        ov_a = MapOverlay.objects.create(
            title='Child A Plat',
            timeline=child_a,
            image=SimpleUploadedFile('plat_a.png', b'fake', content_type='image/png'),
            corners={'tl': [41.5, -85.8], 'tr': [41.5, -85.7], 'bl': [41.4, -85.8]},
            owner=self.owner,
        )
        ann_g = MapAnnotation.objects.create(
            label='Grandchild Marker',
            timeline=grandchild,
            geometry={'point': [41.5, -85.8]},
            owner=self.owner,
        )

        # Stage & commit an event into child_b; it should automatically roll up to parent_tl
        batch = create_staging_batch(
            self.owner,
            {
                'title': 'Child B Batch',
                'records': [
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'Staged child B event.',
                        'citation_detail': 'p. 1',
                        'is_inferred': False,
                        'payload': {'title': 'Staged Child B Event', 'start_date': '1884-05-01'},
                    }
                ],
            },
            timeline_id=child_b.id,
        )
        batch.records.update(review_status='approved')
        commit_batch(batch, self.owner)

        self.client.force_login(self.owner)

        # Parent query rolls up parent + child_a + child_b + grandchild
        p_resp = self.client.get(reverse('events_json'), {'timeline': str(parent_tl.id)})
        self.assertEqual(p_resp.status_code, 200)
        p_titles = {e['event_title'] for e in p_resp.json()['events']}
        self.assertEqual(
            p_titles,
            {'Parent Event', 'Child A Event', 'Child B Event', 'Grandchild Event', 'Staged Child B Event'},
        )

        # include_children=false returns only events directly on parent_tl
        direct_resp = self.client.get(
            reverse('events_json'), {'timeline': str(parent_tl.id), 'include_children': 'false'}
        )
        self.assertEqual(direct_resp.status_code, 200)
        self.assertEqual([e['event_title'] for e in direct_resp.json()['events']], ['Parent Event'])

        # Child A query isolates Child A + Grandchild (no parent, no Child B)
        ca_resp = self.client.get(reverse('events_json'), {'timeline': str(child_a.id)})
        self.assertEqual({e['event_title'] for e in ca_resp.json()['events']}, {'Child A Event', 'Grandchild Event'})

        # Map overlays & annotations roll up to parent and respect include_children=false
        ov_resp = self.client.get(reverse('map_overlays_json'), {'timeline': str(parent_tl.id)})
        self.assertEqual([o['id'] for o in ov_resp.json()['overlays']], [ov_a.id])
        ov_direct = self.client.get(reverse('map_overlays_json'), {'timeline': str(parent_tl.id), 'include_children': 'false'})
        self.assertEqual(ov_direct.json()['overlays'], [])

        ann_resp = self.client.get(reverse('map_annotations_json'), {'timeline': str(parent_tl.id)})
        self.assertEqual([a['id'] for a in ann_resp.json()['annotations']], [ann_g.id])
        ann_direct = self.client.get(reverse('map_annotations_json'), {'timeline': str(parent_tl.id), 'include_children': 'false'})
        self.assertEqual(ann_direct.json()['annotations'], [])

    def test_v2_export_import_preserves_timeline_parent_hierarchy(self):
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle

        root_tl = Timeline.objects.create(name='Root Era', owner=self.owner)
        sub_tl = Timeline.objects.create(name='Sub Chapter', parent=root_tl, owner=self.owner)
        leaf_tl = Timeline.objects.create(name='Leaf Scene', parent=sub_tl, owner=self.owner)

        bundle = export_workspace_bundle(user=self.owner, timeline_ids=[root_tl.id])
        tl_by_name = {t['name']: t for t in bundle['timelines']}
        self.assertIn('Root Era', tl_by_name)
        self.assertIn('Sub Chapter', tl_by_name)
        self.assertIn('Leaf Scene', tl_by_name)
        self.assertEqual(tl_by_name['Sub Chapter']['parent_export_uid'], tl_by_name['Root Era']['export_uid'])
        self.assertEqual(tl_by_name['Leaf Scene']['parent_export_uid'], tl_by_name['Sub Chapter']['export_uid'])

        Timeline.objects.all().delete()
        res = JsonEventImporter(user=self.owner).import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))

        r_root = Timeline.objects.get(name='Root Era', owner=self.owner)
        r_sub = Timeline.objects.get(name='Sub Chapter', owner=self.owner)
        r_leaf = Timeline.objects.get(name='Leaf Scene', owner=self.owner)
        self.assertIsNone(r_root.parent_id)
        self.assertEqual(r_sub.parent_id, r_root.id)
        self.assertEqual(r_leaf.parent_id, r_sub.id)


class ImageAttributionTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='tasl_editor', password='pw', is_staff=True)
        self.client.force_login(self.user)
        self.timeline = Timeline.objects.create(name='TASL Timeline', owner=self.user)

    @staticmethod
    def _png_file(name='photo.png'):
        import io
        from PIL import Image
        from django.core.files.uploadedfile import SimpleUploadedFile

        buf = io.BytesIO()
        Image.new('RGB', (4, 4), color=(120, 80, 40)).save(buf, format='PNG')
        return SimpleUploadedFile(name, buf.getvalue(), content_type='image/png')

    def test_save_and_serialize_tasl_attribution_on_entities(self):
        # 1. Person save + detail payload
        p_resp = self.client.post(
            reverse('save_person_json'),
            data={
                'payload': json.dumps({
                    'name': 'Jane Smith',
                    'image_attribution': 'Photo by John Doe, via Wikimedia Commons',
                    'image_source_url': 'https://commons.wikimedia.org/wiki/File:Jane_Smith.jpg',
                    'image_license': 'CC BY-SA 4.0',
                }),
                'image': self._png_file('jane.png'),
            },
        )
        self.assertEqual(p_resp.status_code, 200, p_resp.content)
        person_id = p_resp.json()['id']

        p_detail = self.client.get(reverse('person_detail_json', args=[person_id])).json()['person']
        self.assertEqual(p_detail['image_attribution'], 'Photo by John Doe, via Wikimedia Commons')
        self.assertEqual(p_detail['image_source_url'], 'https://commons.wikimedia.org/wiki/File:Jane_Smith.jpg')
        self.assertEqual(p_detail['image_license'], 'CC BY-SA 4.0')

        # 2. Reject invalid image_source_url
        bad_resp = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'id': person_id,
                'name': 'Jane Smith',
                'image_source_url': 'javascript:alert(1)',
            }),
            content_type='application/json',
        )
        self.assertEqual(bad_resp.status_code, 400)

        # 3. Location save + detail payload
        l_resp = self.client.post(
            reverse('save_location_json'),
            data={
                'payload': json.dumps({
                    'name': 'Tombstone Courthouse',
                    'image_attribution': 'Library of Congress',
                    'image_source_url': 'https://www.loc.gov/item/12345/',
                    'image_license': 'Public Domain',
                }),
                'image': self._png_file('courthouse.png'),
            },
        )
        self.assertEqual(l_resp.status_code, 200, l_resp.content)
        loc_id = l_resp.json()['id']
        l_detail = self.client.get(reverse('location_detail_json', args=[loc_id])).json()['location']
        self.assertEqual(l_detail['image_attribution'], 'Library of Congress')
        self.assertEqual(l_detail['image_source_url'], 'https://www.loc.gov/item/12345/')
        self.assertEqual(l_detail['image_license'], 'Public Domain')

        # 4. EventImage gallery upload + event_detail_json
        ev = TimelineEvent.objects.create(
            title='Courthouse Dedication',
            start_date=datetime.date(1882, 10, 1),
            owner=self.user,
        )
        ev.timelines.add(self.timeline)
        g_resp = self.client.post(
            reverse('add_event_gallery_image_json', args=[ev.id]),
            data={
                'image': self._png_file('gallery.png'),
                'caption': 'Front facade',
                'image_attribution': 'Arizona Historical Society',
                'image_source_url': 'https://commons.wikimedia.org/wiki/File:Facade.jpg',
                'image_license': 'CC0',
            },
        )
        self.assertEqual(g_resp.status_code, 200, g_resp.content)
        g_img = g_resp.json()['image']
        self.assertEqual(g_img['image_attribution'], 'Arizona Historical Society')
        self.assertEqual(g_img['image_source_url'], 'https://commons.wikimedia.org/wiki/File:Facade.jpg')
        self.assertEqual(g_img['image_license'], 'CC0')

        ev_detail = self.client.get(reverse('event_detail_json', args=[ev.id])).json()['event']
        self.assertEqual(len(ev_detail['gallery_images']), 1)
        self.assertEqual(ev_detail['gallery_images'][0]['image_attribution'], 'Arizona Historical Society')
        self.assertEqual(ev_detail['images'][0]['image_license'], 'CC0')

        # 5. Attachment upload + serialized on event
        att_resp = self.client.post(
            reverse('save_attachment_json'),
            data={
                'entity_type': 'timelineevent',
                'entity_id': str(ev.id),
                'file': self._png_file('scan.png'),
                'title': 'Archival Scan',
                'image_attribution': 'National Archives',
                'image_source_url': 'https://archives.gov/record/42',
                'image_license': 'Public Domain',
            },
        )
        self.assertEqual(att_resp.status_code, 200, att_resp.content)
        att_data = att_resp.json()['attachment']
        self.assertEqual(att_data['image_attribution'], 'National Archives')
        self.assertEqual(att_data['image_source_url'], 'https://archives.gov/record/42')
        self.assertEqual(att_data['image_license'], 'Public Domain')

        ev_detail2 = self.client.get(reverse('event_detail_json', args=[ev.id])).json()['event']
        self.assertEqual(ev_detail2['attachments'][0]['image_attribution'], 'National Archives')

        # 6. MapAnnotation photo pin + map_annotations_json
        ann_resp = self.client.post(
            reverse('save_map_annotation_json'),
            data={
                'payload': json.dumps({
                    'kind': 'photo',
                    'label': 'Street View',
                    'timeline_id': self.timeline.id,
                    'geometry': {'point': [31.71, -110.06]},
                    'image_attribution': 'C.S. Fly',
                    'image_source_url': 'https://commons.wikimedia.org/wiki/File:Fly.jpg',
                    'image_license': 'Public Domain',
                }),
                'image': self._png_file('fly.png'),
            },
        )
        self.assertEqual(ann_resp.status_code, 200, ann_resp.content)
        anns = self.client.get(reverse('map_annotations_json'), {'timeline': str(self.timeline.id)}).json()['annotations']
        self.assertEqual(anns[0]['image_attribution'], 'C.S. Fly')
        self.assertEqual(anns[0]['image_source_url'], 'https://commons.wikimedia.org/wiki/File:Fly.jpg')
        self.assertEqual(anns[0]['image_license'], 'Public Domain')

    def test_v2_export_import_roundtrip_and_legacy_defaults(self):
        from .models import Attachment, EventImage, MapAnnotation
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle

        loc = Location.objects.create(
            name='Allen Street',
            image=self._png_file('allen.png'),
            image_attribution='LOC Prints',
            image_source_url='https://www.loc.gov/item/999/',
            image_license='Public Domain',
            owner=self.user,
        )
        person = Person.objects.create(
            name='Wyatt Earp',
            image=self._png_file('wyatt.png'),
            image_attribution='Wikimedia User X',
            image_source_url='https://commons.wikimedia.org/wiki/File:Wyatt.jpg',
            image_license='CC BY 2.0',
            owner=self.user,
        )
        ev = TimelineEvent.objects.create(
            title='O.K. Corral',
            start_date=datetime.date(1881, 10, 26),
            location=loc,
            owner=self.user,
        )
        ev.timelines.add(self.timeline)
        EventParticipant.objects.create(event=ev, person=person)
        EventImage.objects.create(
            event=ev,
            image=self._png_file('corral.png'),
            caption='Corral lot',
            image_attribution='AHS Archive',
            image_source_url='https://commons.wikimedia.org/wiki/File:Corral.jpg',
            image_license='CC BY-SA 4.0',
        )
        att = Attachment.objects.create(
            title='Inquest Transcript',
            file=self._png_file('inquest.png'),
            file_type='document',
            image_attribution='Cochise County',
            image_source_url='https://example.org/inquest',
            image_license='Public Domain',
            owner=self.user,
        )
        att.events.add(ev)
        att.people.add(person)
        MapAnnotation.objects.create(
            timeline=self.timeline,
            kind='photo',
            label='Fly Studio',
            image=self._png_file('studio.png'),
            image_attribution='Fly Studio Archive',
            image_source_url='https://commons.wikimedia.org/wiki/File:Studio.jpg',
            image_license='CC0',
            geometry={'point': [31.71, -110.06]},
            owner=self.user,
        )

        bundle = export_workspace_bundle(user=self.user, timeline_ids=[self.timeline.id])

        # Verify exported fields
        self.assertEqual(bundle['locations'][0]['image_attribution'], 'LOC Prints')
        self.assertEqual(bundle['people'][0]['image_license'], 'CC BY 2.0')
        self.assertEqual(bundle['events'][0]['images'][0]['image_source_url'], 'https://commons.wikimedia.org/wiki/File:Corral.jpg')
        self.assertEqual(bundle['events'][0]['attachments'][0]['image_attribution'], 'Cochise County')
        self.assertEqual(bundle['map_annotations'][0]['image_license'], 'CC0')

        # Clear and re-import
        MapAnnotation.objects.all().delete()
        Attachment.objects.all().delete()
        EventImage.objects.all().delete()
        TimelineEvent.objects.all().delete()
        Person.objects.all().delete()
        Location.objects.all().delete()
        Timeline.objects.all().delete()

        res = JsonEventImporter(user=self.user).import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))

        r_loc = Location.objects.get(name='Allen Street', owner=self.user)
        self.assertEqual(r_loc.image_attribution, 'LOC Prints')
        self.assertEqual(r_loc.image_source_url, 'https://www.loc.gov/item/999/')
        self.assertEqual(r_loc.image_license, 'Public Domain')

        r_person = Person.objects.get(name='Wyatt Earp', owner=self.user)
        self.assertEqual(r_person.image_attribution, 'Wikimedia User X')
        self.assertEqual(r_person.image_source_url, 'https://commons.wikimedia.org/wiki/File:Wyatt.jpg')
        self.assertEqual(r_person.image_license, 'CC BY 2.0')

        r_ev = TimelineEvent.objects.get(title='O.K. Corral', owner=self.user)
        r_img = r_ev.additional_images.first()
        self.assertEqual(r_img.image_attribution, 'AHS Archive')
        self.assertEqual(r_img.image_source_url, 'https://commons.wikimedia.org/wiki/File:Corral.jpg')
        self.assertEqual(r_img.image_license, 'CC BY-SA 4.0')

        r_att = Attachment.objects.get(title='Inquest Transcript', owner=self.user)
        self.assertEqual(r_att.image_attribution, 'Cochise County')
        self.assertEqual(r_att.image_source_url, 'https://example.org/inquest')
        self.assertEqual(r_att.image_license, 'Public Domain')
        self.assertIn(r_person, r_att.people.all())

        r_ann = MapAnnotation.objects.get(label='Fly Studio', owner=self.user)
        self.assertEqual(r_ann.image_attribution, 'Fly Studio Archive')
        self.assertEqual(r_ann.image_source_url, 'https://commons.wikimedia.org/wiki/File:Studio.jpg')
        self.assertEqual(r_ann.image_license, 'CC0')

        # Legacy v2 bundle without attribution keys should default gracefully to ""
        legacy_bundle = {
            'schema_version': '2.0',
            'tags': [],
            'timelines': [],
            'sources': [],
            'locations': [{'export_uid': 'location:99', 'name': 'Legacy Town'}],
            'people': [{'export_uid': 'person:99', 'name': 'Legacy Person'}],
            'events': [],
            'stories': [],
        }
        res_legacy = JsonEventImporter(user=self.user).import_bundle(legacy_bundle, mode='commit')
        self.assertTrue(res_legacy['ok'], res_legacy.get('errors'))
        leg_p = Person.objects.get(name='Legacy Person', owner=self.user)
        self.assertEqual(leg_p.image_attribution, '')
        self.assertEqual(leg_p.image_source_url, '')
        self.assertEqual(leg_p.image_license, '')


class HubEntityHardeningTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='hub_researcher', password='pw')
        self.other_user = User.objects.create_user(username='viewer_user', password='pw')
        self.timeline = Timeline.objects.create(name='Tombstone Hub', owner=self.user)
        self.source = Source.objects.create(title='Tombstone Epitaph', source_tier='primary', owner=self.user)

    def test_duplicate_sourced_note_prevented_on_staging_commit(self):
        from .staging import create_staging_batch, commit_batch

        wyatt = Person.objects.create(name='Wyatt Earp', owner=self.user)
        p_ct = ContentType.objects.get_for_model(Person)
        SourcedNote.objects.create(
            content_type=p_ct,
            object_id=wyatt.pk,
            note_type='quote',
            label='Staged Person',
            text='Wyatt Earp served as deputy marshal in Tombstone.',
            source=self.source,
            citation_detail='p. 4',
            owner=self.user,
        )

        # Same quote with extra whitespace/newlines should NOT create a duplicate SourcedNote
        batch = create_staging_batch(
            self.user,
            {
                'title': 'Epitaph Re-extraction',
                'records': [
                    {
                        'record_type': 'person',
                        'verbatim_quote': 'Wyatt Earp   served as\n  deputy marshal in Tombstone.',
                        'citation_detail': 'p.  4',
                        'is_inferred': False,
                        'payload': {'name': 'Wyatt Earp'},
                    },
                    {
                        'record_type': 'sourced_note',
                        'verbatim_quote': 'Wyatt Earp served as deputy marshal in Tombstone.',
                        'citation_detail': 'p. 4',
                        'is_inferred': False,
                        'payload': {
                            'target_type': 'person',
                            'target_name': 'Wyatt Earp',
                            'note_type': 'quote',
                            'text': 'Wyatt Earp served as   deputy marshal in Tombstone.',
                        },
                    },
                ],
            },
            timeline_id=self.timeline.id,
            source_id=self.source.id,
        )
        batch.records.filter(record_type='person').update(matched_entity_id=wyatt.pk)
        batch.records.update(review_status='approved')

        summary = commit_batch(batch, self.user)
        self.assertEqual(summary['sourced_notes_attached'], 0)
        self.assertEqual(
            SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk).count(),
            1,
        )

    def test_redundant_staged_relationship_note_suppressed_when_covered_by_batch_event(self):
        from .models import PersonRelationship
        from .staging import create_staging_batch, commit_batch

        shared_quote = 'Wyatt Earp and Doc Holliday walked down Fremont Street together.'
        diff_quote = 'Doc Holliday was a close ally of Wyatt Earp.'

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Fremont Street Batch',
                'records': [
                    {
                        'record_type': 'event',
                        'verbatim_quote': shared_quote,
                        'citation_detail': 'Oct. 26, 1881',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Walk to O.K. Corral',
                            'start_date': '1881-10-26',
                            'participants': [
                                {'name': 'Wyatt Earp', 'role': 'Marshal'},
                                {'name': 'Doc Holliday', 'role': 'Deputy'},
                            ],
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': shared_quote,
                        'citation_detail': 'Oct. 26, 1881',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Wyatt Earp',
                            'to_person': 'Doc Holliday',
                            'relationship_type': 'ally',
                        },
                    },
                    {
                        'record_type': 'relationship',
                        'verbatim_quote': diff_quote,
                        'citation_detail': 'p. 12',
                        'is_inferred': False,
                        'payload': {
                            'from_person': 'Wyatt Earp',
                            'to_person': 'Doc Holliday',
                            'relationship_type': 'friend',
                        },
                    },
                ],
            },
            timeline_id=self.timeline.id,
            source_id=self.source.id,
        )
        batch.records.update(review_status='approved')
        commit_batch(batch, self.user)

        wyatt = Person.objects.get(name='Wyatt Earp', owner=self.user)
        p_ct = ContentType.objects.get_for_model(Person)
        person_notes = list(SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk))
        self.assertEqual(len(person_notes), 1)
        self.assertEqual(person_notes[0].text, diff_quote)
        self.assertEqual(PersonRelationship.objects.filter(from_person=wyatt).count(), 2)

    def test_enrich_existing_event_upgrades_coarser_and_circa_dates(self):
        from .dates import parse_historical_date
        from .staging import create_staging_batch, commit_batch

        jdn_1881, _ = parse_historical_date('1881')
        ev_year = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            start_date=datetime.date(1881, 1, 1),
            start_date_jdn=jdn_1881,
            start_date_precision='year',
            start_date_granularity='year',
            owner=self.user,
        )
        ev_year.timelines.add(self.timeline)

        ev_circa = TimelineEvent.objects.create(
            title='Wyatt Earp Leaves Tombstone',
            start_date=datetime.date(1882, 3, 18),
            start_date_jdn=parse_historical_date('1882-03-18')[0],
            start_date_precision='circa',
            start_date_granularity='day',
            owner=self.user,
        )
        ev_circa.timelines.add(self.timeline)

        ev_exact = TimelineEvent.objects.create(
            title='Already Exact Event',
            start_date=datetime.date(1881, 10, 26),
            start_date_jdn=parse_historical_date('1881-10-26')[0],
            start_date_precision='exact',
            start_date_granularity='day',
            owner=self.user,
        )
        ev_exact.timelines.add(self.timeline)

        batch = create_staging_batch(
            self.user,
            {
                'title': 'Date Refinement Batch',
                'records': [
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'The shooting occurred on October 26, 1881.',
                        'citation_detail': 'p. 1',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Gunfight at the O.K. Corral',
                            'start_date': '1881-10-26',
                            'start_date_precision': 'exact',
                        },
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'He departed on March 18, 1882.',
                        'citation_detail': 'p. 9',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Wyatt Earp Leaves Tombstone',
                            'start_date': '1882-03-18',
                            'start_date_precision': 'exact',
                        },
                    },
                    {
                        'record_type': 'event',
                        'verbatim_quote': 'Coarser mention in 1881.',
                        'citation_detail': 'p. 11',
                        'is_inferred': False,
                        'payload': {
                            'title': 'Already Exact Event',
                            'start_date': '1881',
                            'start_date_precision': 'circa',
                        },
                    },
                ],
            },
            timeline_id=self.timeline.id,
            source_id=self.source.id,
        )
        r1, r2, r3 = list(batch.records.order_by('id'))
        for rec, target in ((r1, ev_year), (r2, ev_circa), (r3, ev_exact)):
            rec.matched_entity_id = target.pk
            rec.reconcile_meta = {'action': 'enrich_existing_event', 'enrich_as': 'sourced_note'}
            rec.review_status = 'approved'
            rec.save()

        commit_batch(batch, self.user)

        ev_year.refresh_from_db()
        self.assertEqual(ev_year.start_date, datetime.date(1881, 10, 26))
        self.assertEqual(ev_year.start_date_granularity, 'day')
        self.assertEqual(ev_year.start_date_precision, 'exact')

        ev_circa.refresh_from_db()
        self.assertEqual(ev_circa.start_date_precision, 'exact')
        self.assertEqual(ev_circa.start_date_granularity, 'day')

        ev_exact.refresh_from_db()
        self.assertEqual(ev_exact.start_date, datetime.date(1881, 10, 26))
        self.assertEqual(ev_exact.start_date_precision, 'exact')
        self.assertEqual(ev_exact.start_date_granularity, 'day')

        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertTrue(SourcedNote.objects.filter(content_type=ev_ct, object_id=ev_year.pk).exists())
        self.assertTrue(EntityCitation.objects.filter(content_type=ev_ct, object_id=ev_year.pk, source=self.source).exists())

    def test_synthesize_sourced_notes_endpoint_mocked_gemini(self):
        from unittest.mock import MagicMock, patch

        wyatt = Person.objects.create(name='Wyatt Earp', owner=self.user)
        p_ct = ContentType.objects.get_for_model(Person)
        SourcedNote.objects.create(
            content_type=p_ct,
            object_id=wyatt.pk,
            note_type='quote',
            label='Staged Person',
            text='Wyatt Earp arrived in Tombstone in December 1879.',
            source=self.source,
            citation_detail='p. 3',
            owner=self.user,
        )

        # Non-editor cannot call synthesize
        self.client.force_login(self.other_user)
        unauth_resp = self.client.post(
            '/api/sourced-notes/synthesize/',
            data=json.dumps({'entity_type': 'person', 'entity_id': wyatt.pk}),
            content_type='application/json',
        )
        self.assertEqual(unauth_resp.status_code, 403)

        self.client.force_login(self.user)
        fake_gemini_payload = {
            'synthesized_notes': [
                {
                    'label': 'Arrival',
                    'date_context': 'Dec. 1879',
                    'text': 'Wyatt Earp arrived in Tombstone in December 1879.',
                    'source_id': self.source.id,
                    'citation_detail': 'p. 3',
                }
            ]
        }
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'candidates': [{'content': {'parts': [{'text': json.dumps(fake_gemini_payload)}]}}],
            'usageMetadata': {'promptTokenCount': 50, 'candidatesTokenCount': 30, 'totalTokenCount': 80},
        }

        with patch('timeline.staging.requests.post', return_value=mock_resp) as mock_post:
            resp = self.client.post(
                '/api/sourced-notes/synthesize/',
                data=json.dumps({
                    'entity_type': 'person',
                    'entity_id': wyatt.pk,
                    'api_key': 'test-byok-key',
                }),
                content_type='application/json',
            )

        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body['model'], 'gemini-3.5-flash-lite')
        self.assertEqual(len(body['synthesized_notes']), 1)
        self.assertEqual(body['synthesized_notes'][0]['source_id'], self.source.id)
        self.assertEqual(body['synthesized_notes'][0]['source_title'], 'Tombstone Epitaph')
        self.assertEqual(body['synthesized_notes'][0]['citation_detail'], 'p. 3')
        # Preview-only: original note count remains 1 until user confirms
        self.assertEqual(SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk).count(), 1)
        self.assertIn('gemini-3.5-flash-lite', mock_post.call_args[0][0])

    def test_parent_city_coordinate_fallback_and_nominatim_lookup(self):
        import requests
        from unittest.mock import MagicMock, patch

        tombstone = Location.objects.create(
            name='Tombstone',
            coordinates='31.7126, -110.0676',
            owner=self.user,
        )
        district = Location.objects.create(
            name='Allen Street District',
            parent=tombstone,
            coordinates=None,
            owner=self.user,
        )
        saloon = Location.objects.create(
            name='Oriental Saloon',
            parent=district,
            coordinates='',
            owner=self.user,
        )
        ev = TimelineEvent.objects.create(
            title='Faro Game at Oriental Saloon',
            start_date=datetime.date(1881, 10, 25),
            location=saloon,
            owner=self.user,
        )
        ev.timelines.add(self.timeline)

        self.client.force_login(self.user)
        resp = self.client.get(f'/api/events/?timeline={self.timeline.id}')
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        ev_loc = data['events'][0]['location']
        self.assertFalse(ev_loc['coordinates'])
        self.assertEqual(ev_loc['effective_coordinates'], '31.7126, -110.0676')
        self.assertTrue(ev_loc['coordinates_approximate'])
        self.assertEqual(ev_loc['coordinates_source_name'], 'Tombstone')

        # Nominatim coordinate lookup endpoint
        mock_nom = MagicMock()
        mock_nom.status_code = 200
        mock_nom.json.return_value = [
            {
                'display_name': 'Tombstone, Cochise County, Arizona, USA',
                'lat': '31.712600',
                'lon': '-110.067600',
                'type': 'city',
            }
        ]
        with patch('timeline.views.requests.get', return_value=mock_nom) as mock_get:
            lookup_resp = self.client.get(
                f'/api/locations/lookup-coordinates/?name=Oriental+Saloon&parent_id={tombstone.id}'
            )
        self.assertEqual(lookup_resp.status_code, 200)
        lookup_data = lookup_resp.json()
        self.assertEqual(lookup_data['query'], 'Oriental Saloon, Tombstone')
        self.assertEqual(lookup_data['results'][0]['coordinates'], '31.712600, -110.067600')
        self.assertIn('TimeWrit', mock_get.call_args[1]['headers']['User-Agent'])

        # Graceful error handling when Nominatim is unreachable
        with patch('timeline.views.requests.get', side_effect=requests.Timeout('timed out')):
            err_resp = self.client.get('/api/locations/lookup-coordinates/?name=Tombstone')
        self.assertEqual(err_resp.status_code, 502)


class ReliabilityPlacesAndV2HygieneTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user('arizona_owner', password='pw')
        self.collab = User.objects.create_user('arizona_collab', password='pw')
        self.outsider = User.objects.create_user('arizona_outsider', password='pw')
        self.staff = User.objects.create_user('arizona_staff', password='pw', is_staff=True)
        self.timeline = Timeline.objects.create(name='Arizona Old West', owner=self.owner)
        TimelineCollaborator.objects.create(
            timeline=self.timeline, user=self.collab, role='editor', added_by=self.owner
        )
        self.source_a = Source.objects.create(title='Tombstone Epitaph', owner=self.owner)
        self.source_b = Source.objects.create(title='Nugget', owner=self.owner)

    def test_full_v2_json_export_completeness_headers_and_error_handling(self):
        from unittest.mock import patch
        from .models import MergeAuditLog

        territory = Location.objects.create(name='Arizona Territory', owner=self.owner)
        tombstone = Location.objects.create(
            name='Tombstone',
            parent=territory,
            coordinates='31.7126, -110.0676',
            owner=self.owner,
        )
        wyatt = Person.objects.create(
            name='Wyatt Earp',
            birth_date=datetime.date(1848, 3, 19),
            owner=self.owner,
        )
        ev = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            start_date=datetime.date(1881, 10, 26),
            end_date=None,
            location=tombstone,
            owner=self.owner,
        )
        ev.timelines.add(self.timeline)
        EventParticipant.objects.create(event=ev, person=wyatt, role='Deputy')

        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        SourcedNote.objects.create(
            content_type=ev_ct,
            object_id=ev.pk,
            note_type='quote',
            text='The firing lasted about thirty seconds.',
            source=self.source_a,
            citation_detail='Oct 27, 1881',
            owner=self.owner,
        )
        DisputedFact.objects.create(
            content_type=ev_ct,
            object_id=ev.pk,
            field_name='start_date',
            alternative_value='1881-10-27',
            source=self.source_b,
            owner=self.owner,
        )
        MergeAuditLog.objects.create(
            entity_type='person',
            survivor_id=wyatt.pk,
            survivor_label=wyatt.name,
            absorbed_id=999999,
            absorbed_label='W. Earp',
            snapshot_json={'name': 'W. Earp'},
            summary={'events_reassigned': 1},
            merged_by=self.owner,
        )

        self.client.force_login(self.owner)
        resp = self.client.get(reverse('export_full_json'), {'timeline_ids': str(self.timeline.id)})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(int(resp['Content-Length']), len(resp.content))
        self.assertEqual(resp['Cache-Control'], 'no-store')
        self.assertEqual(resp['X-Content-Type-Options'], 'nosniff')

        raw_text = resp.content.decode('utf-8')
        self.assertNotIn('api_key', raw_text)
        self.assertNotIn('GEMINI_API_KEY', raw_text)
        bundle = json.loads(raw_text)
        self.assertEqual(bundle['schema_version'], '2.0')
        self.assertEqual({l['name'] for l in bundle['locations']}, {'Arizona Territory', 'Tombstone'})
        tomb_entry = next(l for l in bundle['locations'] if l['name'] == 'Tombstone')
        self.assertEqual(tomb_entry['parent_export_uid'], f'location:{territory.id}')
        ev_entry = bundle['events'][0]
        self.assertIsNone(ev_entry['end_date'])
        self.assertIsNone(ev_entry['end_date_jdn'])
        self.assertEqual(len(bundle['merge_audit_logs']), 1)

        # Compact mode
        compact_resp = self.client.get(
            reverse('export_full_json'), {'timeline_ids': str(self.timeline.id), 'compact': '1'}
        )
        self.assertEqual(compact_resp.status_code, 200)
        self.assertEqual(int(compact_resp['Content-Length']), len(compact_resp.content))
        self.assertEqual(json.loads(compact_resp.content.decode('utf-8'))['schema_version'], '2.0')

        # Explicit JSON 500 error rather than partial JSON on failure
        with patch('timeline.interchange.export_workspace_bundle', side_effect=RuntimeError('Simulated failure')):
            err_resp = self.client.get(reverse('export_full_json'))
        self.assertEqual(err_resp.status_code, 500)
        self.assertIn('Simulated failure', err_resp.json()['error'])

    def test_places_display_parity_and_privacy_permissions(self):
        tombstone = Location.objects.create(name='Tombstone', owner=self.owner)
        unlinked_venue = Location.objects.create(
            name='Bird Cage Theatre',
            parent=tombstone,
            needs_research=True,
            owner=self.owner,
        )
        standalone_admin_loc = Location.objects.create(
            name='Bisbee',
            coordinates='31.4482, -109.9284',
            owner=self.owner,
        )
        private_loc = Location.objects.create(
            name='Private Claim',
            parent=tombstone,
            is_private=True,
            owner=self.owner,
        )
        ev = TimelineEvent.objects.create(
            title='Tombstone Founding',
            start_date=datetime.date(1879, 3, 5),
            location=tombstone,
            owner=self.owner,
        )
        ev.timelines.add(self.timeline)

        # Public / outsider sees public standalone, child, and needs_research locations, not private
        self.client.force_login(self.outsider)
        out_resp = self.client.get(f'/api/events/?timeline={self.timeline.id}')
        self.assertEqual(out_resp.status_code, 200)
        out_names = {l['name'] for l in out_resp.json()['entities']['locations']}
        self.assertIn('Tombstone', out_names)
        self.assertIn('Bird Cage Theatre', out_names)
        self.assertIn('Bisbee', out_names)
        self.assertNotIn('Private Claim', out_names)

        # Owner sees private location as well, plus needs_research flag
        self.client.force_login(self.owner)
        own_resp = self.client.get(f'/api/events/?timeline={self.timeline.id}')
        self.assertEqual(own_resp.status_code, 200)
        own_locs = {l['name']: l for l in own_resp.json()['entities']['locations']}
        self.assertIn('Private Claim', own_locs)
        self.assertTrue(own_locs['Bird Cage Theatre']['needs_research'])
        self.assertEqual(unlinked_venue.parent_id, tombstone.id)
        self.assertEqual(standalone_admin_loc.name, 'Bisbee')
        self.assertEqual(private_loc.is_private, True)

    def test_v2_import_two_pass_parent_location_cycle_rejection_and_dates(self):
        from .importers.json_importer import JsonEventImporter

        importer = JsonEventImporter(user=self.owner)

        # Child listed BEFORE parent using parent_export_uid and parent_location
        out_of_order_bundle = {
            'schema_version': '2.0',
            'locations': [
                {
                    'export_uid': 'location:venue',
                    'name': 'Crystal Palace Saloon',
                    'parent_export_uid': 'location:town',
                    'established_date': '1880s',
                    'established_date_precision': 'exact',
                },
                {
                    'export_uid': 'location:district',
                    'name': 'Allen Street',
                    'parent_location': 'Tombstone',
                },
                {
                    'export_uid': 'location:town',
                    'name': 'Tombstone',
                    'established_date': '19th century',
                    'established_date_precision': 'exact',
                },
            ],
            'events': [
                {
                    'export_uid': 'event:1',
                    'title': 'Point Event',
                    'start_date': '1881-10-26',
                    'end_date': None,
                    'location_export_uid': 'location:venue',
                }
            ],
        }
        res = importer.import_bundle(out_of_order_bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))
        town = Location.objects.get(name='Tombstone', owner=self.owner)
        venue = Location.objects.get(name='Crystal Palace Saloon', owner=self.owner)
        district = Location.objects.get(name='Allen Street', owner=self.owner)
        self.assertEqual(venue.parent_id, town.id)
        self.assertEqual(district.parent_id, town.id)
        # Coarse dates are not marked exact
        self.assertEqual(venue.established_date_granularity, 'decade')
        self.assertEqual(venue.established_date_precision, 'decade')
        self.assertEqual(town.established_date_granularity, 'century')
        self.assertEqual(town.established_date_precision, 'circa')
        # Point event preserves end_date=None
        ev = TimelineEvent.objects.get(title='Point Event', owner=self.owner)
        self.assertIsNone(ev.end_date)
        self.assertIsNone(ev.end_date_jdn)

        # Self-loop / cycle is rejected
        cycle_bundle = {
            'schema_version': '2.0',
            'locations': [
                {'export_uid': 'location:a', 'name': 'Loc A', 'parent_export_uid': 'location:b'},
                {'export_uid': 'location:b', 'name': 'Loc B', 'parent_location': 'Loc A'},
            ],
        }
        cycle_res = importer.import_bundle(cycle_bundle, mode='dry_run')
        self.assertFalse(cycle_res['ok'])
        self.assertTrue(any('Circular parent hierarchy' in e for e in cycle_res['errors']))

        # Mismatched ISO date and JDN is rejected
        bad_jdn_bundle = {
            'schema_version': '2.0',
            'events': [
                {
                    'export_uid': 'event:bad',
                    'title': 'Bad JDN',
                    'start_date': '1881-10-26',
                    'start_date_jdn': 12345,
                }
            ],
        }
        jdn_res = importer.import_bundle(bad_jdn_bundle, mode='dry_run')
        self.assertFalse(jdn_res['ok'])
        self.assertTrue(any('Mismatched' in e for e in jdn_res['errors']))

    def test_v2_import_sourced_note_dedup_and_disputed_fact_preservation(self):
        from .importers.json_importer import JsonEventImporter

        importer = JsonEventImporter(user=self.owner)
        bundle = {
            'schema_version': '2.0',
            'sources': [
                {'export_uid': 'source:a', 'title': 'Tombstone Epitaph'},
                {'export_uid': 'source:b', 'title': 'Nugget'},
            ],
            'people': [
                {
                    'export_uid': 'person:wyatt',
                    'name': 'Wyatt Earp',
                    'birth_date': None,
                    'sourced_notes': [
                        {
                            'export_uid': 'note:1',
                            'note_type': 'quote',
                            'text': 'Wyatt   arrived   in  Tombstone.',
                            'source_export_uid': 'source:a',
                            'citation_detail': 'p.  1',
                        }
                    ],
                    'disputed_facts': [
                        {
                            'field_name': 'birth_date',
                            'alternative_value': '1848-03-19',
                            'source_export_uid': 'source:a',
                        },
                        {
                            'field_name': 'birth_date',
                            'alternative_value': '1848-03-19',
                            'source_export_uid': 'source:b',
                        },
                    ],
                }
            ],
        }
        res1 = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res1['ok'], res1.get('errors'))
        # Re-import with normalized whitespace differences
        bundle['people'][0]['sourced_notes'][0]['text'] = 'Wyatt arrived in Tombstone.'
        bundle['people'][0]['sourced_notes'][0]['citation_detail'] = 'p. 1'
        res2 = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res2['ok'], res2.get('errors'))

        wyatt = Person.objects.get(name='Wyatt Earp', owner=self.owner)
        self.assertIsNone(wyatt.birth_date)
        self.assertIsNone(wyatt.birth_date_jdn)
        p_ct = ContentType.objects.get_for_model(Person)
        self.assertEqual(SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk).count(), 1)
        # Both competing DisputedFact rows from distinct sources are preserved
        self.assertEqual(DisputedFact.objects.filter(content_type=p_ct, object_id=wyatt.pk).count(), 2)

    def test_staging_non_llm_parent_uid_dates_and_dispute_dedup(self):
        from django.test import override_settings
        from .staging import commit_batch, create_staging_batch

        with override_settings(GEMINI_API_KEY=''):
            # Self-loop in staging is rejected
            with self.assertRaises(ValueError):
                create_staging_batch(
                    user=self.owner,
                    raw_data={
                        'records': [
                            {
                                'record_type': 'location',
                                'verbatim_quote': 'Loop',
                                'citation_detail': '',
                                'is_inferred': False,
                                'payload': {'name': 'LoopTown', 'parent_location': 'LoopTown'},
                            }
                        ]
                    },
                )

            batch = create_staging_batch(
                user=self.owner,
                title='Non-LLM Staged Batch',
                timeline_id=self.timeline.id,
                source_id=self.source_a.id,
                raw_data={
                    'records': [
                        {
                            'record_type': 'location',
                            'verbatim_quote': 'The O.K. Corral in Tombstone.',
                            'citation_detail': 'p. 2',
                            'is_inferred': False,
                            'payload': {
                                'export_uid': 'loc:corral',
                                'name': 'O.K. Corral',
                                'parent_export_uid': 'loc:tomb',
                                'established_date': '1880s',
                                'established_date_precision': 'exact',
                            },
                        },
                        {
                            'record_type': 'location',
                            'verbatim_quote': 'Tombstone was founded in the 19th century.',
                            'citation_detail': 'p. 1',
                            'is_inferred': False,
                            'payload': {
                                'export_uid': 'loc:tomb',
                                'name': 'Tombstone',
                                'established_date': '19th century',
                                'established_date_precision': 'exact',
                            },
                        },
                        {
                            'record_type': 'event',
                            'verbatim_quote': 'The shooting occurred on Oct 26, 1881.',
                            'citation_detail': 'p. 2',
                            'is_inferred': False,
                            'payload': {
                                'title': 'O.K. Corral Shooting',
                                'start_date': '1881-10-26',
                                'end_date': None,
                                'location': 'O.K. Corral',
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'verbatim_quote': 'Some claimed Oct 27.',
                            'citation_detail': 'p. 4',
                            'is_inferred': False,
                            'payload': {
                                'target_type': 'event',
                                'target_name': 'O.K. Corral Shooting',
                                'field_name': 'start_date',
                                'alternative_value': '1881-10-27',
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'verbatim_quote': 'Some claimed Oct 27.',
                            'citation_detail': 'p. 4',
                            'is_inferred': False,
                            'payload': {
                                'target_type': 'event',
                                'target_name': 'O.K. Corral Shooting',
                                'field_name': 'start_date',
                                'alternative_value': '1881-10-27',
                            },
                        },
                    ]
                },
            )
            batch.records.update(review_status='approved')
            summary = commit_batch(batch, self.owner)
            self.assertEqual(summary['batch_status'], 'committed')

        tomb = Location.objects.get(name='Tombstone', owner=self.owner)
        corral = Location.objects.get(name='O.K. Corral', owner=self.owner)
        self.assertEqual(corral.parent_id, tomb.id)
        self.assertEqual(corral.established_date_granularity, 'decade')
        self.assertEqual(corral.established_date_precision, 'decade')
        self.assertEqual(tomb.established_date_granularity, 'century')
        self.assertEqual(tomb.established_date_precision, 'circa')

        ev = TimelineEvent.objects.get(title='O.K. Corral Shooting', owner=self.owner)
        self.assertIsNone(ev.end_date)
        self.assertIsNone(ev.end_date_jdn)
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        # Identical dispute from same source was deduplicated to 1
        self.assertEqual(DisputedFact.objects.filter(content_type=ev_ct, object_id=ev.pk).count(), 1)

    def test_location_and_person_timeline_association_and_visibility_isolation(self):
        other_tl = Timeline.objects.create(name='Other Era Timeline', owner=self.owner)
        self.client.force_login(self.owner)

        # Create a Location explicitly associated with self.timeline (no events yet)
        loc_resp = self.client.post(
            '/api/locations/save/',
            data=json.dumps({
                'name': 'Turquoise',
                'coordinates': '31.9234, -109.8400',
                'timeline_ids': [self.timeline.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(loc_resp.status_code, 200)
        loc_data = loc_resp.json()
        self.assertEqual(loc_data['timeline_ids'], [self.timeline.id])
        self.assertEqual(loc_data['linked_event_count'], 0)

        # Create a private Person explicitly associated with self.timeline (no events yet)
        per_resp = self.client.post(
            '/api/people/save/',
            data=json.dumps({
                'name': 'John Behan',
                'disambiguation': 'Cochise County Sheriff',
                'is_private': True,
                'timeline_ids': [self.timeline.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(per_resp.status_code, 200)
        per_data = per_resp.json()
        self.assertEqual(per_data['timeline_ids'], [self.timeline.id])
        self.assertEqual(per_data['linked_event_count'], 0)

        # Owner sees both in self.timeline with linked_event_count == 0
        own_ev_resp = self.client.get(f'/api/events/?timeline={self.timeline.id}')
        self.assertEqual(own_ev_resp.status_code, 200)
        entities = own_ev_resp.json()['entities']
        locs_by_name = {l['name']: l for l in entities['locations']}
        people_by_name = {p['name']: p for p in entities['people']}
        self.assertIn('Turquoise', locs_by_name)
        self.assertEqual(locs_by_name['Turquoise']['linked_event_count'], 0)
        self.assertEqual(locs_by_name['Turquoise']['timeline_ids'], [self.timeline.id])
        self.assertIn('John Behan', people_by_name)
        self.assertEqual(people_by_name['John Behan']['linked_event_count'], 0)

        # Unrelated timeline does NOT show entities explicitly scoped to self.timeline
        other_ev_resp = self.client.get(f'/api/events/?timeline={other_tl.id}')
        self.assertEqual(other_ev_resp.status_code, 200)
        other_entities = other_ev_resp.json()['entities']
        self.assertNotIn('Turquoise', {l['name'] for l in other_entities['locations']})
        self.assertNotIn('John Behan', {p['name'] for p in other_entities['people']})

        # Outsider sees public Turquoise on self.timeline, but NOT private John Behan
        self.client.force_login(self.outsider)
        out_resp = self.client.get(f'/api/events/?timeline={self.timeline.id}')
        self.assertEqual(out_resp.status_code, 200)
        out_entities = out_resp.json()['entities']
        self.assertIn('Turquoise', {l['name'] for l in out_entities['locations']})
        self.assertNotIn('John Behan', {p['name'] for p in out_entities['people']})

    def test_v2_export_import_preserves_and_backward_compats_timeline_uids(self):
        from .interchange import export_workspace_bundle
        from .importers.json_importer import JsonEventImporter

        loc = Location.objects.create(name='Gleeson', owner=self.owner)
        loc.timelines.add(self.timeline)
        person = Person.objects.create(name='Milton York', owner=self.owner)
        person.timelines.add(self.timeline)

        bundle = export_workspace_bundle(self.owner, timeline_ids=[self.timeline.id])
        loc_entry = next(l for l in bundle['locations'] if l['name'] == 'Gleeson')
        per_entry = next(p for p in bundle['people'] if p['name'] == 'Milton York')
        self.assertEqual(loc_entry['timeline_uids'], [f'timeline:{self.timeline.id}'])
        self.assertEqual(per_entry['timeline_uids'], [f'timeline:{self.timeline.id}'])

        # Clear associations and re-import via JsonEventImporter
        loc.timelines.clear()
        person.timelines.clear()
        res = JsonEventImporter(user=self.owner).import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))
        self.assertEqual(list(loc.timelines.values_list('id', flat=True)), [self.timeline.id])
        self.assertEqual(list(person.timelines.values_list('id', flat=True)), [self.timeline.id])

        # Backward compatibility: bundle omitting timeline_uids imports cleanly
        legacy_bundle = {
            'schema_version': '2.0',
            'timelines': [{'export_uid': 'timeline:legacy', 'name': 'Legacy TL'}],
            'locations': [{'export_uid': 'location:legacy', 'name': 'Legacy Camp'}],
            'people': [{'export_uid': 'person:legacy', 'name': 'Legacy Miner'}],
        }
        res_legacy = JsonEventImporter(user=self.owner).import_bundle(legacy_bundle, mode='commit')
        self.assertTrue(res_legacy['ok'], res_legacy.get('errors'))
        self.assertTrue(Location.objects.filter(name='Legacy Camp', owner=self.owner).exists())
        self.assertTrue(Person.objects.filter(name='Legacy Miner', owner=self.owner).exists())

    def test_staging_sample_extracted_reviewed_json_route_and_anti_conflation(self):
        from .staging import commit_batch, create_staging_batch

        az_tl = Timeline.objects.create(
            name='Arizona Old West',
            default_window_start='1872-11-01',
            default_window_end='1886-06-01',
            owner=self.owner,
        )
        src = Source.objects.create(title='Arizona Citizen', source_tier='contemporary', owner=self.owner)
        sample_json = json.dumps({
            'title': 'Tucson and Turquoise Dispatch',
            'records': [
                {
                    'record_type': 'location',
                    'verbatim_quote': 'He departed Tucson, Arizona Territory for the camp at Turquoise.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {'name': 'Tucson, Arizona Territory', 'parent_location': None, 'aliases': []},
                },
                {
                    'record_type': 'location',
                    'verbatim_quote': 'He departed Tucson, Arizona Territory for the camp at Turquoise.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {'name': 'Turquoise', 'parent_location': None, 'aliases': ['Gleeson']},
                },
                {
                    'record_type': 'person',
                    'verbatim_quote': 'Deputy Billy Breakenridge rode east.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {'name': 'Billy Breakenridge', 'description': 'Deputy sheriff', 'aliases': []},
                },
                {
                    'record_type': 'event',
                    'verbatim_quote': 'Court convened in Tucson on 1880-05.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {
                        'title': 'District Court Convenes in Tucson',
                        'start_date': '1880-05',
                        'start_date_precision': 'circa',
                        'start_date_granularity': 'month',
                        'end_date': None,
                        'end_date_precision': None,
                        'location': 'Tucson, Arizona Territory',
                        'end_location': None,
                        'is_approximate_route': False,
                        'participants': [{'name': 'Billy Breakenridge', 'role': 'Deputy'}],
                    },
                },
                {
                    'record_type': 'event',
                    'verbatim_quote': 'He departed Tucson, Arizona Territory for the camp at Turquoise on May 10, 1880.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {
                        'title': 'Ride from Tucson to Turquoise',
                        'start_date': '1880-05-10',
                        'start_date_precision': 'exact',
                        'start_date_granularity': 'day',
                        'end_date': None,
                        'end_date_precision': None,
                        'location': 'Tucson, Arizona Territory',
                        'end_location': 'Turquoise',
                        'is_approximate_route': True,
                        'participants': [{'name': 'Billy Breakenridge', 'role': 'Rider'}],
                    },
                },
                {
                    'record_type': 'dispute',
                    'verbatim_quote': 'Some claimed May 11.',
                    'citation_detail': 'p. 2',
                    'is_inferred': False,
                    'payload': {
                        'target_type': 'event',
                        'target_name': 'Ride from Tucson to Turquoise',
                        'field_name': 'start_date',
                        'claim_label': 'Historical consensus / external verification',
                        'alternative_value': '1880-05-11',
                    },
                },
            ],
        })
        parsed = json.loads(sample_json)
        batch = create_staging_batch(
            user=self.owner,
            raw_data=parsed,
            title='Sample Dispatch',
            timeline_id=az_tl.id,
            source_id=src.id,
        )
        batch.records.update(review_status='approved')
        summary = commit_batch(batch, self.owner)
        self.assertEqual(summary['batch_status'], 'committed')

        tucson = Location.objects.get(name='Tucson, Arizona Territory', owner=self.owner)
        turquoise = Location.objects.get(name='Turquoise', owner=self.owner)
        self.assertNotEqual(tucson.id, turquoise.id)
        self.assertIn(az_tl.id, list(tucson.timelines.values_list('id', flat=True)))
        self.assertIn(az_tl.id, list(turquoise.timelines.values_list('id', flat=True)))

        stationary_ev = TimelineEvent.objects.get(title='District Court Convenes in Tucson', owner=self.owner)
        self.assertFalse(stationary_ev.is_approximate_route)
        self.assertIsNone(stationary_ev.end_date)

        route_ev = TimelineEvent.objects.get(title='Ride from Tucson to Turquoise', owner=self.owner)
        self.assertTrue(route_ev.is_approximate_route)
        self.assertEqual(route_ev.end_location_id, turquoise.id)

    def test_legacy_prompt_skills_removed_from_repo(self):
        from pathlib import Path
        from django.conf import settings

        root = Path(settings.BASE_DIR)
        self.assertFalse((root / '.agents' / 'skills' / 'timewrit-photo-extractor').exists())
        self.assertFalse((root / '.agents' / 'skills' / 'timewrit-json-reviewer').exists())
        modal_html = (root / 'templates' / 'timeline' / 'modern' / '_staging_modal.html').read_text(encoding='utf-8')
        self.assertNotIn('@timewrit-photo-extractor', modal_html)
        self.assertNotIn('@timewrit-json-reviewer', modal_html)

    def test_sample_focused_and_inferred_focus_staging_json_payloads(self):
        from .staging import validate_and_normalize_staging_payload

        focused_json_raw = """{
          "title": "The Earps Pre-Tombstone (Dodge City)",
          "records": [
            {
              "record_type": "location",
              "verbatim_quote": "At Dodge City, Kansas, Wyatt Earp served alongside Assistant Marshal Bat Masterson.",
              "citation_detail": "p. 118",
              "is_inferred": false,
              "payload": {
                "name": "Dodge City, Kansas",
                "parent_location": null,
                "description": "Frontier cattle town in Ford County, Kansas.",
                "coordinates": null,
                "established_date": null,
                "established_date_precision": null,
                "established_date_granularity": null,
                "ceased_date": null,
                "ceased_date_precision": null,
                "ceased_date_granularity": null,
                "aliases": []
              }
            },
            {
              "record_type": "location",
              "verbatim_quote": "George Hoy fired into the Comique Theater in Dodge City.",
              "citation_detail": "p. 119",
              "is_inferred": false,
              "payload": {
                "name": "Comique Theater",
                "parent_location": "Dodge City, Kansas",
                "description": null,
                "coordinates": null,
                "established_date": null,
                "established_date_precision": null,
                "established_date_granularity": null,
                "ceased_date": null,
                "ceased_date_precision": null,
                "ceased_date_granularity": null,
                "aliases": []
              }
            },
            {
              "record_type": "person",
              "verbatim_quote": "Wyatt Earp served as assistant marshal in Dodge City.",
              "citation_detail": "p. 118",
              "is_inferred": false,
              "payload": {
                "name": "Wyatt Earp",
                "disambiguation": null,
                "description": "Frontier lawman.",
                "birth_date": null,
                "birth_date_precision": null,
                "birth_date_granularity": null,
                "death_date": null,
                "death_date_precision": null,
                "death_date_granularity": null,
                "gender": "male",
                "aliases": []
              }
            },
            {
              "record_type": "person",
              "verbatim_quote": "George Hoy, a Texas cowboy, was mortally wounded during the July 26, 1878 shooting.",
              "citation_detail": "p. 119",
              "is_inferred": false,
              "payload": {
                "name": "George Hoy",
                "disambiguation": null,
                "description": "Texas cowboy shot in Dodge City.",
                "birth_date": null,
                "birth_date_precision": null,
                "birth_date_granularity": null,
                "death_date": null,
                "death_date_precision": null,
                "death_date_granularity": null,
                "gender": "male",
                "aliases": []
              }
            },
            {
              "record_type": "event",
              "verbatim_quote": "On July 26, 1878, George Hoy fired at the Comique Theater and was shot by Wyatt Earp and Bat Masterson.",
              "citation_detail": "p. 119",
              "is_inferred": false,
              "payload": {
                "title": "Shooting of George Hoy in Dodge City",
                "description": "Confrontation outside the Comique Theater; passing bystanders and saloon patrons were not given standalone records.",
                "start_date": "1878-07-26",
                "start_date_precision": "exact",
                "start_date_granularity": "day",
                "end_date": null,
                "end_date_precision": null,
                "end_date_granularity": null,
                "location": "Comique Theater",
                "end_location": null,
                "is_approximate_route": false,
                "participants": [
                  {"name": "Wyatt Earp", "role": "Assistant Marshal"},
                  {"name": "George Hoy", "role": "Assailant"}
                ]
              }
            },
            {
              "record_type": "sourced_note",
              "verbatim_quote": "Two unnamed cowboys and a stagehand ducked behind wagons during the gunfire.",
              "citation_detail": "p. 119",
              "is_inferred": false,
              "payload": {
                "target_type": "event",
                "target_name": "Shooting of George Hoy in Dodge City",
                "note_type": "fact",
                "label": "Peripheral Mentions",
                "date_context": "1878-07-26",
                "text": "Incidental bystanders (two unnamed cowboys and a stagehand) folded into note."
              }
            }
          ]
        }"""

        inferred_focus_json_raw = """{
          "title": "Inferred Focus: Cochise & Pima Mining Camps",
          "records": [
            {
              "record_type": "location",
              "verbatim_quote": "Freighters hauled ore between Tucson, Arizona Territory, and the camp at Turquoise.",
              "citation_detail": "p. 44",
              "is_inferred": false,
              "payload": {
                "name": "Tucson, Arizona Territory",
                "parent_location": null,
                "description": "Territorial commercial hub in Pima County.",
                "coordinates": null,
                "established_date": null,
                "established_date_precision": null,
                "established_date_granularity": null,
                "ceased_date": null,
                "ceased_date_precision": null,
                "ceased_date_granularity": null,
                "aliases": []
              }
            },
            {
              "record_type": "location",
              "verbatim_quote": "Freighters hauled ore between Tucson, Arizona Territory, and the camp at Turquoise.",
              "citation_detail": "p. 44",
              "is_inferred": false,
              "payload": {
                "name": "Turquoise",
                "parent_location": null,
                "description": "Mining camp in Cochise County.",
                "coordinates": null,
                "established_date": null,
                "established_date_precision": null,
                "established_date_granularity": null,
                "ceased_date": null,
                "ceased_date_precision": null,
                "ceased_date_granularity": null,
                "aliases": []
              }
            },
            {
              "record_type": "event",
              "verbatim_quote": "In May 1882, district court convened in Tucson, Arizona Territory.",
              "citation_detail": "p. 45",
              "is_inferred": false,
              "payload": {
                "title": "District Court Convenes in Tucson",
                "description": "Stationary court session.",
                "start_date": "1882-05",
                "start_date_precision": "circa",
                "start_date_granularity": "month",
                "end_date": null,
                "end_date_precision": null,
                "end_date_granularity": null,
                "location": "Tucson, Arizona Territory",
                "end_location": null,
                "is_approximate_route": false,
                "participants": []
              }
            },
            {
              "record_type": "dispute",
              "verbatim_quote": "The local column printed the court opening as May 1881.",
              "citation_detail": "p. 45",
              "is_inferred": true,
              "payload": {
                "target_type": "event",
                "target_name": "District Court Convenes in Tucson",
                "field_name": "start_date",
                "claim_label": "Historical consensus / external verification",
                "alternative_value": "1882-05",
                "notes": "Source text printed May 1881; external court docket indicates May 1882."
              }
            }
          ]
        }"""

        parsed_focused = json.loads(focused_json_raw)
        norm_focused = validate_and_normalize_staging_payload(parsed_focused)
        self.assertEqual(len(norm_focused['records']), 6)
        focused_event = next(r for r in norm_focused['records'] if r['record_type'] == 'event')
        self.assertIsNone(focused_event['payload']['end_date'])
        self.assertIsNone(focused_event['payload']['end_date_precision'])
        self.assertFalse(focused_event['payload']['is_approximate_route'])
        comique = next(r for r in norm_focused['records'] if r['record_type'] == 'location' and r['payload']['name'] == 'Comique Theater')
        self.assertEqual(comique['payload']['parent_location'], 'Dodge City, Kansas')

        parsed_inferred = json.loads(inferred_focus_json_raw)
        norm_inferred = validate_and_normalize_staging_payload(parsed_inferred)
        self.assertEqual(len(norm_inferred['records']), 4)
        loc_names = {r['payload']['name'] for r in norm_inferred['records'] if r['record_type'] == 'location'}
        self.assertEqual(loc_names, {'Tucson, Arizona Territory', 'Turquoise'})
        dispute_rec = next(r for r in norm_inferred['records'] if r['record_type'] == 'dispute')
        self.assertEqual(dispute_rec['payload']['claim_label'], 'Historical consensus / external verification')


class ResearcherDashboardTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='rd_owner', password='pw')
        self.editor = User.objects.create_user(username='rd_editor', password='pw')
        self.viewer = User.objects.create_user(username='rd_viewer', password='pw')
        self.outsider = User.objects.create_user(username='rd_outsider', password='pw')

        self.tl = Timeline.objects.create(
            name='Arizona Old West',
            owner=self.owner,
            is_private=True,
            default_window_start='1872-11-01',
            default_window_end='1886-06-01',
        )
        TimelineCollaborator.objects.create(timeline=self.tl, user=self.editor, role='editor')
        TimelineCollaborator.objects.create(timeline=self.tl, user=self.viewer, role='viewer')

        self.source = Source.objects.create(
            title='Tombstone Epitaph',
            source_tier='contemporary',
            owner=self.owner,
        )
        self.tombstone = Location.objects.create(
            name='Tombstone, Arizona Territory',
            coordinates='31.7126,-110.0676',
            owner=self.owner,
        )
        self.wyatt = Person.objects.create(
            name='Wyatt Earp',
            birth_date='1848-03-19',
            death_date='1929-01-13',
            owner=self.owner,
        )
        self.ev_ok = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            start_date='1881-10-26',
            start_date_precision='exact',
            start_date_granularity='day',
            location=self.tombstone,
            owner=self.owner,
        )
        self.ev_ok.timelines.add(self.tl)
        EventParticipant.objects.create(event=self.ev_ok, person=self.wyatt, role='Deputy Marshal')
        EntityCitation.objects.create(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=self.ev_ok.id,
            field_name='start_date',
            source=self.source,
            citation_detail='Oct 27, 1881',
        )
        SourcedNote.objects.create(
            content_type=ContentType.objects.get_for_model(TimelineEvent),
            object_id=self.ev_ok.id,
            note_type='quote',
            text='The shooting lasted about thirty seconds.',
            source=self.source,
            citation_detail='p. 1',
            owner=self.owner,
        )

    def test_deterministic_checks_dates_window_citations_and_hierarchy(self):
        from .dates import astro_to_jdn
        from .research_dashboard import resolve_dashboard_scope, run_deterministic_checks

        # 1. Event outside window (1870-01-01) + exact/year precision mismatch + uncited
        ev_early = TimelineEvent.objects.create(
            title='Early Arizona Skirmish',
            start_date='1870-01-01',
            start_date_precision='exact',
            start_date_granularity='year',
            owner=self.owner,
        )
        ev_early.timelines.add(self.tl)

        # 2. Event with mismatched start_date_jdn
        ev_bad_jdn = TimelineEvent.objects.create(
            title='Corrupted JDN Event',
            start_date='1882-03-18',
            owner=self.owner,
        )
        ev_bad_jdn.timelines.add(self.tl)
        TimelineEvent.objects.filter(pk=ev_bad_jdn.pk).update(start_date_jdn=astro_to_jdn(1880, 1, 1))

        # 3. Valid BCE event on another timeline should NOT trigger missing DateField error
        bce_tl = Timeline.objects.create(name='Ancient Rome', owner=self.owner)
        ev_bce = TimelineEvent.objects.create(
            title='Ides of March',
            start_date_jdn=astro_to_jdn(-43, 3, 15),
            owner=self.owner,
        )
        ev_bce.timelines.add(bce_tl)

        # 4. Circular location parent + pre-1881 Cochise County + unparented venue
        cochise = Location.objects.create(name='Cochise County, Arizona Territory', owner=self.owner)
        venue = Location.objects.create(name='Oriental Saloon', parent=cochise, owner=self.owner)
        ev_pre_cochise = TimelineEvent.objects.create(
            title='Pre-1881 Saloon Meeting',
            start_date='1880-06-01',
            location=venue,
            owner=self.owner,
        )
        ev_pre_cochise.timelines.add(self.tl)

        loc_a = Location.objects.create(name='Camp A', owner=self.owner)
        loc_b = Location.objects.create(name='Camp B', parent=loc_a, owner=self.owner)
        Location.objects.filter(pk=loc_a.pk).update(parent=loc_b)
        ev_cyc = TimelineEvent.objects.create(
            title='Cyclic Camp Event',
            start_date='1881-05-01',
            location=loc_a,
            owner=self.owner,
        )
        ev_cyc.timelines.add(self.tl)

        # 5. Person with inverted birth/death dates
        bad_person = Person.objects.create(
            name='Chronology Test Person',
            birth_date='1890-01-01',
            death_date='1880-01-01',
            owner=self.owner,
        )
        EventParticipant.objects.create(event=ev_early, person=bad_person)

        scope_data = resolve_dashboard_scope(self.owner, timeline_ids=[self.tl.id])
        findings, summary = run_deterministic_checks(scope_data)
        codes = {f['check_code'] for f in findings}

        self.assertIn('event_outside_window', codes)
        self.assertIn('date_precision_granularity', codes)
        self.assertIn('date_jdn_mismatch', codes)
        self.assertIn('date_order_inverted', codes)
        self.assertIn('event_uncited', codes)
        self.assertIn('anachronistic_cochise_county', codes)
        self.assertIn('hierarchy_cycle', codes)
        self.assertGreater(summary['errors'], 0)
        self.assertGreater(summary['warnings'], 0)

        # Check valid BCE event does not emit date_jdn_mismatch
        bce_scope = resolve_dashboard_scope(self.owner, timeline_ids=[bce_tl.id])
        bce_findings, _ = run_deterministic_checks(bce_scope)
        self.assertFalse(
            any(f['check_code'] == 'date_jdn_mismatch' and f['entity_id'] == ev_bce.id for f in bce_findings)
        )

    def test_log_finding_requires_confirmation_and_summary_respects_privacy(self):
        self.client.force_login(self.editor)

        # Missing confirmed=True must fail without mutating DB
        bad_resp = self.client.post(
            '/api/research-dashboard/log-finding/',
            data=json.dumps({
                'record_kind': 'research_question',
                'entity_type': 'event',
                'entity_id': self.ev_ok.id,
                'question': 'Verify exact time of gunfight.',
            }),
            content_type='application/json',
        )
        self.assertEqual(bad_resp.status_code, 400)
        self.assertEqual(ResearchQuestion.objects.count(), 0)

        # Confirmed=True creates ResearchQuestion, Private SourcedNote, and DisputedFact
        rq_resp = self.client.post(
            '/api/research-dashboard/log-finding/',
            data=json.dumps({
                'confirmed': True,
                'record_kind': 'research_question',
                'entity_type': 'event',
                'entity_id': self.ev_ok.id,
                'priority': 'high',
                'question': 'Verify exact time of gunfight.',
            }),
            content_type='application/json',
        )
        self.assertEqual(rq_resp.status_code, 201)
        self.assertEqual(ResearchQuestion.objects.count(), 1)

        note_resp = self.client.post(
            '/api/research-dashboard/log-finding/',
            data=json.dumps({
                'confirmed': True,
                'record_kind': 'researcher_note',
                'entity_type': 'person',
                'entity_id': self.wyatt.id,
                'label': 'Chronology',
                'text': 'SECRET_RESEARCH_NOTE_ONLY_FOR_TEAM',
                'is_private': True,
            }),
            content_type='application/json',
        )
        self.assertEqual(note_resp.status_code, 201)

        df_resp = self.client.post(
            '/api/research-dashboard/log-finding/',
            data=json.dumps({
                'confirmed': True,
                'record_kind': 'disputed_fact',
                'entity_type': 'event',
                'entity_id': self.ev_ok.id,
                'field_name': 'location',
                'alternative_value': 'Fremont Street vacant lot (not inside O.K. Corral)',
            }),
            content_type='application/json',
        )
        self.assertEqual(df_resp.status_code, 201)

        # Toggle needs_research
        self.wyatt.needs_research = True
        self.wyatt.save(update_fields=['needs_research'])
        clear_resp = self.client.post(
            '/api/research-dashboard/toggle-needs-research/',
            data=json.dumps({'entity_type': 'person', 'entity_id': self.wyatt.id, 'needs_research': False}),
            content_type='application/json',
        )
        self.assertEqual(clear_resp.status_code, 200)
        self.wyatt.refresh_from_db()
        self.assertFalse(self.wyatt.needs_research)

        # Dashboard GET & Summary GET
        dash_resp = self.client.get(f'/api/research-dashboard/?timeline={self.tl.id}')
        self.assertEqual(dash_resp.status_code, 200)
        dash_data = dash_resp.json()
        self.assertEqual(dash_data['summary_counts']['open_questions'], 1)
        self.assertEqual(dash_data['summary_counts']['unresolved_disputes'], 1)
        self.assertEqual(dash_data['summary_counts']['researcher_notes'], 1)

        sum_priv = self.client.get(f'/api/research-dashboard/summary/?timeline={self.tl.id}&include_private=true')
        self.assertEqual(sum_priv.status_code, 200)
        self.assertIn('SECRET_RESEARCH_NOTE_ONLY_FOR_TEAM', sum_priv.json()['summary_markdown'])
        self.assertIn('Verify exact time of gunfight.', sum_priv.json()['summary_markdown'])

        sum_pub = self.client.get(f'/api/research-dashboard/summary/?timeline={self.tl.id}&include_private=false')
        self.assertEqual(sum_pub.status_code, 200)
        self.assertNotIn('SECRET_RESEARCH_NOTE_ONLY_FOR_TEAM', sum_pub.json()['summary_markdown'])

    def test_ai_historian_review_presets_empty_instructions_and_missing_key(self):
        import os
        from unittest.mock import patch

        self.client.force_login(self.editor)

        # 1. Missing API key returns HTTP 400 + deterministic_findings without crashing
        with patch.dict(os.environ, {'GEMINI_API_KEY': ''}, clear=False):
            with self.settings(GEMINI_API_KEY=''):
                no_key_resp = self.client.post(
                    '/api/research-dashboard/ai-review/',
                    data=json.dumps({
                        'timeline_ids': [self.tl.id],
                        'instructions': 'Review Wyatt Earp',
                        'api_key': '',
                    }),
                    content_type='application/json',
                )
        self.assertEqual(no_key_resp.status_code, 400)
        no_key_data = no_key_resp.json()
        self.assertFalse(no_key_data['ai_available'])
        self.assertIn('deterministic_findings', no_key_data)

        # 2. Mocked Gemini with custom preset instructions & hallucinated ID filtering
        captured_bodies = []

        class _FakeResp:
            status_code = 200

            def __init__(self, payload):
                self._payload = payload

            def json(self):
                return self._payload

        def _fake_post(url, headers=None, json=None, timeout=60):
            captured_bodies.append((headers, json))
            return _FakeResp({
                'candidates': [{
                    'content': {
                        'parts': [{
                            'text': __import__('json').dumps({
                                'review_summary': 'Focused review of Wyatt Earp.',
                                'findings': [
                                    {
                                        'entity_type': 'person',
                                        'entity_id': self.wyatt.id,
                                        'category': 'biography',
                                        'severity': 'warning',
                                        'title': 'Check Wyatt Earp deputy appointment date',
                                        'detail': 'Verify exact date of appointment.',
                                        'suggested_record_kind': 'research_question',
                                        'suggested_priority': 'high',
                                        'suggested_question': 'When was Wyatt Earp appointed deputy?',
                                    },
                                    {
                                        'entity_type': 'person',
                                        'entity_id': 999999,
                                        'category': 'biography',
                                        'severity': 'info',
                                        'title': 'Hallucinated ID',
                                        'detail': 'Should be dropped.',
                                    },
                                ],
                            })
                        }]
                    }
                }],
                'usageMetadata': {'promptTokenCount': 250, 'candidatesTokenCount': 80, 'totalTokenCount': 330},
            })

        with patch('timeline.staging.requests.post', side_effect=_fake_post):
            ai_resp = self.client.post(
                '/api/research-dashboard/ai-review/',
                data=json.dumps({
                    'timeline_ids': [self.tl.id],
                    'instructions': 'Review Wyatt Earp',
                    'api_key': 'AIza-TEST-SECRET-KEY',
                    'model': 'gemini-3.5-flash-lite',
                }),
                content_type='application/json',
            )
        self.assertEqual(ai_resp.status_code, 200)
        ai_data = ai_resp.json()
        self.assertFalse(ai_data['used_default_instructions'])
        self.assertEqual(len(ai_data['ai_findings']), 1)
        self.assertEqual(ai_data['ai_findings'][0]['entity_id'], self.wyatt.id)
        self.assertNotIn('AIza-TEST-SECRET-KEY', ai_resp.content.decode('utf-8'))
        # Zero silent DB mutations
        self.assertEqual(ResearchQuestion.objects.count(), 0)
        self.assertEqual(DisputedFact.objects.count(), 0)
        self.assertIn('Review Wyatt Earp', captured_bodies[0][1]['contents'][0]['parts'][0]['text'])

        # 3. Empty instructions fall back cleanly to default scoped review
        with patch('timeline.staging.requests.post', side_effect=_fake_post):
            empty_resp = self.client.post(
                '/api/research-dashboard/ai-review/',
                data=json.dumps({
                    'timeline_ids': [self.tl.id],
                    'instructions': '   ',
                    'api_key': 'AIza-TEST-SECRET-KEY',
                }),
                content_type='application/json',
            )
        self.assertEqual(empty_resp.status_code, 200)
        self.assertTrue(empty_resp.json()['used_default_instructions'])

    def test_permissions_and_private_visibility_enforced(self):
        priv_note = SourcedNote.objects.create(
            content_type=ContentType.objects.get_for_model(Person),
            object_id=self.wyatt.id,
            note_type='note',
            label='Owner Private',
            text='OWNER_ONLY_SECRET_NOTE',
            is_private=True,
            owner=self.owner,
        )
        priv_rq = ResearchQuestion.objects.create(
            content_type=ContentType.objects.get_for_model(Person),
            object_id=self.wyatt.id,
            question='OWNER_PRIVATE_QUESTION',
            owner=self.owner,
        )

        # Anonymous user rejected
        self.assertEqual(self.client.get('/api/research-dashboard/').status_code, 403)
        self.assertEqual(self.client.post('/api/research-dashboard/ai-review/', data='{}', content_type='application/json').status_code, 403)

        # Outsider rejected on private timeline and cannot see owner's items in workspace scope
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(f'/api/research-dashboard/?timeline={self.tl.id}').status_code, 403)
        ws_resp = self.client.get('/api/research-dashboard/?scope=workspace')
        self.assertEqual(ws_resp.status_code, 200)
        ws_text = ws_resp.content.decode('utf-8')
        self.assertNotIn('OWNER_ONLY_SECRET_NOTE', ws_text)
        self.assertNotIn('OWNER_PRIVATE_QUESTION', ws_text)

        # Viewer collaborator can read dashboard without edit rights, but cannot run AI review or log findings
        self.client.force_login(self.viewer)
        v_resp = self.client.get(f'/api/research-dashboard/?timeline={self.tl.id}')
        self.assertEqual(v_resp.status_code, 200)
        self.assertFalse(v_resp.json()['can_edit_scope'])
        self.assertEqual(
            self.client.post('/api/research-dashboard/ai-review/', data=json.dumps({'timeline_ids': [self.tl.id]}), content_type='application/json').status_code,
            403,
        )
        self.assertEqual(
            self.client.post('/api/research-dashboard/log-finding/', data=json.dumps({'confirmed': True, 'record_kind': 'research_question', 'entity_type': 'event', 'entity_id': self.ev_ok.id, 'question': 'Nope'}), content_type='application/json').status_code,
            403,
        )

        # Keep priv_note/priv_rq referenced
        self.assertTrue(priv_note.is_private and priv_rq.pk)

    def test_modern_index_renders_researcher_dashboard_for_editors_only(self):
        anon_resp = self.client.get('/')
        self.assertEqual(anon_resp.status_code, 200)
        anon_html = anon_resp.content.decode('utf-8')
        self.assertNotIn('id="m-view-research"', anon_html)
        self.assertNotIn('research_dashboard.js', anon_html)

        self.client.force_login(self.editor)
        ed_resp = self.client.get('/')
        self.assertEqual(ed_resp.status_code, 200)
        ed_html = ed_resp.content.decode('utf-8')
        self.assertIn('data-view="research"', ed_html)
        self.assertIn('id="m-research-dashboard-btn"', ed_html)
        self.assertIn('id="m-view-research"', ed_html)
        self.assertIn('id="m-rd-instructions"', ed_html)
        self.assertIn('Review Wyatt Earp', ed_html)
        self.assertIn('id="m-rd-log-modal"', ed_html)
        self.assertIn('research_dashboard.js', ed_html)























class PassageGroupedIngestionTests(TestCase):
    """Comprehensive tests for passage-grouped ingestion, generic Python normalizer, coalescing, and passage review UI."""

    def setUp(self):
        self.editor = User.objects.create_user(username='pg_editor', password='pw', is_staff=True)
        self.viewer = User.objects.create_user(username='pg_viewer', password='pw', is_staff=False)
        self.other = User.objects.create_user(username='pg_other', password='pw', is_staff=True)
        self.tl = Timeline.objects.create(name='American Civil War', owner=self.editor)
        self.other_tl = Timeline.objects.create(name='Unauthorized TL', owner=self.other)
        self.source = Source.objects.create(title='Regimental History', author='J. Smith', source_tier='secondary', owner=self.editor)

    def test_normalizer_fixed_schemas_stray_keys_and_verbatim_quotes(self):
        from .ingestion_normalizer import FIXED_PAYLOAD_SCHEMAS, normalize_ingestion_payload

        raw_quote = 'On June 15, 1862, Captain Robert Smalls sailed from Port Royal, Beaufort County, South Carolina.'
        raw_cit = 'ch. 4, p. 88'
        raw = {
            'source': {'title': 'Regimental History', 'author': 'J. Smith'},
            'theme': 'Lowcountry Maritime Operations',
            'passages': [
                {
                    'passage_id': 'P1',
                    'page_range': 'pp. 88-89',
                    'source_images': ['page_088.jpg', 'page_089.jpg'],
                    'citation_detail': raw_cit,
                    'quote': raw_quote,
                    'passage_summary': 'Smalls departs Port Royal.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'location',
                            'payload': {
                                'name': 'Port Royal, Beaufort County, South Carolina',
                                'type': 'city/port',
                                'is_approximate_route': True,  # stray key must be stripped
                                'stray_key': 'remove-me',
                            },
                        },
                        {
                            'record_type': 'person',
                            'payload': {
                                'name': 'Robert Smalls',
                                'roles': ['Captain', 'Pilot'],
                                'aliases': ['Captain', 'Robert Smalls', 'Bob Smalls', 'bob smalls', 'Pilot'],
                            },
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'the escape of robert smalls from port royal',
                                'start_date': '1862-06-15',
                                'end_date': '1862-06-15',
                                'location': 'Port Royal, Beaufort County, South Carolina',
                                'end_location': 'Union Blockade',
                                'is_approximate_route': False,  # must force end_location=None
                            },
                        },
                    ],
                }
            ],
        }
        norm = normalize_ingestion_payload(raw)
        self.assertEqual(norm['input_mode'], 'passage_grouped')
        self.assertEqual(norm['passages'][0]['quote'], raw_quote)
        self.assertEqual(norm['passages'][0]['citation_detail'], raw_cit)

        locs = [r for r in norm['records'] if r['record_type'] == 'location']
        port_royal = next(l for l in locs if l['payload']['name'] == 'Port Royal')
        # Fixed schema keys enforced & stray keys stripped
        self.assertEqual(set(port_royal['payload'].keys()), set(FIXED_PAYLOAD_SCHEMAS['location']))
        self.assertNotIn('is_approximate_route', port_royal['payload'])
        self.assertNotIn('stray_key', port_royal['payload'])
        self.assertEqual(port_royal['payload']['location_type'], 'city')
        self.assertEqual(port_royal['payload']['parent_location'], 'Beaufort County, South Carolina')

        # Dynamic 3-level parent chain synthesized
        loc_names = {l['payload']['name']: l for l in locs}
        self.assertIn('Beaufort County, South Carolina', loc_names)
        self.assertIn('South Carolina', loc_names)
        self.assertEqual(loc_names['Beaufort County, South Carolina']['payload']['parent_location'], 'South Carolina')
        self.assertIsNone(loc_names['South Carolina']['payload']['parent_location'])
        self.assertTrue(loc_names['Beaufort County, South Carolina']['is_inferred'])

        # Person alias hygiene
        person_rec = next(r for r in norm['records'] if r['record_type'] == 'person')
        self.assertEqual(set(person_rec['payload'].keys()), set(FIXED_PAYLOAD_SCHEMAS['person']))
        self.assertEqual(person_rec['payload']['aliases'], ['Bob Smalls'])

        # Event Title Case, point-event end_date=None, and is_approximate_route=False -> end_location=None
        ev_rec = next(r for r in norm['records'] if r['record_type'] == 'event')
        self.assertEqual(ev_rec['payload']['title'], 'The Escape of Robert Smalls from Port Royal')
        self.assertEqual(ev_rec['payload']['location'], 'Port Royal')
        self.assertIsNone(ev_rec['payload']['end_date'])
        self.assertFalse(ev_rec['payload']['is_approximate_route'])
        self.assertIsNone(ev_rec['payload']['end_location'])

    def test_normalizer_date_hygiene_routes_and_symmetrical_relationships(self):
        from .ingestion_normalizer import normalize_ingestion_payload

        raw = {
            'theme': 'Date & Relationship Hygiene',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'In 1839 or 1840, Judge Henry Clay and Lucretia Hart were parents of Thomas.',
                    'citation_detail': 'p. 10',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'march across the valley',
                                'date_text': '1839',
                                'start_date': '1839-01-01',  # fabricated -01-01 must be stripped
                                'start_date_granularity': 'year',
                                'start_date_precision': 'exact',
                                'location': 'Lexington, Kentucky',
                                'end_location': 'Frankfort, Kentucky',
                            },
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'uncertain meeting',
                                'start_date': '1839 or 1840',
                                'start_date_precision': 'exact',
                            },
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'seasonal campaign',
                                'start_date': 'summer 1863',
                                'start_date_precision': 'exact',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {'from_person': 'Henry Clay', 'to_person': 'Lucretia Hart', 'relationship_type': 'wife'},
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {'from_person': 'Lucretia Hart', 'to_person': 'Henry Clay', 'relationship_type': 'spouse'},
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {'from_person': 'Henry Clay', 'to_person': 'Thomas Clay', 'relationship_type': 'father'},
                        },
                    ],
                }
            ],
        }
        norm = normalize_ingestion_payload(raw)
        events = [r for r in norm['records'] if r['record_type'] == 'event']

        ev0 = events[0]['payload']
        self.assertEqual(ev0['start_date'], '1839')
        self.assertEqual(ev0['start_date_granularity'], 'year')
        self.assertNotEqual(ev0['start_date_precision'], 'exact')
        self.assertTrue(ev0['is_approximate_route'])

        ev1 = events[1]['payload']
        self.assertEqual(ev1['date_text'], '1839 or 1840')
        self.assertEqual(ev1['start_date'], '1839')
        self.assertEqual(ev1['start_date_precision'], 'circa')
        self.assertEqual(ev1['start_date_granularity'], 'year')

        ev2 = events[2]['payload']
        self.assertEqual(ev2['date_text'], 'summer 1863')
        self.assertEqual(ev2['start_date'], '1863')
        self.assertEqual(ev2['start_date_precision'], 'circa')

        rels = [r for r in norm['records'] if r['record_type'] == 'relationship']
        # Bidirectional spouse deduplicated to 1; parent link symmetrized to Lucretia Hart -> Thomas Clay
        spouse_rels = [r for r in rels if r['payload']['relationship_type'] == 'spouse']
        parent_rels = [r for r in rels if r['payload']['relationship_type'] == 'parent']
        self.assertEqual(len(spouse_rels), 1)
        self.assertEqual(len(parent_rels), 2)
        sym_parent = next(r for r in parent_rels if r['payload']['from_person'] == 'Lucretia Hart')
        self.assertEqual(sym_parent['payload']['to_person'], 'Thomas Clay')
        self.assertTrue(sym_parent['is_inferred'])

    def test_intra_batch_coalescing_and_db_prematching(self):
        from .staging import create_staging_batch, serialize_batch

        existing_person = Person.objects.create(name='Clara Barton', owner=self.editor)
        raw = {
            'theme': 'Medical Relief',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Clara Barton organized supplies.',
                    'citation_detail': 'p. 12',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'track_as_record': False,
                            'is_inferred': False,
                            'payload': {'name': 'Clara Barton', 'roles': ['Nurse'], 'notes': 'Organized supplies.'},
                        }
                    ],
                },
                {
                    'passage_id': 'P2',
                    'quote': 'Miss Barton possibly visited the depot.',
                    'citation_detail': 'p. 19',
                    'relevance': 'medium',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'name': 'Clara Barton',
                                'aliases': ['Angel of the Battlefield'],
                                'roles': ['Superintendent'],
                                'notes': 'Possibly visited the depot.',
                            },
                        }
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        ser = serialize_batch(batch, self.editor)
        self.assertEqual(len(ser['coalesced_entities']), 1)
        ent = ser['coalesced_entities'][0]
        self.assertTrue(ent['track_as_record'])  # True wins across batch
        self.assertTrue(ent['is_inferred'])  # "Possibly" triggers is_inferred=True
        self.assertEqual(ent['match_status'], 'existing_match')
        self.assertEqual(ent['matched_entity_id'], existing_person.id)
        self.assertEqual(set(ent['payload']['roles']), {'Nurse', 'Superintendent'})
        self.assertIn('Angel of the Battlefield', ent['payload']['aliases'])
        self.assertIn('Organized supplies.', ent['payload']['notes'])
        self.assertIn('Possibly visited the depot.', ent['payload']['notes'])
        # Per-passage flags remain intact
        self.assertFalse(ser['passages'][0]['extractions'][0]['track_as_record'])
        self.assertTrue(ser['passages'][1]['extractions'][0]['track_as_record'])

    def test_selective_passage_commit_track_as_record_false_merge_audit_dispute_and_timeline_visibility(self):
        from django.test import override_settings
        import datetime
        from .models import MergeAuditLog

        existing_p = Person.objects.create(
            name='Frederick Douglass',
            birth_date=datetime.date(1818, 2, 14),
            owner=self.editor,
        )
        raw = {
            'theme': 'Abolitionist Speeches',
            'passages': [
                {
                    'passage_id': 'P1',
                    'page_range': 'pp. 40-41',
                    'source_images': ['p40.png'],
                    'citation_detail': 'p. 40',
                    'quote': 'Frederick Douglass spoke at Corinthian Hall in Rochester, Monroe County, New York while bystander John Doe watched.',
                    'passage_summary': 'Douglass speaks in Rochester; passing bystander mentioned.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'track_as_record': True,
                            'payload': {'name': 'Frederick Douglass', 'birth_date': '1817', 'aliases': ['Fred Douglass']},
                        },
                        {
                            'record_type': 'person',
                            'track_as_record': False,
                            'payload': {'name': 'John Doe'},
                        },
                        {
                            'record_type': 'location',
                            'track_as_record': True,
                            'payload': {'name': 'Corinthian Hall', 'parent_location': 'Rochester, Monroe County, New York'},
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Speech at Corinthian Hall',
                                'start_date': '1852-07-05',
                                'location': 'Corinthian Hall',
                                'participants': [
                                    {'name': 'Frederick Douglass', 'role': 'Speaker'},
                                    {'name': 'John Doe', 'role': 'Bystander'},
                                ],
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P2',
                    'citation_detail': 'p. 45',
                    'quote': 'Skipped off-topic passage.',
                    'passage_summary': 'Irrelevant note.',
                    'relevance': 'low',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Skipped Person'}},
                    ],
                },
            ],
        }

        self.client.force_login(self.editor)
        with override_settings(GEMINI_API_KEY=''):
            create_resp = self.client.post(
                '/api/staging/batches/',
                data=json.dumps({'timeline_id': self.tl.id, 'source_id': self.source.id, 'raw_json': raw}),
                content_type='application/json',
            )
            self.assertEqual(create_resp.status_code, 201)
            batch_data = create_resp.json()['batch']
            self.assertEqual(len(batch_data['passages']), 2)

            # Skip passage P2 via master toggle
            p2_pk = batch_data['passages'][1]['id']
            tog_resp = self.client.patch(
                f'/api/staging/passages/{p2_pk}/',
                data=json.dumps({'included': False}),
                content_type='application/json',
            )
            self.assertEqual(tog_resp.status_code, 200)
            self.assertFalse(tog_resp.json()['batch']['passages'][1]['included'])

            # Commit selected derivations from P1
            p1_ids = [e['id'] for e in tog_resp.json()['batch']['passages'][0]['extractions']]
            commit_resp = self.client.post(
                f"/api/staging/batches/{batch_data['id']}/commit/",
                data=json.dumps({'record_ids': p1_ids}),
                content_type='application/json',
            )
            self.assertEqual(commit_resp.status_code, 200)

        # Untracked bystander John Doe & skipped person were NOT created as standalone Person records
        self.assertFalse(Person.objects.filter(name='John Doe').exists())
        self.assertFalse(Person.objects.filter(name='Skipped Person').exists())

        # Matched Frederick Douglass kept canonical birth_date and routed conflicting 1817 into DisputedFact
        existing_p.refresh_from_db()
        self.assertEqual(existing_p.birth_date, datetime.date(1818, 2, 14))
        p_ct = ContentType.objects.get_for_model(Person)
        self.assertTrue(
            DisputedFact.objects.filter(content_type=p_ct, object_id=existing_p.pk, field_name='birth_date', alternative_value='1817').exists()
        )
        # MergeAuditLog recorded with before/after snapshots
        mlog = MergeAuditLog.objects.filter(entity_type='person', survivor_id=existing_p.pk).first()
        self.assertIsNotNone(mlog)
        self.assertIn('before', mlog.snapshot_json)
        self.assertIn('after', mlog.snapshot_json)

        # Location hierarchy created top-down and bound to target timeline
        ny = Location.objects.get(name='New York')
        monroe = Location.objects.get(name='Monroe County, New York')
        rochester = Location.objects.get(name='Rochester, Monroe County, New York')
        hall = Location.objects.get(name='Corinthian Hall')
        self.assertEqual(monroe.parent_id, ny.id)
        self.assertEqual(rochester.parent_id, monroe.id)
        self.assertEqual(hall.parent_id, rochester.id)

        # Committed person, locations, and event appear immediately on /api/events/?timeline=<id>
        ev_api = self.client.get(f'/api/events/?timeline={self.tl.id}').json()
        loc_names = {l['name'] for l in ev_api['entities']['locations']}
        ppl_names = {p['name'] for p in ev_api['entities']['people']}
        ev_titles = {e['title'] for e in ev_api['events']}
        self.assertIn('Corinthian Hall', loc_names)
        self.assertIn('Frederick Douglass', ppl_names)
        self.assertIn('Speech at Corinthian Hall', ev_titles)

    def test_optional_ai_semantic_review_telemetry_and_permissions(self):
        from unittest.mock import MagicMock, patch
        from .staging import create_staging_batch

        self.client.force_login(self.viewer)
        v_resp = self.client.post('/api/staging/batches/', data=json.dumps({'passages': [{'quote': 'x', 'extractions': []}]}), content_type='application/json')
        self.assertEqual(v_resp.status_code, 403)

        self.client.force_login(self.editor)
        unauth_resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({'timeline_id': self.other_tl.id, 'passages': [{'quote': 'x', 'extractions': []}]}),
            content_type='application/json',
        )
        self.assertEqual(unauth_resp.status_code, 403)

        batch = create_staging_batch(
            self.editor,
            {
                'theme': 'Semantic Review Test',
                'passages': [
                    {
                        'passage_id': 'P1',
                        'quote': 'Harriet Tubman guided refugees.',
                        'citation_detail': 'p. 5',
                        'relevance': 'high',
                        'extractions': [
                            {'record_type': 'person', 'payload': {'name': 'Harriet Tubman'}}
                        ],
                    }
                ],
            },
            timeline_id=self.tl.id,
        )
        rec = batch.records.first()
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.json.return_value = {
            'usageMetadata': {'promptTokenCount': 500, 'candidatesTokenCount': 120, 'totalTokenCount': 620},
            'candidates': [{'content': {'parts': [{'text': json.dumps({
                'timeline_suggestions': ['Matches American Civil War scope.'],
                'recommendations': [
                    {
                        'record_id': rec.id,
                        'reconcile_action': 'create_new',
                        'recommended_is_inferred': False,
                        'confidence': 0.95,
                        'reason': 'Explicitly named in quote.',
                    }
                ],
            })}]}}],
        }
        with patch('timeline.staging.requests.post', return_value=mock_resp):
            rec_resp = self.client.post(
                f'/api/staging/batches/{batch.id}/reconcile/',
                data=json.dumps({'api_key': 'AIza-secret-semantic-key'}),
                content_type='application/json',
            )
        self.assertEqual(rec_resp.status_code, 200)
        bdata = rec_resp.json()['batch']
        self.assertEqual(bdata['reconcile_meta']['total_tokens'], 620)
        self.assertEqual(bdata['reconcile_meta']['timeline_suggestions'], ['Matches American Civil War scope.'])
        self.assertNotIn('AIza-secret-semantic-key', json.dumps(bdata))

    def test_skill_json_outer_name_or_title_date_text_spans_related_entities_and_source_autocreate(self):
        from .models import EventParticipant, PersonRelationship, SourcedNote, Source
        from .ingestion_normalizer import normalize_ingestion_payload

        skill_payload = {
            'source': 'The Last Gunfight, Chapter Two: The Earps',
            'theme': 'The Earps and early family/frontier history',
            'passages': [
                {
                    'passage_id': 'p23-2',
                    'page_range': '23',
                    'source_images': ['PXL_20261207_160603741.MACRO_FOCUS.jpg'],
                    'citation_detail': 'Chapter Two: THE EARPS, p. 23, paras. 1–2',
                    'quote': 'The first Earps reached the New World in the early eighteenth century. Walter Earp farmed and neighbors called him "Judge" Earp.',
                    'passage_summary': 'Traces early Earp origins and Walter Earp.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'name_or_title': 'Walter Earp',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'aliases': ['Judge Earp'],
                                'roles': ['farmer', 'teacher'],
                                'notes': 'Settled in Kentucky and later moved to Monmouth, Illinois in 1845.',
                            },
                        },
                        {
                            'record_type': 'person',
                            'name_or_title': 'Daniel Boone',
                            'track_as_record': False,
                            'is_inferred': False,
                            'payload': {'aliases': [], 'roles': ['frontiersman'], 'notes': 'Path reference.'},
                        },
                        {
                            'record_type': 'location',
                            'name_or_title': 'Kentucky',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {'parent_location': None, 'location_type': 'state'},
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Arrival of the First Earps in the New World',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'date_text': 'early eighteenth century',
                                'location': 'Kentucky',
                                'end_location': None,
                                'is_approximate_route': True,
                                'participants': [],
                                'summary': 'Earliest Earps reached the New World in the early eighteenth century.',
                            },
                        },
                        {
                            'record_type': 'sourced_note',
                            'name_or_title': 'Earp Family Frontier Ambition',
                            'track_as_record': False,
                            'is_inferred': False,
                            'payload': {
                                'date_text': None,
                                'title': 'Earp Family Frontier Ambition',
                                'content': 'The text characterizes the Earps as wandering across much of the frontier.',
                                'related_entities': ['Walter Earp', 'Kentucky'],
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'p24-2',
                    'page_range': '24',
                    'citation_detail': 'Chapter Two: THE EARPS, p. 24',
                    'quote': 'In 1846 Nicholas fought in Vera Cruz and returned by December 1847. Virgil eloped with Ellen Rysdam in the summer of 1862.',
                    'passage_summary': 'Mexican War and Civil War marriage.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'name_or_title': 'Nicholas Earp',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {'aliases': []},
                        },
                        {
                            'record_type': 'person',
                            'name_or_title': 'Virgil Earp',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {'aliases': []},
                        },
                        {
                            'record_type': 'person',
                            'name_or_title': 'Ellen Rysdam',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {'aliases': []},
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Mexican-American War Service of Nicholas Earp',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'date_text': '1846–December 1847',
                                'location': 'Kentucky',
                                'end_location': 'Vera Cruz',
                                'is_approximate_route': True,
                                'participants': [{'name': 'Nicholas Earp', 'role': 'third sergeant'}],
                                'summary': 'Nicholas served in Vera Cruz and returned by December 1847.',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'name_or_title': 'Virgil Earp and Ellen Rysdam (Spouse)',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'from_person': 'Virgil Earp',
                                'to_person': 'Ellen Rysdam',
                                'relationship_type': 'spouse',
                                'start_date_text': 'summer of 1862',
                                'end_date_text': '1865',
                                'notes': 'Eloped in summer 1862.',
                            },
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Return to Monmouth',
                            'track_as_record': True,
                            'is_inferred': True,
                            'payload': {
                                'date_text': 'six years after 1848 (circa 1854) to two years later (circa 1856)',
                                'location': 'Kentucky',
                                'summary': 'Returned for two years.',
                            },
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Civil War Service',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'date_text': 'Civil War (1862–1865)',
                                'location': 'Kentucky',
                                'summary': 'Enlisted during the Civil War.',
                            },
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Wagon Train Expedition',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'date_text': 'May 12, 1864–December 19, 1864',
                                'location': 'Kentucky',
                                'summary': 'Crossed the plains.',
                            },
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Peoria Raids',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {
                                'date_text': 'February 24, 1872 and May 1872',
                                'location': 'Kentucky',
                                'summary': 'Two raids in 1872.',
                            },
                        },
                    ],
                },
            ],
        }

        norm = normalize_ingestion_payload(skill_payload)
        self.assertEqual(norm['source_meta']['title'], 'The Last Gunfight, Chapter Two: The Earps')
        ev_arrival = next(r for r in norm['records'] if r['record_type'] == 'event' and 'Arrival' in r['payload']['title'])
        self.assertEqual(ev_arrival['payload']['start_date_granularity'], 'century')
        self.assertEqual(ev_arrival['payload']['start_date_precision'], 'circa')
        self.assertEqual(ev_arrival['payload']['description'], 'Earliest Earps reached the New World in the early eighteenth century.')

        ev_mex = next(r for r in norm['records'] if r['record_type'] == 'event' and 'Mexican-American' in r['payload']['title'])
        self.assertEqual(ev_mex['payload']['start_date'], '1846')
        self.assertEqual(ev_mex['payload']['start_date_granularity'], 'year')
        self.assertNotEqual(ev_mex['payload']['start_date_precision'], 'exact')
        self.assertEqual(ev_mex['payload']['end_date'], '1847-12')
        self.assertEqual(ev_mex['payload']['end_date_granularity'], 'month')

        ev_wagon = next(r for r in norm['records'] if r['record_type'] == 'event' and 'Wagon Train' in r['payload']['title'])
        self.assertEqual(ev_wagon['payload']['start_date'], '1864-05-12')
        self.assertEqual(ev_wagon['payload']['start_date_precision'], 'exact')
        self.assertEqual(ev_wagon['payload']['end_date'], '1864-12-19')

        sn = next(r for r in norm['records'] if r['record_type'] == 'sourced_note')
        self.assertEqual(sn['payload']['target_type'], 'person')
        self.assertEqual(sn['payload']['target_name'], 'Walter Earp')

        self.client.force_login(self.editor)
        post_resp = self.client.post(
            '/api/staging/batches/',
            data=json.dumps({'timeline_id': self.tl.id, 'raw_json': skill_payload}),
            content_type='application/json',
        )
        self.assertEqual(post_resp.status_code, 201)
        batch_data = post_resp.json()['batch']
        rec_ids = [r['id'] for r in batch_data['records']]
        self.assertTrue(rec_ids)

        commit_resp = self.client.post(
            f"/api/staging/batches/{batch_data['id']}/commit/",
            data=json.dumps({'record_ids': rec_ids}),
            content_type='application/json',
        )
        self.assertEqual(commit_resp.status_code, 200)

        # Auto-created Source from top-level string
        auto_src = Source.objects.filter(title='The Last Gunfight, Chapter Two: The Earps', owner=self.editor).first()
        self.assertIsNotNone(auto_src)

        # Tracked Walter Earp created with Extracted Note; untracked Daniel Boone omitted
        walter = Person.objects.get(name='Walter Earp', owner=self.editor)
        self.assertFalse(Person.objects.filter(name='Daniel Boone').exists())
        p_ct = ContentType.objects.get_for_model(Person)
        self.assertTrue(
            SourcedNote.objects.filter(content_type=p_ct, object_id=walter.pk, source=auto_src, text__icontains='Monmouth, Illinois').exists()
        )
        self.assertTrue(
            PersonRelationship.objects.filter(from_person__name='Virgil Earp', to_person__name='Ellen Rysdam', relationship_type='spouse').exists()
        )

    def test_track_as_record_false_never_matches_or_creates_stubs(self):
        from unittest.mock import patch
        from .staging import (
            commit_batch,
            create_staging_batch,
            recheck_batch_matches,
            reconcile_batch_with_llm,
            update_staged_record,
        )

        existing_p = Person.objects.create(name='Bystander Bob', owner=self.editor)
        existing_l = Location.objects.create(name='Side Street', owner=self.editor)

        raw = {
            'theme': 'Text-Only Isolation',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Bystander Bob stood on Side Street while Wyatt Earp arrived.',
                    'citation_detail': 'p. 10',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'track_as_record': False,
                            'payload': {'name': 'Bystander Bob'},
                        },
                        {
                            'record_type': 'location',
                            'track_as_record': False,
                            'payload': {'name': 'Side Street'},
                        },
                        {
                            'record_type': 'person',
                            'track_as_record': True,
                            'payload': {'name': 'Wyatt Earp'},
                        },
                        {
                            'record_type': 'person',
                            'track_as_record': False,
                            'payload': {'name': 'Unnamed Clerk'},
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Arrival on Side Street',
                                'start_date': '1880-05-01',
                                'location': 'Side Street',
                                'participants': [
                                    {'name': 'Wyatt Earp', 'role': 'Traveler'},
                                    {'name': 'Unnamed Clerk', 'role': 'Witness'},
                                ],
                            },
                        },
                    ],
                }
            ],
        }

        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        bob_rec = batch.records.get(record_type='person', payload__name='Bystander Bob')
        street_rec = batch.records.get(record_type='location', payload__name='Side Street')
        wyatt_rec = batch.records.get(record_type='person', payload__name='Wyatt Earp')
        clerk_rec = batch.records.get(record_type='person', payload__name='Unnamed Clerk')

        self.assertIsNone(bob_rec.matched_entity_id)
        self.assertIsNone(street_rec.matched_entity_id)
        self.assertIsNone(clerk_rec.matched_entity_id)

        # recheck_batch_matches must keep track_as_record=False unmatched
        recheck_batch_matches(batch, self.editor, overwrite=True)
        bob_rec.refresh_from_db()
        street_rec.refresh_from_db()
        self.assertIsNone(bob_rec.matched_entity_id)
        self.assertIsNone(street_rec.matched_entity_id)

        # Linking while track_as_record=False raises ValueError
        with self.assertRaises(ValueError):
            update_staged_record(bob_rec, self.editor, {'matched_entity_id': existing_p.id})

        # Toggling track_as_record True -> link -> False clears matched_entity_id and link_existing
        update_staged_record(wyatt_rec, self.editor, {
            'matched_entity_id': existing_p.id,
            'reconcile_meta': {'action': 'link_existing', 'target_id': existing_p.id, 'target_label': 'Bystander Bob'},
        })
        update_staged_record(wyatt_rec, self.editor, {'track_as_record': False})
        wyatt_rec.refresh_from_db()
        self.assertFalse(wyatt_rec.track_as_record)
        self.assertIsNone(wyatt_rec.matched_entity_id)
        self.assertEqual(wyatt_rec.reconcile_meta.get('action'), 'create_new')

        # Restore Wyatt to tracked=True for the event test
        update_staged_record(wyatt_rec, self.editor, {'track_as_record': True})

        # Mock LLM attempting link_existing on track_as_record=False records
        fake_llm_resp = (
            {
                'recommendations': [
                    {'record_id': bob_rec.id, 'reconcile_action': 'link_existing', 'target_id': existing_p.id, 'confidence': 0.9, 'reason': 'Name match'},
                    {'record_id': street_rec.id, 'reconcile_action': 'link_existing', 'target_id': existing_l.id, 'confidence': 0.9, 'reason': 'Place match'},
                ],
                'timeline_suggestions': [],
            },
            {'model': 'gemini-3.5-flash-lite', 'input_tokens': 10, 'output_tokens': 10, 'thinking_tokens': 0, 'total_tokens': 20, 'estimated_cost_usd': 0.0},
        )
        with patch('timeline.staging._call_gemini_json', return_value=fake_llm_resp):
            reconcile_batch_with_llm(batch, self.editor, api_key='AIzaFakeKey123')

        bob_rec.refresh_from_db()
        street_rec.refresh_from_db()
        self.assertIsNone(bob_rec.matched_entity_id)
        self.assertIsNone(street_rec.matched_entity_id)
        self.assertEqual(bob_rec.reconcile_meta.get('action'), 'create_new')

        # Commit batch: Unnamed Clerk is never created as a standalone Person
        commit_batch(batch, self.editor)
        self.assertTrue(Person.objects.filter(name='Wyatt Earp', owner=self.editor).exists())
        self.assertFalse(Person.objects.filter(name='Unnamed Clerk').exists())

    def test_inferred_child_location_auto_approves_and_promotes_with_parent_on_partial_commit(self):
        from .staging import commit_batch, create_staging_batch

        raw = {
            'theme': 'Westward Migration',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'The family settled in Pella, Iowa in 1850.',
                    'citation_detail': 'p. 14',
                    'relevance': 'medium',
                    'extractions': [
                        {
                            'record_type': 'location',
                            'is_inferred': True,
                            'payload': {'name': 'Pella, Iowa', 'location_type': 'city', 'parent_location': 'Iowa'},
                        },
                        {
                            'record_type': 'event',
                            'is_inferred': False,
                            'payload': {
                                'title': 'Settlement in Pella',
                                'start_date': '1850',
                                'location': 'Pella, Iowa',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        pella_rec = batch.records.get(record_type='location', payload__name='Pella, Iowa')
        iowa_rec = batch.records.get(record_type='location', payload__name='Iowa')
        event_rec = batch.records.get(record_type='event')

        # Inferred child location with parent_location auto-approves on medium/high relevance
        self.assertEqual(pella_rec.review_status, 'approved')
        self.assertEqual(iowa_rec.review_status, 'approved')

        # Simulate user unchecking both location rows and committing ONLY the event
        pella_rec.review_status = 'pending'
        pella_rec.save(update_fields=['review_status'])
        iowa_rec.review_status = 'pending'
        iowa_rec.save(update_fields=['review_status'])

        commit_batch(batch, self.editor, record_ids=[event_rec.id])

        pella_loc = Location.objects.get(name='Pella, Iowa', owner=self.editor)
        iowa_loc = Location.objects.get(name='Iowa', owner=self.editor)
        self.assertEqual(pella_loc.parent_id, iowa_loc.id)
        ev = TimelineEvent.objects.get(title='Settlement in Pella', owner=self.editor)
        self.assertEqual(ev.location_id, pella_loc.id)

    def test_commit_relationship_deduplicates_identical_and_symmetric_pairs(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch

        raw1 = {
            'theme': 'Family Ties',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Virgil Earp married Ellen Rysdam; Wyatt and Morgan were brothers; Doc was a friend of Wyatt.',
                    'citation_detail': 'p. 22',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Virgil Earp'}},
                        {'record_type': 'person', 'payload': {'name': 'Ellen Rysdam'}},
                        {'record_type': 'person', 'payload': {'name': 'Wyatt Earp'}},
                        {'record_type': 'person', 'payload': {'name': 'Morgan Earp'}},
                        {'record_type': 'person', 'payload': {'name': 'Doc Holliday'}},
                        {'record_type': 'relationship', 'payload': {'from_person': 'Virgil Earp', 'to_person': 'Ellen Rysdam', 'relationship_type': 'spouse'}},
                        {'record_type': 'relationship', 'payload': {'from_person': 'Wyatt Earp', 'to_person': 'Morgan Earp', 'relationship_type': 'sibling'}},
                        {'record_type': 'relationship', 'payload': {'from_person': 'Doc Holliday', 'to_person': 'Wyatt Earp', 'relationship_type': 'friend'}},
                    ],
                }
            ],
        }
        batch1 = create_staging_batch(self.editor, raw1, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch1, self.editor)

        # Second batch with reversed symmetric pairs and new notes/dates
        raw2 = {
            'theme': 'Family Ties Follow-up',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Ellen Rysdam was Virgil Earp’s wife in 1870; Morgan and Wyatt were siblings; Wyatt befriended Doc.',
                    'citation_detail': 'p. 30',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'relationship', 'payload': {'from_person': 'Ellen Rysdam', 'to_person': 'Virgil Earp', 'relationship_type': 'spouse', 'start_date': '1870', 'notes': 'Married in Lamar.'}},
                        {'record_type': 'relationship', 'payload': {'from_person': 'Morgan Earp', 'to_person': 'Wyatt Earp', 'relationship_type': 'sibling'}},
                        {'record_type': 'relationship', 'payload': {'from_person': 'Wyatt Earp', 'to_person': 'Doc Holliday', 'relationship_type': 'friend'}},
                    ],
                }
            ],
        }
        batch2 = create_staging_batch(self.editor, raw2, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch2, self.editor)

        self.assertEqual(PersonRelationship.objects.filter(relationship_type='spouse').count(), 2)
        self.assertEqual(PersonRelationship.objects.filter(relationship_type='sibling').count(), 2)
        self.assertEqual(PersonRelationship.objects.filter(relationship_type='friend').count(), 2)

        for spouse_rel in PersonRelationship.objects.filter(relationship_type='spouse'):
            self.assertEqual(spouse_rel.notes, 'Married in Lamar.')
            self.assertIsNotNone(spouse_rel.start_date_jdn)

    def test_get_staging_schema_payload_includes_extractor_prompt_without_secrets(self):
        from django.test import override_settings
        from .staging import get_staging_schema_payload

        with override_settings(GEMINI_API_KEY='AIzaSecretShouldNeverLeak'):
            payload = get_staging_schema_payload()
            prompt = payload.get('extractor_prompt_template', '')
            self.assertTrue(len(prompt) > 200)
            self.assertIn('parent_location', prompt)
            self.assertIn('track_as_record', prompt)
            self.assertIn('is_inferred', prompt)
            self.assertNotIn('AIzaSecretShouldNeverLeak', json.dumps(payload))

            self.client.force_login(self.editor)
            resp = self.client.get('/api/staging/schema/')
            self.assertEqual(resp.status_code, 200)
            data = resp.json()
            self.assertEqual(data['status'], 'ok')
            self.assertIn('extractor_prompt_template', data)
            self.assertNotIn('AIzaSecretShouldNeverLeak', resp.content.decode('utf-8'))

    def test_normalizer_quote_snippets_and_non_canonical_note_dispute_payloads(self):
        from .ingestion_normalizer import normalize_ingestion_payload

        raw = {
            'title': 'Sample Extraction',
            'passages': [
                {
                    'passage_id': 'p24-example',
                    'page_range': '24',
                    'source_images': ['page_024.jpg'],
                    'citation_detail': 'p. 24',
                    'quote': (
                        'Full passage text kept once at the passage level, covering Nicholas Earp '
                        'joining a Monmouth volunteer brigade under Wyatt Berry Stapp and later '
                        'fighting in Vera Cruz before returning by December 1847.'
                    ),
                    'passage_summary': 'Nicholas Earp joins a volunteer brigade in Monmouth under Wyatt Berry Stapp and serves through December 1847.',
                    'relevance': 'high',
                    'included': True,
                    'extractions': [
                        {
                            'record_type': 'person',
                            'name_or_title': 'Wyatt Berry Stapp',
                            'track_as_record': False,
                            'is_inferred': False,
                            'verbatim_quote': 'that honor went to Wyatt Berry Stapp, a local merchant',
                            'citation_detail': 'p. 24',
                            'payload': {
                                'name': 'Wyatt Berry Stapp',
                                'aliases': [],
                                'description': 'Local merchant and volunteer brigade commander.',
                            },
                        },
                        {
                            'record_type': 'location',
                            'name_or_title': 'Monmouth, Illinois',
                            'track_as_record': True,
                            'is_inferred': False,
                            'payload': {'name': 'Monmouth, Illinois', 'parent_location': 'Illinois'},
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Nicholas Earp',
                                'to_person': 'Wyatt Berry Stapp',
                                'relationship_type': 'subordinate',
                            },
                        },
                        {
                            'record_type': 'event',
                            'name_or_title': 'Nicholas Earp Serves with Illinois Mounted Volunteers',
                            'track_as_record': True,
                            'is_inferred': False,
                            'verbatim_quote': 'As soon as Monmouth began organizing a volunteer brigade, Nicholas signed up.',
                            'citation_detail': 'p. 24',
                            'payload': {
                                'title': 'Nicholas Earp Serves with Illinois Mounted Volunteers',
                                'description': 'Nicholas Earp enlisted in 1846 as third sergeant in the Monmouth volunteer brigade under Wyatt Berry Stapp and returned by December 1847.',
                                'quote_snippets': [
                                    'As soon as Monmouth began organizing a volunteer brigade, Nicholas signed up.',
                                    'The Illinois Mounted Volunteers went off to fight in Vera Cruz, and by December 1847 Nicholas was back home',
                                ],
                                'start_date': '1846',
                                'start_date_precision': 'circa',
                                'start_date_granularity': 'year',
                                'end_date': '1847-12',
                                'end_date_precision': 'before',
                                'end_date_granularity': 'month',
                                'location': 'Monmouth, Illinois',
                                'end_location': None,
                                'is_approximate_route': False,
                                'participants': ['Nicholas Earp', 'Wyatt Berry Stapp'],
                            },
                        },
                        {
                            'record_type': 'event',
                            'verbatim_quote': 'Fallback event quote.',
                            'payload': {'title': 'Fallback Snippet Event', 'start_date': '1847', 'quote_snippets': []},
                        },
                        {
                            'record_type': 'sourced_note',
                            'payload': {'note': 'Non-canonical note body preserved cleanly.', 'title': 'Brigade Note'},
                        },
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'topic': 'Enlistment Rank',
                                'positions': ['Third sergeant in muster roll', 'Private in later memoir'],
                            },
                        },
                    ],
                }
            ],
        }
        norm = normalize_ingestion_payload(raw)
        p0 = norm['passages'][0]
        self.assertEqual(p0['passage_id'], 'p24-example')
        self.assertTrue(p0['included'])
        self.assertEqual(p0['relevance'], 'high')
        self.assertEqual(p0['citation_detail'], 'p. 24')

        ev1 = next(r for r in norm['records'] if r['record_type'] == 'event' and 'Illinois Mounted Volunteers' in r['payload']['title'])
        self.assertEqual(len(ev1['payload']['quote_snippets']), 2)
        self.assertEqual(ev1['payload']['quote_snippet_attachments'], [True, True])

        ev_fb = next(r for r in norm['records'] if r['record_type'] == 'event' and r['payload']['title'] == 'Fallback Snippet Event')
        self.assertEqual(ev_fb['payload']['quote_snippets'], ['Fallback event quote.'])
        self.assertEqual(ev_fb['payload']['quote_snippet_attachments'], [True])

        sn = next(r for r in norm['records'] if r['record_type'] == 'sourced_note')
        self.assertEqual(sn['payload']['text'], 'Non-canonical note body preserved cleanly.')
        self.assertEqual(sn['payload']['label'], 'Brigade Note')

        disp = next(r for r in norm['records'] if r['record_type'] == 'dispute')
        self.assertEqual(disp['payload']['claim_label'], 'Enlistment Rank')
        self.assertIn('Third sergeant in muster roll', disp['payload']['alternative_value'])
        self.assertIn('Private in later memoir', disp['payload']['alternative_value'])

    def test_event_uncheck_snippet_cascade_and_restore(self):
        from .staging import create_staging_batch, update_staged_record

        raw = {
            'title': 'Snippet Cascade Test',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Full passage text.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Enlistment at Monmouth',
                                'description': 'Preserved description text.',
                                'quote_snippets': ['Snippet one.', 'Snippet two.'],
                                'start_date': '1846',
                            },
                        }
                    ],
                },
                {
                    'passage_id': 'P2',
                    'quote': 'Low relevance passage.',
                    'relevance': 'low',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Pending Event',
                                'quote_snippets': ['Alpha.', 'Beta.'],
                                'start_date': '1847',
                            },
                        }
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        ev1 = batch.records.get(record_type='event', payload__title='Enlistment at Monmouth')
        self.assertEqual(ev1.review_status, 'approved')

        # Uncheck snippet 2
        pl = dict(ev1.payload)
        pl['quote_snippet_attachments'] = [True, False]
        update_staged_record(ev1, self.editor, {'payload': pl})
        ev1.refresh_from_db()
        self.assertEqual(ev1.payload['quote_snippet_attachments'], [True, False])

        # Uncheck event -> cascades snippets to [False, False] while keeping description intact
        update_staged_record(ev1, self.editor, {'review_status': 'rejected'})
        ev1.refresh_from_db()
        self.assertEqual(ev1.payload['quote_snippet_attachments'], [False, False])
        self.assertEqual(ev1.payload['description'], 'Preserved description text.')
        self.assertEqual(ev1.reconcile_meta.get('snippet_attachment_snapshot'), [True, False])

        # Re-check event -> restores [True, False]
        update_staged_record(ev1, self.editor, {'review_status': 'approved'})
        ev1.refresh_from_db()
        self.assertEqual(ev1.payload['quote_snippet_attachments'], [True, False])

        # Event with no prior snapshot defaults to [True, True] when checked
        ev2 = batch.records.get(record_type='event', payload__title='Pending Event')
        update_staged_record(ev2, self.editor, {'review_status': 'approved'})
        ev2.refresh_from_db()
        self.assertEqual(ev2.payload['quote_snippet_attachments'], [True, True])

    def test_person_tracking_sync_across_checked_and_unchecked_events_preserves_canonical_db(self):
        from .staging import create_staging_batch, update_staged_record

        canon_person = Person.objects.create(name='Wyatt Berry Stapp', owner=self.editor)
        canon_ev = TimelineEvent.objects.create(title='Existing Canonical Event', owner=self.editor)
        canon_ev.timelines.add(self.tl)
        EventParticipant.objects.create(event=canon_ev, person=canon_person, role='Commander')

        raw = {
            'title': 'Person Sync Test',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Wyatt Berry Stapp led the brigade.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'track_as_record': True,
                            'payload': {'name': 'Wyatt Berry Stapp'},
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Checked Brigade Event',
                                'start_date': '1846',
                                'participants': [
                                    {'name': 'Nicholas Earp', 'role': 'Sergeant'},
                                    {'name': 'Wyatt Berry Stapp', 'role': 'Commander'},
                                ],
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P2',
                    'quote': 'Later skirmish.',
                    'relevance': 'low',
                    'included': False,
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Unchecked Skirmish Event',
                                'start_date': '1847',
                                'participants': [{'name': 'Wyatt Berry Stapp', 'role': 'Captain'}],
                            },
                        },
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        stapp_rec = batch.records.get(record_type='person', payload__name='Wyatt Berry Stapp')
        ev_checked = batch.records.get(record_type='event', payload__title='Checked Brigade Event')
        ev_unchecked = batch.records.get(record_type='event', payload__title='Unchecked Skirmish Event')
        self.assertEqual(ev_checked.review_status, 'approved')
        self.assertEqual(ev_unchecked.review_status, 'rejected')

        # Toggle person to Text / Notes Only -> removed from BOTH checked & unchecked staged events; canonical DB untouched
        update_staged_record(stapp_rec, self.editor, {'track_as_record': False})
        ev_checked.refresh_from_db()
        ev_unchecked.refresh_from_db()
        self.assertEqual([pt['name'] for pt in ev_checked.payload['participants']], ['Nicholas Earp'])
        self.assertEqual(ev_unchecked.payload['participants'], [])
        self.assertTrue(EventParticipant.objects.filter(event=canon_ev, person=canon_person).exists())

        # Toggle person back to Track as Record -> re-added (with extracted role) to BOTH events
        update_staged_record(stapp_rec, self.editor, {'track_as_record': True})
        ev_checked.refresh_from_db()
        ev_unchecked.refresh_from_db()
        self.assertIn({'name': 'Wyatt Berry Stapp', 'role': 'Commander'}, ev_checked.payload['participants'])
        self.assertIn({'name': 'Wyatt Berry Stapp', 'role': 'Captain'}, ev_unchecked.payload['participants'])

    def test_location_uncheck_warning_while_referenced_by_checked_event(self):
        from .staging import create_staging_batch

        raw = {
            'title': 'Location Guard Test',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Nicholas enlisted in Monmouth, Illinois.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'location', 'track_as_record': True, 'payload': {'name': 'Monmouth, Illinois'}},
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Nicholas Earp Enlists',
                                'start_date': '1846',
                                'location': 'Monmouth, Illinois',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        loc_rec = batch.records.get(record_type='location', payload__name='Monmouth, Illinois')
        ev_rec = batch.records.get(record_type='event', payload__title='Nicholas Earp Enlists')

        self.client.force_login(self.editor)
        # Uncheck location while checked event uses it -> HTTP 400 warning
        resp1 = self.client.patch(
            f'/api/staging/records/{loc_rec.id}/',
            data=json.dumps({'review_status': 'rejected'}),
            content_type='application/json',
        )
        self.assertEqual(resp1.status_code, 400)
        self.assertIn('Cannot remove Monmouth, Illinois as a location while it is used in Nicholas Earp Enlists.', resp1.json()['error'])
        loc_rec.refresh_from_db()
        self.assertEqual(loc_rec.review_status, 'approved')

        # Set to Text / Notes Only while checked event uses it -> HTTP 400 warning
        resp2 = self.client.patch(
            f'/api/staging/records/{loc_rec.id}/',
            data=json.dumps({'track_as_record': False}),
            content_type='application/json',
        )
        self.assertEqual(resp2.status_code, 400)
        self.assertIn('Nicholas Earp Enlists', resp2.json()['error'])
        loc_rec.refresh_from_db()
        self.assertTrue(loc_rec.track_as_record)

        # Uncheck conflicting event first -> now location uncheck succeeds
        resp3 = self.client.patch(
            f'/api/staging/records/{ev_rec.id}/',
            data=json.dumps({'review_status': 'rejected'}),
            content_type='application/json',
        )
        self.assertEqual(resp3.status_code, 200)
        resp4 = self.client.patch(
            f'/api/staging/records/{loc_rec.id}/',
            data=json.dumps({'review_status': 'rejected'}),
            content_type='application/json',
        )
        self.assertEqual(resp4.status_code, 200)
        loc_rec.refresh_from_db()
        self.assertEqual(loc_rec.review_status, 'rejected')

    def test_selective_snippet_commit_and_full_passage_backlink_roundtrip(self):
        from .interchange import export_workspace_bundle
        from .importers.json_importer import JsonEventImporter
        from .staging import commit_batch, create_staging_batch, update_staged_record

        full_quote = (
            'Full passage text kept once at the passage level, covering Nicholas Earp joining a '
            'Monmouth volunteer brigade under Wyatt Berry Stapp and later fighting in Vera Cruz '
            'before returning by December 1847.'
        )
        snip1 = 'As soon as Monmouth began organizing a volunteer brigade, Nicholas signed up.'
        snip2 = 'The Illinois Mounted Volunteers went off to fight in Vera Cruz, and by December 1847 Nicholas was back home'

        raw = {
            'title': 'Selective Snippet Commit',
            'passages': [
                {
                    'passage_id': 'p24-example',
                    'page_range': '24',
                    'citation_detail': 'p. 24',
                    'quote': full_quote,
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Nicholas Earp Serves with Illinois Mounted Volunteers',
                                'description': 'Edited concise event description.',
                                'quote_snippets': [snip1, snip2],
                                'start_date': '1846',
                            },
                        }
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        ev_rec = batch.records.get(record_type='event')
        pl = dict(ev_rec.payload)
        pl['quote_snippet_attachments'] = [True, False]
        update_staged_record(ev_rec, self.editor, {'payload': pl})

        commit_batch(batch, self.editor)
        ev = TimelineEvent.objects.get(title='Nicholas Earp Serves with Illinois Mounted Volunteers')
        self.assertEqual(ev.description, 'Edited concise event description.')

        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        notes = list(SourcedNote.objects.filter(content_type=ev_ct, object_id=ev.pk, note_type='quote'))
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0].text, snip1)
        self.assertEqual(notes[0].staged_passage.passage_id, 'p24-example')
        self.assertEqual(notes[0].passage_meta.get('full_quote'), full_quote)
        self.assertEqual(notes[0].passage_meta.get('citation_detail'), 'p. 24')

        # Event detail API exposes passage_provenance
        self.client.force_login(self.editor)
        ev_api = self.client.get(f'/api/events/{ev.id}/').json()
        sn_api = ev_api['event']['sourced_notes'][0]
        self.assertEqual(sn_api['text'], snip1)
        self.assertIsNotNone(sn_api['passage_provenance'])
        self.assertEqual(sn_api['passage_provenance']['passage_id'], 'p24-example')
        self.assertEqual(sn_api['passage_provenance']['full_quote'], full_quote)

        # v2 export & re-import preserves passage_meta
        bundle = export_workspace_bundle(user=self.editor)
        exported_ev = next(e for e in bundle['events'] if e['title'] == ev.title)
        self.assertEqual(exported_ev['sourced_notes'][0]['passage_meta']['full_quote'], full_quote)
        notes[0].delete()
        JsonEventImporter(user=self.editor).import_bundle(bundle, mode="commit")
        reimported_note = SourcedNote.objects.get(content_type=ev_ct, object_id=ev.pk, note_type='quote')
        self.assertEqual(reimported_note.passage_meta.get('full_quote'), full_quote)

    def _make_wyatt_sally_passage_payload(self):
        return {
            'title': 'Peoria Passage',
            'passages': [
                {
                    'passage_id': 'p31-example',
                    'citation_detail': 'p. 31',
                    'quote': (
                        "Some historians theorize that Sally was not in a relationship with Wyatt at all... "
                        "But based on evidence to come, it's probable that for a time Sally became Wyatt Earp's second wife"
                    ),
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'relationship',
                            'name_or_title': 'Wyatt Earp — Sally Heckell (spouse)',
                            'track_as_record': True,
                            'is_inferred': True,
                            'verbatim_quote': "But based on evidence to come, it's probable that for a time Sally became Wyatt Earp's second wife",
                            'citation_detail': 'p. 31',
                            'payload': {
                                'from_person': 'Wyatt Earp',
                                'to_person': 'Sally Heckell',
                                'relationship_type': 'spouse',
                                'date_text': '1872',
                                'start_date': '1872',
                                'end_date': None,
                                'notes': 'Probable common-law second wife by mutual consent for a time.',
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'name_or_title': "Nature of Wyatt Earp and Sally Heckell's Peoria Relationship",
                            'track_as_record': False,
                            'is_inferred': False,
                            'verbatim_quote': 'Some historians theorize that Sally was not in a relationship with Wyatt at all...',
                            'citation_detail': 'p. 31',
                            'payload': {
                                'topic': 'Whether Sally Heckell and Wyatt Earp were spouses/partners or merely friends/co-arrestees',
                                'positions': [
                                    'Some historians theorize they were merely friends and she claimed wife status to avoid compelled testimony',
                                    "The author states it is probable that for a time Sally became Wyatt's second wife by mutual consent",
                                ],
                                'notes': 'Peoria, Illinois context.',
                            },
                        },
                    ],
                }
            ],
        }

    def test_normalizer_relationship_dispute_and_sourced_note_target_inference(self):
        from .ingestion_normalizer import normalize_ingestion_payload

        norm = normalize_ingestion_payload(self._make_wyatt_sally_passage_payload())
        exts = norm['passages'][0]['extractions']
        disp = next(e for e in exts if e['record_type'] == 'dispute')
        d_pl = disp['payload']
        self.assertEqual(d_pl['target_type'], 'person')
        self.assertEqual(d_pl['target_name'], 'Wyatt Earp')
        self.assertEqual(d_pl['field_name'], 'claim')
        self.assertEqual(
            d_pl['claim_label'],
            'Whether Sally Heckell and Wyatt Earp were spouses/partners or merely friends/co-arrestees',
        )
        self.assertIn('Some historians theorize they were merely friends', d_pl['alternative_value'])
        self.assertIn('Peoria, Illinois context.', d_pl['notes'])

        # sourced_note with note/content/body/summary/text variants and '?' target_name
        note_variants = {
            'title': 'Note Variants',
            'passages': [
                {
                    'passage_id': 'p1',
                    'quote': 'Wyatt Earp and Sally Heckell lived in Peoria.',
                    'extractions': [
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Wyatt Earp',
                                'to_person': 'Sally Heckell',
                                'relationship_type': 'spouse',
                            },
                        },
                        {
                            'record_type': 'sourced_note',
                            'payload': {'target_name': '?', 'content': 'Body via content key about Wyatt Earp and Sally Heckell.'},
                        },
                        {
                            'record_type': 'sourced_note',
                            'payload': {'body': 'Body via body key.'},
                        },
                        {
                            'record_type': 'sourced_note',
                            'payload': {'summary': 'Body via summary key.'},
                        },
                    ],
                }
            ],
        }
        norm_notes = normalize_ingestion_payload(note_variants)
        notes = [e for e in norm_notes['passages'][0]['extractions'] if e['record_type'] == 'sourced_note']
        self.assertEqual(len(notes), 3)
        for sn in notes:
            self.assertEqual(sn['payload']['target_type'], 'person')
            self.assertEqual(sn['payload']['target_name'], 'Wyatt Earp')
            self.assertTrue(sn['payload']['text'])

    def test_nested_dispute_relationship_mode_commits_relationship_and_dispute(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch, serialize_batch, update_staged_record

        batch = create_staging_batch(
            self.editor,
            self._make_wyatt_sally_passage_payload(),
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        rel_rec = batch.records.get(record_type='relationship')
        disp_rec = batch.records.get(record_type='dispute')

        # Parent relationship was inferred -> pending; nested dispute must start non-approved until parent is enabled
        self.assertEqual(rel_rec.review_status, 'pending')
        self.assertNotEqual(disp_rec.review_status, 'approved')

        ser = serialize_batch(batch, self.editor)
        disp_ser = next(r for r in ser['records'] if r['id'] == disp_rec.id)
        self.assertEqual(disp_ser['nested_parent_id'], rel_rec.id)
        self.assertEqual(disp_ser['nested_target_label'], 'Disputes relationship: Wyatt Earp —[spouse]→ Sally Heckell')

        # Approve parent relationship -> restores nested dispute to approved
        update_staged_record(rel_rec, self.editor, {'review_status': 'approved'})
        disp_rec.refresh_from_db()
        self.assertEqual(disp_rec.review_status, 'approved')

        res = commit_batch(batch, self.editor)
        self.assertEqual(res['batch_status'], 'committed')

        wyatt = Person.objects.get(name='Wyatt Earp')
        sally = Person.objects.get(name='Sally Heckell')
        self.assertTrue(
            PersonRelationship.objects.filter(from_person=wyatt, to_person=sally, relationship_type='spouse').exists()
        )
        p_ct = ContentType.objects.get_for_model(Person)
        df = DisputedFact.objects.get(content_type=p_ct, object_id=wyatt.pk, field_name='claim')
        self.assertIsNone(df.disputed_note_id)
        self.assertIn('Wyatt Earp —[spouse]→ Sally Heckell', df.notes or '')

        self.client.force_login(self.editor)
        p_api = self.client.get(f'/api/people/{wyatt.id}/').json()
        self.assertIn('claim', p_api['person']['disputed_facts'])
        self.assertEqual(p_api['person']['disputed_facts']['claim'][0]['id'], df.id)

    def test_nested_dispute_note_only_mode_creates_note_and_links_disputed_note_id(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch, serialize_batch, update_staged_record

        batch = create_staging_batch(
            self.editor,
            self._make_wyatt_sally_passage_payload(),
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        rel_rec = batch.records.get(record_type='relationship')
        disp_rec = batch.records.get(record_type='dispute')

        # Switch relationship to Note Only mode & approve
        update_staged_record(rel_rec, self.editor, {'relationship_mode': 'note_only', 'review_status': 'approved'})
        ser = serialize_batch(batch, self.editor)
        rel_ser = next(r for r in ser['records'] if r['id'] == rel_rec.id)
        disp_ser = next(r for r in ser['records'] if r['id'] == disp_rec.id)
        self.assertEqual(rel_ser['relationship_mode'], 'note_only')
        self.assertEqual(disp_ser['nested_target_label'], 'Disputes note on Wyatt Earp')

        commit_batch(batch, self.editor)
        self.assertEqual(PersonRelationship.objects.count(), 0)
        wyatt = Person.objects.get(name='Wyatt Earp')
        p_ct = ContentType.objects.get_for_model(Person)
        sn = SourcedNote.objects.get(content_type=p_ct, object_id=wyatt.pk, note_type='note')
        self.assertIn('Sally Heckell', sn.text)
        df = DisputedFact.objects.get(content_type=p_ct, object_id=wyatt.pk, field_name='claim')
        self.assertEqual(df.disputed_note_id, sn.id)

        # Person detail API exposes both disputed_facts['claim'] with disputed_note_id and note.disputes
        self.client.force_login(self.editor)
        p_api = self.client.get(f'/api/people/{wyatt.id}/').json()
        self.assertEqual(p_api['person']['disputed_facts']['claim'][0]['disputed_note_id'], sn.id)
        sn_api = next(n for n in p_api['person']['sourced_notes'] if n['id'] == sn.id)
        self.assertEqual(len(sn_api['disputes']), 1)
        self.assertEqual(sn_api['disputes'][0]['id'], df.id)

    def test_nested_dispute_parent_ignored_disables_and_blocks_commit(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch, update_staged_record

        batch = create_staging_batch(
            self.editor,
            self._make_wyatt_sally_passage_payload(),
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )
        rel_rec = batch.records.get(record_type='relationship')
        disp_rec = batch.records.get(record_type='dispute')

        # Approve parent first (restoring dispute), then reject parent -> dispute is auto-rejected
        update_staged_record(rel_rec, self.editor, {'review_status': 'approved'})
        disp_rec.refresh_from_db()
        self.assertEqual(disp_rec.review_status, 'approved')

        update_staged_record(rel_rec, self.editor, {'review_status': 'rejected'})
        disp_rec.refresh_from_db()
        self.assertEqual(disp_rec.review_status, 'rejected')

        # Cannot approve nested dispute while parent is ignored
        with self.assertRaises(ValueError):
            update_staged_record(disp_rec, self.editor, {'review_status': 'approved'})

        # Committing with parent ignored creates neither relationship, note, nor dispute
        commit_batch(batch, self.editor)
        self.assertEqual(PersonRelationship.objects.count(), 0)
        self.assertEqual(SourcedNote.objects.count(), 0)
        self.assertEqual(DisputedFact.objects.count(), 0)

    def test_commit_dispute_and_sourced_note_fallback_target_resolution(self):
        from .models import IngestionBatch, StagedPassage, StagedRecord
        from .staging import commit_batch

        batch = IngestionBatch.objects.create(
            title='Fallback Target Resolution Batch',
            status='draft',
            timeline=self.tl,
            source=self.source,
            owner=self.editor,
        )
        passage = StagedPassage.objects.create(
            batch=batch,
            passage_id='P1',
            citation_detail='p. 50',
            quote='Wyatt Earp arrived in Dodge City.',
            relevance='high',
            included=True,
        )
        StagedRecord.objects.create(
            batch=batch,
            passage=passage,
            record_type='person',
            payload={'name': 'Wyatt Earp'},
            track_as_record=True,
            review_status='approved',
            order=0,
        )
        # Explicitly stage dispute and sourced_note with blank/'?' target_name to exercise commit-time fallback
        StagedRecord.objects.create(
            batch=batch,
            passage=passage,
            record_type='sourced_note',
            payload={'target_type': 'event', 'target_name': '?', 'note_type': 'fact', 'text': 'Fallback note text.'},
            review_status='approved',
            order=1,
        )
        StagedRecord.objects.create(
            batch=batch,
            passage=passage,
            record_type='dispute',
            payload={
                'target_type': 'event',
                'target_name': '',
                'field_name': 'claim',
                'claim_label': 'Arrival Date',
                'alternative_value': 'Spring 1876',
            },
            review_status='approved',
            order=2,
        )

        res = commit_batch(batch, self.editor)
        self.assertEqual(res['batch_status'], 'committed')
        wyatt = Person.objects.get(name='Wyatt Earp')
        p_ct = ContentType.objects.get_for_model(Person)
        self.assertTrue(SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk, text='Fallback note text.').exists())
        self.assertTrue(DisputedFact.objects.filter(content_type=p_ct, object_id=wyatt.pk, alternative_value='Spring 1876').exists())

    def test_person_and_location_nested_notes_disputes_cascade_and_commit_guard(self):
        from .staging import commit_batch, create_staging_batch, serialize_batch, update_staged_record

        raw = {
            'title': 'Entity Nesting Batch',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Morgan Earp lived in Dodge City.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Morgan Earp'}},
                        {'record_type': 'location', 'payload': {'name': 'Dodge City, Kansas'}},
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Morgan Earp',
                                'label': 'Residence',
                                'text': 'Lived on Second Avenue.',
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'target_type': 'location',
                                'target_name': 'Dodge City, Kansas',
                                'field_name': 'established_date',
                                'claim_label': 'Founding Year',
                                'alternative_value': '1872',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        p_rec = batch.records.get(record_type='person')
        l_rec = batch.records.get(record_type='location')
        sn_rec = batch.records.get(record_type='sourced_note')
        disp_rec = batch.records.get(record_type='dispute')

        ser = serialize_batch(batch, self.editor)
        sn_ser = next(r for r in ser['records'] if r['id'] == sn_rec.id)
        disp_ser = next(r for r in ser['records'] if r['id'] == disp_rec.id)
        self.assertEqual(sn_ser['nested_parent_id'], p_rec.id)
        self.assertEqual(sn_ser['nested_target_label'], 'Note on Morgan Earp')
        self.assertEqual(disp_ser['nested_parent_id'], l_rec.id)
        self.assertEqual(disp_ser['nested_target_label'], 'Disputes Dodge City, Kansas')

        # Unchecking parent person/location auto-rejects nested note/dispute and blocks re-approval
        update_staged_record(p_rec, self.editor, {'review_status': 'rejected'})
        update_staged_record(l_rec, self.editor, {'review_status': 'rejected'})
        sn_rec.refresh_from_db()
        disp_rec.refresh_from_db()
        self.assertEqual(sn_rec.review_status, 'rejected')
        self.assertEqual(disp_rec.review_status, 'rejected')

        with self.assertRaises(ValueError):
            update_staged_record(sn_rec, self.editor, {'review_status': 'approved'})
        with self.assertRaises(ValueError):
            update_staged_record(disp_rec, self.editor, {'review_status': 'approved'})

        # Committing while parents are unchecked creates zero stray records
        commit_batch(batch, self.editor)
        self.assertFalse(Person.objects.filter(name='Morgan Earp').exists())
        self.assertFalse(Location.objects.filter(name='Dodge City, Kansas').exists())
        self.assertEqual(SourcedNote.objects.count(), 0)
        self.assertEqual(DisputedFact.objects.count(), 0)

        # Re-approving parents restores nested children cleanly
        update_staged_record(p_rec, self.editor, {'review_status': 'approved'})
        update_staged_record(l_rec, self.editor, {'review_status': 'approved'})
        sn_rec.refresh_from_db()
        disp_rec.refresh_from_db()
        self.assertEqual(sn_rec.review_status, 'approved')
        self.assertEqual(disp_rec.review_status, 'approved')

    def test_event_nested_notes_and_disputes_cascade_and_prevent_stray_event(self):
        from .staging import commit_batch, create_staging_batch, serialize_batch, update_staged_record

        raw = {
            'title': 'Event Nesting Batch',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'The shootout occurred near the corral.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Corral Skirmish',
                                'description': 'Brief gunfire near the corral.',
                                'quote_snippets': ['The shootout occurred near the corral.'],
                                'start_date': '1881-10-26',
                            },
                        },
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'event',
                                'target_name': 'Corral Skirmish',
                                'label': 'Weaponry',
                                'text': 'Colt revolvers were used.',
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'target_type': 'event',
                                'target_name': 'Corral Skirmish',
                                'field_name': 'claim',
                                'claim_label': 'Who Fired First',
                                'alternative_value': 'McLaury fired first.',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        ev_rec = batch.records.get(record_type='event')
        sn_rec = batch.records.get(record_type='sourced_note')
        disp_rec = batch.records.get(record_type='dispute')

        ser = serialize_batch(batch, self.editor)
        sn_ser = next(r for r in ser['records'] if r['id'] == sn_rec.id)
        disp_ser = next(r for r in ser['records'] if r['id'] == disp_rec.id)
        self.assertEqual(sn_ser['nested_parent_id'], ev_rec.id)
        self.assertEqual(sn_ser['nested_target_label'], 'Note on event: Corral Skirmish')
        self.assertEqual(disp_ser['nested_parent_id'], ev_rec.id)
        self.assertEqual(disp_ser['nested_target_label'], 'Disputes event: Corral Skirmish')

        # Uncheck parent event -> cascades to snippet, note, and dispute
        update_staged_record(ev_rec, self.editor, {'review_status': 'rejected'})
        sn_rec.refresh_from_db()
        disp_rec.refresh_from_db()
        self.assertEqual(sn_rec.review_status, 'rejected')
        self.assertEqual(disp_rec.review_status, 'rejected')

        commit_batch(batch, self.editor)
        self.assertFalse(TimelineEvent.objects.filter(title='Corral Skirmish').exists())
        self.assertEqual(SourcedNote.objects.count(), 0)
        self.assertEqual(DisputedFact.objects.count(), 0)

        # Re-checking event restores nested note & dispute
        update_staged_record(ev_rec, self.editor, {'review_status': 'approved'})
        sn_rec.refresh_from_db()
        disp_rec.refresh_from_db()
        self.assertEqual(sn_rec.review_status, 'approved')
        self.assertEqual(disp_rec.review_status, 'approved')

    def test_text_only_person_nested_note_and_dispute_with_and_without_event(self):
        from .staging import commit_batch, create_staging_batch, serialize_batch

        # Case A: Text / Notes Only person WITH a passage event -> attaches cleanly to event, no Person created
        raw_with_event = {
            'title': 'Text-Only Person With Event',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Bystander John Doe watched the parade in 1880.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'track_as_record': False, 'payload': {'name': 'John Doe'}},
                        {'record_type': 'event', 'payload': {'title': 'Parade of 1880', 'start_date': '1880'}},
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'John Doe',
                                'field_name': 'claim',
                                'claim_label': 'Presence',
                                'alternative_value': 'May have been in another town.',
                            },
                        },
                    ],
                }
            ],
        }
        batch_a = create_staging_batch(self.editor, raw_with_event, timeline_id=self.tl.id, source_id=self.source.id)
        ser_a = serialize_batch(batch_a, self.editor)
        disp_a_ser = next(r for r in ser_a['records'] if r['record_type'] == 'dispute')
        self.assertEqual(disp_a_ser['nested_target_label'], 'Attaches to passage event: Parade of 1880')

        commit_batch(batch_a, self.editor)
        self.assertFalse(Person.objects.filter(name='John Doe').exists())
        ev = TimelineEvent.objects.get(title='Parade of 1880')
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertTrue(DisputedFact.objects.filter(content_type=ev_ct, object_id=ev.pk, claim_label='Presence').exists())

        # Case B: Text / Notes Only person WITHOUT a passage event -> skips gracefully, no crash, no Person created
        raw_no_event = {
            'title': 'Text-Only Person Without Event',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Bystander Jane Roe was mentioned in passing.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'track_as_record': False, 'payload': {'name': 'Jane Roe'}},
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Jane Roe',
                                'field_name': 'claim',
                                'claim_label': 'Spelling',
                                'alternative_value': 'Also spelled Jane Rowe.',
                            },
                        },
                    ],
                }
            ],
        }
        batch_b = create_staging_batch(self.editor, raw_no_event, timeline_id=self.tl.id, source_id=self.source.id)
        ser_b = serialize_batch(batch_b, self.editor)
        disp_b_ser = next(r for r in ser_b['records'] if r['record_type'] == 'dispute')
        self.assertEqual(disp_b_ser['nested_target_label'], 'Skipped — no tracked target in passage')

        res_b = commit_batch(batch_b, self.editor)
        self.assertEqual(res_b['batch_status'], 'committed')
        self.assertFalse(Person.objects.filter(name='Jane Roe').exists())

    def test_note_only_relationship_no_duplicate_quote_note_and_unselected_promotion_skips_notes(self):
        from .staging import commit_batch, create_staging_batch, update_staged_record

        raw = {
            'title': 'Note Only & Unselected Promotion Hygiene',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 77',
                    'quote': 'Wyatt Earp knew Bat Masterson in Dodge City.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Wyatt Earp', 'notes': 'Deputy marshal.'}},
                        {'record_type': 'person', 'payload': {'name': 'Bat Masterson', 'notes': 'Sheriff of Ford County.'}},
                        {
                            'record_type': 'relationship',
                            'track_as_record': False,
                            'payload': {
                                'from_person': 'Wyatt Earp',
                                'to_person': 'Bat Masterson',
                                'relationship_type': 'friend',
                                'notes': 'Worked together in Dodge City.',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        wyatt_rec = batch.records.get(record_type='person', payload__name='Wyatt Earp')
        bat_rec = batch.records.get(record_type='person', payload__name='Bat Masterson')
        rel_rec = batch.records.get(record_type='relationship')

        # Uncheck Bat Masterson and keep Wyatt + Note Only relationship approved
        update_staged_record(bat_rec, self.editor, {'review_status': 'rejected'})
        self.assertEqual(rel_rec.review_status, 'approved')

        res = commit_batch(batch, self.editor)
        self.assertEqual(res['sourced_notes_attached'], 2)  # 1 on Wyatt (verbatim quote) + 1 Note Only rel note

        wyatt = Person.objects.get(name='Wyatt Earp')
        p_ct = ContentType.objects.get_for_model(Person)
        wyatt_notes = SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk)
        self.assertEqual(wyatt_notes.filter(label='Staged Relationship').count(), 0)
        self.assertEqual(wyatt_notes.filter(note_type='note').count(), 1)
        self.assertIn('Worked together in Dodge City.', wyatt_notes.get(note_type='note').text)

        # Toggling track_as_record on an already-committed record is blocked and cannot mutate canonical DB
        wyatt_rec.refresh_from_db()
        with self.assertRaises(ValueError):
            update_staged_record(wyatt_rec, self.editor, {'track_as_record': False})
        self.assertTrue(Person.objects.filter(pk=wyatt.pk, name='Wyatt Earp').exists())

        # Re-running an identical Note Only relationship in a new batch deduplicates cleanly
        batch2 = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch2, self.editor)
        self.assertEqual(SourcedNote.objects.filter(content_type=p_ct, object_id=wyatt.pk, note_type='note').count(), 1)

        # Verify unselected promoted person in another passage does not attach SourcedNotes
        raw_promo = {
            'title': 'Unselected Promoted Person',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 88',
                    'quote': 'Doc Holliday rode into town.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Doc Holliday', 'notes': 'Dentist and gambler.'}},
                        {'record_type': 'event', 'payload': {'title': 'Arrival of Doc Holliday', 'start_date': '1878', 'participants': ['Doc Holliday']}},
                    ],
                }
            ],
        }
        batch3 = create_staging_batch(self.editor, raw_promo, timeline_id=self.tl.id, source_id=self.source.id)
        doc_rec = batch3.records.get(record_type='person', payload__name='Doc Holliday')
        ev_rec = batch3.records.get(record_type='event')
        update_staged_record(doc_rec, self.editor, {'review_status': 'rejected'})
        commit_batch(batch3, self.editor, record_ids=[ev_rec.id])
        doc = Person.objects.get(name='Doc Holliday')
        self.assertEqual(SourcedNote.objects.filter(content_type=p_ct, object_id=doc.pk).count(), 0)

    def test_parent_location_inference_and_v2_export_parent_name(self):
        from .interchange import export_workspace_bundle
        from .staging import commit_batch, create_staging_batch

        raw = {
            'title': 'Parent Location Hygiene',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 10',
                    'quote': 'In 1876, a meeting took place in Dodge City, Kansas and at Long Branch Saloon.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'location', 'payload': {'name': 'Dodge City, Kansas'}},
                        {'record_type': 'location', 'payload': {'name': 'Long Branch Saloon', 'parent_location': 'Dodge City, Kansas'}},
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Dodge City Meeting',
                                'start_date': '1876',
                                'end_date': None,
                                'location': 'Long Branch Saloon',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        res = commit_batch(batch, self.editor)
        self.assertEqual(res['batch_status'], 'committed')

        kansas = Location.objects.get(name='Kansas', owner=self.editor)
        dodge = Location.objects.get(name='Dodge City, Kansas', owner=self.editor)
        saloon = Location.objects.get(name='Long Branch Saloon', owner=self.editor)
        self.assertEqual(dodge.parent_id, kansas.id)
        self.assertEqual(saloon.parent_id, dodge.id)

        ev = TimelineEvent.objects.get(title='Dodge City Meeting', owner=self.editor)
        self.assertIsNone(ev.end_date)
        self.assertIsNone(ev.end_date_jdn)
        self.assertEqual(ev.start_date_granularity, 'year')

        bundle = export_workspace_bundle(self.editor)
        self.assertEqual(bundle['schema_version'], '2.0')
        loc_by_name = {l['name']: l for l in bundle['locations']}
        self.assertEqual(loc_by_name['Dodge City, Kansas']['parent_name'], 'Kansas')
        self.assertEqual(loc_by_name['Long Branch Saloon']['parent_name'], 'Dodge City, Kansas')

    def test_explicit_non_event_target_in_event_enrichment_and_target_resolution(self):
        from .models import IngestionBatch, StagedPassage, StagedRecord
        from .staging import commit_batch

        existing_ev = TimelineEvent.objects.create(
            title='Gunfight at the O.K. Corral',
            start_date='1881-10-26',
            owner=self.editor,
        )
        existing_ev.timelines.add(self.tl)

        batch = IngestionBatch.objects.create(
            title='Explicit Target Enrichment',
            status='draft',
            timeline=self.tl,
            source=self.source,
            owner=self.editor,
        )
        passage = StagedPassage.objects.create(
            batch=batch,
            passage_id='P1',
            citation_detail='p. 112',
            quote='Virgil Earp was wounded during the fight.',
            relevance='high',
            included=True,
        )
        StagedRecord.objects.create(
            batch=batch,
            passage=passage,
            record_type='person',
            payload={'name': 'Virgil Earp'},
            track_as_record=True,
            review_status='approved',
            order=0,
        )
        StagedRecord.objects.create(
            batch=batch,
            passage=passage,
            record_type='event',
            matched_entity_id=existing_ev.id,
            verbatim_quote='Virgil Earp was wounded during the fight.',
            citation_detail='p. 112',
            payload={'title': 'Gunfight at the O.K. Corral', 'target_type': 'person', 'target_name': 'Virgil Earp'},
            reconcile_meta={'action': 'enrich_existing_event', 'enrich_as': 'sourced_note', 'target_type': 'person', 'target_name': 'Virgil Earp'},
            review_status='approved',
            order=1,
        )
        StagedRecord.objects.create(
            batch=batch,
            passage=passage,
            record_type='dispute',
            citation_detail='p. 112',
            payload={
                'target_type': 'relationship',
                'target_name': '',
                'field_name': 'claim',
                'claim_label': 'Leadership',
                'alternative_value': 'Virgil led the posse.',
            },
            review_status='approved',
            order=2,
        )

        res = commit_batch(batch, self.editor)
        self.assertEqual(res['batch_status'], 'committed')
        virgil = Person.objects.get(name='Virgil Earp')
        p_ct = ContentType.objects.get_for_model(Person)
        self.assertTrue(
            SourcedNote.objects.filter(
                content_type=p_ct,
                object_id=virgil.pk,
                text='Virgil Earp was wounded during the fight.',
            ).exists()
        )
        self.assertTrue(
            DisputedFact.objects.filter(
                content_type=p_ct,
                object_id=virgil.pk,
                claim_label='Leadership',
            ).exists()
        )

    def test_passage_exclusion_cascades_and_restores_nested_notes_and_disputes(self):
        from .staging import commit_batch, create_staging_batch, update_staged_passage

        raw = {
            'title': 'Passage Cascade Batch',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Ike Clanton disputed the testimony in Tombstone.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Ike Clanton'}},
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Ike Clanton',
                                'label': 'Testimony',
                                'text': 'Claimed he was unarmed.',
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Ike Clanton',
                                'field_name': 'claim',
                                'claim_label': 'Armed Status',
                                'alternative_value': 'Witnesses said he carried a rifle.',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.editor, raw, timeline_id=self.tl.id, source_id=self.source.id)
        passage = batch.passages.get(passage_id='P1')

        # Exclude passage -> all nested notes and disputes become rejected
        update_staged_passage(passage, self.editor, {'included': False})
        self.assertEqual(batch.records.filter(review_status='approved').count(), 0)
        self.assertEqual(batch.records.filter(review_status='rejected').count(), 3)

        # Re-include passage -> restores person, nested note, and nested dispute to approved
        update_staged_passage(passage, self.editor, {'included': True})
        self.assertEqual(batch.records.filter(review_status='approved').count(), 3)

        res = commit_batch(batch, self.editor)
        self.assertEqual(res['batch_status'], 'committed')
        self.assertTrue(Person.objects.filter(name='Ike Clanton').exists())


class InverseRelationshipAndCoarseDateHygieneTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='hygiene_owner', password='pw', is_staff=True)
        self.tl = Timeline.objects.create(name='Hygiene Timeline', owner=self.owner)
        self.source = Source.objects.create(title='Archival Ledger', owner=self.owner)

    def test_staging_commit_inverse_relationships_and_citation_detail_normalization(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch

        raw = {
            'title': 'Inverse Rels & Citations',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'Nicholas was father of Wyatt; Wyatt married Mattie; Wyatt and Virgil were siblings; Doc was an associate of Wyatt.',
                    'citation_detail': '24',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Nicholas Earp'}},
                        {'record_type': 'person', 'payload': {'name': 'Wyatt Earp'}},
                        {'record_type': 'person', 'payload': {'name': 'Mattie Blaylock'}},
                        {'record_type': 'person', 'payload': {'name': 'Virgil Earp'}},
                        {'record_type': 'person', 'payload': {'name': 'Doc Holliday'}},
                        {
                            'record_type': 'relationship',
                            'citation_detail': '24',
                            'payload': {
                                'from_person': 'Nicholas Earp',
                                'to_person': 'Wyatt Earp',
                                'relationship_type': 'parent',
                                'notes': 'Father and son.',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'citation_detail': '32-33',
                            'payload': {
                                'from_person': 'Wyatt Earp',
                                'to_person': 'Mattie Blaylock',
                                'relationship_type': 'spouse',
                                'start_date': '1870',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'citation_detail': 'ch. 4, p. 50',
                            'payload': {
                                'from_person': 'Wyatt Earp',
                                'to_person': 'Virgil Earp',
                                'relationship_type': 'sibling',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Doc Holliday',
                                'to_person': 'Wyatt Earp',
                                'relationship_type': 'associate',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.owner, raw, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch, self.owner)

        nicholas = Person.objects.get(name='Nicholas Earp')
        wyatt = Person.objects.get(name='Wyatt Earp')
        mattie = Person.objects.get(name='Mattie Blaylock')
        virgil = Person.objects.get(name='Virgil Earp')
        doc = Person.objects.get(name='Doc Holliday')

        # Reciprocal edges exist and citations are normalized
        parent_rel = PersonRelationship.objects.get(from_person=nicholas, to_person=wyatt, relationship_type='parent')
        child_rel = PersonRelationship.objects.get(from_person=wyatt, to_person=nicholas, relationship_type='child')
        self.assertEqual(parent_rel.citation_detail, 'p. 24')
        self.assertEqual(child_rel.citation_detail, 'p. 24')
        self.assertEqual(child_rel.notes, 'Father and son.')

        spouse_a = PersonRelationship.objects.get(from_person=wyatt, to_person=mattie, relationship_type='spouse')
        spouse_b = PersonRelationship.objects.get(from_person=mattie, to_person=wyatt, relationship_type='spouse')
        self.assertEqual(spouse_a.citation_detail, 'pp. 32–33')
        self.assertEqual(spouse_b.citation_detail, 'pp. 32–33')
        self.assertEqual(spouse_b.start_date_granularity, 'year')
        self.assertEqual(spouse_b.start_date_precision, 'circa')

        self.assertTrue(PersonRelationship.objects.filter(from_person=virgil, to_person=wyatt, relationship_type='sibling').exists())
        self.assertEqual(
            PersonRelationship.objects.get(from_person=virgil, to_person=wyatt, relationship_type='sibling').citation_detail,
            'ch. 4, p. 50',
        )
        self.assertTrue(PersonRelationship.objects.filter(from_person=wyatt, to_person=doc, relationship_type='associate').exists())

    def test_manual_relationship_create_update_delete_syncs_inverse(self):
        from .models import PersonRelationship

        p1 = Person.objects.create(name='Bat Masterson', owner=self.owner)
        p2 = Person.objects.create(name='Luke Short', owner=self.owner)
        self.client.force_login(self.owner)

        # Create
        resp = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'from_person_id': p1.id,
                'to_person_id': p2.id,
                'relationship_type': 'mentor',
                'start_date': '1878',
                'start_date_granularity': 'year',
                'source_id': self.source.id,
                'citation_detail': '19',
                'notes': 'Dodge City mentor.',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        rel_id = resp.json()['id']

        inv = PersonRelationship.objects.get(from_person=p2, to_person=p1, relationship_type='student')
        self.assertEqual(inv.start_date_granularity, 'year')
        self.assertEqual(inv.start_date_precision, 'circa')
        self.assertEqual(inv.citation_detail, 'p. 19')
        self.assertEqual(inv.notes, 'Dodge City mentor.')

        # Update
        resp_upd = self.client.post(
            reverse('save_relationship_json'),
            data=json.dumps({
                'id': rel_id,
                'from_person_id': p1.id,
                'to_person_id': p2.id,
                'relationship_type': 'employer',
                'start_date': '1879-04',
                'start_date_granularity': 'month',
                'source_id': self.source.id,
                'citation_detail': '20-21',
                'notes': 'Updated role.',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_upd.status_code, 200)
        self.assertFalse(PersonRelationship.objects.filter(from_person=p2, to_person=p1, relationship_type='student').exists())
        inv_upd = PersonRelationship.objects.get(from_person=p2, to_person=p1, relationship_type='employee')
        self.assertEqual(inv_upd.start_date_granularity, 'month')
        self.assertEqual(inv_upd.start_date_precision, 'month')
        self.assertEqual(inv_upd.citation_detail, 'pp. 20–21')
        self.assertEqual(inv_upd.notes, 'Updated role.')

        # Delete
        resp_del = self.client.post(reverse('delete_relationship_json', args=[rel_id]))
        self.assertEqual(resp_del.status_code, 200)
        self.assertEqual(PersonRelationship.objects.count(), 0)

    def test_v2_export_import_round_trip_and_legacy_one_way_import(self):
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle
        from .models import PersonRelationship

        p1 = Person.objects.create(name='Henry Clay', birth_date='1777-01-01', birth_date_granularity='year', birth_date_precision='exact', owner=self.owner)
        p2 = Person.objects.create(name='Thomas Clay', owner=self.owner)
        p1.timelines.add(self.tl)
        p2.timelines.add(self.tl)
        PersonRelationship.objects.create(
            from_person=p1,
            to_person=p2,
            relationship_type='parent',
            start_date='1803-01-01',
            start_date_granularity='year',
            source=self.source,
            citation_detail='p. 5',
        )
        bundle = export_workspace_bundle(self.owner, timeline_ids=[self.tl.id])
        # Null death_date emits None precision/granularity, coarse year emits circa
        clay_out = next(p for p in bundle['people'] if p['name'] == 'Henry Clay')
        self.assertEqual(clay_out['birth_date_granularity'], 'year')
        self.assertEqual(clay_out['birth_date_precision'], 'circa')
        self.assertIsNone(clay_out['death_date_precision'])
        self.assertIsNone(clay_out['death_date_granularity'])
        self.assertEqual(len(clay_out['relationships']), 1)

        # Round-trip re-import does not duplicate relationships
        importer = JsonEventImporter(user=self.owner)
        res = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))
        self.assertEqual(PersonRelationship.objects.filter(from_person=p1, to_person=p2, relationship_type='parent').count(), 1)
        self.assertEqual(PersonRelationship.objects.filter(from_person=p2, to_person=p1, relationship_type='child').count(), 1)

        # Legacy one-way export auto-generates missing inverse on import
        PersonRelationship.objects.all().delete()
        legacy_bundle = {
            'schema_version': '2.0',
            'people': [
                {
                    'export_uid': 'person:a',
                    'name': 'Henry Clay',
                    'relationships': [
                        {
                            'to_person_export_uid': 'person:b',
                            'to_person_name': 'Thomas Clay',
                            'relationship_type': 'parent',
                            'start_date': '1803-01-01',
                            'start_date_granularity': 'year',
                        }
                    ],
                },
                {'export_uid': 'person:b', 'name': 'Thomas Clay', 'relationships': []},
            ],
        }
        res_leg = importer.import_bundle(legacy_bundle, mode='commit')
        self.assertTrue(res_leg['ok'], res_leg.get('errors'))
        self.assertEqual(PersonRelationship.objects.filter(from_person=p2, to_person=p1, relationship_type='child').count(), 1)

    def test_seasonal_and_coarse_date_normalization_and_formatting(self):
        from .dates import format_historical_date
        from .ingestion_normalizer import normalize_ingestion_payload
        from .models import EntityCitation

        raw = {
            'title': 'Seasonal Dates',
            'passages': [
                {
                    'passage_id': 'P1',
                    'quote': 'In spring 1874 they moved; early summer 1877 they camped; by April 1878 they settled; prior to May 12, 1871 they departed.',
                    'citation_detail': '12',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'event', 'payload': {'title': 'Spring Move', 'start_date': 'spring 1874'}},
                        {'record_type': 'event', 'payload': {'title': 'Summer Camp', 'start_date': 'early summer 1877'}},
                        {'record_type': 'event', 'payload': {'title': 'Fall Arrival', 'start_date': 'fall 1877'}},
                        {'record_type': 'event', 'payload': {'title': 'Winter Stay', 'start_date': 'winter 1876'}},
                        {'record_type': 'event', 'payload': {'title': 'Settlement', 'start_date': 'by April 1878'}},
                        {'record_type': 'event', 'payload': {'title': 'Departure', 'start_date': 'prior to May 12, 1871'}},
                        {'record_type': 'event', 'payload': {'title': 'Year Only', 'start_date': '1868'}},
                    ],
                }
            ],
        }
        norm = normalize_ingestion_payload(raw)
        evs = {r['payload']['title']: r['payload'] for r in norm['records'] if r['record_type'] == 'event'}

        for title, phrase in [
            ('Spring Move', 'spring 1874'),
            ('Summer Camp', 'early summer 1877'),
            ('Fall Arrival', 'fall 1877'),
            ('Winter Stay', 'winter 1876'),
        ]:
            self.assertEqual(evs[title]['start_date_granularity'], 'year')
            self.assertEqual(evs[title]['start_date_precision'], 'circa')
            self.assertEqual(evs[title]['date_text'], phrase)

        self.assertEqual(evs['Settlement']['start_date_granularity'], 'month')
        self.assertEqual(evs['Settlement']['start_date_precision'], 'before')
        self.assertEqual(evs['Departure']['start_date_granularity'], 'day')
        self.assertEqual(evs['Departure']['start_date_precision'], 'before')
        self.assertEqual(evs['Year Only']['start_date_granularity'], 'year')
        self.assertEqual(evs['Year Only']['start_date_precision'], 'circa')

        # Formatting never emits Jan 1 or YYYY-01-01 for year/month granularity
        self.assertEqual(format_historical_date('1874-01-01', 'circa', 'year'), 'c. 1874')
        self.assertEqual(format_historical_date('1878-04-01', 'before', 'month'), 'bef. April 1878')
        self.assertEqual(format_historical_date('1871-05-12', 'before', 'day'), 'bef. May 12, 1871')

        # source_detail_view renders start_date_display instead of raw Y-m-d / F j, Y
        ev_obj = TimelineEvent.objects.create(
            title='Spring 1874 Event',
            start_date='1874-01-01',
            start_date_granularity='year',
            start_date_precision='circa',
            owner=self.owner,
        )
        ev_obj.timelines.add(self.tl)
        ct_ev = ContentType.objects.get_for_model(TimelineEvent)
        EntityCitation.objects.create(content_type=ct_ev, object_id=ev_obj.id, field_name='start_date', source=self.source)
        self.client.force_login(self.owner)
        resp = self.client.get(reverse('source_detail', args=[self.source.id]))
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('c. 1874', html)
        self.assertNotIn('1874-01-01', html)
        self.assertNotIn('January 1, 1874', html)

    def test_management_commands_backfill_and_normalize_coarse_dates(self):
        from io import StringIO
        from django.core.management import call_command
        from .models import PersonRelationship

        p1 = Person.objects.create(name='Person One', owner=self.owner)
        p2 = Person.objects.create(name='Person Two', owner=self.owner)
        rel = PersonRelationship(from_person=p1, to_person=p2, relationship_type='parent')
        rel.save(sync_inverse=False)
        self.assertEqual(PersonRelationship.objects.count(), 1)

        out_dry = StringIO()
        call_command('backfill_inverse_relationships', '--dry-run', stdout=out_dry)
        self.assertIn('1 would create', out_dry.getvalue())
        self.assertEqual(PersonRelationship.objects.count(), 1)

        out_live = StringIO()
        call_command('backfill_inverse_relationships', stdout=out_live)
        self.assertIn('1 created', out_live.getvalue())
        self.assertEqual(PersonRelationship.objects.count(), 2)
        self.assertTrue(PersonRelationship.objects.filter(from_person=p2, to_person=p1, relationship_type='child').exists())

        # Idempotent second run
        out_again = StringIO()
        call_command('backfill_inverse_relationships', stdout=out_again)
        self.assertIn('0 created', out_again.getvalue())

        # Create a YYYY-01-01 event with seasonal context marked exact/day
        ev = TimelineEvent(
            title='Seasonal Event',
            description='Occurred in the spring of 1874.',
            start_date='1874-01-01',
            start_date_granularity='day',
            start_date_precision='exact',
            owner=self.owner,
        )
        ev.save()

        out_date_dry = StringIO()
        call_command('normalize_coarse_dates', '--dry-run', stdout=out_date_dry)
        self.assertIn('Would normalize 1 record(s)', out_date_dry.getvalue())
        ev.refresh_from_db()
        self.assertEqual(ev.start_date_granularity, 'day')

        out_date_live = StringIO()
        call_command('normalize_coarse_dates', stdout=out_date_live)
        self.assertIn('Normalized 1 record(s)', out_date_live.getvalue())
        ev.refresh_from_db()
        self.assertEqual(ev.start_date_granularity, 'year')
        self.assertEqual(ev.start_date_precision, 'circa')

        # Idempotent second run
        out_date_again = StringIO()
        call_command('normalize_coarse_dates', stdout=out_date_again)
        self.assertIn('Normalized 0 record(s)', out_date_again.getvalue())


class InlineEditorStagingParityTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='inline_owner', password='pw', is_staff=True)
        self.tl = Timeline.objects.create(name='Inline Parity Timeline', owner=self.owner)
        self.source = Source.objects.create(title='Primary Chronicle', owner=self.owner)
        self.parent_loc = Location.objects.create(name='Arizona Territory', owner=self.owner)
        self.client.force_login(self.owner)

    def test_inline_save_location_person_event_staging_parity_and_partial_updates(self):
        # 1. Location inline create/update with staging-parity fields + full_quote note
        resp_loc = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'name': 'Tombstone',
                'parent_id': self.parent_loc.id,
                'coordinates': '31.7126, -110.0676',
                'established_date': '1879',
                'established_date_granularity': 'year',
                'ceased_date': '1882-05',
                'ceased_date_granularity': 'month',
                'aliases': [{'name': 'Goose Flats', 'valid_from': '1877', 'valid_to': '1879'}],
                'wikipedia_url': 'https://en.wikipedia.org/wiki/Tombstone,_Arizona',
                'link': 'https://example.com/tombstone',
                'needs_research': True,
                'is_private': False,
                'timeline_ids': [self.tl.id],
                'sourced_notes': [
                    {
                        'note_type': 'quote',
                        'label': 'Founding',
                        'date_context': '1879',
                        'text': 'Schieffelin staked the Lucky Cuss claim.',
                        'source_id': self.source.id,
                        'citation_detail': '34',
                        'full_quote': 'Ed Schieffelin staked the Lucky Cuss claim in the hills above Goose Flats.',
                        'page_range': 'pp. 34-35',
                        'passage_id': 'P1',
                        'batch_id': 42,
                    }
                ],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_loc.status_code, 200)
        loc = Location.objects.get(pk=resp_loc.json()['id'])
        self.assertEqual(loc.parent_id, self.parent_loc.id)
        self.assertEqual(loc.established_date_granularity, 'year')
        self.assertEqual(loc.established_date_precision, 'circa')
        self.assertEqual(loc.ceased_date_granularity, 'month')
        self.assertEqual(loc.ceased_date_precision, 'month')
        self.assertTrue(loc.needs_research)
        self.assertEqual(loc.aliases.count(), 1)

        loc_ct = ContentType.objects.get_for_model(Location)
        loc_note = SourcedNote.objects.get(content_type=loc_ct, object_id=loc.id)
        self.assertEqual(loc_note.citation_detail, 'p. 34')
        self.assertEqual(loc_note.passage_meta.get('full_quote'), 'Ed Schieffelin staked the Lucky Cuss claim in the hills above Goose Flats.')
        self.assertEqual(loc_note.passage_meta.get('batch_id'), 42)
        self.assertEqual(loc_note.passage_meta.get('passage_id'), 'P1')

        # Partial update without sourced_notes preserves existing note & passage_meta
        resp_loc_partial = self.client.post(
            reverse('save_location_json'),
            data=json.dumps({
                'id': loc.id,
                'name': 'Tombstone, Arizona',
                'parent_id': self.parent_loc.id,
                'coordinates': '31.7126, -110.0676',
                'established_date': '1879',
                'established_date_granularity': 'year',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_loc_partial.status_code, 200)
        loc_note.refresh_from_db()
        self.assertEqual(loc_note.passage_meta.get('batch_id'), 42)
        self.assertEqual(loc_note.passage_meta.get('full_quote'), 'Ed Schieffelin staked the Lucky Cuss claim in the hills above Goose Flats.')

        # 2. Person inline create with disambiguation, gender_custom, burial_location, aliases, and full-text inline_note
        resp_p = self.client.post(
            reverse('save_person_json'),
            data=json.dumps({
                'name': 'Wyatt Earp',
                'disambiguation': 'Deputy U.S. Marshal',
                'gender': 'other',
                'gender_custom': 'Historical Figure',
                'birth_date': '1848-03-19',
                'death_date': '1929',
                'death_date_granularity': 'year',
                'burial_location': 'Hills of Eternity Memorial Park',
                'wikipedia_url': 'https://en.wikipedia.org/wiki/Wyatt_Earp',
                'needs_research': True,
                'timeline_ids': [self.tl.id],
                'aliases': [{'name': 'Lion of Tombstone', 'alias_type': 'nickname'}],
                'inline_note': {
                    'note_type': 'quote',
                    'label': 'Service',
                    'text': 'Appointed deputy marshal.',
                    'source_id': self.source.id,
                    'citation_detail': '12-13',
                    'full_quote': 'Wyatt Earp was appointed deputy marshal in the spring of 1880.',
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_p.status_code, 200)
        person = Person.objects.get(pk=resp_p.json()['id'])
        self.assertEqual(person.disambiguation, 'Deputy U.S. Marshal')
        self.assertEqual(person.gender_custom, 'Historical Figure')
        self.assertEqual(person.death_date_granularity, 'year')
        self.assertEqual(person.death_date_precision, 'circa')
        self.assertEqual(person.burial_location, 'Hills of Eternity Memorial Park')
        p_ct = ContentType.objects.get_for_model(Person)
        p_note = SourcedNote.objects.get(content_type=p_ct, object_id=person.id)
        self.assertEqual(p_note.citation_detail, 'pp. 12–13')
        self.assertIn('appointed deputy marshal', p_note.passage_meta.get('full_quote', ''))

        # 3. Event inline create with point-event end_date normalization & route parity
        dest_loc = Location.objects.create(name='Tucson', parent=self.parent_loc, owner=self.owner)
        resp_ev = self.client.post(
            reverse('save_event_json'),
            data=json.dumps({
                'title': 'Ride to Tucson',
                'start_date': '1881-10-26',
                'end_date': '1881-10-26',
                'location_id': loc.id,
                'end_location_id': dest_loc.id,
                'is_approximate_route': False,
                'needs_research': True,
                'wikipedia_url': 'https://en.wikipedia.org/wiki/Gunfight_at_the_O.K._Corral',
                'timeline_ids': [self.tl.id],
                'person_ids': [person.id],
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_ev.status_code, 200)
        ev = TimelineEvent.objects.get(pk=resp_ev.json()['id'])
        self.assertIsNone(ev.end_date)
        self.assertIsNone(ev.end_date_jdn)
        self.assertFalse(ev.is_approximate_route)
        self.assertEqual(ev.end_location_id, dest_loc.id)

    def test_inline_sourced_note_full_text_dedup_and_v2_round_trip(self):
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle

        ev = TimelineEvent.objects.create(
            title='O.K. Corral',
            start_date='1881-10-26',
            owner=self.owner,
        )
        ev.timelines.add(self.tl)

        # Add sourced note inline with blank full_quote (must not store "undefined"/"null")
        resp1 = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'note_type': 'quote',
                'label': 'Eyewitness',
                'text': 'Shots were fired near Fly’s Studio.',
                'source_id': self.source.id,
                'citation_detail': '45',
                'full_quote': '',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp1.status_code, 200)
        note_id = resp1.json()['id']
        note = SourcedNote.objects.get(pk=note_id)
        self.assertEqual(note.citation_detail, 'p. 45')
        self.assertEqual(note.passage_meta, {})

        # Duplicate add with full_quote enriches existing note without creating a second row
        resp2 = self.client.post(
            reverse('save_sourced_note_json'),
            data=json.dumps({
                'entity_type': 'timelineevent',
                'entity_id': ev.id,
                'note_type': 'quote',
                'text': 'Shots  were  fired  near  Fly’s  Studio.',
                'source_id': self.source.id,
                'citation_detail': 'p. 45',
                'full_quote': 'Thirty shots were fired in thirty seconds near Fly’s Studio.',
                'page_range': 'pp. 45–46',
                'passage_id': 'P9',
            }),
            content_type='application/json',
        )
        self.assertEqual(resp2.status_code, 200)
        self.assertTrue(resp2.json()['deduplicated'])
        self.assertEqual(resp2.json()['id'], note_id)
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertEqual(SourcedNote.objects.filter(content_type=ev_ct, object_id=ev.id).count(), 1)

        # Partial edit preserving passage_meta.full_quote
        note.refresh_from_db()
        self.assertEqual(note.passage_meta.get('passage_id'), 'P9')
        self.assertEqual(note.passage_meta.get('full_quote'), 'Thirty shots were fired in thirty seconds near Fly’s Studio.')

        # Export v2 JSON -> delete -> re-import v2 JSON preserves full_quote and passage_meta
        bundle = export_workspace_bundle(self.owner, timeline_ids=[self.tl.id])
        ev_bundle = next(e for e in bundle['events'] if e['title'] == 'O.K. Corral')
        self.assertEqual(ev_bundle['sourced_notes'][0]['passage_meta']['full_quote'], 'Thirty shots were fired in thirty seconds near Fly’s Studio.')

        SourcedNote.objects.all().delete()
        TimelineEvent.objects.all().delete()

        importer = JsonEventImporter(user=self.owner)
        res_imp = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res_imp['ok'], res_imp.get('errors'))
        restored_ev = TimelineEvent.objects.get(title='O.K. Corral', owner=self.owner)
        restored_note = SourcedNote.objects.get(content_type=ev_ct, object_id=restored_ev.id)
        self.assertEqual(restored_note.passage_meta.get('full_quote'), 'Thirty shots were fired in thirty seconds near Fly’s Studio.')
        self.assertEqual(restored_note.passage_meta.get('passage_id'), 'P9')


class StagingHardeningRegressionTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='stg_hard_owner', password='pw', is_staff=True)
        self.tl = Timeline.objects.create(name='Hardening Timeline', owner=self.owner)
        self.source = Source.objects.create(title='Primary Frontier Chronicle', owner=self.owner)
        self.client.force_login(self.owner)

    def test_relationship_promotion_reciprocal_dedup_and_normalized_note_dedup(self):
        from .ingestion_normalizer import normalize_ingestion_payload
        from .models import PersonRelationship, SourcedNote
        from .staging import commit_batch, create_staging_batch

        raw = {
            'title': 'Rel & Note Dedup',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': '24',
                    'quote': 'Nicholas was parent of Wyatt, Wyatt was child of Nicholas, and Bat was a relative of Wyatt.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'track_as_record': True, 'payload': {'name': 'Nicholas Earp'}},
                        # Even if endpoint person is text-only, an approved relationship in relationship mode promotes it
                        {'record_type': 'person', 'track_as_record': False, 'payload': {'name': 'Wyatt Earp'}},
                        {'record_type': 'person', 'track_as_record': True, 'payload': {'name': 'Bat Masterson'}},
                        {
                            'record_type': 'relationship',
                            'track_as_record': True,
                            'payload': {'from_person': 'Nicholas Earp', 'to_person': 'Wyatt Earp', 'relationship_type': 'parent'},
                        },
                        {
                            'record_type': 'relationship',
                            'track_as_record': True,
                            'payload': {'from_person': 'Wyatt Earp', 'to_person': 'Nicholas Earp', 'relationship_type': 'child'},
                        },
                        {
                            'record_type': 'relationship',
                            'track_as_record': True,
                            'payload': {'from_person': 'Bat Masterson', 'to_person': 'Wyatt Earp', 'relationship_type': 'relative'},
                        },
                        {
                            'record_type': 'relationship',
                            'track_as_record': True,
                            'payload': {'from_person': 'Wyatt Earp', 'to_person': 'Bat Masterson', 'relationship_type': 'relative'},
                        },
                    ],
                }
            ],
        }
        norm = normalize_ingestion_payload(raw)
        rels = [r for r in norm['records'] if r['record_type'] == 'relationship']
        self.assertEqual(len(rels), 2)

        batch1 = create_staging_batch(self.owner, raw, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch1, self.owner)

        nicholas = Person.objects.get(name='Nicholas Earp')
        wyatt = Person.objects.get(name='Wyatt Earp')
        bat = Person.objects.get(name='Bat Masterson')
        self.assertEqual(PersonRelationship.objects.filter(from_person=nicholas, to_person=wyatt, relationship_type='parent').count(), 1)
        self.assertEqual(PersonRelationship.objects.filter(from_person=wyatt, to_person=nicholas, relationship_type='child').count(), 1)
        self.assertEqual(PersonRelationship.objects.filter(from_person=bat, to_person=wyatt, relationship_type='relative').count(), 1)
        self.assertEqual(PersonRelationship.objects.filter(from_person=wyatt, to_person=bat, relationship_type='relative').count(), 1)

        # Re-commit same quote with citation_detail formatted differently ("p. 24" vs "24") -> SourcedNote deduplicates
        raw_repeat = {
            'title': 'Rel & Note Repeat',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 24',
                    'quote': 'Nicholas was parent of Wyatt, Wyatt was child of Nicholas, and Bat was a relative of Wyatt.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Nicholas Earp'}},
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Nicholas Earp',
                                'note_type': 'quote',
                                'text': 'Nicholas   was parent of Wyatt.',
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P2',
                    'citation_detail': '32-33',
                    'quote': 'Second citation.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Nicholas Earp',
                                'note_type': 'fact',
                                'text': 'Range citation fact.',
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P3',
                    'citation_detail': 'pp. 32–33',
                    'quote': 'Second citation.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'person',
                                'target_name': 'Nicholas Earp',
                                'note_type': 'fact',
                                'text': 'Range citation fact.',
                            },
                        },
                    ],
                },
            ],
        }
        batch2 = create_staging_batch(self.owner, raw_repeat, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch2, self.owner)
        p_ct = ContentType.objects.get_for_model(Person)
        self.assertEqual(
            SourcedNote.objects.filter(content_type=p_ct, object_id=nicholas.id, text__icontains='Range citation fact').count(),
            1,
        )
        self.assertEqual(
            SourcedNote.objects.filter(content_type=p_ct, object_id=nicholas.id, text__icontains='Nicholas was parent of Wyatt').count(),
            1,
        )

    def test_event_dates_granularity_precision_and_route_endpoints(self):
        from .ingestion_normalizer import normalize_ingestion_payload
        from .staging import commit_batch, create_staging_batch

        raw = {
            'title': 'Dates & Routes',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': '15',
                    'quote': 'In late October 1881, they met. In May 1877, they relocated from Dodge City, Kansas to Deadwood, Dakota Territory.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Late October Meeting',
                                'start_date': 'late October 1881',
                                'end_date': 'late October 1881',
                            },
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Relocation to Deadwood',
                                'date_text': 'in May 1877',
                                'start_date': '1877-01-01',
                                'location': 'Dodge City, Kansas',
                                'end_location': 'Deadwood, Dakota Territory',
                            },
                        },
                    ],
                }
            ],
        }
        norm = normalize_ingestion_payload(raw)
        evs = {r['payload']['title']: r['payload'] for r in norm['records'] if r['record_type'] == 'event'}

        oct_ev = evs['Late October Meeting']
        self.assertEqual(oct_ev['start_date'], '1881-10')
        self.assertEqual(oct_ev['start_date_granularity'], 'month')
        self.assertEqual(oct_ev['start_date_precision'], 'circa')
        self.assertIsNone(oct_ev['end_date'])

        reloc_ev = evs['Relocation to Deadwood']
        self.assertEqual(reloc_ev['start_date'], '1877-05')
        self.assertEqual(reloc_ev['start_date_granularity'], 'month')
        self.assertEqual(reloc_ev['location'], 'Dodge City, Kansas')
        self.assertEqual(reloc_ev['end_location'], 'Deadwood, Dakota Territory')
        self.assertTrue(reloc_ev['is_approximate_route'])

        batch = create_staging_batch(self.owner, raw, timeline_id=self.tl.id, source_id=self.source.id)
        commit_batch(batch, self.owner)

        db_reloc = TimelineEvent.objects.get(title='Relocation to Deadwood', owner=self.owner)
        self.assertEqual(db_reloc.start_date_granularity, 'month')
        self.assertEqual(db_reloc.location.name, 'Dodge City, Kansas')
        self.assertEqual(db_reloc.end_location.name, 'Deadwood, Dakota Territory')
        self.assertTrue(db_reloc.is_approximate_route)

        # Matched existing event with blank end_location gets enriched cleanly
        blank_ev = TimelineEvent.objects.create(title='Wagon Trip North', owner=self.owner)
        blank_ev.timelines.add(self.tl)
        raw_enrich = {
            'title': 'Enrich Route',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': '18',
                    'quote': 'Wagon trip from Dodge City, Kansas to Deadwood, Dakota Territory.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Wagon Trip North',
                                'location': 'Dodge City, Kansas',
                                'end_location': 'Deadwood, Dakota Territory',
                            },
                        }
                    ],
                }
            ],
        }
        batch2 = create_staging_batch(self.owner, raw_enrich, timeline_id=self.tl.id, source_id=self.source.id)
        rec2 = batch2.records.get(record_type='event')
        self.assertEqual(rec2.matched_entity_id, blank_ev.id)
        commit_batch(batch2, self.owner)
        blank_ev.refresh_from_db()
        self.assertEqual(blank_ev.location.name, 'Dodge City, Kansas')
        self.assertEqual(blank_ev.end_location.name, 'Deadwood, Dakota Territory')
        self.assertTrue(blank_ev.is_approximate_route)

    def test_staging_ui_bulk_actions_snippet_cascade_location_guard_and_patch_parity(self):
        from .staging import create_staging_batch

        existing_p = Person.objects.create(name='Wyatt Earp', owner=self.owner)
        raw = {
            'title': 'Bulk UI Controls',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': '40',
                    'quote': 'Wyatt Earp arrived at Tombstone.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Wyatt Earp'}},
                        {'record_type': 'location', 'payload': {'name': 'Tombstone, Arizona Territory'}},
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Arrival in Tombstone',
                                'description': 'Earp arrived in town.',
                                'quote_snippets': ['Wyatt Earp arrived at Tombstone.'],
                                'location': 'Tombstone, Arizona Territory',
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P2',
                    'citation_detail': '41',
                    'quote': 'Skipped passage.',
                    'relevance': 'low',
                    'included': False,
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Minor Witness'}},
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.owner, raw, timeline_id=self.tl.id, source_id=self.source.id)
        loc_rec = batch.records.get(record_type='location')
        ev_rec = batch.records.get(record_type='event')
        p_rec = batch.records.get(record_type='person', passage__passage_id='P1')
        p2_rec = batch.records.get(record_type='person', passage__passage_id='P2')

        # PATCH keeps matched_entity_label and returns updated passages when approving record in skipped passage
        patch_p1 = self.client.patch(
            f'/api/staging/records/{p_rec.id}/',
            data=json.dumps({'review_status': 'approved'}),
            content_type='application/json',
        )
        self.assertEqual(patch_p1.status_code, 200)
        self.assertEqual(patch_p1.json()['record']['matched_entity_id'], existing_p.id)
        self.assertEqual(patch_p1.json()['record']['matched_entity_label'], 'Wyatt Earp')

        patch_p2 = self.client.patch(
            f'/api/staging/records/{p2_rec.id}/',
            data=json.dumps({'review_status': 'approved'}),
            content_type='application/json',
        )
        self.assertEqual(patch_p2.status_code, 200)
        p2_state = next(p for p in patch_p2.json()['passages'] if p['id'] == p2_rec.passage_id)
        self.assertTrue(p2_state['included'])

        # Bulk reject location while event is approved -> blocked with 400
        guard_resp = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'reject', 'record_ids': [loc_rec.id]}),
            content_type='application/json',
        )
        self.assertEqual(guard_resp.status_code, 400)
        self.assertIn('Tombstone, Arizona Territory', guard_resp.json()['error'])

        # Bulk reject event -> snapshots and unchecks quote_snippet_attachments while keeping description
        rej_ev = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'reject', 'record_ids': [ev_rec.id]}),
            content_type='application/json',
        )
        self.assertEqual(rej_ev.status_code, 200)
        ev_rec.refresh_from_db()
        self.assertEqual(ev_rec.payload['description'], 'Earp arrived in town.')
        self.assertEqual(ev_rec.payload['quote_snippet_attachments'], [False])

        # Bulk approve event -> restores quote_snippet_attachments
        app_ev = self.client.post(
            f'/api/staging/batches/{batch.id}/records/bulk-action/',
            data=json.dumps({'action': 'approve', 'record_ids': [ev_rec.id]}),
            content_type='application/json',
        )
        self.assertEqual(app_ev.status_code, 200)
        ev_rec.refresh_from_db()
        self.assertEqual(ev_rec.payload['quote_snippet_attachments'], [True])

    def test_noop_merge_audit_log_guard_and_v2_compatibility(self):
        from django.test import override_settings
        from .importers.json_importer import JsonEventImporter
        from .interchange import export_workspace_bundle
        from .models import MergeAuditLog
        from .staging import commit_batch, create_staging_batch

        p = Person.objects.create(name='Doc Holliday', owner=self.owner)
        p.timelines.add(self.tl)

        raw_noop = {
            'title': 'No-op Reimport',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': '99',
                    'quote': 'Doc Holliday was in town.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Doc Holliday'}},
                    ],
                }
            ],
        }
        with override_settings(GEMINI_API_KEY=''):
            batch1 = create_staging_batch(self.owner, raw_noop, timeline_id=self.tl.id, source_id=self.source.id)
            commit_batch(batch1, self.owner)

        self.assertEqual(MergeAuditLog.objects.filter(entity_type='person', survivor_id=p.id).count(), 0)

        # Real enrichment (new alias) DOES create a MergeAuditLog with distinct before/after
        raw_real = {
            'title': 'Real Enrichment',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': '100',
                    'quote': 'John Henry Holliday was called Doc Holliday.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'payload': {'name': 'Doc Holliday', 'aliases': ['John Henry Holliday']},
                        },
                    ],
                }
            ],
        }
        with override_settings(GEMINI_API_KEY=''):
            batch2 = create_staging_batch(self.owner, raw_real, timeline_id=self.tl.id, source_id=self.source.id)
            commit_batch(batch2, self.owner)

        logs = MergeAuditLog.objects.filter(entity_type='person', survivor_id=p.id)
        self.assertEqual(logs.count(), 1)
        log = logs.first()
        self.assertNotEqual(log.snapshot_json['before'], log.snapshot_json['after'])

        # v2 export/import remains backward compatible
        bundle = export_workspace_bundle(self.owner, timeline_ids=[self.tl.id])
        self.assertEqual(bundle['schema_version'], '2.0')
        importer = JsonEventImporter(user=self.owner)
        res = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res['ok'], res.get('errors'))


class StagingPreCommitHygieneTests(TestCase):
    def setUp(self):
        self.owner = User.objects.create_user(username='hygiene_owner', password='pw')
        self.tl = Timeline.objects.create(name='Hygiene Timeline', owner=self.owner)
        self.source = Source.objects.create(title='Archival Ledger', owner=self.owner)
        self.client.force_login(self.owner)

    def _create_batch(self, passages):
        from .staging import create_staging_batch
        return create_staging_batch(
            self.owner,
            {'source': {'title': self.source.title}, 'passages': passages},
            timeline_id=self.tl.id,
            source_id=self.source.id,
        )

    def test_inline_drawer_edits_persist_through_commit(self):
        from .staging import commit_batch
        batch = self._create_batch([
            {
                'passage_id': 'P1',
                'citation_detail': 'p. 10',
                'quote': 'Wyatt Earp met Doc Holliday at Oriental Saloon in 1881.',
                'relevance': 'high',
                'extractions': [
                    {
                        'record_type': 'location',
                        'payload': {'name': 'Oriental Saloon', 'location_type': 'saloon'},
                    },
                    {
                        'record_type': 'person',
                        'payload': {'name': 'Wyatt Earp', 'birth_date': '1848'},
                    },
                    {
                        'record_type': 'event',
                        'payload': {
                            'title': 'Initial Title',
                            'start_date': '1881',
                            'end_date': '1881',
                            'location': 'Oriental Saloon',
                            'participants': [{'name': 'Wyatt Earp'}],
                            'description': 'Initial desc',
                        },
                    },
                ],
            }
        ])
        loc_rec = batch.records.get(record_type='location')
        per_rec = batch.records.get(record_type='person')
        ev_rec = batch.records.get(record_type='event')

        # Inline edit Location
        r1 = self.client.patch(
            f'/api/staging/records/{loc_rec.id}/',
            data=json.dumps({
                'review_status': 'approved',
                'payload': {
                    'name': 'Oriental Saloon, Tombstone',
                    'parent_location': 'Tombstone, Arizona',
                    'location_type': 'building',
                    'description': 'Historic saloon',
                    'coordinates': '31.7129, -110.0676',
                    'sourced_notes': 'Located on Allen Street',
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(r1.status_code, 200)

        # Inline edit Person
        r2 = self.client.patch(
            f'/api/staging/records/{per_rec.id}/',
            data=json.dumps({
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {
                    'name': 'Wyatt Berry Stapp Earp',
                    'aliases': ['Wyatt Earp'],
                    'birth_date': '1848-03-19',
                    'birth_date_precision': 'exact',
                    'birth_date_granularity': 'day',
                    'death_date': '1929',
                    'death_date_precision': 'circa',
                    'death_date_granularity': 'year',
                    'description': 'Frontier lawman',
                    'notes': 'Served as deputy marshal',
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(r2.status_code, 200)

        # Inline edit Event
        r3 = self.client.patch(
            f'/api/staging/records/{ev_rec.id}/',
            data=json.dumps({
                'review_status': 'approved',
                'payload': {
                    'title': 'Meeting at Oriental Saloon',
                    'start_date': '1881-10',
                    'start_date_granularity': 'month',
                    'start_date_precision': 'circa',
                    'end_date': None,
                    'location': 'Oriental Saloon, Tombstone',
                    'participants': [{'name': 'Wyatt Berry Stapp Earp', 'role': 'deputy'}],
                    'description': 'Edited event description',
                    'notes': 'Event sourced note text',
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(r3.status_code, 200)

        batch.refresh_from_db()
        commit_batch(batch, self.owner)

        ev = TimelineEvent.objects.get(title='Meeting at Oriental Saloon')
        self.assertIsNone(ev.end_date)
        self.assertEqual(ev.start_date_granularity, 'month')
        self.assertEqual(ev.start_date_precision, 'circa')
        self.assertEqual(ev.description, 'Edited event description')
        self.assertEqual(ev.location.name, 'Oriental Saloon, Tombstone')
        self.assertEqual(ev.location.coordinates, '31.7129, -110.0676')
        self.assertTrue(SourcedNote.objects.filter(object_id=ev.id, text='Event sourced note text').exists())

        person = Person.objects.get(name='Wyatt Berry Stapp Earp')
        self.assertEqual(person.birth_date_granularity, 'day')
        self.assertEqual(person.death_date_precision, 'circa')
        self.assertTrue(PersonAlias.objects.filter(person=person, name='Wyatt Earp').exists())
        self.assertTrue(EventParticipant.objects.filter(event=ev, person=person, role='deputy').exists())
        self.assertTrue(SourcedNote.objects.filter(object_id=person.id, text='Served as deputy marshal').exists())

    def test_stage_a_validate_selection_catches_and_repairs_issues(self):
        records_payload = [
            {
                'id': 1,
                'record_type': 'location',
                'review_status': 'rejected',
                'track_as_record': True,
                'payload': {'name': 'Tombstone'},
            },
            {
                'id': 2,
                'record_type': 'event',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {
                    'title': 'Gunfight',
                    'start_date': '1881-10-26',
                    'start_date_granularity': 'year',  # mismatch
                    'end_date': '1881-10-26',  # point event duplicate
                    'location': 'Tombstone',
                },
            },
            {
                'id': 3,
                'record_type': 'person',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'name': 'Alice'},
            },
            {
                'id': 4,
                'record_type': 'person',
                'review_status': 'approved',
                'track_as_record': False,
                'payload': {'name': 'Bob'},
            },
            {
                'id': 5,
                'record_type': 'person',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'name': 'Carol'},
            },
            {
                'id': 6,
                'record_type': 'relationship',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'from_person': 'Alice', 'to_person': 'Bob', 'relationship_type': 'associate'},
            },
            {
                'id': 7,
                'record_type': 'relationship',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'from_person': 'Alice', 'to_person': 'Carol', 'relationship_type': 'spouse'},
            },
            {
                'id': 8,
                'record_type': 'relationship',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'from_person': 'Carol', 'to_person': 'Alice', 'relationship_type': 'spouse'},
            },
            {
                'id': 9,
                'record_type': 'relationship',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'from_person': 'Alice', 'to_person': 'Carol', 'relationship_type': 'parent'},
            },
            {
                'id': 10,
                'record_type': 'relationship',
                'review_status': 'approved',
                'track_as_record': True,
                'payload': {'from_person': 'Carol', 'to_person': 'Alice', 'relationship_type': 'child'},
            },
        ]
        resp = self.client.post(
            '/timeline/staging/validate-selection/',
            data=json.dumps({'records': records_payload}),
            content_type='application/json',
        )
        self.assertEqual(resp.status_code, 200)
        data = resp.json()
        titles = [f['title'] for f in data['findings']]
        self.assertIn('Unchecked location referenced by checked event', titles)
        self.assertIn('Relationship target is unchecked or Text-Only', titles)
        self.assertIn('Duplicate symmetric relationship', titles)
        self.assertIn('Redundant inverse relationship', titles)
        self.assertIn('Granularity mismatch on start date', titles)
        self.assertIn('Point event duplicates start_date into end_date', titles)

        repaired = {r['id']: r for r in data['repaired_records']}
        self.assertEqual(repaired[1]['review_status'], 'approved')
        self.assertEqual(repaired[2]['payload']['start_date_granularity'], 'day')
        self.assertIsNone(repaired[2]['payload']['end_date'])
        self.assertFalse(repaired[6]['track_as_record'])
        self.assertEqual(repaired[8]['review_status'], 'rejected')
        self.assertEqual(repaired[10]['review_status'], 'rejected')

    def test_stage_b_final_pass_review_and_fallback(self):
        from unittest import mock
        from django.test import override_settings
        records_payload = [
            {
                'id': 1,
                'record_type': 'event',
                'review_status': 'approved',
                'track_as_record': True,
                'verbatim_quote': 'He arrived in town about 1880.',
                'payload': {
                    'title': 'Arrival',
                    'start_date': '1880',
                    'start_date_precision': 'exact',
                    'start_date_granularity': 'year',
                    'end_date': '1880',
                },
            }
        ]
        # 1. Deterministic fallback when no API key is configured
        with override_settings(GEMINI_API_KEY=''):
            resp_fb = self.client.post(
                '/timeline/staging/final-pass-review/',
                data=json.dumps({'records': records_payload}),
                content_type='application/json',
            )
        self.assertEqual(resp_fb.status_code, 200)
        fb_data = resp_fb.json()
        self.assertFalse(fb_data['llm_executed'])
        self.assertIn('No Gemini API key', fb_data['fallback_reason'])
        self.assertGreaterEqual(len(fb_data['python_findings']), 1)
        self.assertIn('Point event duplicates start_date into end_date', [f['title'] for f in fb_data['python_findings']])

        # 2. Mocked Gemini returning precision mismatch + dispute finding without leaking api_key
        fake_llm_resp = {
            'findings': [
                {
                    'record_id': 1,
                    'category': 'precision_mismatch',
                    'severity': 'warning',
                    'safe_auto_fix': True,
                    'title': 'Precision should be circa',
                    'message': 'Quote says "about 1880", so precision should be circa.',
                    'fix_label': 'Set circa',
                    'patch': {
                        'record_id': 1,
                        'action': 'update_payload',
                        'payload_updates': {'start_date_precision': 'circa'},
                        'record_updates': {},
                    },
                },
                {
                    'record_id': 1,
                    'category': 'alias_or_dispute',
                    'severity': 'info',
                    'safe_auto_fix': False,
                    'title': 'Competing arrival year',
                    'message': 'Another source cites 1879.',
                    'fix_label': 'Log DisputedFact',
                    'patch': {
                        'record_id': 1,
                        'action': 'add_dispute',
                        'payload_updates': {},
                        'record_updates': {},
                        'dispute': {
                            'field_name': 'start_date',
                            'claim_label': 'Alternative account',
                            'alternative_value': '1879',
                        },
                    },
                },
            ]
        }
        with mock.patch('timeline.staging._call_gemini_json', return_value=(fake_llm_resp, {'total_tokens': 120, 'estimated_cost_usd': 0.0001})):
            resp_ai = self.client.post(
                '/timeline/staging/final-pass-review/',
                data=json.dumps({'records': records_payload, 'api_key': 'secret-byok-key-123', 'model': 'gemini-3.5-flash-lite'}),
                content_type='application/json',
            )
        self.assertEqual(resp_ai.status_code, 200)
        ai_data = resp_ai.json()
        self.assertTrue(ai_data['llm_executed'])
        self.assertEqual(len(ai_data['ai_findings']), 2)
        self.assertNotIn('secret-byok-key-123', json.dumps(ai_data))

    def test_modal_html_contains_final_pass_controls(self):
        resp = self.client.get('/')
        self.assertEqual(resp.status_code, 200)
        html = resp.content.decode('utf-8')
        self.assertIn('id="m-stg-final-pass-btn"', html)
        self.assertIn('id="m-stg-final-pass-panel"', html)


class ConsolidatedStagingImportMergeTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='consolidated_editor', password='pw')
        self.collab = User.objects.create_user(username='consolidated_collab', password='pw')
        self.tl = Timeline.objects.create(
            name='Consolidated Test Timeline',
            owner=self.user,
            default_window_start='1875-01-01',
            default_window_end='1890-12-31',
        )
        TimelineCollaborator.objects.create(timeline=self.tl, user=self.collab, role='editor')
        self.src = Source.objects.create(title='Consolidated Ledger', owner=self.user)

    def test_distinct_dated_relationship_phases_inverse_sync_and_untracked_participant(self):
        from .models import PersonRelationship
        from .staging import commit_batch, create_staging_batch

        raw = {
            'title': 'Dated Phases & Untracked Mentions',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 10',
                    'quote': 'Alice and Bob were business partners in 1879, then rivals in 1882. Bystander Pete watched.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'track_as_record': True, 'payload': {'name': 'Alice Vance'}},
                        {'record_type': 'person', 'track_as_record': True, 'payload': {'name': 'Bob Mercer'}},
                        {'record_type': 'person', 'track_as_record': False, 'payload': {'name': 'Bystander Pete'}},
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Alice Vance',
                                'to_person': 'Bob Mercer',
                                'relationship_type': 'business_partner',
                                'start_date': '1879',
                                'notes': 'Joint freight venture.',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Alice Vance',
                                'to_person': 'Bob Mercer',
                                'relationship_type': 'business_partner',
                                'start_date': '1884',
                                'notes': 'Second partnership.',
                            },
                        },
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Alice Vance',
                                'to_person': 'Bob Mercer',
                                'relationship_type': 'rival',
                                'start_date': '1882',
                                'notes': 'Mining claim dispute.',
                            },
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Freight Hearing',
                                'start_date': '1882-05-01',
                                'participants': [
                                    {'name': 'Alice Vance', 'role': 'Claimant'},
                                    {'name': 'Bystander Pete', 'role': 'Onlooker'},
                                ],
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.src.id)
        rel_recs = list(batch.records.filter(record_type='relationship'))
        self.assertEqual(len(rel_recs), 3)

        commit_batch(batch, self.user)

        alice = Person.objects.get(name='Alice Vance')
        bob = Person.objects.get(name='Bob Mercer')
        self.assertFalse(Person.objects.filter(name='Bystander Pete').exists())

        forward_rels = PersonRelationship.objects.filter(from_person=alice, to_person=bob).order_by('start_date_jdn')
        self.assertEqual(forward_rels.count(), 3)
        inverse_rels = PersonRelationship.objects.filter(from_person=bob, to_person=alice).order_by('start_date_jdn')
        self.assertEqual(inverse_rels.count(), 3)
        for inv in inverse_rels:
            self.assertEqual(inv.source_id, self.src.id)
            self.assertEqual(inv.citation_detail, 'p. 10')
            self.assertEqual(inv.start_date_granularity, 'year')
            self.assertEqual(inv.start_date_precision, 'circa')

        ev = TimelineEvent.objects.get(title='Freight Hearing')
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        mention_notes = SourcedNote.objects.filter(content_type=ev_ct, object_id=ev.pk, label='Mentioned Figures')
        self.assertEqual(mention_notes.count(), 1)
        self.assertIn('Bystander Pete (Onlooker)', mention_notes.first().text)

    def test_event_end_location_and_is_approximate_route_staging_edit_and_commit(self):
        from .staging import commit_batch, create_staging_batch, update_staged_record

        raw = {
            'title': 'Route Edit Test',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 4',
                    'quote': 'They rode from Dodge City to Tombstone.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'location', 'payload': {'name': 'Dodge City'}},
                        {'record_type': 'location', 'payload': {'name': 'Tombstone'}},
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Westward Ride',
                                'start_date': '1880-06-01',
                                'location': 'Dodge City',
                            },
                        },
                    ],
                }
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.src.id)
        ev_rec = batch.records.get(record_type='event')

        update_staged_record(
            ev_rec,
            self.user,
            {
                'payload': {
                    **ev_rec.payload,
                    'end_location': 'Tombstone',
                    'is_approximate_route': False,
                }
            },
        )
        ev_rec.refresh_from_db()
        self.assertEqual(ev_rec.payload['end_location'], 'Tombstone')
        self.assertFalse(ev_rec.payload['is_approximate_route'])

        commit_batch(batch, self.user)
        ev = TimelineEvent.objects.get(title='Westward Ride')
        self.assertEqual(ev.location.name, 'Dodge City')
        self.assertEqual(ev.end_location.name, 'Tombstone')
        self.assertFalse(ev.is_approximate_route)

    def test_cross_passage_dispute_and_sourced_note_resolution_and_batch_prefetch(self):
        from .staging import _build_passage_nesting_map, create_staging_batch

        raw = {
            'title': 'Cross-Passage Nesting',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 1',
                    'quote': 'Clara Barton and Henry Dunant formed a partnership in 1864.',
                    'relevance': 'high',
                    'extractions': [
                        {'record_type': 'person', 'payload': {'name': 'Clara Barton'}},
                        {'record_type': 'person', 'payload': {'name': 'Henry Dunant'}},
                        {
                            'record_type': 'relationship',
                            'payload': {
                                'from_person': 'Clara Barton',
                                'to_person': 'Henry Dunant',
                                'relationship_type': 'ally',
                                'start_date': '1864',
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P2',
                    'citation_detail': 'p. 2',
                    'quote': 'Clara Barton wrote to Henry Dunant regarding relief supplies.',
                    'relevance': 'medium',
                    'extractions': [
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'note_type': 'fact',
                                'label': 'Correspondence note',
                                'text': 'Clara Barton wrote to Henry Dunant regarding relief supplies.',
                            },
                        },
                    ],
                },
                {
                    'passage_id': 'P3',
                    'citation_detail': 'p. 3',
                    'quote': 'Later letters dispute whether Clara Barton and Henry Dunant met in 1864 or 1865.',
                    'relevance': 'medium',
                    'extractions': [
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'field_name': 'start_date',
                                'claim_label': 'Year of alliance',
                                'alternative_value': '1865',
                                'notes': 'Clara Barton and Henry Dunant alliance date.',
                            },
                        },
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.src.id)
        recs = list(batch.records.select_related('passage').order_by('order', 'id'))
        dispute_rec = next(r for r in recs if r.record_type == 'dispute')
        note_rec = next(r for r in recs if r.record_type == 'sourced_note')
        rel_rec = next(r for r in recs if r.record_type == 'relationship')

        self.assertEqual(dispute_rec.payload.get('target_name'), 'Clara Barton')
        self.assertEqual(note_rec.payload.get('target_name'), 'Clara Barton')

        parent_by_child, _ = _build_passage_nesting_map(recs)
        self.assertEqual(parent_by_child.get(dispute_rec.id).id, rel_rec.id)
        self.assertIn(parent_by_child.get(note_rec.id).record_type, ('person', 'relationship'))

        self.client.force_login(self.user)
        resp = self.client.get(f'/api/staging/batches/{batch.id}/')
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()['batch']['timeline_window_start'], '1875-01-01')

    def test_coarse_placeholder_granularity_and_year_only_normalization(self):
        from .ingestion_normalizer import _normalize_date_value
        from .staging import _expected_granularity_for_iso

        # Placeholder YYYY-01-01 with coarse granularity must be flagged
        self.assertEqual(_expected_granularity_for_iso('1881-01-01', 'year'), 'day')
        self.assertEqual(_expected_granularity_for_iso('1880-01-01', 'decade'), 'day')
        # Valid Jan 1 historical date with day granularity passes cleanly
        self.assertIsNone(_expected_granularity_for_iso('1881-01-01', 'day'))

        # Year-only normalization must not fabricate -01-01
        clean_out, jdn, prec, gran, _ = _normalize_date_value(
            '1881-01-01',
            raw_granularity='year',
            date_text='1881',
        )
        self.assertEqual(clean_out, '1881')
        self.assertEqual(gran, 'year')
        self.assertEqual(prec, 'circa')
        self.assertIsNotNone(jdn)

        clean_bce, bce_jdn, bce_prec, bce_gran, _ = _normalize_date_value('44 BCE')
        self.assertEqual(clean_bce, '44 BCE')
        self.assertEqual(bce_gran, 'year')
        self.assertEqual(bce_prec, 'circa')
        self.assertIsNotNone(bce_jdn)

    def test_json_importer_accessible_relationships_and_sourced_note_dedup(self):
        from .importers.json_importer import JsonEventImporter
        from .models import PersonRelationship

        p_owner = Person.objects.create(name='Shared Figure A', owner=self.user)
        p_collab = Person.objects.create(name='Shared Figure B', owner=self.collab)
        ev_owner = TimelineEvent.objects.create(title='Shared Summit', start_date='1881-01-01', owner=self.user)
        ev_owner.timelines.add(self.tl)
        TimelineEvent.objects.create(title='Collab Summit', start_date='1882-01-01', owner=self.collab).timelines.add(self.tl)
        EventParticipant.objects.create(event=ev_owner, person=p_owner)
        EventParticipant.objects.create(event=ev_owner, person=p_collab)

        importer = JsonEventImporter(user=self.collab)
        importer._import_relationships([
            {
                'from_person_name': 'Shared Figure A',
                'to_person_name': 'Shared Figure B',
                'relationship_type': 'ally',
                'start_date': '1881',
                'start_date_granularity': 'year',
                'start_date_precision': 'circa',
            }
        ])
        self.assertTrue(
            PersonRelationship.objects.filter(
                from_person=p_owner,
                to_person=p_collab,
                relationship_type='ally',
            ).exists()
        )

        # Distinct note_type/label with null source must not collide in v2 import_bundle
        bundle = {
            'schema_version': '2.0',
            'events': [
                {
                    'export_uid': 'event:1',
                    'title': 'Collab Summit',
                    'start_date': '1882-01-01',
                    'sourced_notes': [
                        {'export_uid': 'sn:1', 'note_type': 'fact', 'label': 'Label A', 'text': 'Same quote text'},
                        {'export_uid': 'sn:2', 'note_type': 'quote', 'label': 'Label B', 'text': 'Same quote text'},
                    ],
                }
            ],
        }
        res = importer.import_bundle(bundle, mode='commit')
        self.assertTrue(res.get('ok'), res)
        ev_c = TimelineEvent.objects.get(title='Collab Summit', owner=self.collab)
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        self.assertEqual(SourcedNote.objects.filter(content_type=ev_ct, object_id=ev_c.pk).count(), 2)

    def test_merge_audit_before_after_snapshots_and_shared_alias_scoring(self):
        from .dates import parse_historical_date
        from .duplicates import _preload_person_metadata, _score_person_pair
        from .merge import execute_merge

        surv = Person.objects.create(name='William Bonney', owner=self.user)
        abs_p = Person.objects.create(
            name='Henry McCarty',
            description='Known in Lincoln County.',
            owner=self.user,
        )
        PersonAlias.objects.create(person=surv, name='Billy the Kid', alias_type='nickname')
        PersonAlias.objects.create(person=abs_p, name='Billy the Kid', alias_type='nickname')

        meta = _preload_person_metadata([surv, abs_p])
        scored = _score_person_pair(surv, abs_p, meta)
        self.assertIsNotNone(scored)
        _, _, reasons = scored
        self.assertTrue(any("Shared alias 'Billy the Kid'" in r for r in reasons))

        # Conflicting exact birth years still exclude
        surv.set_historical_date('birth_date', parse_historical_date('1859-11-23')[0])
        surv.birth_date_precision = 'exact'
        surv.save()
        abs_p.set_historical_date('birth_date', parse_historical_date('1870-01-01')[0])
        abs_p.birth_date_precision = 'exact'
        abs_p.save()
        self.assertIsNone(_score_person_pair(surv, abs_p, meta))

        abs_p.set_historical_date('birth_date', None)
        abs_p.save()
        _, audit = execute_merge('person', surv, abs_p, user=self.user)
        self.assertIn('before', audit.snapshot_json)
        self.assertIn('after', audit.snapshot_json)
        self.assertEqual(audit.snapshot_json['before']['description'], '')
        self.assertEqual(audit.snapshot_json['after']['description'], 'Known in Lincoln County.')


class StagingParityAndHistoriographicalLabelTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username='parity_researcher', password='pw')
        self.other_user = User.objects.create_user(username='parity_other', password='pw')
        self.tl = Timeline.objects.create(name='Parity Timeline', owner=self.user)
        self.source = Source.objects.create(
            title='Primary County Ledger',
            source_tier='primary',
            owner=self.user,
        )
        self.client.force_login(self.user)

    def test_inline_editing_staged_dispute_and_sourced_note_standalone_and_nested(self):
        from .staging import commit_batch, create_staging_batch, update_staged_record

        raw = {
            'title': 'Dispute and Note Inline Edit Batch',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 14',
                    'quote': 'Witnesses disagreed on who fired first at the corral.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'event',
                            'name_or_title': 'Corral Confrontation',
                            'payload': {
                                'title': 'Corral Confrontation',
                                'start_date': '1881-10-26',
                                'end_date': '1881-10-26',  # point event duplicate must normalize to None
                            },
                        },
                        {
                            'record_type': 'dispute',
                            'payload': {
                                'target_type': 'event',
                                'target_name': 'Corral Confrontation',
                                'field_name': 'claim',
                                'claim_label': 'Initial claim',
                                'alternative_value': 'Initial value',
                                'notes': 'Initial note',
                            },
                        },
                        {
                            'record_type': 'sourced_note',
                            'payload': {
                                'target_type': 'event',
                                'target_name': 'Corral Confrontation',
                                'note_type': 'fact',
                                'label': 'Initial Label',
                                'date_context': '1881',
                                'text': 'Initial sourced note text.',
                            },
                        },
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.source.id)
        ev_rec = batch.records.get(record_type='event')
        disp_rec = batch.records.get(record_type='dispute')
        note_rec = batch.records.get(record_type='sourced_note')

        # Point event invariant: duplicate end_date normalized to None
        self.assertIsNone(ev_rec.payload['end_date'])

        # Inline PATCH edit via API for dispute and sourced_note
        resp_disp = self.client.patch(
            reverse('staging_record_patch_json', args=[disp_rec.id]),
            data=json.dumps({
                'payload': {
                    **disp_rec.payload,
                    'field_name': 'description',
                    'claim_label': 'Who Fired First',
                    'alternative_value': 'Billy Claiborne claimed McLaury fired first.',
                    'notes': 'Coroner inquest testimony.',
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_disp.status_code, 200)
        disp_rec.refresh_from_db()
        self.assertEqual(disp_rec.payload['field_name'], 'description')
        self.assertEqual(disp_rec.payload['claim_label'], 'Who Fired First')
        self.assertEqual(disp_rec.payload['alternative_value'], 'Billy Claiborne claimed McLaury fired first.')

        resp_note = self.client.patch(
            reverse('staging_record_patch_json', args=[note_rec.id]),
            data=json.dumps({
                'reviewer_notes': 'Verified against page 14 scan.',
                'payload': {
                    **note_rec.payload,
                    'note_type': 'note',
                    'label': 'Eyewitness Account',
                    'date_context': 'Oct 26, 1881',
                    'text': 'Updated eyewitness analysis note.',
                },
            }),
            content_type='application/json',
        )
        self.assertEqual(resp_note.status_code, 200)
        note_rec.refresh_from_db()
        self.assertEqual(note_rec.payload['note_type'], 'note')
        self.assertEqual(note_rec.payload['label'], 'Eyewitness Account')
        self.assertEqual(note_rec.reviewer_notes, 'Verified against page 14 scan.')

        # Parent-ignored cascade: rejecting parent event rejects nested dispute & sourced_note
        update_staged_record(ev_rec, self.user, {'review_status': 'rejected'})
        disp_rec.refresh_from_db()
        note_rec.refresh_from_db()
        self.assertEqual(disp_rec.review_status, 'rejected')
        self.assertEqual(note_rec.review_status, 'rejected')
        with self.assertRaises(ValueError):
            update_staged_record(disp_rec, self.user, {'review_status': 'approved'})

        # Re-approving parent event restores nested children
        update_staged_record(ev_rec, self.user, {'review_status': 'approved'})
        disp_rec.refresh_from_db()
        note_rec.refresh_from_db()
        self.assertEqual(disp_rec.review_status, 'approved')
        self.assertEqual(note_rec.review_status, 'approved')

        # Commit and verify edited values landed on canonical models
        commit_batch(batch, self.user)
        ev = TimelineEvent.objects.get(title='Corral Confrontation')
        self.assertIsNone(ev.end_date)
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        df = DisputedFact.objects.get(content_type=ev_ct, object_id=ev.pk)
        self.assertEqual(df.field_name, 'description')
        self.assertEqual(df.claim_label, 'Who Fired First')
        self.assertEqual(df.alternative_value, 'Billy Claiborne claimed McLaury fired first.')
        sn = SourcedNote.objects.get(content_type=ev_ct, object_id=ev.pk, label='Eyewitness Account')
        self.assertEqual(sn.note_type, 'note')
        self.assertEqual(sn.date_context, 'Oct 26, 1881')
        self.assertEqual(sn.text, 'Updated eyewitness analysis note.')
        self.assertIsNotNone(sn.staged_passage)
        self.assertEqual(sn.passage_meta.get('passage_id'), 'P1')

    def test_event_person_location_staging_drawer_parity_and_commit(self):
        from .staging import commit_batch, create_staging_batch, update_staged_record

        raw = {
            'title': 'Model Parity Batch',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 22',
                    'quote': 'Virgil Earp led the afternoon patrol during the 1880s boom.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'location',
                            'payload': {
                                'name': 'Tombstone, Arizona Territory',
                                'established_date': '1879',
                                'ceased_date': '1880s',
                                'description': 'Silver mining boomtown.',
                            },
                        },
                        {
                            'record_type': 'person',
                            'payload': {
                                'name': 'Virgil Earp',
                                'gender': 'male',
                                'burial_location': 'Riverview Cemetery, Portland, OR',
                                'wikipedia_url': 'https://en.wikipedia.org/wiki/Virgil_Earp',
                                'aliases': [
                                    {'name': 'Virge', 'alias_type': 'nickname', 'is_moniker': True},
                                    {'name': 'Virgil Walter Earp', 'alias_type': 'birth_name'},
                                ],
                            },
                        },
                        # Child event appears BEFORE parent event to verify 2nd-pass parent resolution
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Afternoon Patrol',
                                'parent_event': 'Tombstone Patrol Campaign',
                                'start_date': '1881-10-26',
                                'start_time': '14:30',
                                'end_time': '15:00',
                                'day_order': 2,
                                'is_era_band': False,
                                'location': 'Tombstone, Arizona Territory',
                                'quote_snippets': ['Led the afternoon patrol.', 'Checked Fremont Street.'],
                                'quote_snippet_attachments': [True, False],
                            },
                        },
                        {
                            'record_type': 'event',
                            'payload': {
                                'title': 'Tombstone Patrol Campaign',
                                'start_date': '1881',
                                'end_date': '1882',
                                'is_era_band': True,
                                'location': 'Tombstone, Arizona Territory',
                            },
                        },
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.source.id)
        loc_rec = batch.records.get(record_type='location')
        self.assertEqual(loc_rec.payload['established_date_granularity'], 'year')
        self.assertNotEqual(loc_rec.payload['established_date_precision'], 'exact')
        self.assertEqual(loc_rec.payload['ceased_date_granularity'], 'decade')
        self.assertEqual(loc_rec.payload['ceased_date_precision'], 'decade')

        # Test updating event fields via PATCH (e.g. changing day_order)
        child_rec = batch.records.get(record_type='event', payload__title='Afternoon Patrol')
        update_staged_record(child_rec, self.user, {
            'payload': {**child_rec.payload, 'day_order': 3},
        })

        commit_batch(batch, self.user)

        loc = Location.objects.get(name='Tombstone, Arizona Territory')
        self.assertEqual(loc.established_date_granularity, 'year')
        self.assertNotEqual(loc.established_date_precision, 'exact')
        self.assertEqual(loc.ceased_date_granularity, 'decade')

        virgil = Person.objects.get(name='Virgil Earp')
        self.assertEqual(virgil.gender, 'male')
        self.assertEqual(virgil.burial_location, 'Riverview Cemetery, Portland, OR')
        self.assertEqual(virgil.wikipedia_url, 'https://en.wikipedia.org/wiki/Virgil_Earp')
        self.assertTrue(PersonAlias.objects.filter(person=virgil, name='Virge', alias_type='nickname').exists())
        self.assertTrue(PersonAlias.objects.filter(person=virgil, name='Virgil Walter Earp', alias_type='birth_name').exists())

        parent_ev = TimelineEvent.objects.get(title='Tombstone Patrol Campaign')
        child_ev = TimelineEvent.objects.get(title='Afternoon Patrol')
        self.assertTrue(parent_ev.is_era_band)
        self.assertEqual(child_ev.parent_id, parent_ev.id)
        self.assertEqual(child_ev.start_time.strftime('%H:%M'), '14:30')
        self.assertEqual(child_ev.end_time.strftime('%H:%M'), '15:00')
        self.assertEqual(child_ev.day_order, 3)
        self.assertIsNone(child_ev.end_date)

        # Only the checked quote_snippet should be attached as SourcedNote
        ev_ct = ContentType.objects.get_for_model(TimelineEvent)
        child_notes = SourcedNote.objects.filter(content_type=ev_ct, object_id=child_ev.pk)
        self.assertEqual(child_notes.count(), 1)
        self.assertEqual(child_notes.first().text, 'Led the afternoon patrol.')

    def test_historiographical_labels_and_conflict_routing(self):
        from .staging import commit_batch, create_staging_batch

        existing_p = Person.objects.create(
            name='Morgan Earp',
            birth_date='1851-04-24',
            birth_date_precision='exact',
            birth_date_granularity='day',
            owner=self.user,
        )
        raw = {
            'title': 'Historiographical Labels Batch',
            'passages': [
                {
                    'passage_id': 'P1',
                    'citation_detail': 'p. 9',
                    'quote': 'Morgan Earp was born in 1852 according to the county register.',
                    'relevance': 'high',
                    'extractions': [
                        {
                            'record_type': 'person',
                            'payload': {
                                'name': 'Morgan Earp',
                                'birth_date': '1852',
                            },
                        },
                    ],
                },
            ],
        }
        batch = create_staging_batch(self.user, raw, timeline_id=self.tl.id, source_id=self.source.id)
        p_rec = batch.records.get(record_type='person')
        p_rec.matched_entity_id = existing_p.id
        p_rec.save(update_fields=['matched_entity_id'])

        commit_batch(batch, self.user)

        p_ct = ContentType.objects.get_for_model(Person)
        notes = SourcedNote.objects.filter(content_type=p_ct, object_id=existing_p.pk)
        self.assertTrue(notes.filter(label='Biographical Mention').exists())
        self.assertFalse(notes.filter(label__startswith='Staged ').exists())

        disputes = DisputedFact.objects.filter(content_type=p_ct, object_id=existing_p.pk, field_name='birth_date')
        self.assertEqual(disputes.count(), 1)
        self.assertEqual(disputes.first().claim_label, 'Competing Account')


class MapUserLocationViewTests(TestCase):
    """Ensure the main map view renders the My Location control and privacy notice."""

    def test_index_renders_locate_control_and_privacy_modal(self):
        response = self.client.get('/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="m-map-locate-btn"')
        self.assertContains(response, 'id="m-locate-privacy-modal"')
        self.assertContains(response, 'Your location is never sent to, stored by, or used by TimeWrit.')
        self.assertContains(response, 'just for your benefit')




