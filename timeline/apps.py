from django.apps import AppConfig


class TimelineConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'timeline'

    def ready(self):
        from .signals import register_media_signals, register_provenance_signals
        register_media_signals()
        register_provenance_signals()
