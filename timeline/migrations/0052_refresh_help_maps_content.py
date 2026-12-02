import importlib

from django.db import migrations

_help_refresh_mod = importlib.import_module('timeline.migrations.0048_refresh_help_content')


class Migration(migrations.Migration):

    dependencies = [
        ('timeline', '0051_alter_mapoverlay_image'),
    ]

    operations = [
        migrations.RunPython(_help_refresh_mod.refresh_help_content, migrations.RunPython.noop),
    ]
