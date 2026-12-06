import json
import io
from typing import List, Dict, Any, Tuple
from ..models import (
    TimelineEvent, EventParticipant, Location, Person, PersonAlias, Tag, Story, StoryEvent, 
    Timeline, Source, PersonRelationship, LocationAlias, 
    Attachment, EventImage, DisputedFact, SourcedNote, EntityCitation,
    ResearchQuestion, MergeAuditLog
)
from ..dates import parse_historical_date
from django.db import transaction
from django.utils.dateparse import parse_date, parse_time
from django.contrib.contenttypes.models import ContentType

class JsonEventImporter:
    """
    Advanced Multi-Stage Importer for Timewrit Deep Archives (v4.0).
    Ensures structural integrity by processing hierarchical and linked entities
    in dependency order before events.
    """
    def __init__(self, user=None):
        self.user = user
        from collections import defaultdict
        self.stats = defaultdict(int)

    def parse(self, file_obj) -> Dict[str, Any]:
        if isinstance(file_obj, bytes):
            content = file_obj.decode('utf-8')
        elif hasattr(file_obj, 'read'):
            content = file_obj.read()
            if isinstance(content, bytes):
                content = content.decode('utf-8')
        else:
            content = file_obj
        return json.loads(content)

    def import_data(self, file_obj) -> Tuple[int, List[str]]:
        parsed_data = self.parse(file_obj)
        errors = []
        created_count = 0

        # Detection logic
        is_deep_archive = False
        if isinstance(parsed_data, dict):
            if parsed_data.get('type') == 'deep-archive' or parsed_data.get('version') == '4.0':
                is_deep_archive = True
        
        if not is_deep_archive:
            # Fallback to legacy event-centric import
            return self._legacy_import(parsed_data)

        entities = parsed_data.get('entities', {})
        
        try:
            with transaction.atomic():
                # 1. Base Entities (No FK dependencies)
                self._import_tags(entities.get('tags', []))
                self._import_sources(entities.get('sources', []))
                
                # 2. Hierarchical Infrastructure (Parent links)
                self._import_locations(entities.get('locations', []))
                self._import_timelines(entities.get('timelines', []))
                
                # 3. People & Stories
                self._import_people(entities.get('people', []))
                self._import_stories(entities.get('stories', []))
                
                # 4. Connecting People (Relationships)
                self._import_relationships(entities.get('relationships', []))
                
                # 5. Events (The Final Graph)
                created_count, event_errors = self._import_events(entities.get('events', []))
                errors.extend(event_errors)

                # 6. Generic Relations (Disputed Facts, Research Questions, etc.)
                self._import_generic_relations(entities)

                # 7. Merge Audit Logs
                self._import_merge_audit_logs(entities.get('merge_audit_logs', []))
            
        except Exception as e:
            errors.append(f"Critical error during deep import: {str(e)}")

        summary = ", ".join([f"{count} {key.capitalize()}" for key, count in self.stats.items()])
        return created_count, errors if errors else [f"Imported: {summary}"]

    def _import_tags(self, tags: List[Dict]):
        for t in tags:
            tag, created = Tag.objects.update_or_create(
                name=t['name'],
                defaults={
                    'color': t.get('color', '#3B82F6'),
                    'researcher_notes': t.get('researcher_notes', ''),
                    'needs_research': t.get('needs_research', False)
                }
            )
            self.stats['tags'] += 1

    @staticmethod
    def _safe_relative_image(data: Dict[str, Any]):
        """Return only a relative storage path, never an http(s) signed URL."""
        path = data.get('image_path')
        if path and not str(path).startswith(('http://', 'https://')):
            return path
        return None

    def _import_sources(self, sources: List[Dict]):
        created = {}
        for s_data in sources:
            source, _ = Source.objects.update_or_create(
                title=s_data['title'],
                owner=self.user,
                defaults={
                    'source_tier': s_data.get('source_tier', 'unspecified'),
                    'author': s_data.get('author', ''),
                    'publication_date': s_data.get('publication_date'),
                    'archive_reference': s_data.get('archive_reference'),
                    'original_date_precision': s_data.get('original_date_precision') or 'exact',
                    'original_date_granularity': s_data.get('original_date_granularity') or 'day',
                    'url': s_data.get('url'),
                    'needs_research': s_data.get('needs_research', False),
                    'is_private': s_data.get('is_private', False),
                }
            )
            orig_raw = s_data.get('original_date')
            if orig_raw:
                orig_jdn, _ = parse_historical_date(orig_raw)
                if orig_jdn is not None:
                    source.set_historical_date('original_date', orig_jdn)
                    source.save(update_fields=['original_date', 'original_date_jdn'])
            created[s_data['title']] = source
            self.stats['sources'] += 1
        
        # Resolve parents
        for s_data in sources:
            if s_data.get('parent_title'):
                parent = created.get(s_data['parent_title'])
                if parent:
                    Source.objects.filter(pk=created[s_data['title']].pk).update(parent=parent)

    def _import_locations(self, locations: List[Dict]):
        # Recursive-style parent resolution
        created = {}
        
        def _get_or_create_loc(loc_data):
            name = loc_data['name']
            if name in created:
                return created[name]
            
            parent = None
            if loc_data.get('parent_name'):
                # Find parent data in the full list
                parent_data = next((l for l in locations if l['name'] == loc_data['parent_name']), None)
                if parent_data:
                    parent = _get_or_create_loc(parent_data)
            
            loc, _ = Location.objects.update_or_create(
                name=name,
                parent=parent,
                owner=self.user,
                defaults={
                    'coordinates': loc_data.get('coordinates'),
                    'description': loc_data.get('description', ''),
                    'image': self._safe_relative_image(loc_data),
                    'link': loc_data.get('link'),
                    'wikipedia_url': loc_data.get('wikipedia_url'),
                    'established_date': parse_date(loc_data['established_date']) if loc_data.get('established_date') else None,
                    'established_date_precision': loc_data.get('established_date_precision', 'exact'),
                    'established_date_granularity': loc_data.get('established_date_granularity', 'day'),
                    'ceased_date': parse_date(loc_data['ceased_date']) if loc_data.get('ceased_date') else None,
                    'ceased_date_precision': loc_data.get('ceased_date_precision', 'exact'),
                    'ceased_date_granularity': loc_data.get('ceased_date_granularity', 'day'),
                    'needs_research': loc_data.get('needs_research', False),
                    'is_private': loc_data.get('is_private', False),
                }
            )
            self.stats['locations'] += 1
            
            # Import Aliases
            for alias_data in loc_data.get('aliases', []):
                LocationAlias.objects.get_or_create(
                    location=loc,
                    name=alias_data['name'],
                    defaults={
                        'valid_from': parse_date(alias_data['valid_from']) if alias_data.get('valid_from') else None,
                        'valid_to': parse_date(alias_data['valid_to']) if alias_data.get('valid_to') else None,
                    }
                )
            
            created[name] = loc
            return loc

        for l in locations:
            _get_or_create_loc(l)

    def _import_timelines(self, timelines: List[Dict]):
        created = {}
        def _get_or_create_tl(tl_data):
            name = tl_data['name']
            if name in created: return created[name]
            parent_obj = None
            if tl_data.get('parent_name'):
                p_data = next((t for t in timelines if t['name'] == tl_data['parent_name']), None)
                if p_data: parent_obj = _get_or_create_tl(p_data)
            
            tl, _ = Timeline.objects.update_or_create(
                name=name,
                owner=self.user,
                defaults={
                    'parent': parent_obj,
                    'description': tl_data.get('description', ''),
                    'map_basemap': tl_data.get('map_basemap', 'default') or 'default',
                    'calendar_config': tl_data.get('calendar_config', {}) or {},
                    'default_window_start': tl_data.get('default_window_start', '') or '',
                    'default_window_end': tl_data.get('default_window_end', '') or '',
                    'is_default': tl_data.get('is_default', False),
                    'needs_research': tl_data.get('needs_research', False),
                    'is_private': tl_data.get('is_private', False),
                }
            )
            created[name] = tl
            self.stats['timelines'] += 1
            return tl
        for t in timelines: _get_or_create_tl(t)

    def _import_people(self, people: List[Dict]):
        for p in people:
            person, _ = Person.objects.update_or_create(
                name=p['name'],
                disambiguation=p.get('disambiguation'),
                owner=self.user,
                defaults={
                    'gender': p.get('gender', 'unknown'),
                    'gender_custom': p.get('gender_custom'),
                    'description': p.get('description', ''),
                    'image': self._safe_relative_image(p),
                    'link': p.get('link'),
                    'wikipedia_url': p.get('wikipedia_url'),
                    'birth_date': parse_date(p['birth_date']) if p.get('birth_date') else None,
                    'birth_date_precision': p.get('birth_date_precision', 'exact'),
                    'birth_date_granularity': p.get('birth_date_granularity', 'day'),
                    'death_date': parse_date(p['death_date']) if p.get('death_date') else None,
                    'death_date_precision': p.get('death_date_precision', 'exact'),
                    'death_date_granularity': p.get('death_date_granularity', 'day'),
                    'burial_location': p.get('burial_location'),
                    'needs_research': p.get('needs_research', False),
                    'is_private': p.get('is_private', False),
                }
            )
            for alias_data in p.get('aliases', []):
                if not isinstance(alias_data, dict) or not alias_data.get('name'):
                    continue
                alias_obj, _ = PersonAlias.objects.get_or_create(
                    person=person,
                    name=alias_data['name'],
                    defaults={
                        'alias_type': alias_data.get('alias_type') or 'other',
                    }
                )
                alias_obj.alias_type = alias_data.get('alias_type') or alias_obj.alias_type or 'other'
                vf_jdn = parse_historical_date(alias_data.get('valid_from'))[0] if alias_data.get('valid_from') else None
                vt_jdn = parse_historical_date(alias_data.get('valid_to'))[0] if alias_data.get('valid_to') else None
                alias_obj.set_historical_date('valid_from', vf_jdn)
                alias_obj.set_historical_date('valid_to', vt_jdn)
                alias_obj.save()
            self.stats['people'] += 1

    def _import_stories(self, stories: List[Dict]):
        for s in stories:
            Story.objects.update_or_create(
                title=s.get('title') or s.get('story_title'),
                owner=self.user,
                defaults={
                    'subtitle': s.get('subtitle'),
                    'description': s.get('description', ''),
                    'conclusion': s.get('conclusion'),
                    'color': s.get('color', '#8B5CF6'),
                    'needs_research': s.get('needs_research', False),
                    'is_private': s.get('is_private', False),
                }
            )
            self.stats['stories'] += 1

    def _import_relationships(self, rels: List[Dict]):
        for r in rels:
            from_p = Person.objects.filter(name=r['from_person_name'], owner=self.user).first()
            to_p = Person.objects.filter(name=r['to_person_name'], owner=self.user).first()
            if from_p and to_p:
                rel_src = None
                if r.get('source_title'):
                    rel_src = Source.objects.filter(title=r['source_title'], owner=self.user).first()
                PersonRelationship.objects.update_or_create(
                    from_person=from_p,
                    to_person=to_p,
                    relationship_type=r.get('type') or r.get('relationship_type'),
                    defaults={
                        'start_date': parse_date(r['start_date']) if r.get('start_date') else None,
                        'start_date_precision': r.get('start_date_precision', 'exact'),
                        'start_date_granularity': r.get('start_date_granularity', 'day'),
                        'end_date': parse_date(r['end_date']) if r.get('end_date') else None,
                        'end_date_precision': r.get('end_date_precision', 'exact'),
                        'end_date_granularity': r.get('end_date_granularity', 'day'),
                        'notes': r.get('notes', ''),
                        'source': rel_src,
                        'citation_detail': r.get('citation_detail') or None,
                    }
                )
                self.stats['relationships'] += 1

    def _import_events(self, events: List[Dict]) -> Tuple[int, List[str]]:
        count = 0
        errors = []
        for e in events:
            try:
                # Resolve primary FKs (scoped to current user)
                location = Location.objects.filter(name=e.get('location_name'), owner=self.user).first() if e.get('location_name') else None
                end_loc = Location.objects.filter(name=e.get('end_location_name'), owner=self.user).first() if e.get('end_location_name') else None
                
                # Use 'event_title' if available to avoid mangled tooltip 'title'
                canonical_title = e.get('event_title') or e.get('content') or e.get('title')
                start_val = e.get('start_date') or e.get('start')
                end_val = e.get('end_date') or e.get('end')
                
                event, created = TimelineEvent.objects.update_or_create(
                    title=canonical_title,
                    start_date=parse_date(start_val),
                    owner=self.user,
                    defaults={
                        'description': e.get('description', ''),
                        'end_date': parse_date(end_val) if end_val else None,
                        'start_date_precision': e.get('start_date_precision') or 'exact',
                        'start_date_granularity': e.get('start_date_granularity') or 'day',
                        'end_date_precision': e.get('end_date_precision') or 'exact',
                        'end_date_granularity': e.get('end_date_granularity') or 'day',
                        'start_time': parse_time(e['start_time']) if e.get('start_time') else None,
                        'end_time': parse_time(e['end_time']) if e.get('end_time') else None,
                        'day_order': e.get('day_order'),
                        'is_era_band': bool(e.get('is_era_band', False)),
                        'location': location,
                        'end_location': end_loc,
                        'is_private': e.get('is_private', False),
                        'needs_research': e.get('needs_research', False),
                        'link': e.get('link'),
                        'wikipedia_url': e.get('wikipedia_url'),
                        'image': self._safe_relative_image(e)
                    }
                )
                
                # Resolve M2Ms & EventParticipants
                if e.get('participants'):
                    for part in e['participants']:
                        p_name = part.get('person_name')
                        if not p_name:
                            continue
                        p_obj = Person.objects.filter(name=p_name, owner=self.user).first()
                        if not p_obj:
                            continue
                        ep_src = None
                        src_title = (part.get('source') or {}).get('title') if isinstance(part.get('source'), dict) else None
                        if src_title:
                            ep_src = Source.objects.filter(title=src_title, owner=self.user).first()
                        EventParticipant.objects.update_or_create(
                            event=event,
                            person=p_obj,
                            defaults={
                                'role': part.get('role') or '',
                                'source': ep_src,
                            },
                        )
                elif e.get('people'):
                    for p_obj in Person.objects.filter(name__in=e['people'], owner=self.user):
                        EventParticipant.objects.get_or_create(event=event, person=p_obj)
                if e.get('timelines'):
                    event.timelines.set(Timeline.objects.filter(name__in=e['timelines'], owner=self.user))
                if e.get('tags'):
                    tag_names = [t['name'] if isinstance(t, dict) else t for t in e['tags']]
                    event.tags.set(Tag.objects.filter(name__in=tag_names))

                # Story links
                for s_link in e.get('stories', []):
                    story = Story.objects.filter(title=s_link['title'], owner=self.user).first()
                    if story:
                        StoryEvent.objects.get_or_create(story=story, event=event, defaults={'sequence': s_link.get('sequence', 0)})

                # Attachments & Gallery
                self._import_attachments(event, e.get('attachments', []), 'event')
                for img in e.get('images', []):
                    if img.get('path') and not str(img['path']).startswith(('http://', 'https://')):
                        EventImage.objects.get_or_create(event=event, image=img['path'], defaults={'caption': img.get('caption', '')})

                count += 1
                self.stats['events'] += 1
            except Exception as ex:
                errors.append(f"Event import error '{e.get('event_title') or e.get('title')}': {str(ex)}")

        # Resolve nested parent_title links after all events are created
        for e in events:
            p_title = e.get('parent_title')
            if p_title:
                canonical_title = e.get('event_title') or e.get('content') or e.get('title')
                child_ev = TimelineEvent.objects.filter(title=canonical_title, owner=self.user).first()
                parent_ev = TimelineEvent.objects.filter(title=p_title, owner=self.user).first()
                if child_ev and parent_ev and child_ev.pk != parent_ev.pk:
                    TimelineEvent.objects.filter(pk=child_ev.pk).update(parent=parent_ev)

        return count, errors

    def _import_attachments(self, obj, attachments: List[Dict], type_name: str):
        for a in attachments:
            path = a.get('relative_path')
            if path and not str(path).startswith(('http://', 'https://')):
                attachment, _ = Attachment.objects.update_or_create(
                    file=path,
                    owner=self.user,
                    defaults={
                        'title': a.get('title', 'Imported'),
                        'file_type': a.get('type', 'other'),
                        'description': a.get('description', ''),
                    }
                )
                self.stats['attachments'] += 1
                if type_name == 'event': attachment.events.add(obj)

    def _import_generic_relations(self, entities: Dict):
        """
        Processes Disputed Facts, Research Questions, and Public Comments 
        nested within their parent entities.
        """
        entity_specs = (
            ('location', 'locations', Location),
            ('person', 'people', Person),
            ('event', 'events', TimelineEvent),
            ('story', 'stories', Story),
            ('source', 'sources', Source),
            ('timeline', 'timelines', Timeline),
        )

        for type_key, plural_key, model_class in entity_specs:
            entity_list = entities.get(plural_key, [])
            for e_data in entity_list:
                # Find the existing object by natural key (scoped to current user)
                if type_key == 'event':
                    lookup_val = e_data.get('event_title') or e_data.get('content') or e_data.get('title')
                    obj = model_class.objects.filter(title=lookup_val, owner=self.user).first()
                elif type_key in ('story', 'source'):
                    lookup_val = e_data.get('title') or e_data.get('story_title')
                    obj = model_class.objects.filter(title=lookup_val, owner=self.user).first()
                else:
                    obj = model_class.objects.filter(name=e_data.get('name'), owner=self.user).first()
                if not obj:
                    continue

                ct = ContentType.objects.get_for_model(model_class)

                # Backwards-compat: migrate legacy researcher_notes from older JSON archives
                legacy_rn = (e_data.get('researcher_notes') or '').strip()
                if legacy_rn:
                    SourcedNote.objects.get_or_create(
                        content_type=ct,
                        object_id=obj.id,
                        note_type='note',
                        label='Researcher Note',
                        text=legacy_rn,
                        is_private=True,
                        owner=self.user,
                        defaults={'sequence': 0},
                    )

                # Sourced Notes first so DisputedFact.disputed_note can link to restored notes
                notes_by_orig_id = {}
                notes_by_text = {}
                for sn in e_data.get('sourced_notes', []):
                    sn_src = None
                    if isinstance(sn.get('source'), dict) and sn['source'].get('title'):
                        sn_src = Source.objects.filter(title=sn['source']['title'], owner=self.user).first()
                    note_obj, _ = SourcedNote.objects.update_or_create(
                        content_type=ct,
                        object_id=obj.id,
                        text=sn.get('text', ''),
                        owner=self.user,
                        defaults={
                            'note_type': sn.get('note_type') or 'fact',
                            'label': sn.get('label') or '',
                            'date_context': sn.get('date_context') or '',
                            'source': sn_src,
                            'citation_detail': sn.get('citation_detail') or '',
                            'dispute_group': sn.get('dispute_group') or None,
                            'sequence': sn.get('sequence', 0),
                            'is_private': bool(sn.get('is_private', False)),
                        },
                    )
                    if sn.get('id') is not None:
                        notes_by_orig_id[sn['id']] = note_obj
                    if note_obj.text:
                        notes_by_text[note_obj.text] = note_obj
                    self.stats['sourced_notes'] += 1

                # Disputed Facts: serialize_disputed_facts outputs {field_name: [choices]}
                raw_df = e_data.get('disputed_facts')
                df_dicts = []
                if isinstance(raw_df, dict):
                    df_dicts = [raw_df]
                elif isinstance(raw_df, list):
                    df_dicts = [d for d in raw_df if isinstance(d, dict)]

                resolved_list = e_data.get('resolved_disputed_facts') or []
                all_choices = []
                for df_map in df_dicts:
                    for field, choices in df_map.items():
                        for choice in choices:
                            all_choices.append((field, choice))
                for choice in resolved_list:
                    if isinstance(choice, dict) and choice.get('field_name'):
                        all_choices.append((choice['field_name'], choice))

                for field, choice in all_choices:
                    source_obj = None
                    if isinstance(choice.get('source'), dict) and choice['source'].get('title'):
                        source_obj = Source.objects.filter(
                            title=choice['source']['title'], owner=self.user
                        ).first()
                    disputed_note_obj = (
                        notes_by_orig_id.get(choice.get('disputed_note_id'))
                        or notes_by_text.get(choice.get('disputed_note_text') or '')
                    )
                    DisputedFact.objects.update_or_create(
                        content_type=ct,
                        object_id=obj.id,
                        field_name=field,
                        alternative_value=choice['alternative_value'],
                        owner=self.user,
                        defaults={
                            'claim_label': choice.get('claim_label') or None,
                            'disputed_note': disputed_note_obj,
                            'source': source_obj,
                            'citation_detail': choice.get('citation_detail') or None,
                            'notes': choice.get('notes', ''),
                            'is_resolved': choice.get('is_resolved', False),
                        }
                    )
                    self.stats['disputed_facts'] += 1

                # Per-citation pinpoint details (EntityCitation)
                for cit in e_data.get('citations', []):
                    cit_src_title = cit.get('source_title')
                    if not cit_src_title:
                        continue
                    cit_src = Source.objects.filter(title=cit_src_title, owner=self.user).first()
                    if cit_src:
                        EntityCitation.objects.update_or_create(
                            content_type=ct,
                            object_id=obj.id,
                            field_name=cit.get('field_name') or 'description',
                            source=cit_src,
                            defaults={'citation_detail': cit.get('citation_detail') or ''},
                        )

                # Research Questions
                for rq in e_data.get('research_questions', []):
                    ResearchQuestion.objects.update_or_create(
                        content_type=ct,
                        object_id=obj.id,
                        question=rq['question'],
                        owner=self.user,
                        defaults={
                            'answer': rq.get('answer'),
                            'status': rq.get('status', 'open'),
                        }
                    )
                    self.stats['research_questions'] += 1

    def _import_merge_audit_logs(self, logs: List[Dict]):
        if not logs:
            return
        from django.contrib.auth.models import User
        for entry in logs:
            entity_type = entry.get('entity_type')
            survivor_id = entry.get('survivor_id')
            absorbed_id = entry.get('absorbed_id')
            survivor_label = entry.get('survivor_label') or ''
            absorbed_label = entry.get('absorbed_label') or ''
            if not entity_type or survivor_id is None or absorbed_id is None:
                continue
            merged_by = None
            username = entry.get('merged_by')
            if username:
                merged_by = User.objects.filter(username=username).first()
            _, created = MergeAuditLog.objects.get_or_create(
                entity_type=entity_type,
                survivor_id=survivor_id,
                absorbed_id=absorbed_id,
                survivor_label=survivor_label[:255],
                absorbed_label=absorbed_label[:255],
                defaults={
                    'snapshot_json': entry.get('snapshot_json') or {},
                    'summary': entry.get('summary') or {},
                    'merged_by': merged_by,
                },
            )
            if created:
                self.stats['merge_audit_logs'] += 1

    def _legacy_import(self, data):
        """
        Handles v2.0 portable JSON exports produced by `/api/export-json/`
        (payload shape: {'events': [...], 'sources': [...]} or a list of events).
        """
        events_list = data.get('events', []) if isinstance(data, dict) else (data if isinstance(data, list) else [])
        sources_list = data.get('sources', []) if isinstance(data, dict) else []

        if not events_list:
            return 0, ["No events found in JSON payload."]

        errors = []
        try:
            with transaction.atomic():
                if sources_list:
                    self._import_sources(sources_list)

                # Pre-create referenced locations, people, timelines, tags, and stories for this user
                for e in events_list:
                    for loc_key in ('location_name', 'end_location_name'):
                        loc_name = e.get(loc_key)
                        if loc_name:
                            Location.objects.get_or_create(name=loc_name, owner=self.user)
                    for person_name in e.get('people', []):
                        Person.objects.get_or_create(name=person_name, owner=self.user)
                    for tl_name in e.get('timelines', []):
                        Timeline.objects.get_or_create(name=tl_name, owner=self.user)
                    for tag in e.get('tags', []):
                        t_name = tag['name'] if isinstance(tag, dict) else tag
                        t_color = tag.get('color', '#3B82F6') if isinstance(tag, dict) else '#3B82F6'
                        Tag.objects.get_or_create(name=t_name, defaults={'color': t_color})
                    for s_link in e.get('stories', []):
                        if isinstance(s_link, dict) and s_link.get('title'):
                            Story.objects.get_or_create(
                                title=s_link['title'],
                                owner=self.user,
                                defaults={'color': s_link.get('color', '#8B5CF6')}
                            )

                created_count, event_errors = self._import_events(events_list)
                errors.extend(event_errors)
        except Exception as exc:
            errors.append(f"Error during portable JSON import: {str(exc)}")
            created_count = 0

        summary = ", ".join([f"{count} {key.capitalize()}" for key, count in self.stats.items()])
        return created_count, errors if errors else [f"Imported: {summary}"]
