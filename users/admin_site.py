from django.contrib.admin import AdminSite


class SuperAdminSite(AdminSite):
    site_header = 'Clemmoh Loans Administration'

    def has_permission(self, request):
        user = request.user
        if not user or not user.is_active:
            return False
        # Require the user's admin profile to exist and be flagged super_admin
        try:
            return bool(user.admin_profile and user.admin_profile.super_admin)
        except Exception:
            return False


admin_site = SuperAdminSite(name='superadmin')


# Auto-register all models from installed apps with our `admin_site`.
# This keeps the admin populated during development without having to
# register each model manually. We skip models that are already
# registered or cannot be registered for any reason.
try:
    from django.apps import apps as django_apps
    from django.contrib import admin as django_admin

    for model in django_apps.get_models():
        try:
            admin_site.register(model)
        except django_admin.sites.AlreadyRegistered:
            # model already registered with this site; ignore
            pass
        except Exception:
            # best-effort: do not break startup if a particular model fails
            # to register (for example, proxy models or unusual meta).
            continue
except Exception:
    # If something goes wrong during import-time registration, don't
    # prevent the project from starting. The admin will still be usable
    # for models that are registered elsewhere.
    pass
