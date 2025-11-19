from django.contrib import admin
from django.apps import apps


# Auto-register all models in this app to the default admin site
def _auto_register_app_models(app_label: str):
	try:
		app_config = apps.get_app_config(app_label)
	except LookupError:
		return
	for model in app_config.get_models():
		if model not in admin.site._registry:
			try:
				admin.site.register(model)
			except Exception:
				pass


_auto_register_app_models('notifications')
