from django.db import migrations


def delete_auto_generated_events(apps, schema_editor):
    TimelineEvent = apps.get_model('timeline', 'TimelineEvent')
    TimelineEvent.objects.filter(is_auto_generated=True).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('timeline', '0064_batch_1_schema_completeness'),
    ]

    operations = [
        migrations.RunPython(delete_auto_generated_events, migrations.RunPython.noop),
    ]
