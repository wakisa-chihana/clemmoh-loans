from django.contrib import admin
from django.apps import apps
import sys


def _register_all_models_to_admin():
    """
    Register all models from installed apps to Django's default admin site.
    
    This provides a fallback registration for models that don't have custom
    ModelAdmin classes defined. Models with custom admin classes will be
    ignored due to AlreadyRegistered exception handling.
    
    Features:
    - Skips registration during management commands like 'makemigrations' and 'migrate'
    - Gracefully handles already registered models
    - Provides basic admin interface for models without custom configurations
    - Fails silently on models that can't be registered (e.g., proxy models)
    """
    # Skip auto-registration during certain management commands to avoid issues
    if len(sys.argv) > 1 and sys.argv[1] in ("makemigrations", "migrate", "check"):
        return

    # Track statistics for logging
    registered_count = 0
    already_registered_count = 0
    failed_count = 0

    for app_config in apps.get_app_configs():
        # Skip Django's built-in apps to reduce noise
        if app_config.name.startswith('django.'):
            continue
            
        for model in app_config.get_models():
            try:
                admin.site.register(model)
                registered_count += 1
            except admin.sites.AlreadyRegistered:
                # Model already has a custom registration - this is expected and good
                already_registered_count += 1
                continue
            except Exception:
                # Some models can't be registered (proxy models, abstract models, etc.)
                failed_count += 1
                continue


# Auto-register models on module import
_register_all_models_to_admin()


# Customize the admin site
admin.site.site_header = "Clemmoh Loans Administration"
admin.site.site_title = "Clemmoh Loans Admin"
admin.site.index_title = "Welcome to Clemmoh Loans Administration"
