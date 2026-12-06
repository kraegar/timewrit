from django.db import migrations


def normalize_colors(apps, schema_editor):
    from timeline.models import normalize_hex_color

    Tag = apps.get_model("timeline", "Tag")
    for tag in Tag.objects.all().iterator():
        cleaned = normalize_hex_color(tag.color, default="#3B82F6")
        if cleaned != tag.color:
            Tag.objects.filter(pk=tag.pk).update(color=cleaned)

    Story = apps.get_model("timeline", "Story")
    for story in Story.objects.all().iterator():
        cleaned = normalize_hex_color(story.color, default="#8B5CF6")
        if cleaned != story.color:
            Story.objects.filter(pk=story.pk).update(color=cleaned)


class Migration(migrations.Migration):

    dependencies = [
        ("timeline", "0072_historicalsource"),
    ]

    operations = [
        migrations.RunPython(normalize_colors, migrations.RunPython.noop),
    ]
