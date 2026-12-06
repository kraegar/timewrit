import csv
import io
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Tuple
from datetime import datetime
from ..models import TimelineEvent, EventParticipant, Location, Person, Timeline, Source, EntityCitation
from ..dates import parse_historical_date, jdn_to_date_or_none, date_to_jdn
from django.contrib.contenttypes.models import ContentType
from django.utils.dateparse import parse_date, parse_time
from dateutil import parser as dateutil_parser

class BaseImporter(ABC):
    """
    Abstract base class for all data importers.
    """
    def __init__(self, user=None):
        self.user = user
        
    @abstractmethod
    def parse(self, file_obj) -> List[Dict[str, Any]]:
        pass

    def import_data(self, file_obj):
        parsed_data = self.parse(file_obj)
        created_count = 0
        errors = []

        for row in parsed_data:
            try:
                self.create_record(row)
                created_count += 1
            except Exception as e:
                errors.append(f"Error importing row {row}: {str(e)}")
        
        return created_count, errors

    @abstractmethod
    def create_record(self, data: Dict[str, Any]):
        pass

    def _get_or_create_sources(self, sources_str: str) -> List[Source]:
        """Parses a comma-separated string of sources and creates Source records."""
        sources = []
        if not sources_str:
            return sources
        
        names = [s.strip() for s in sources_str.split(',') if s.strip()]
        for name in names:
            source, _ = Source.objects.get_or_create(title=name)
            if not source.owner and self.user and self.user.is_authenticated:
                source.owner = self.user
                source.save()
            sources.append(source)
        return sources

    def _get_or_create_timelines(self, timelines_str: str) -> List[Timeline]:
        timelines = []
        if not timelines_str:
            return timelines
        
        names = [t.strip() for t in timelines_str.split(',') if t.strip()]
        for name in names:
            tl, _ = Timeline.objects.get_or_create(name=name)
            if not tl.owner and self.user and self.user.is_authenticated:
                tl.owner = self.user
                tl.save()
            timelines.append(tl)
        return timelines

    def _parse_historical_date(self, raw: str):
        """
        Parse a date string (including BCE ISO '-0043-03-15' or '44 BCE')
        into (jdn | None, date | None, display: str | None).
        """
        if not raw:
            return None, None, None
        s = str(raw).strip()
        if not s:
            return None, None, None

        jdn, _ = parse_historical_date(s)
        if jdn is not None:
            return jdn, jdn_to_date_or_none(jdn), None

        # Fallback to dateutil fuzzy parse
        try:
            parsed = dateutil_parser.parse(s, fuzzy=True).date()
            return date_to_jdn(parsed), parsed, None
        except (ValueError, TypeError):
            return None, None, s

    def _parse_date_field(self, raw: str):
        """
        Parse a date string (e.g. "1847-06-01" or "June 1, 1847").

        Returns a tuple (date | None, display: str | None).
        """
        _, d, display = self._parse_historical_date(raw)
        return d, display


class EventImporter(BaseImporter):
    """
    Importer for Events CSV.
    Headers: title, description, start_date, start_time, end_date, end_time,
             day_order, is_era_band, location, end_location, people,
             participant_roles, timelines, link, sources
    Supports BCE dates: e.g. "-0043-03-15", "44 BCE", "44 BC", "c. 500 BCE"
    """
    def parse(self, file_obj) -> List[Dict[str, Any]]:
        if isinstance(file_obj, bytes):
            file_obj = io.StringIO(file_obj.decode('utf-8'))
        elif hasattr(file_obj, 'read'):
            content = file_obj.read()
            if isinstance(content, bytes):
                content = content.decode('utf-8')
            file_obj = io.StringIO(content)

        reader = csv.DictReader(file_obj)
        results = []
        for row in reader:
            if not row.get('title') or not row.get('start_date'):
                continue

            raw_start = row['start_date'].strip()
            s_jdn, s_date, s_display = self._parse_historical_date(raw_start)
            row['start_date_jdn'] = s_jdn
            row['start_date'] = s_date
            row['start_date_display'] = s_display

            if row.get('end_date'):
                raw_end = row['end_date'].strip()
                e_jdn, e_date, e_display = self._parse_historical_date(raw_end)
                row['end_date_jdn'] = e_jdn
                row['end_date'] = e_date
                row['end_date_display'] = e_display
            else:
                row['end_date_jdn'] = None
                row['end_date'] = None
                row['end_date_display'] = None

            results.append(row)
        return results

    def create_record(self, data: Dict[str, Any]):
        location = None
        if data.get('location'):
            location, _ = Location.objects.get_or_create(name=data['location'].strip())

        end_location = None
        if data.get('end_location'):
            end_location, _ = Location.objects.get_or_create(name=data['end_location'].strip())

        timelines = self._get_or_create_timelines(data.get('timelines', ''))
        sources = self._get_or_create_sources(data.get('sources', ''))

        raw_day_order = (data.get('day_order') or '').strip()
        day_order = int(raw_day_order) if raw_day_order.lstrip('-').isdigit() else None

        raw_era = str(data.get('is_era_band') or '').strip().lower()
        is_era_band = raw_era in ('1', 'true', 'yes', 'y')

        start_time = parse_time(data['start_time'].strip()) if (data.get('start_time') or '').strip() else None
        end_time = parse_time(data['end_time'].strip()) if (data.get('end_time') or '').strip() else None

        event = TimelineEvent(
            title=data.get('title'),
            description=data.get('description', ''),
            start_time=start_time,
            end_time=end_time,
            day_order=day_order,
            is_era_band=is_era_band,
            location=location,
            end_location=end_location,
            link=data.get('link', ''),
            owner=self.user if self.user and self.user.is_authenticated else None,
        )
        event.set_historical_date('start_date', data.get('start_date_jdn'))
        event.set_historical_date('end_date', data.get('end_date_jdn'))
        event.save()

        if data.get('participant_roles'):
            entries = [p.strip() for p in data['participant_roles'].split(';') if p.strip()]
            for entry in entries:
                if ':' in entry:
                    p_name, role = entry.split(':', 1)
                    p_name, role = p_name.strip(), role.strip()
                else:
                    p_name, role = entry, ''
                if not p_name:
                    continue
                person, _ = Person.objects.get_or_create(name=p_name)
                EventParticipant.objects.update_or_create(
                    event=event,
                    person=person,
                    defaults={'role': role},
                )
        elif data.get('people'):
            names = [t.strip() for t in data['people'].split(',') if t.strip()]
            for name in names:
                person, _ = Person.objects.get_or_create(name=name)
                EventParticipant.objects.get_or_create(event=event, person=person)

        if timelines:
            event.timelines.set(timelines)
        if sources:
            ct = ContentType.objects.get_for_model(TimelineEvent)
            for src in sources:
                EntityCitation.objects.get_or_create(
                    content_type=ct,
                    object_id=event.pk,
                    field_name='description',
                    source=src,
                    defaults={'citation_detail': ''},
                )

        return event

