import json
import io
from typing import List, Dict, Any, Tuple
from ..models import (
    TimelineEvent, EventParticipant, Location, Person, PersonAlias, Tag, Story, StoryEvent, 
    Timeline, TimelineCollaborator, Source, PersonRelationship, LocationAlias, 
    Attachment, EventImage, DisputedFact, SourcedNote, EntityCitation,
    ResearchQuestion, MergeAuditLog, MapOverlay, MapAnnotation,
    normalize_default_window_bounds,
)
from django.contrib.auth.models import User
from django.core.cache import cache
from django.db.models import Q
from ..dates import normalize_coarse_date_fields, parse_historical_date
from ..ingestion_normalizer import normalize_citation_detail
from ..permissions import can_edit_entity, can_view_private_record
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

    def _find_accessible_person(self, name: str):
        if not name:
            return None
        own = Person.objects.filter(name=name, owner=self.user).order_by('id').first()
        if own:
            return own
        for cand in Person.objects.filter(name=name).order_by('id'):
            if self.user is None or can_edit_entity(self.user, cand):
                return cand
        return None

    def _find_accessible_source(self, title: str):
        if not title:
            return None
        own = Source.objects.filter(title=title, owner=self.user).order_by('id').first()
        if own:
            return own
        for cand in Source.objects.filter(title=title).order_by('id'):
            if self.user is None or can_view_private_record(cand, self.user):
                return cand
        return None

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
        if isinstance(parsed_data, dict) and parsed_data.get('schema_version') is not None:
            result = self.import_bundle(parsed_data, mode='commit')
            if not result.get('ok'):
                return 0, result.get('errors') or ['Invalid JSON bundle.']
            summary_parts = [
                f"{counts['created'] + counts['updated']} {key.capitalize()}"
                for key, counts in result.get('summary', {}).items()
                if (counts['created'] + counts['updated']) > 0
            ]
            ev_counts = result.get('summary', {}).get('events', {})
            ev_total = ev_counts.get('created', 0) + ev_counts.get('updated', 0)
            return ev_total, [f"Imported: {', '.join(summary_parts)}"] if summary_parts else ["Imported: 0 records"]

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
            cache.clear()
            
        except Exception as exc:
            errors.append(f"Critical error during deep import: {str(exc)}")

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
            
            est_jdn, est_gran, est_prec = self._v2_resolve_date_meta(loc_data, 'established_date') if loc_data.get('established_date') or loc_data.get('established_date_jdn') is not None else (None, 'day', 'exact')
            ceased_jdn, ceased_gran, ceased_prec = self._v2_resolve_date_meta(loc_data, 'ceased_date') if loc_data.get('ceased_date') or loc_data.get('ceased_date_jdn') is not None else (None, 'day', 'exact')

            loc, _ = Location.objects.update_or_create(
                name=name,
                parent=parent,
                owner=self.user,
                defaults={
                    'coordinates': loc_data.get('coordinates'),
                    'description': loc_data.get('description', ''),
                    'image': self._safe_relative_image(loc_data),
                    'image_attribution': (loc_data.get('image_attribution') or '')[:300],
                    'image_source_url': (loc_data.get('image_source_url') or '')[:500],
                    'image_license': (loc_data.get('image_license') or '')[:100],
                    'link': loc_data.get('link'),
                    'wikipedia_url': loc_data.get('wikipedia_url'),
                    'established_date_precision': est_prec or 'exact',
                    'established_date_granularity': est_gran or 'day',
                    'ceased_date_precision': ceased_prec or 'exact',
                    'ceased_date_granularity': ceased_gran or 'day',
                    'needs_research': loc_data.get('needs_research', False),
                    'is_private': loc_data.get('is_private', False),
                }
            )
            loc.set_historical_date('established_date', est_jdn)
            loc.set_historical_date('ceased_date', ceased_jdn)
            loc.save()
            self.stats['locations'] += 1
            
            # Import Aliases
            for alias_data in loc_data.get('aliases', []):
                la_obj, _ = LocationAlias.objects.get_or_create(
                    location=loc,
                    name=alias_data['name'],
                )
                vf_jdn = parse_historical_date(alias_data.get('valid_from'))[0] if alias_data.get('valid_from') else None
                vt_jdn = parse_historical_date(alias_data.get('valid_to'))[0] if alias_data.get('valid_to') else None
                la_obj.set_historical_date('valid_from', vf_jdn)
                la_obj.set_historical_date('valid_to', vt_jdn)
                la_obj.save()
            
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
            b_jdn, b_gran, b_prec = self._v2_resolve_date_meta(p, 'birth_date') if p.get('birth_date') or p.get('birth_date_jdn') is not None else (None, 'day', 'exact')
            d_jdn, d_gran, d_prec = self._v2_resolve_date_meta(p, 'death_date') if p.get('death_date') or p.get('death_date_jdn') is not None else (None, 'day', 'exact')
            person, _ = Person.objects.update_or_create(
                name=p['name'],
                disambiguation=p.get('disambiguation'),
                owner=self.user,
                defaults={
                    'gender': p.get('gender', 'unknown'),
                    'gender_custom': p.get('gender_custom'),
                    'description': p.get('description', ''),
                    'image': self._safe_relative_image(p),
                    'image_attribution': (p.get('image_attribution') or '')[:300],
                    'image_source_url': (p.get('image_source_url') or '')[:500],
                    'image_license': (p.get('image_license') or '')[:100],
                    'link': p.get('link'),
                    'wikipedia_url': p.get('wikipedia_url'),
                    'birth_date_precision': b_prec or 'exact',
                    'birth_date_granularity': b_gran or 'day',
                    'death_date_precision': d_prec or 'exact',
                    'death_date_granularity': d_gran or 'day',
                    'burial_location': p.get('burial_location'),
                    'needs_research': p.get('needs_research', False),
                    'is_private': p.get('is_private', False),
                }
            )
            person.set_historical_date('birth_date', b_jdn)
            person.set_historical_date('death_date', d_jdn)
            person.save()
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
            from_p = self._find_accessible_person(r.get('from_person_name'))
            to_p = self._find_accessible_person(r.get('to_person_name'))
            if from_p and to_p:
                rel_src = self._find_accessible_source(r.get('source_title')) if r.get('source_title') else None
                r_type = r.get('type') or r.get('relationship_type')
                s_jdn, s_gran, s_prec = self._v2_resolve_date_meta(r, 'start_date')
                e_jdn, e_gran, e_prec = self._v2_resolve_date_meta(r, 'end_date')
                cit_detail = normalize_citation_detail(r.get('citation_detail')) or None
                existing_rel = PersonRelationship.objects.filter(
                    from_person=from_p,
                    to_person=to_p,
                    relationship_type=r_type,
                    start_date_jdn=s_jdn,
                    end_date_jdn=e_jdn,
                ).order_by('id').first()
                rel_obj = existing_rel or PersonRelationship(
                    from_person=from_p,
                    to_person=to_p,
                    relationship_type=r_type,
                )
                rel_obj.start_date_precision = s_prec
                rel_obj.start_date_granularity = s_gran
                rel_obj.end_date_precision = e_prec
                rel_obj.end_date_granularity = e_gran
                rel_obj.notes = r.get('notes', '')
                rel_obj.source = rel_src
                rel_obj.citation_detail = cit_detail
                rel_obj.set_historical_date('start_date', s_jdn)
                rel_obj.set_historical_date('end_date', e_jdn)
                rel_obj.save()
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
                ev_date_payload = dict(e)
                if start_val and not ev_date_payload.get('start_date'):
                    ev_date_payload['start_date'] = start_val
                if end_val and not ev_date_payload.get('end_date'):
                    ev_date_payload['end_date'] = end_val
                s_jdn, s_gran, s_prec = self._v2_resolve_date_meta(ev_date_payload, 'start_date')
                e_jdn, e_gran, e_prec = self._v2_resolve_date_meta(ev_date_payload, 'end_date')

                event, created = TimelineEvent.objects.update_or_create(
                    title=canonical_title,
                    start_date_jdn=s_jdn,
                    owner=self.user,
                    defaults={
                        'description': e.get('description', ''),
                        'start_date_precision': s_prec or 'exact',
                        'start_date_granularity': s_gran or 'day',
                        'end_date_precision': e_prec or 'exact',
                        'end_date_granularity': e_gran or 'day',
                        'start_time': parse_time(e['start_time']) if e.get('start_time') else None,
                        'end_time': parse_time(e['end_time']) if e.get('end_time') else None,
                        'day_order': e.get('day_order'),
                        'is_era_band': bool(e.get('is_era_band', False)),
                        'location': location,
                        'end_location': end_loc,
                        'is_approximate_route': bool(e.get('is_approximate_route', True)),
                        'is_private': e.get('is_private', False),
                        'needs_research': e.get('needs_research', False),
                        'link': e.get('link'),
                        'wikipedia_url': e.get('wikipedia_url'),
                        'image': self._safe_relative_image(e)
                    }
                )
                event.set_historical_date('start_date', s_jdn)
                event.set_historical_date('end_date', e_jdn)
                event.save()
                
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
                primary_img_path = event.image.name if event.image else self._safe_relative_image(e)
                for img in e.get('images', []):
                    img_p = img.get('path')
                    if img_p and not str(img_p).startswith(('http://', 'https://')) and img_p != primary_img_path:
                        EventImage.objects.update_or_create(
                            event=event,
                            image=img_p,
                            defaults={
                                'caption': img.get('caption', ''),
                                'image_attribution': (img.get('image_attribution') or '')[:300],
                                'image_source_url': (img.get('image_source_url') or '')[:500],
                                'image_license': (img.get('image_license') or '')[:100],
                            },
                        )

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
                        'image_attribution': (a.get('image_attribution') or '')[:300],
                        'image_source_url': (a.get('image_source_url') or '')[:500],
                        'image_license': (a.get('image_license') or '')[:100],
                    }
                )
                self.stats['attachments'] += 1
                if type_name == 'event':
                    attachment.events.add(obj)
                elif type_name == 'person':
                    attachment.people.add(obj)
                elif type_name == 'location':
                    attachment.locations.add(obj)
                elif type_name == 'source':
                    attachment.sources.add(obj)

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
                        sn_src = self._find_accessible_source(sn['source']['title'])
                    sn_type = sn.get('note_type') or 'fact'
                    sn_label = (sn.get('label') or '').strip()
                    note_obj, _ = SourcedNote.objects.update_or_create(
                        content_type=ct,
                        object_id=obj.id,
                        note_type=sn_type,
                        label=sn_label,
                        text=sn.get('text', ''),
                        source=sn_src,
                        owner=self.user,
                        defaults={
                            'date_context': sn.get('date_context') or '',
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
            cache.clear()
        except Exception as exc:
            errors.append(f"Error during portable JSON import: {str(exc)}")
            created_count = 0

        summary = ", ".join([f"{count} {key.capitalize()}" for key, count in self.stats.items()])
        return created_count, errors if errors else [f"Imported: {summary}"]

    # ------------------------------------------------------------------
    # Schema v2.0 Authoritative Interchange (Dry-Run + Atomic Commit)
    # ------------------------------------------------------------------

    _V2_VALID_GRANULARITIES = {"day", "month", "year", "decade", "century"}
    _V2_VALID_PRECISIONS = {"exact", "circa", "before", "after", "decade", "month", "year"}

    @staticmethod
    def _v2_normalize_ws(text: Any) -> str:
        return " ".join(str(text or "").split())

    @staticmethod
    def _v2_resolve_jdn(item: Dict[str, Any], field_name: str):
        jdn_val = item.get(f"{field_name}_jdn")
        iso_val = item.get(field_name)
        parsed_jdn = None
        if iso_val not in (None, ""):
            parsed_jdn, _ = parse_historical_date(iso_val)
            if parsed_jdn is None:
                raise ValueError(f"Unparseable historical date for '{field_name}': {iso_val!r}")
        if jdn_val is not None:
            if isinstance(jdn_val, bool) or not isinstance(jdn_val, int):
                raise ValueError(f"Invalid integer JDN for '{field_name}_jdn': {jdn_val!r}")
            if parsed_jdn is not None and parsed_jdn != jdn_val:
                raise ValueError(
                    f"Mismatched '{field_name}' ({iso_val!r} -> JDN {parsed_jdn}) and '{field_name}_jdn' ({jdn_val})."
                )
            return jdn_val
        return parsed_jdn

    @classmethod
    def _v2_resolve_date_meta(cls, item: Dict[str, Any], field_name: str, default_granularity: str = "day") -> Tuple[Any, str, str]:
        jdn = cls._v2_resolve_jdn(item, field_name)
        iso_val = item.get(field_name)
        raw_gran = str(item.get(f"{field_name}_granularity") or "").strip().lower()
        raw_prec = str(item.get(f"{field_name}_precision") or "").strip().lower()

        if raw_gran and raw_gran not in cls._V2_VALID_GRANULARITIES:
            raise ValueError(f"Invalid granularity for '{field_name}_granularity': {raw_gran!r}")
        if raw_prec and raw_prec not in cls._V2_VALID_PRECISIONS:
            raise ValueError(f"Invalid precision for '{field_name}_precision': {raw_prec!r}")

        if jdn is None:
            return None, None, None

        inferred_gran = None
        if iso_val not in (None, ""):
            _, inferred_gran = parse_historical_date(iso_val)

        if raw_gran:
            eff_gran = raw_gran
        elif inferred_gran:
            eff_gran = inferred_gran
        else:
            eff_gran = default_granularity

        return normalize_coarse_date_fields(jdn, eff_gran, raw_prec)

    @staticmethod
    def _v2_detect_parent_cycles(items: List[Dict[str, Any]], kind: str, name_key: str) -> List[str]:
        errors = []
        key_to_idx = {}
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            uid = item.get("export_uid")
            name_val = item.get(name_key)
            if uid:
                key_to_idx[f"uid:{uid}"] = idx
            if name_val:
                key_to_idx.setdefault(f"name:{str(name_val).strip().lower()}", idx)

        parent_of = {}
        for idx, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            p_uid = item.get("parent_export_uid")
            p_name = item.get(f"parent_{name_key}") or (item.get("parent_location") if kind == "locations" else None)
            target_idx = None
            if p_uid and f"uid:{p_uid}" in key_to_idx:
                target_idx = key_to_idx[f"uid:{p_uid}"]
            elif p_name:
                target_idx = key_to_idx.get(f"name:{str(p_name).strip().lower()}")
            if target_idx is not None:
                if target_idx == idx:
                    label = item.get("export_uid") or item.get(name_key) or f"#{idx}"
                    errors.append(f"Self-parenting cycle detected in {kind} at '{label}'.")
                else:
                    parent_of[idx] = target_idx

        for start_idx in list(parent_of.keys()):
            seen = set()
            curr = start_idx
            while curr in parent_of:
                if curr in seen:
                    label = items[start_idx].get("export_uid") or items[start_idx].get(name_key) or f"#{start_idx}"
                    errors.append(f"Circular parent hierarchy detected in {kind} at '{label}'.")
                    break
                seen.add(curr)
                curr = parent_of[curr]
        return errors

    @staticmethod
    def _v2_toposort_parents(items: List[Dict[str, Any]], name_key: str) -> List[Dict[str, Any]]:
        """Orders hierarchical items so parents are processed before children."""
        ordered = []
        visited = set()
        by_uid = {}
        by_name = {}
        for idx, item in enumerate(items):
            uid = item.get("export_uid") or f"__idx_{idx}"
            by_uid[uid] = (idx, item)
            if item.get(name_key):
                by_name[item[name_key]] = (idx, item)

        def visit(idx, item):
            uid = item.get("export_uid") or f"__idx_{idx}"
            if uid in visited:
                return
            visited.add(uid)
            p_uid = item.get("parent_export_uid")
            p_name = item.get(f"parent_{name_key}")
            parent_entry = by_uid.get(p_uid) if p_uid else (by_name.get(p_name) if p_name else None)
            if parent_entry:
                visit(parent_entry[0], parent_entry[1])
            ordered.append(item)

        for idx, item in enumerate(items):
            visit(idx, item)
        return ordered

    def _validate_v2_bundle(self, data: Any) -> Tuple[List[str], List[str]]:
        errors = []
        warnings = []
        if not isinstance(data, dict):
            return ["JSON payload must be an object."], warnings

        sv = data.get("schema_version")
        if str(sv) != "2.0":
            errors.append(f"Unsupported schema_version '{sv}'. Expected '2.0'.")
            return errors, warnings

        required_name_fields = [
            ("tags", "name"),
            ("timelines", "name"),
            ("sources", "title"),
            ("locations", "name"),
            ("people", "name"),
            ("events", "title"),
            ("stories", "title"),
        ]
        for section, key in required_name_fields:
            items = data.get(section) or []
            if not isinstance(items, list):
                errors.append(f"Section '{section}' must be a list.")
                continue
            for idx, item in enumerate(items):
                if not isinstance(item, dict):
                    errors.append(f"{section}[{idx}] must be an object.")
                    continue
                val = item.get(key) or (item.get("event_title") if section == "events" else None)
                if not val or not str(val).strip():
                    errors.append(f"{section}[{idx}] is missing required '{key}'.")

        for section, key in [("timelines", "name"), ("sources", "title"), ("locations", "name"), ("events", "title")]:
            items = data.get(section) or []
            if isinstance(items, list):
                errors.extend(self._v2_detect_parent_cycles(items, section, key))

        # Validate historical dates & JDN fields
        date_checks = [
            ("sources", ["original_date"]),
            ("locations", ["established_date", "ceased_date"]),
            ("people", ["birth_date", "death_date"]),
            ("events", ["start_date", "end_date"]),
            ("map_overlays", ["map_date"]),
        ]
        for section, fields in date_checks:
            for idx, item in enumerate(data.get(section) or []):
                if not isinstance(item, dict):
                    continue
                for f in fields:
                    try:
                        self._v2_resolve_date_meta(item, f)
                    except ValueError as exc:
                        errors.append(f"{section}[{idx}]: {exc}")

        # Validate Story stops
        for idx, st in enumerate(data.get("stories") or []):
            if not isinstance(st, dict):
                continue
            for s_idx, stop in enumerate(st.get("stops") or []):
                if not isinstance(stop, dict):
                    errors.append(f"stories[{idx}].stops[{s_idx}] must be an object.")
                    continue
                has_ev = bool(stop.get("event_export_uid") or stop.get("event_title"))
                has_text = bool((stop.get("heading") or "").strip() or (stop.get("narrative") or "").strip())
                if not has_ev and not has_text:
                    errors.append(f"stories[{idx}].stops[{s_idx}] must link an event or provide heading/narrative.")
                mz = stop.get("map_zoom")
                if mz is not None:
                    try:
                        mz_int = int(mz)
                        if not (1 <= mz_int <= 21):
                            errors.append(f"stories[{idx}].stops[{s_idx}].map_zoom must be between 1 and 21.")
                    except (TypeError, ValueError):
                        errors.append(f"stories[{idx}].stops[{s_idx}].map_zoom is invalid: {mz!r}.")

        return errors, warnings

    def import_bundle(self, data: Any, mode: str = "dry_run") -> Dict[str, Any]:
        """
        Validates and imports a schema_version '2.0' bundle inside an atomic transaction.
        When `mode == 'dry_run'`, rolls back all writes at the end while returning
        exact created/updated/skipped counts and warnings/errors.
        """
        if mode not in ("dry_run", "commit"):
            return {"ok": False, "mode": mode, "errors": [f"Invalid mode '{mode}'."], "warnings": [], "summary": {}}

        errors, warnings = self._validate_v2_bundle(data)
        entity_keys = [
            "tags", "timelines", "sources", "locations", "people",
            "relationships", "map_overlays", "events", "stories",
            "map_annotations", "sourced_notes", "citations",
            "disputed_facts", "research_questions", "merge_audit_logs",
        ]
        summary = {k: {"created": 0, "updated": 0, "skipped": 0} for k in entity_keys}

        if errors:
            return {"ok": False, "mode": mode, "errors": errors, "warnings": warnings, "summary": summary}

        def _bump(kind: str, created: bool):
            summary[kind]["created" if created else "updated"] += 1

        uid_map = {
            "tag": {}, "timeline": {}, "source": {}, "location": {},
            "person": {}, "event": {}, "story": {}, "map_overlay": {},
            "map_annotation": {},
        }

        def _reg(kind: str, item: Dict[str, Any], obj):
            if item.get("export_uid"):
                uid_map[kind][item["export_uid"]] = obj

        def _resolve_tags(tag_list):
            objs = []
            for t in tag_list or []:
                t_uid = t.get("export_uid") if isinstance(t, dict) else None
                t_name = t.get("name") if isinstance(t, dict) else t
                if t_uid and t_uid in uid_map["tag"]:
                    objs.append(uid_map["tag"][t_uid])
                elif t_name:
                    obj = Tag.objects.filter(name=t_name).first()
                    if obj:
                        objs.append(obj)
            return objs

        try:
            with transaction.atomic():
                # 1. Tags
                for t in data.get("tags") or []:
                    defaults = {"color": t.get("color") or "#3B82F6"}
                    if "researcher_notes" in t:
                        defaults["researcher_notes"] = t.get("researcher_notes") or ""
                    if "needs_research" in t:
                        defaults["needs_research"] = bool(t.get("needs_research", False))
                    obj, created = Tag.objects.update_or_create(name=t["name"], defaults=defaults)
                    _reg("tag", t, obj)
                    _bump("tags", created)

                # 2. Timelines (parent-first)
                for tl in self._v2_toposort_parents(data.get("timelines") or [], "name"):
                    parent_obj = uid_map["timeline"].get(tl.get("parent_export_uid"))
                    if not parent_obj and tl.get("parent_name"):
                        parent_obj = Timeline.objects.filter(name=tl["parent_name"], owner=self.user).first()
                    win_start, win_end = normalize_default_window_bounds(
                        tl.get("default_window_start", ""),
                        tl.get("default_window_end", ""),
                        calendar_config=tl.get("calendar_config") or None,
                    )
                    obj, created = Timeline.objects.update_or_create(
                        name=tl["name"],
                        owner=self.user,
                        defaults={
                            "parent": parent_obj,
                            "description": tl.get("description") or "",
                            "map_basemap": tl.get("map_basemap") or "default",
                            "calendar_config": tl.get("calendar_config") or {},
                            "default_window_start": win_start,
                            "default_window_end": win_end,
                            "is_default": bool(tl.get("is_default", False)),
                            "needs_research": bool(tl.get("needs_research", False)),
                            "is_private": bool(tl.get("is_private", False)),
                        },
                    )
                    _reg("timeline", tl, obj)
                    _bump("timelines", created)
                    for collab in tl.get("collaborators") or []:
                        if not isinstance(collab, dict):
                            continue
                        uname = (collab.get("username") or "").strip()
                        role = collab.get("role") or "editor"
                        if not uname or role not in ("editor", "viewer"):
                            continue
                        collab_user = User.objects.filter(username=uname).first()
                        if collab_user and collab_user.id != obj.owner_id:
                            TimelineCollaborator.objects.update_or_create(
                                timeline=obj,
                                user=collab_user,
                                defaults={"role": role, "added_by": self.user},
                            )

                # 3. Sources (parent-first)
                for s in self._v2_toposort_parents(data.get("sources") or [], "title"):
                    parent_obj = uid_map["source"].get(s.get("parent_export_uid"))
                    if not parent_obj and s.get("parent_title"):
                        parent_obj = Source.objects.filter(title=s["parent_title"], owner=self.user).first()
                    orig_jdn, orig_gran, orig_prec = self._v2_resolve_date_meta(s, "original_date")
                    obj, created = Source.objects.update_or_create(
                        title=s["title"],
                        owner=self.user,
                        defaults={
                            "parent": parent_obj,
                            "source_tier": s.get("source_tier") or "unspecified",
                            "author": s.get("author") or "",
                            "url": s.get("url") or None,
                            "publication_date": s.get("publication_date") or "",
                            "archive_reference": s.get("archive_reference") or "",
                            "original_date_precision": orig_prec,
                            "original_date_granularity": orig_gran,
                            "needs_research": bool(s.get("needs_research", False)),
                            "is_private": bool(s.get("is_private", False)),
                        },
                    )
                    if orig_jdn is not None:
                        obj.set_historical_date("original_date", orig_jdn)
                        obj.save(update_fields=["original_date", "original_date_jdn"])
                    if s.get("tags"):
                        obj.tags.set(_resolve_tags(s.get("tags")))
                    self._import_attachments(obj, s.get("attachments") or [], "source")
                    _reg("source", s, obj)
                    _bump("sources", created)

                # 4. Locations (two-pass parent hierarchy resolution)
                loc_items = data.get("locations") or []
                loc_by_name = {}
                loc_pass1 = []
                for loc in loc_items:
                    est_jdn, est_gran, est_prec = self._v2_resolve_date_meta(loc, "established_date")
                    ceased_jdn, ceased_gran, ceased_prec = self._v2_resolve_date_meta(loc, "ceased_date")
                    existing_loc = Location.objects.filter(name=loc["name"], owner=self.user).first()
                    created = existing_loc is None
                    obj = existing_loc or Location(name=loc["name"], owner=self.user)
                    obj.coordinates = loc.get("coordinates") or ""
                    obj.description = loc.get("description") or ""
                    if self._safe_relative_image(loc):
                        obj.image = self._safe_relative_image(loc)
                    obj.image_attribution = (loc.get("image_attribution") or "")[:300]
                    obj.image_source_url = (loc.get("image_source_url") or "")[:500]
                    obj.image_license = (loc.get("image_license") or "")[:100]
                    obj.link = loc.get("link") or None
                    obj.wikipedia_url = loc.get("wikipedia_url") or None
                    obj.established_date_precision = est_prec
                    obj.established_date_granularity = est_gran
                    obj.ceased_date_precision = ceased_prec
                    obj.ceased_date_granularity = ceased_gran
                    obj.needs_research = bool(loc.get("needs_research", False))
                    obj.is_private = bool(loc.get("is_private", False))
                    obj.set_historical_date("established_date", est_jdn)
                    obj.set_historical_date("ceased_date", ceased_jdn)
                    obj.save()

                    if loc.get("tags"):
                        obj.tags.set(_resolve_tags(loc.get("tags")))
                    if "timeline_uids" in loc:
                        resolved_tls = [
                            uid_map["timeline"][u]
                            for u in (loc.get("timeline_uids") or [])
                            if u in uid_map["timeline"]
                        ]
                        obj.timelines.set(resolved_tls)
                    self._import_attachments(obj, loc.get("attachments") or [], "location")
                    for al in loc.get("aliases") or []:
                        if not isinstance(al, dict) or not al.get("name"):
                            continue
                        al_obj, _ = LocationAlias.objects.get_or_create(location=obj, name=al["name"])
                        al_obj.set_historical_date("valid_from", self._v2_resolve_jdn(al, "valid_from"))
                        al_obj.set_historical_date("valid_to", self._v2_resolve_jdn(al, "valid_to"))
                        al_obj.save()
                    _reg("location", loc, obj)
                    loc_by_name[loc["name"].strip().lower()] = obj
                    loc_pass1.append((loc, obj))
                    _bump("locations", created)

                # Second pass: resolve parent_export_uid / parent_name / parent_location
                for loc, obj in loc_pass1:
                    p_uid = loc.get("parent_export_uid")
                    p_name = loc.get("parent_name") or loc.get("parent_location")
                    if not p_uid and not p_name:
                        continue
                    parent_obj = uid_map["location"].get(p_uid) if p_uid else None
                    if not parent_obj and p_name:
                        parent_obj = loc_by_name.get(str(p_name).strip().lower())
                        if not parent_obj:
                            parent_obj = Location.objects.filter(name=str(p_name).strip(), owner=self.user).first()
                    if not parent_obj:
                        warnings.append(f"Location '{obj.name}': parent location ({p_uid or p_name}) not found.")
                        continue
                    if parent_obj.pk == obj.pk:
                        warnings.append(f"Location '{obj.name}': ignored self-parent reference.")
                        continue
                    old_parent = obj.parent
                    obj.parent = parent_obj
                    try:
                        obj.clean()
                        obj.save(update_fields=["parent"])
                    except Exception as exc:
                        obj.parent = old_parent
                        warnings.append(f"Location '{obj.name}': skipped invalid parent '{parent_obj.name}' ({exc}).")

                # 5. People
                for p in data.get("people") or []:
                    disambig = (p.get("disambiguation") or "").strip()
                    if disambig:
                        existing = Person.objects.filter(name=p["name"], disambiguation=disambig, owner=self.user).first()
                    else:
                        existing = Person.objects.filter(
                            Q(disambiguation="") | Q(disambiguation__isnull=True),
                            name=p["name"],
                            owner=self.user,
                        ).first()

                    b_loc = uid_map["location"].get(p.get("birth_location_export_uid"))
                    if not b_loc and p.get("birth_location_name"):
                        b_loc = Location.objects.filter(name=p["birth_location_name"], owner=self.user).first()
                    d_loc = uid_map["location"].get(p.get("death_location_export_uid"))
                    if not d_loc and p.get("death_location_name"):
                        d_loc = Location.objects.filter(name=p["death_location_name"], owner=self.user).first()

                    created = existing is None
                    obj = existing or Person(name=p["name"], owner=self.user)
                    obj.disambiguation = disambig or None
                    obj.gender = p.get("gender") or "unknown"
                    obj.gender_custom = p.get("gender_custom") or None
                    obj.description = p.get("description") or ""
                    if self._safe_relative_image(p):
                        obj.image = self._safe_relative_image(p)
                    obj.image_attribution = (p.get("image_attribution") or "")[:300]
                    obj.image_source_url = (p.get("image_source_url") or "")[:500]
                    obj.image_license = (p.get("image_license") or "")[:100]
                    obj.link = p.get("link") or None
                    obj.wikipedia_url = p.get("wikipedia_url") or None
                    obj.birth_location = b_loc
                    obj.death_location = d_loc
                    obj.burial_location = p.get("burial_location") or None
                    b_jdn, b_gran, b_prec = self._v2_resolve_date_meta(p, "birth_date")
                    d_jdn, d_gran, d_prec = self._v2_resolve_date_meta(p, "death_date")
                    obj.birth_date_precision = b_prec
                    obj.birth_date_granularity = b_gran
                    obj.death_date_precision = d_prec
                    obj.death_date_granularity = d_gran
                    obj.needs_research = bool(p.get("needs_research", False))
                    obj.is_private = bool(p.get("is_private", False))
                    obj.set_historical_date("birth_date", b_jdn)
                    obj.set_historical_date("death_date", d_jdn)
                    obj.save()

                    if p.get("tags"):
                        obj.tags.set(_resolve_tags(p.get("tags")))
                    if "timeline_uids" in p:
                        resolved_tls = [
                            uid_map["timeline"][u]
                            for u in (p.get("timeline_uids") or [])
                            if u in uid_map["timeline"]
                        ]
                        obj.timelines.set(resolved_tls)
                    self._import_attachments(obj, p.get("attachments") or [], "person")

                    for al in p.get("aliases") or []:
                        if not isinstance(al, dict) or not al.get("name"):
                            continue
                        al_obj, _ = PersonAlias.objects.get_or_create(
                            person=obj,
                            name=al["name"],
                            defaults={"alias_type": al.get("alias_type") or "other"},
                        )
                        al_obj.alias_type = al.get("alias_type") or al_obj.alias_type or "other"
                        vf_jdn, vf_gran, vf_prec = self._v2_resolve_date_meta(al, "valid_from")
                        vt_jdn, vt_gran, vt_prec = self._v2_resolve_date_meta(al, "valid_to")
                        al_obj.valid_from_precision = vf_prec
                        al_obj.valid_from_granularity = vf_gran
                        al_obj.valid_to_precision = vt_prec
                        al_obj.valid_to_granularity = vt_gran
                        al_obj.set_historical_date("valid_from", vf_jdn)
                        al_obj.set_historical_date("valid_to", vt_jdn)
                        al_obj.save()

                    _reg("person", p, obj)
                    _bump("people", created)

                # 6. Relationships (nested on people)
                for p in data.get("people") or []:
                    from_p = uid_map["person"].get(p.get("export_uid")) or self._find_accessible_person(p.get("name"))
                    if not from_p:
                        continue
                    for r in p.get("relationships") or []:
                        to_p = uid_map["person"].get(r.get("to_person_export_uid"))
                        if not to_p and r.get("to_person_name"):
                            to_p = self._find_accessible_person(r["to_person_name"])
                        if not to_p:
                            summary["relationships"]["skipped"] += 1
                            warnings.append(f"Skipped relationship for '{from_p.name}': target person not found.")
                            continue
                        rel_src = uid_map["source"].get(r.get("source_export_uid"))
                        if not rel_src and r.get("source_title"):
                            rel_src = self._find_accessible_source(r["source_title"])
                        r_type = r.get("relationship_type") or r.get("type")
                        s_jdn, s_gran, s_prec = self._v2_resolve_date_meta(r, "start_date")
                        e_jdn, e_gran, e_prec = self._v2_resolve_date_meta(r, "end_date")
                        cit_detail = normalize_citation_detail(r.get("citation_detail")) or None

                        existing_rel = PersonRelationship.objects.filter(
                            from_person=from_p,
                            to_person=to_p,
                            relationship_type=r_type,
                            start_date_jdn=s_jdn,
                            source=rel_src,
                        ).first()
                        if existing_rel is None and rel_src is not None:
                            existing_rel = PersonRelationship.objects.filter(
                                from_person=from_p,
                                to_person=to_p,
                                relationship_type=r_type,
                                start_date_jdn=s_jdn,
                                source__isnull=True,
                            ).first()
                        if existing_rel is None:
                            existing_rel = PersonRelationship.objects.filter(
                                from_person=from_p,
                                to_person=to_p,
                                relationship_type=r_type,
                                start_date_jdn=s_jdn,
                                end_date_jdn=e_jdn,
                            ).first()

                        created = existing_rel is None
                        rel_obj = existing_rel or PersonRelationship(
                            from_person=from_p,
                            to_person=to_p,
                            relationship_type=r_type,
                        )
                        rel_obj.start_date_precision = s_prec
                        rel_obj.start_date_granularity = s_gran
                        rel_obj.end_date_precision = e_prec
                        rel_obj.end_date_granularity = e_gran
                        rel_obj.notes = r.get("notes") or ""
                        rel_obj.source = rel_src
                        rel_obj.citation_detail = cit_detail
                        rel_obj.set_historical_date("start_date", s_jdn)
                        rel_obj.set_historical_date("end_date", e_jdn)
                        rel_obj.save()
                        _bump("relationships", created)

                # 7. MapOverlays
                for ov in data.get("map_overlays") or []:
                    tl_obj = uid_map["timeline"].get(ov.get("timeline_export_uid"))
                    if not tl_obj and ov.get("timeline_name"):
                        tl_obj = Timeline.objects.filter(name=ov["timeline_name"], owner=self.user).first()
                    src_obj = uid_map["source"].get(ov.get("source_export_uid"))
                    if not src_obj and ov.get("source_title"):
                        src_obj = Source.objects.filter(title=ov["source_title"], owner=self.user).first()
                    img_path = self._safe_relative_image(ov)
                    existing_ov = MapOverlay.objects.filter(title=ov["title"], timeline=tl_obj, owner=self.user).first()
                    created = existing_ov is None
                    ov_obj = existing_ov or MapOverlay(title=ov["title"], timeline=tl_obj, owner=self.user)
                    ov_obj.description = ov.get("description") or ""
                    ov_obj.map_type = ov.get("map_type") or "survey"
                    ov_obj.source = src_obj
                    ov_obj.map_date_granularity = ov.get("map_date_granularity") or "year"
                    if img_path:
                        ov_obj.image = img_path
                    ov_obj.corners = ov.get("corners") or {}
                    ov_obj.default_opacity = ov.get("default_opacity") if ov.get("default_opacity") is not None else 0.75
                    ov_obj.z_order = ov.get("z_order") if ov.get("z_order") is not None else 0
                    ov_obj.folder_path = MapOverlay.normalize_folder_path(ov.get("folder_path") or "")
                    ov_obj.is_private = bool(ov.get("is_private", False))
                    ov_obj.set_historical_date("map_date", self._v2_resolve_jdn(ov, "map_date"))
                    ov_obj.save()
                    _reg("map_overlay", ov, ov_obj)
                    _bump("map_overlays", created)

                # 8. Events
                events_list = data.get("events") or []
                for e in events_list:
                    title = e.get("title") or e.get("event_title")
                    start_jdn, start_gran, start_prec = self._v2_resolve_date_meta(e, "start_date")
                    end_jdn, end_gran, end_prec = self._v2_resolve_date_meta(e, "end_date")
                    loc_obj = uid_map["location"].get(e.get("location_export_uid"))
                    if not loc_obj and e.get("location_name"):
                        loc_obj = Location.objects.filter(name=e["location_name"], owner=self.user).first()
                    end_loc_obj = uid_map["location"].get(e.get("end_location_export_uid"))
                    if not end_loc_obj and e.get("end_location_name"):
                        end_loc_obj = Location.objects.filter(name=e["end_location_name"], owner=self.user).first()

                    existing_ev = TimelineEvent.objects.filter(
                        title=title, start_date_jdn=start_jdn, owner=self.user
                    ).first()
                    created = existing_ev is None
                    ev_obj = existing_ev or TimelineEvent(title=title, owner=self.user)
                    ev_obj.description = e.get("description") or ""
                    ev_obj.start_date_precision = start_prec
                    ev_obj.start_date_granularity = start_gran
                    ev_obj.start_time = parse_time(e["start_time"]) if e.get("start_time") else None
                    ev_obj.end_date_precision = end_prec
                    ev_obj.end_date_granularity = end_gran
                    ev_obj.end_time = parse_time(e["end_time"]) if e.get("end_time") else None
                    ev_obj.day_order = e.get("day_order")
                    ev_obj.is_era_band = bool(e.get("is_era_band", False))
                    ev_obj.location = loc_obj
                    ev_obj.end_location = end_loc_obj
                    ev_obj.is_approximate_route = bool(e.get("is_approximate_route", True))
                    ev_obj.link = e.get("link") or None
                    ev_obj.wikipedia_url = e.get("wikipedia_url") or None
                    if self._safe_relative_image(e):
                        ev_obj.image = self._safe_relative_image(e)
                    ev_obj.needs_research = bool(e.get("needs_research", False))
                    ev_obj.is_private = bool(e.get("is_private", False))
                    ev_obj.set_historical_date("start_date", start_jdn)
                    ev_obj.set_historical_date("end_date", end_jdn)
                    ev_obj.save()

                    # Timelines
                    tl_objs = []
                    for t_uid in e.get("timeline_export_uids") or []:
                        if t_uid in uid_map["timeline"]:
                            tl_objs.append(uid_map["timeline"][t_uid])
                    if not tl_objs and e.get("timelines"):
                        tl_objs = list(Timeline.objects.filter(name__in=e["timelines"], owner=self.user))
                    if tl_objs:
                        ev_obj.timelines.set(tl_objs)

                    # Tags
                    if e.get("tags"):
                        ev_obj.tags.set(_resolve_tags(e.get("tags")))

                    # Participants
                    for part in e.get("participants") or []:
                        p_obj = uid_map["person"].get(part.get("person_export_uid"))
                        if not p_obj and part.get("person_name"):
                            p_obj = Person.objects.filter(name=part["person_name"], owner=self.user).first()
                        if not p_obj:
                            continue
                        ep_src = uid_map["source"].get(part.get("source_export_uid"))
                        if not ep_src and part.get("source_title"):
                            ep_src = Source.objects.filter(title=part["source_title"], owner=self.user).first()
                        EventParticipant.objects.update_or_create(
                            event=ev_obj,
                            person=p_obj,
                            defaults={"role": part.get("role") or "", "source": ep_src},
                        )

                    # Attachments & gallery
                    self._import_attachments(ev_obj, e.get("attachments") or [], "event")
                    primary_img_path = ev_obj.image.name if ev_obj.image else self._safe_relative_image(e)
                    for img in e.get("images") or []:
                        img_p = self._safe_relative_image({"image_path": img.get("path")})
                        if img_p and img_p != primary_img_path:
                            EventImage.objects.update_or_create(
                                event=ev_obj,
                                image=img_p,
                                defaults={
                                    "caption": img.get("caption") or "",
                                    "image_attribution": (img.get("image_attribution") or "")[:300],
                                    "image_source_url": (img.get("image_source_url") or "")[:500],
                                    "image_license": (img.get("image_license") or "")[:100],
                                },
                            )

                    _reg("event", e, ev_obj)
                    _bump("events", created)

                # Second pass: parent event hierarchy
                for e in events_list:
                    child_ev = uid_map["event"].get(e.get("export_uid"))
                    if not child_ev:
                        continue
                    parent_ev = uid_map["event"].get(e.get("parent_export_uid"))
                    if not parent_ev and e.get("parent_title"):
                        parent_ev = TimelineEvent.objects.filter(title=e["parent_title"], owner=self.user).first()
                    if parent_ev and parent_ev.pk != child_ev.pk:
                        TimelineEvent.objects.filter(pk=child_ev.pk).update(parent=parent_ev)

                # 9. Stories & StoryEvents (stops + interludes)
                for st in data.get("stories") or []:
                    tl_obj = uid_map["timeline"].get(st.get("timeline_export_uid"))
                    if not tl_obj and st.get("timeline_name"):
                        tl_obj = Timeline.objects.filter(name=st["timeline_name"], owner=self.user).first()
                    story_obj, created = Story.objects.update_or_create(
                        title=st["title"],
                        owner=self.user,
                        defaults={
                            "subtitle": st.get("subtitle") or None,
                            "timeline": tl_obj,
                            "description": st.get("description") or "",
                            "conclusion": st.get("conclusion") or None,
                            "color": st.get("color") or "#8B5CF6",
                            "needs_research": bool(st.get("needs_research", False)),
                            "is_private": bool(st.get("is_private", False)),
                        },
                    )
                    if st.get("cover_image_path") and not str(st["cover_image_path"]).startswith(("http://", "https://")):
                        story_obj.cover_image = st["cover_image_path"]
                        story_obj.save(update_fields=["cover_image"])
                    if st.get("tags"):
                        story_obj.tags.set(_resolve_tags(st.get("tags")))

                    for stop in st.get("stops") or []:
                        ev_obj = uid_map["event"].get(stop.get("event_export_uid"))
                        if not ev_obj and stop.get("event_title"):
                            ev_obj = TimelineEvent.objects.filter(title=stop["event_title"], owner=self.user).first()
                        ov_obj = uid_map["map_overlay"].get(stop.get("map_overlay_export_uid"))
                        if not ov_obj and stop.get("map_overlay_title"):
                            ov_obj = MapOverlay.objects.filter(title=stop["map_overlay_title"], owner=self.user).first()
                        stop_img = self._safe_relative_image(stop)
                        defaults = {
                            "sequence": stop.get("sequence", 0),
                            "heading": stop.get("heading") or None,
                            "narrative": stop.get("narrative") or None,
                            "replace_event_description": bool(stop.get("replace_event_description", False)),
                            "image_caption": stop.get("image_caption") or None,
                            "map_overlay": ov_obj,
                            "map_zoom": stop.get("map_zoom"),
                        }
                        if stop_img:
                            defaults["image"] = stop_img
                        if ev_obj:
                            StoryEvent.objects.update_or_create(story=story_obj, event=ev_obj, defaults=defaults)
                        else:
                            interlude = StoryEvent.objects.filter(
                                story=story_obj,
                                event__isnull=True,
                                sequence=defaults["sequence"],
                                heading=defaults["heading"],
                            ).first()
                            if interlude:
                                for k, v in defaults.items():
                                    setattr(interlude, k, v)
                                interlude.save()
                            else:
                                StoryEvent.objects.create(story=story_obj, event=None, **defaults)

                    _reg("story", st, story_obj)
                    _bump("stories", created)

                # 10. MapAnnotations
                for ann in data.get("map_annotations") or []:
                    tl_obj = uid_map["timeline"].get(ann.get("timeline_export_uid"))
                    ov_obj = uid_map["map_overlay"].get(ann.get("overlay_export_uid"))
                    ov_objs = []
                    seen_ov_ids = set()
                    for ov_uid in ann.get("map_overlay_export_uids") or []:
                        resolved_ov = uid_map["map_overlay"].get(ov_uid)
                        if resolved_ov and resolved_ov.id not in seen_ov_ids:
                            seen_ov_ids.add(resolved_ov.id)
                            ov_objs.append(resolved_ov)
                    if ov_obj and ov_obj.id not in seen_ov_ids:
                        seen_ov_ids.add(ov_obj.id)
                        ov_objs.insert(0, ov_obj)
                    primary_ov = ov_obj or (ov_objs[0] if ov_objs else None)
                    ev_obj = uid_map["event"].get(ann.get("event_export_uid"))
                    loc_obj = uid_map["location"].get(ann.get("location_export_uid"))
                    src_obj = uid_map["source"].get(ann.get("source_export_uid"))
                    ann_obj, created = MapAnnotation.objects.update_or_create(
                        label=ann.get("label") or "Annotation",
                        kind=ann.get("kind") or "pin",
                        timeline=tl_obj,
                        owner=self.user,
                        defaults={
                            "overlay": primary_ov,
                            "folder_path": MapAnnotation.normalize_folder_path(ann.get("folder_path") or ""),
                            "notes": ann.get("notes") or "",
                            "image_attribution": (ann.get("image_attribution") or "")[:300],
                            "image_source_url": (ann.get("image_source_url") or "")[:500],
                            "image_license": (ann.get("image_license") or "")[:100],
                            "color": ann.get("color") or "#2563eb",
                            "style": ann.get("style") or {},
                            "geometry": ann.get("geometry") or {},
                            "event": ev_obj,
                            "location": loc_obj,
                            "source": src_obj,
                            "is_private": bool(ann.get("is_private", False)),
                        },
                    )
                    if "map_overlay_export_uids" in ann or ov_objs:
                        ann_obj.map_overlays.set(ov_objs)
                    if self._safe_relative_image(ann):
                        ann_obj.image = self._safe_relative_image(ann)
                        ann_obj.save(update_fields=["image"])
                    p_objs = [uid_map["person"][u] for u in (ann.get("people_export_uids") or []) if u in uid_map["person"]]
                    if p_objs:
                        ann_obj.people.set(p_objs)
                    _reg("map_annotation", ann, ann_obj)
                    _bump("map_annotations", created)

                # 11. Generic Relations across all entity types
                generic_specs = [
                    ("timeline", "timelines", Timeline),
                    ("source", "sources", Source),
                    ("location", "locations", Location),
                    ("person", "people", Person),
                    ("event", "events", TimelineEvent),
                    ("story", "stories", Story),
                ]
                for kind, plural, model_cls in generic_specs:
                    ct = ContentType.objects.get_for_model(model_cls)
                    for item in data.get(plural) or []:
                        obj = uid_map[kind].get(item.get("export_uid"))
                        if not obj:
                            continue

                        note_uid_map = {}
                        note_text_map = {}
                        existing_notes = list(
                            SourcedNote.objects.filter(content_type=ct, object_id=obj.id).order_by("id")
                        )
                        for sn in item.get("sourced_notes") or []:
                            sn_src = uid_map["source"].get(sn.get("source_export_uid"))
                            if not sn_src and sn.get("source_title"):
                                sn_src = self._find_accessible_source(sn["source_title"])
                            sn_text = (sn.get("text") or "").strip()
                            sn_detail = (sn.get("citation_detail") or "").strip()
                            sn_type = (sn.get("note_type") or "fact").strip().lower()
                            sn_label = self._v2_normalize_ws(sn.get("label") or "")
                            norm_text = self._v2_normalize_ws(sn_text)
                            norm_detail = self._v2_normalize_ws(sn_detail)
                            sn_src_id = sn_src.id if sn_src else None

                            matched_note = None
                            for ex_n in existing_notes:
                                if (
                                    ex_n.source_id == sn_src_id
                                    and (ex_n.note_type or "fact").strip().lower() == sn_type
                                    and self._v2_normalize_ws(ex_n.label) == sn_label
                                    and self._v2_normalize_ws(ex_n.text) == norm_text
                                    and self._v2_normalize_ws(ex_n.citation_detail) == norm_detail
                                ):
                                    matched_note = ex_n
                                    break

                            sn_passage_meta = sn.get("passage_meta") if isinstance(sn.get("passage_meta"), dict) else {}
                            if matched_note is not None:
                                n_created = False
                                note_obj = matched_note
                                note_obj.note_type = sn.get("note_type") or note_obj.note_type or "fact"
                                if sn.get("label"):
                                    note_obj.label = sn.get("label")
                                if sn.get("date_context"):
                                    note_obj.date_context = sn.get("date_context")
                                if sn.get("dispute_group"):
                                    note_obj.dispute_group = sn.get("dispute_group")
                                if sn_passage_meta:
                                    note_obj.passage_meta = sn_passage_meta
                                note_obj.is_private = bool(sn.get("is_private", note_obj.is_private))
                                note_obj.save()
                            else:
                                n_created = True
                                note_obj = SourcedNote.objects.create(
                                    content_type=ct,
                                    object_id=obj.id,
                                    text=sn_text,
                                    owner=self.user,
                                    note_type=sn.get("note_type") or "fact",
                                    label=sn.get("label") or "",
                                    date_context=sn.get("date_context") or "",
                                    source=sn_src,
                                    citation_detail=sn_detail,
                                    dispute_group=sn.get("dispute_group") or None,
                                    sequence=sn.get("sequence", 0),
                                    is_private=bool(sn.get("is_private", False)),
                                    passage_meta=sn_passage_meta,
                                )
                                existing_notes.append(note_obj)
                            if sn.get("export_uid"):
                                note_uid_map[sn["export_uid"]] = note_obj
                            if note_obj.text:
                                note_text_map[note_obj.text] = note_obj
                            _bump("sourced_notes", n_created)

                        for df in item.get("disputed_facts") or []:
                            df_src = uid_map["source"].get(df.get("source_export_uid"))
                            if not df_src and df.get("source_title"):
                                df_src = Source.objects.filter(title=df["source_title"], owner=self.user).first()
                            d_note = note_uid_map.get(df.get("disputed_note_export_uid")) or note_text_map.get(df.get("disputed_note_text") or "")
                            _, df_created = DisputedFact.objects.update_or_create(
                                content_type=ct,
                                object_id=obj.id,
                                field_name=df["field_name"],
                                alternative_value=df["alternative_value"],
                                source=df_src,
                                owner=self.user,
                                defaults={
                                    "claim_label": df.get("claim_label") or None,
                                    "disputed_note": d_note,
                                    "citation_detail": df.get("citation_detail") or None,
                                    "notes": df.get("notes") or "",
                                    "is_resolved": bool(df.get("is_resolved", False)),
                                },
                            )
                            _bump("disputed_facts", df_created)

                        for cit in item.get("citations") or []:
                            cit_src = uid_map["source"].get(cit.get("source_export_uid"))
                            if not cit_src and cit.get("source_title"):
                                cit_src = Source.objects.filter(title=cit["source_title"], owner=self.user).first()
                            if not cit_src:
                                continue
                            _, c_created = EntityCitation.objects.update_or_create(
                                content_type=ct,
                                object_id=obj.id,
                                field_name=cit.get("field_name") or "description",
                                source=cit_src,
                                defaults={"citation_detail": cit.get("citation_detail") or ""},
                            )
                            _bump("citations", c_created)

                        for rq in item.get("research_questions") or []:
                            _, rq_created = ResearchQuestion.objects.update_or_create(
                                content_type=ct,
                                object_id=obj.id,
                                question=rq["question"],
                                owner=self.user,
                                defaults={
                                    "answer": rq.get("answer") or "",
                                    "status": rq.get("status") or "open",
                                    "priority": rq.get("priority") or "medium",
                                },
                            )
                            _bump("research_questions", rq_created)

                # 12. Merge Audit Logs
                for entry in data.get("merge_audit_logs") or []:
                    entity_type = entry.get("entity_type")
                    survivor_id = entry.get("survivor_id")
                    absorbed_id = entry.get("absorbed_id")
                    if not entity_type or survivor_id is None or absorbed_id is None:
                        continue
                    merged_by = User.objects.filter(username=entry.get("merged_by")).first() if entry.get("merged_by") else None
                    _, m_created = MergeAuditLog.objects.get_or_create(
                        entity_type=entity_type,
                        survivor_id=survivor_id,
                        absorbed_id=absorbed_id,
                        survivor_label=(entry.get("survivor_label") or "")[:255],
                        absorbed_label=(entry.get("absorbed_label") or "")[:255],
                        defaults={
                            "snapshot_json": entry.get("snapshot_json") or {},
                            "summary": entry.get("summary") or {},
                            "merged_by": merged_by,
                        },
                    )
                    if m_created:
                        summary["merge_audit_logs"]["created"] += 1

                if mode == "dry_run":
                    transaction.set_rollback(True)

        except Exception as exc:
            return {
                "ok": False,
                "mode": mode,
                "errors": [f"Import failed: {str(exc)}"],
                "warnings": warnings,
                "summary": summary,
            }

        if mode == "commit":
            cache.clear()

        return {
            "ok": True,
            "mode": mode,
            "errors": [],
            "warnings": warnings,
            "summary": summary,
        }
