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
