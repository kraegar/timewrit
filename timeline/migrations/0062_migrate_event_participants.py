from django.db import migrations, models


def copy_people_to_event_participants(apps, schema_editor):
    TimelineEvent = apps.get_model('timeline', 'TimelineEvent')
    EventParticipant = apps.get_model('timeline', 'EventParticipant')
    db_alias = schema_editor.connection.alias
    ThroughModel = TimelineEvent.people.through
    rows = ThroughModel.objects.using(db_alias).all()
    participants = [
        EventParticipant(
            event_id=row.timelineevent_id,
            person_id=row.person_id,
            role='',
            source=None,
        )
        for row in rows
    ]
    if participants:
        EventParticipant.objects.using(db_alias).bulk_create(participants, ignore_conflicts=True)


def reverse_copy_event_participants_to_people(apps, schema_editor):
    TimelineEvent = apps.get_model('timeline', 'TimelineEvent')
    EventParticipant = apps.get_model('timeline', 'EventParticipant')
    db_alias = schema_editor.connection.alias
    ThroughModel = TimelineEvent.people.through
    rows = EventParticipant.objects.using(db_alias).all()
    links = [
        ThroughModel(
            timelineevent_id=row.event_id,
            person_id=row.person_id,
        )
        for row in rows
    ]
    if links:
        ThroughModel.objects.using(db_alias).bulk_create(links, ignore_conflicts=True)


class Migration(migrations.Migration):

    dependencies = [
        ('timeline', '0061_phase1_schema_additions'),
    ]

    operations = [
        migrations.RunPython(
            copy_people_to_event_participants,
            reverse_copy_event_participants_to_people,
        ),
        migrations.RemoveField(
            model_name='timelineevent',
            name='people',
        ),
        migrations.AddField(
            model_name='timelineevent',
            name='people',
            field=models.ManyToManyField(
                blank=True,
                related_name='events',
                through='timeline.EventParticipant',
                to='timeline.person',
            ),
        ),
    ]
