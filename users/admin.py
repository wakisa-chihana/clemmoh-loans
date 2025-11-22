from django.contrib import admin, messages
from django.apps import apps
from django.urls import path, reverse
from django.shortcuts import get_object_or_404, redirect
from django.utils.html import format_html
from django.contrib.auth.forms import AdminPasswordChangeForm
from django.contrib.auth import update_session_auth_hash
from django.utils.translation import gettext as _
from django.template.response import TemplateResponse

from .models import User, Branch, Role, AdminProfile
from .admin_site import admin_site
import sys


class UserAdmin(admin.ModelAdmin):
    """Admin for `User` with password change and inline edits."""
    list_display = (
        'display_id', 'email', 'first_name', 'last_name', 'phone', 'id_number',
        'is_active', 'is_verified', 'locked', 'gamification_points', 'password_action'
    )
    # Keep `email` as the link to the change form
    list_display_links = ('email',)
    # Allow quick inline edits for non-key fields
    list_editable = (
        'first_name', 'last_name', 'phone', 'id_number',
        'is_active', 'is_verified', 'locked', 'gamification_points'
    )
    search_fields = ('email', 'first_name', 'last_name', 'phone', 'id_number')
    list_filter = ('is_active', 'is_verified', 'locked')
    ordering = ('email',)

    def password_action(self, obj):
        url = reverse(f'{self.admin_site.name}:users_user_password', args=[obj.pk])
        return format_html('<a class="button" href="{}">Change password</a>', url)
    password_action.short_description = 'Password'

    def display_id(self, obj):
        """Display the model primary key (works for int or UUID)."""
        return str(obj.pk)
    display_id.short_description = 'ID'
    display_id.admin_order_field = 'id'

    def get_urls(self):
        custom_urls = [
            # Accept any object_id (uuid or integer) so this view works both
            # before and after a PK migration.
            path('<path:object_id>/password/', self.admin_site.admin_view(self.user_change_password), name='users_user_password'),
        ]
        return custom_urls + super().get_urls()

    def user_change_password(self, request, object_id, form_url=''):
        """Change a user's password from the admin using the model PK (works
        whether it's integer or UUID).
        """
        user = get_object_or_404(User, pk=object_id)
        if request.method == 'POST':
            form = AdminPasswordChangeForm(user, request.POST)
            if form.is_valid():
                form.save()
                # If the admin changed their own password, keep the session valid
                try:
                    update_session_auth_hash(request, form.user)
                except Exception:
                    pass
                messages.success(request, _('Password changed successfully.'))
                return redirect(reverse(f'{self.admin_site.name}:users_user_change', args=[user.pk]))
        else:
            form = AdminPasswordChangeForm(user)

        context = dict(
            self.admin_site.each_context(request),
            title=_('Change password: %s') % user,
            form=form,
            user=user,
            original=user,
            is_popup=False,
            is_popup_var='popup',
            opts=self.model._meta,
        )
        return TemplateResponse(request, 'admin/auth/user/change_password.html', context)


class BranchAdmin(admin.ModelAdmin):
    list_display = ('branch_code', 'branch_name', 'location', 'is_active')
    list_editable = ('branch_name', 'location', 'is_active')
    search_fields = ('branch_code', 'branch_name')


class RoleAdmin(admin.ModelAdmin):
    list_display = ('role_name', 'description')
    list_editable = ('description',)
    search_fields = ('role_name',)


class AdminProfileAdmin(admin.ModelAdmin):
    list_display = ('user', 'role', 'branch', 'super_admin', 'locked')
    list_editable = ('role', 'branch', 'super_admin', 'locked')
    search_fields = ('user__email', 'role__role_name')


def _register_with_default_admin():
    """Register models with the default `admin.site` unless running
    a migration/management command that shouldn't import admin UI code.
    """
    for model, model_admin in [
        (User, UserAdmin),
        (Branch, BranchAdmin),
        (Role, RoleAdmin),
        (AdminProfile, AdminProfileAdmin),
    ]:
        try:
            admin.site.register(model, model_admin)
        except admin.sites.AlreadyRegistered:
            pass

# Avoid running admin registrations during manage.py commands that operate on
# the database schema (makemigrations/migrate). Those commands import project
# code but don't expect admin UI registration to trigger model loading or any
# DB access.
if not (len(sys.argv) > 1 and sys.argv[1] in ('makemigrations', 'migrate')):
    _register_with_default_admin()


# Safely register our explicit ModelAdmin classes with the custom `admin_site`.
# `users/admin_site.py` auto-registers app models at import time which can lead
# to the same model being present in `admin_site._registry`. To ensure our
# custom ModelAdmin is used we unregister any existing entry first, then
# register the desired admin class.
def _safe_register_to_admin_site(model, model_admin):
    try:
        if model in admin_site._registry:
            try:
                admin_site.unregister(model)
            except Exception:
                # If unregistering fails for some reason, continue and try to
                # register anyway; registration will raise if it can't.
                pass
        admin_site.register(model, model_admin)
    except admin.sites.AlreadyRegistered:
        # Another import raced to register the same model; ignore.
        pass
    except Exception:
        # Best-effort: don't break startup if registration is problematic.
        pass


if not (len(sys.argv) > 1 and sys.argv[1] in ('makemigrations', 'migrate')):
    _safe_register_to_admin_site(User, UserAdmin)
    _safe_register_to_admin_site(Branch, BranchAdmin)
    _safe_register_to_admin_site(Role, RoleAdmin)
    _safe_register_to_admin_site(AdminProfile, AdminProfileAdmin)


def _auto_register_app_models(app_label: str):
    """Helper: register all models in an app to the default admin.site.

    This allows models added later in the app to appear in the admin without
    explicit registrations; it avoids re-registering the models we already
    registered above for `users`.
    """
    try:
        app_config = apps.get_app_config(app_label)
    except LookupError:
        return
    for model in app_config.get_models():
        # Only register models that aren't already registered
        if model not in admin.site._registry:
            try:
                admin.site.register(model)
            except Exception:
                # If a model requires a specific ModelAdmin, leave it alone
                pass


if not (len(sys.argv) > 1 and sys.argv[1] in ('makemigrations', 'migrate')):
    _auto_register_app_models('users')
