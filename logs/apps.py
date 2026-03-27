from django.apps import AppConfig


class LogsConfig(AppConfig):
    default_auto_field = 'django.db.models.BigAutoField'
    name = 'logs'
    verbose_name = 'Activity Logs'
    
    def ready(self):
        # hh Import signal handlers to ensure they're connected when app is ready
        try:
            from . import signals  # noqa: F401
            from . import security_signals  # noqa: F401
        except Exception:
            # Avoid raising exceptions during migrations or other operations
            pass
