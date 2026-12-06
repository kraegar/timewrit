from django.db import migrations


def migrate_legacy_sources_and_notes(apps, schema_editor):
    TimelineEvent = apps.get_model('timeline', 'TimelineEvent')
    Person = apps.get_model('timeline', 'Person')
    Location = apps.get_model('timeline', 'Location')
    Source = apps.get_model('timeline', 'Source')
    Timeline = apps.get_model('timeline', 'Timeline')
    Story = apps.get_model('timeline', 'Story')
    EntityCitation = apps.get_model('timeline', 'EntityCitation')
    SourcedNote = apps.get_model('timeline', 'SourcedNote')
    ContentType = apps.get_model('contenttypes', 'ContentType')

    def get_ct(model_name):
        ct, _ = ContentType.objects.get_or_create(app_label='timeline', model=model_name)
        return ct

    def add_citation(ct, object_id, field_name, source_id):
        if not source_id:
            return
        EntityCitation.objects.get_or_create(
            content_type=ct,
            object_id=object_id,
            field_name=field_name,
            source_id=source_id,
            defaults={'citation_detail': ''},
        )

    def add_researcher_note(ct, obj):
        text = (getattr(obj, 'researcher_notes', None) or '').strip()
        if not text:
            return
        SourcedNote.objects.get_or_create(
            content_type=ct,
            object_id=obj.pk,
            note_type='note',
            label='Researcher Note',
            text=text,
            is_private=True,
            defaults={
                'owner_id': getattr(obj, 'owner_id', None),
                'sequence': 0,
            },
        )

    event_ct = get_ct('timelineevent')
    for ev in TimelineEvent.objects.prefetch_related('description_sources').all():
        for src in ev.description_sources.all():
            add_citation(event_ct, ev.pk, 'description', src.pk)
        add_citation(event_ct, ev.pk, 'start_date', ev.start_date_source_id)
        add_citation(event_ct, ev.pk, 'end_date', ev.end_date_source_id)
        add_citation(event_ct, ev.pk, 'location', ev.location_source_id)
        add_citation(event_ct, ev.pk, 'end_location', ev.end_location_source_id)
        add_researcher_note(event_ct, ev)

    person_ct = get_ct('person')
    for person in Person.objects.prefetch_related('description_sources').all():
        for src in person.description_sources.all():
            add_citation(person_ct, person.pk, 'description', src.pk)
        add_citation(person_ct, person.pk, 'birth_date', person.birth_date_source_id)
        add_citation(person_ct, person.pk, 'birth_location', person.birth_location_source_id)
        add_citation(person_ct, person.pk, 'death_date', person.death_date_source_id)
        add_citation(person_ct, person.pk, 'death_location', person.death_location_source_id)
        add_citation(person_ct, person.pk, 'burial_location', person.burial_location_source_id)
        add_researcher_note(person_ct, person)

    loc_ct = get_ct('location')
    for loc in Location.objects.prefetch_related('description_sources').all():
        for src in loc.description_sources.all():
            add_citation(loc_ct, loc.pk, 'description', src.pk)
        add_citation(loc_ct, loc.pk, 'coordinates', loc.coordinates_source_id)
        add_citation(loc_ct, loc.pk, 'established_date', loc.established_date_source_id)
        add_citation(loc_ct, loc.pk, 'ceased_date', loc.ceased_date_source_id)
        add_researcher_note(loc_ct, loc)

    source_ct = get_ct('source')
    for src in Source.objects.all():
        add_researcher_note(source_ct, src)

    timeline_ct = get_ct('timeline')
    for tl in Timeline.objects.all():
        add_researcher_note(timeline_ct, tl)

    story_ct = get_ct('story')
    for story in Story.objects.all():
        add_researcher_note(story_ct, story)


class Migration(migrations.Migration):

    dependencies = [
        ('timeline', '0066_cleanup_auto_generated_and_public_comment'),
        ('contenttypes', '0002_remove_content_type_name'),
    ]

    operations = [
        migrations.RunPython(migrate_legacy_sources_and_notes, migrations.RunPython.noop),
    ]
