import json
from pathlib import Path
from django.db import migrations


def refresh_help_content(apps, schema_editor):
    json_path = Path(__file__).resolve().parent.parent / 'help_assets' / 'help_data.json'
    if not json_path.exists():
        return

    with json_path.open('r', encoding='utf-8') as f:
        data = json.load(f)

    HelpCategory = apps.get_model('timeline', 'HelpCategory')
    HelpTopic = apps.get_model('timeline', 'HelpTopic')
    HelpImage = apps.get_model('timeline', 'HelpImage')

    category_map = {}
    for cat_data in data.get('categories', []):
        cat, _ = HelpCategory.objects.update_or_create(
            name=cat_data['name'],
            defaults={'order': cat_data['order']},
        )
        category_map[cat.name] = cat

    for topic_data in data.get('topics', []):
        category = category_map.get(topic_data['category_name'])
        if not category:
            continue

        topic, _ = HelpTopic.objects.update_or_create(
            slug=topic_data['slug'],
            defaults={
                'title': topic_data['title'],
                'category': category,
                'content': topic_data['content'],
                'order': topic_data['order'],
                'is_published': topic_data['is_published'],
            },
        )
        # Clear stale Classic UI screenshots when a topic no longer declares legacy images.
        if not topic_data.get('images'):
            HelpImage.objects.filter(topic=topic).delete()

    retired_slugs = data.get('retired_slugs', [])
    if retired_slugs:
        HelpTopic.objects.filter(slug__in=retired_slugs).delete()


class Migration(migrations.Migration):

    dependencies = [
        ('timeline', '0047_source_source_tier'),
    ]

    operations = [
        migrations.RunPython(refresh_help_content, migrations.RunPython.noop),
    ]