class PersonImporter(BaseImporter):
    """
    Importer for People CSV.
    Headers: name, description, birth_date, death_date, timelines, link, sources
    Supports BCE dates: e.g. "-0043-03-15", "44 BCE", "44 BC"
    """
    def parse(self, file_obj) -> List[Dict[str, Any]]:
        if isinstance(file_obj, bytes):
            file_obj = io.StringIO(file_obj.decode('utf-8'))
        elif hasattr(file_obj, 'read'):
            content = file_obj.read()
            if isinstance(content, bytes):
                content = content.decode('utf-8')
            file_obj = io.StringIO(content)

        reader = csv.DictReader(file_obj)
        results = []
        for row in reader:
            if not row.get('name'):
                continue

            if row.get('birth_date'):
                b_jdn, b_date, b_display = self._parse_historical_date(row['birth_date'].strip())
                row['birth_date_jdn'] = b_jdn
                row['birth_date'] = b_date
                row['birth_date_display'] = b_display
            else:
                row['birth_date_jdn'] = None
                row['birth_date_display'] = None

            if row.get('death_date'):
                d_jdn, d_date, d_display = self._parse_historical_date(row['death_date'].strip())
                row['death_date_jdn'] = d_jdn
                row['death_date'] = d_date
                row['death_date_display'] = d_display
            else:
                row['death_date_jdn'] = None
                row['death_date_display'] = None

            results.append(row)
        return results

    def create_record(self, data: Dict[str, Any]):
        sources = self._get_or_create_sources(data.get('sources', ''))

        person, _ = Person.objects.get_or_create(name=data['name'].strip())

        if data.get('description'):
            person.description = data.get('description')
        if data.get('birth_date_jdn') is not None:
            person.set_historical_date('birth_date', data['birth_date_jdn'])
        if data.get('death_date_jdn') is not None:
            person.set_historical_date('death_date', data['death_date_jdn'])
        if data.get('link'):
            person.link = data.get('link')

        if not person.owner and self.user and self.user.is_authenticated:
            person.owner = self.user

        person.save()

        # Assuming person model has timelines (it doesn't directly, events do, but we could add people to timelines?).
        # Wait, models.py: Timeline has events. Timeline tracking for Person isn't direct.
        # Typically People are mapped via TimelineEvents.
        # For now we'll ignore timelines for people unless we create dummy events. We'll skip timelines for Person.
        
        if sources:
            ct = ContentType.objects.get_for_model(Person)
            for src in sources:
                EntityCitation.objects.get_or_create(
                    content_type=ct,
                    object_id=person.pk,
                    field_name='description',
                    source=src,
                    defaults={'citation_detail': ''},
                )
            
        return person

class LocationImporter(BaseImporter):
    """
    Importer for Locations CSV.
    Headers: name, description, coordinates, link, sources
    """
    def parse(self, file_obj) -> List[Dict[str, Any]]:
        if isinstance(file_obj, bytes):
            file_obj = io.StringIO(file_obj.decode('utf-8'))
        elif hasattr(file_obj, 'read'):
             content = file_obj.read().decode('utf-8')
             file_obj = io.StringIO(content)

        reader = csv.DictReader(file_obj)
        results = []
        for row in reader:
            if not row.get('name'):
                continue
            results.append(row)
        return results

    def create_record(self, data: Dict[str, Any]):
        sources = self._get_or_create_sources(data.get('sources', ''))

        location, created = Location.objects.get_or_create(name=data['name'].strip())
        
        if data.get('description'):
            location.description = data.get('description')
        if data.get('coordinates'):
            location.coordinates = data.get('coordinates')

        if not location.owner and self.user and self.user.is_authenticated:
            location.owner = self.user

        location.save()

        if sources:
            ct = ContentType.objects.get_for_model(Location)
            for src in sources:
                EntityCitation.objects.get_or_create(
                    content_type=ct,
                    object_id=location.pk,
                    field_name='description',
                    source=src,
                    defaults={'citation_detail': ''},
                )
            
        return location
