from django.contrib import admin
from django.apps import apps
import sys


def _register_all_models_to_admin():
    """Register all models from all installed apps to Django's default admin.site.

    - Skips registration during `makemigrations`/`migrate` to avoid import-time DB access.
    - Ignores models that are already registered (including those with custom ModelAdmin).
    """
    # Avoid importing models while running migrations or similar commands
    if len(sys.argv) > 1 and sys.argv[1] in ("makemigrations", "migrate"):
        return

    for app_config in apps.get_app_configs():
        for model in app_config.get_models():
            try:
                admin.site.register(model)
            except admin.sites.AlreadyRegistered:
                # Model already has a registration (explicit ModelAdmin or other code)
                continue
            except Exception:
                # Best-effort: don't break startup on exotic model registration issues
                continue


_register_all_models_to_admin()
