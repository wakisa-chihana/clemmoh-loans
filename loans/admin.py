from django.contrib import admin
from django.apps import apps
from django.contrib.auth import get_user_model


# Generic ModelAdmin that displays all model fields in the changelist
class AllFieldsAdmin(admin.ModelAdmin):
	def __init__(self, model, admin_site):
		# Build a list_display from all concrete fields (skip reverse/m2m relations)
		fields = [
			f.name for f in model._meta.get_fields()
			if not (f.many_to_many or f.one_to_many)
		]
		# Ensure list_display is a tuple/list as expected by Django
		self.list_display = tuple(fields)
		super().__init__(model, admin_site)

	def formfield_for_foreignkey(self, db_field, request, **kwargs):
		# If a model has a `created_by` ForeignKey, limit choices to admin users
		if db_field.name == 'created_by':
			User = get_user_model()
			kwargs['queryset'] = User.objects.filter(is_staff=True)
		return super().formfield_for_foreignkey(db_field, request, **kwargs)


def _register_app_models_with_allfields(admin_class=AllFieldsAdmin, app_label: str = 'loans'):
	try:
		app_config = apps.get_app_config(app_label)
	except LookupError:
		return

	for model in app_config.get_models():
		# If already registered, unregister then register with our admin
		if model in admin.site._registry:
			try:
				admin.site.unregister(model)
			except Exception:
				pass

		try:
			admin.site.register(model, admin_class)
		except Exception:
			# Keep tolerant to avoid breaking on abstract models etc.
			pass


_register_app_models_with_allfields()
