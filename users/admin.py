from django.contrib import admin
admin.site.site_header = 'ClemmohLoans Administration'
admin.site.site_title = 'ClemmohLoans Admin Portal'
admin.site.index_title = 'ClemmohLoans Administration'
from django.contrib import admin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.utils.html import format_html
from django.urls import reverse
from django.utils.safestring import mark_safe
from django import forms
from .models import (
    User, AdminProfile, Branch, Role, PendingRegistration, Device,
    VerificationAttempt, EmailVerification, AuditLog, UserDocument,
    ContactForm, NewsletterSubscription
)


class AdminProfileInline(admin.StackedInline):
    model = AdminProfile
    can_delete = False
    verbose_name_plural = 'Admin Profiles'
    extra = 0
    fieldsets = (
        ('Admin Information', {
            'fields': ('role', 'branch', 'super_admin')
        }),
        ('Security', {
            'fields': ('failed_logins', 'locked')
        }),
    )


class UserDocumentInline(admin.TabularInline):
    model = UserDocument
    fk_name = 'user'  # Specify which ForeignKey to use since there are multiple
    extra = 0
    readonly_fields = ('uploaded_at', 'reviewed_at', 'reviewed_by')
    fields = ('document_type', 'document_name', 'status', 'uploaded_at', 'reviewed_by')
    show_change_link = True


@admin.register(User)
class UserAdmin(BaseUserAdmin):
    class ActionForm(forms.Form):
        # admin.changelist_view expects an 'action' field to exist so it can
        # populate choices; provide it here as an empty ChoiceField.
        action = forms.ChoiceField(required=False, choices=(), label='Action')
        # admin.response_action reads 'select_across' from cleaned_data
        # when the user uses "select across" in the changelist; include it
        # to avoid KeyError.
        select_across = forms.BooleanField(required=False, widget=forms.HiddenInput)
        role = forms.ModelChoiceField(queryset=Role.objects.all(), required=False, label='Role')
        branch = forms.ModelChoiceField(queryset=Branch.objects.all(), required=False, label='Branch')

    action_form = ActionForm
    inlines = (AdminProfileInline, UserDocumentInline)
    list_display = (
        'email', 'get_full_name', 'phone', 'is_verified', 'is_active',
        'is_staff', 'failed_logins', 'created_at'
    )
    list_filter = (
        'is_active', 'is_verified', 'two_factor_enabled', 'locked',
        'created_at', 'admin_profile__super_admin'
    )
    search_fields = ('email', 'first_name', 'last_name', 'phone', 'id_number')
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = (
        'id', 'created_at', 'updated_at', 'deleted_at', 'password_hash', 'is_staff',
        'profile_picture', 'bio', 'failed_logins', 'locked', 'gamification_points',
        'two_factor_enabled', 'is_online', 'last_seen', 'admin_profile',
    )
    
    fieldsets = (
        ('Personal Information', {
            'fields': ('id', 'email', 'first_name', 'last_name', 'phone', 'id_number', 'profile_picture', 'bio')
        }),
        ('Account Status', {
            'fields': ('is_active', 'is_verified', 'two_factor_enabled', 'locked', 'is_online', 'last_seen')
        }),
        ('Security', {
            'fields': ('password', 'password_hash', 'failed_logins', 'gamification_points')
        }),
        ('Admin Profile', {
            'fields': ('admin_profile',)
        }),
        ('Permissions', {
            'fields': ('groups', 'user_permissions', 'is_staff'),
            'classes': ('collapse',)
        }),
        ('Important Dates', {
            'fields': ('created_at', 'updated_at', 'deleted_at'),
            'classes': ('collapse',)
        }),
    )
    
    add_fieldsets = (
        ('Required Information', {
            'classes': ('wide',),
            'fields': ('email', 'first_name', 'last_name', 'phone', 'id_number', 'password1', 'password2')
        }),
        ('Account Status', {
            'fields': ('is_active', 'is_verified')
        }),
    )
    
    actions = ['activate_users', 'deactivate_users', 'verify_users', 'promote_to_admin', 'revoke_admin']
    
    @admin.display(description='Full Name')
    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"
    
    @admin.action(description='Activate selected users')
    def activate_users(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f"{updated} users were successfully activated.")
    
    @admin.action(description='Deactivate selected users')
    def deactivate_users(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"{updated} users were successfully deactivated.")
    
    @admin.action(description='Mark selected users as verified')
    def verify_users(self, request, queryset):
        updated = queryset.update(is_verified=True)
        self.message_user(request, f"{updated} users were successfully verified.")

    @admin.action(description='Promote selected users to admin')
    def promote_to_admin(self, request, queryset):
        """Create an AdminProfile for selected users (if missing).

        Uses the admin `action_form` to receive `role` and `branch` values
        from the changelist form. Skips users who have loans.
        """
        role_id = request.POST.get('role')
        branch_id = request.POST.get('branch')
        try:
            role = Role.objects.get(pk=role_id) if role_id else None
        except Role.DoesNotExist:
            role = None
        try:
            branch = Branch.objects.get(pk=branch_id) if branch_id else None
        except Branch.DoesNotExist:
            branch = None

        created = 0
        skipped = 0
        for user in queryset:
            try:
                has_loans = user.loans.exists()
            except Exception:
                has_loans = True

            if has_loans:
                skipped += 1
                continue

            defaults = {}
            if role:
                defaults['role'] = role
            if branch:
                defaults['branch'] = branch

            obj, was_created = AdminProfile.objects.get_or_create(user=user, defaults=defaults)
            # Update role/branch if AdminProfile already existed
            changed = False
            if not was_created:
                if role and obj.role != role:
                    obj.role = role
                    changed = True
                if branch and obj.branch != branch:
                    obj.branch = branch
                    changed = True
                if changed:
                    obj.save(update_fields=['role', 'branch'])

            if was_created:
                created += 1

        msg = f"{created} users were promoted to admin."
        if skipped:
            msg += f" {skipped} users were skipped because they have loans."
        self.message_user(request, msg)

    @admin.action(description='Revoke admin (remove AdminProfile)')
    def revoke_admin(self, request, queryset):
        """Remove `AdminProfile` for selected users, revoking admin access."""
        from django.db import transaction
        qs = AdminProfile.objects.filter(user__in=queryset)
        removed_count = qs.count()
        if removed_count == 0:
            self.message_user(request, "No admin profiles found for selected users.")
            return

        # Collect affected user ids before deletion
        user_ids = list(qs.values_list('user_id', flat=True))

        with transaction.atomic():
            qs.delete()
            # After deleting AdminProfile (OneToOne), mark users as unverified
            from .models import User
            User.objects.filter(pk__in=user_ids).update(is_verified=False)

        self.message_user(request, f"{removed_count} admin profiles were removed and users marked unverified.")


@admin.register(AdminProfile)
class AdminProfileAdmin(admin.ModelAdmin):
    list_display = (
        'user_email', 'get_user_name', 'role', 'branch',
        'super_admin', 'locked', 'failed_logins', 'created_at'
    )
    list_filter = ('super_admin', 'locked', 'role', 'branch', 'created_at')
    search_fields = ('user__email', 'user__first_name', 'user__last_name', 'role__role_name')
    raw_id_fields = ('user', 'role', 'branch')
    ordering = ('-created_at',)
    readonly_fields = ('id', 'created_at')
    
    fieldsets = (
        ('User Information', {
            'fields': ('user',)
        }),
        ('Admin Details', {
            'fields': ('role', 'branch', 'super_admin')
        }),
        ('Security', {
            'fields': ('failed_logins', 'locked')
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='User Email', ordering='user__email')
    def user_email(self, obj):
        return obj.user.email
    
    @admin.display(description='User Name', ordering='user__first_name')
    def get_user_name(self, obj):
        return f"{obj.user.first_name} {obj.user.last_name}"


@admin.register(Branch)
class BranchAdmin(admin.ModelAdmin):
    list_display = ('branch_name', 'branch_code', 'location', 'is_active', 'admin_count', 'created_at')
    list_filter = ('is_active', 'created_at')
    search_fields = ('branch_name', 'branch_code', 'location')
    ordering = ('branch_name',)
    readonly_fields = ('id', 'created_at', 'admin_count')
    
    fieldsets = (
        ('Branch Information', {
            'fields': ('branch_code', 'branch_name', 'location')
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Statistics', {
            'fields': ('admin_count',),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='Admin Count')
    def admin_count(self, obj):
        return obj.adminprofile_set.count()


@admin.register(Role)
class RoleAdmin(admin.ModelAdmin):
    list_display = ('role_name', 'description', 'admin_count')
    search_fields = ('role_name', 'description')
    ordering = ('role_name',)
    readonly_fields = ('id', 'admin_count')
    
    @admin.display(description='Admins with this Role')
    def admin_count(self, obj):
        return obj.adminprofile_set.count()


@admin.register(PendingRegistration)
class PendingRegistrationAdmin(admin.ModelAdmin):
    list_display = (
        'email', 'get_full_name', 'phone', 'role',
        'processed', 'created_at', 'expires_at'
    )
    list_filter = ('processed', 'role', 'created_at')
    search_fields = ('email', 'first_name', 'last_name', 'phone', 'id_number')
    ordering = ('-created_at',)
    readonly_fields = (
        'pending_id', 'password_hash', 'created_at',
        'processed_at', 'processing_user'
    )
    
    fieldsets = (
        ('Personal Information', {
            'fields': ('first_name', 'last_name', 'email', 'phone', 'id_number')
        }),
        ('Account Details', {
            'fields': ('role',)
        }),
        ('Processing Status', {
            'fields': ('processed', 'processed_at', 'processing_user'),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('created_at', 'expires_at', 'metadata'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_processed']
    
    @admin.display(description='Full Name')
    def get_full_name(self, obj):
        return f"{obj.first_name} {obj.last_name}"
    
    @admin.action(description='Mark selected registrations as processed')
    def mark_as_processed(self, request, queryset):
        updated = 0
        for registration in queryset.filter(processed=False):
            registration.mark_processed(by_user=request.user)
            updated += 1
        self.message_user(request, f"{updated} registrations were marked as processed.")


@admin.register(Device)
class DeviceAdmin(admin.ModelAdmin):
    list_display = (
        'device_name', 'user_email', 'device_type', 'os', 'os_version',
        'browser', 'browser_version', 'ip_address', 'is_trusted', 'last_seen'
    )
    list_filter = ('is_trusted', 'device_type', 'os', 'browser', 'last_seen')
    search_fields = ('user__email', 'device_name', 'device_hash', 'ip_address')
    raw_id_fields = ('user',)
    ordering = ('-last_seen',)
    readonly_fields = ('id', 'device_hash', 'first_seen', 'last_seen')
    
    @admin.display(description='User Email', ordering='user__email')
    def user_email(self, obj):
        return obj.user.email


@admin.register(VerificationAttempt)
class VerificationAttemptAdmin(admin.ModelAdmin):
    list_display = (
        'get_target_email', 'attempt_type', 'success',
        'ip_address', 'attempt_at'
    )
    list_filter = ('attempt_type', 'success', 'attempt_at')
    search_fields = (
        'user__email', 'pending_registration__email',
        'identifier', 'ip_address'
    )
    raw_id_fields = ('user', 'pending_registration')
    ordering = ('-attempt_at',)
    readonly_fields = ('verification_attempt_id', 'attempt_at')
    
    @admin.display(description='Target Email')
    def get_target_email(self, obj):
        if obj.user:
            return obj.user.email
        elif obj.pending_registration:
            return obj.pending_registration.email
        return 'Unknown'


@admin.register(EmailVerification)
class EmailVerificationAdmin(admin.ModelAdmin):
    list_display = (
        'token', 'get_target_email', 'token_type',
        'used', 'created_at', 'expires_at'
    )
    list_filter = ('token_type', 'used', 'created_at')
    search_fields = ('token', 'user__email', 'pending_registration__email')
    raw_id_fields = ('user', 'pending_registration')
    ordering = ('-created_at',)
    readonly_fields = ('id', 'token', 'created_at', 'used_at')
    
    @admin.display(description='Target Email')
    def get_target_email(self, obj):
        if obj.user:
            return obj.user.email
        elif obj.pending_registration:
            return obj.pending_registration.email
        return 'Unknown'


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = (
        'action', 'get_actor_name', 'get_target_name',
        'severity', 'ip_address', 'created_at'
    )
    list_filter = ('severity', 'action', 'created_at')
    search_fields = (
        'action', 'actor__email', 'target_user__email',
        'ip_address'
    )
    raw_id_fields = ('actor', 'target_user')
    ordering = ('-created_at',)
    readonly_fields = ('audit_id', 'created_at')
    
    @admin.display(description='Actor', ordering='actor__email')
    def get_actor_name(self, obj):
        return obj.actor.email if obj.actor else 'System'
    
    @admin.display(description='Target', ordering='target_user__email')
    def get_target_name(self, obj):
        return obj.target_user.email if obj.target_user else 'N/A'


@admin.register(UserDocument)
class UserDocumentAdmin(admin.ModelAdmin):
    list_display = (
        'document_name', 'user_email', 'document_type',
        'status', 'file_size_display', 'uploaded_at'
    )
    list_filter = ('document_type', 'status', 'uploaded_at')
    search_fields = ('user__email', 'document_name', 'file_name')
    raw_id_fields = ('user', 'reviewed_by')
    ordering = ('-uploaded_at',)
    readonly_fields = (
        'id', 'uploaded_at', 'reviewed_at', 'file_size',
        'content_type', 'file_size_display'
    )
    
    fieldsets = (
        ('Document Information', {
            'fields': ('user', 'document_type', 'document_name')
        }),
        ('File Details', {
            'fields': ('file_name', 'file_size_display', 'content_type'),
            'classes': ('collapse',)
        }),
        ('Review Status', {
            'fields': ('status', 'reviewed_by', 'reviewed_at', 'rejection_reason')
        }),
        ('Metadata', {
            'fields': ('uploaded_at', 'is_active', 'metadata'),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['approve_documents', 'mark_pending']
    
    @admin.display(description='User Email', ordering='user__email')
    def user_email(self, obj):
        return obj.user.email
    
    @admin.display(description='File Size')
    def file_size_display(self, obj):
        if obj.file_size:
            if obj.file_size < 1024:
                return f"{obj.file_size} B"
            elif obj.file_size < 1024 * 1024:
                return f"{obj.file_size // 1024} KB"
            else:
                return f"{obj.file_size // (1024 * 1024)} MB"
        return 'Unknown'
    
    @admin.action(description='Approve selected documents')
    def approve_documents(self, request, queryset):
        updated = 0
        for doc in queryset.filter(status='pending'):
            doc.approve(request.user)
            updated += 1
        self.message_user(request, f"{updated} documents were approved.")
    
    @admin.action(description='Mark selected documents as pending')
    def mark_pending(self, request, queryset):
        updated = queryset.update(status='pending')
        self.message_user(request, f"{updated} documents were marked as pending.")


@admin.register(ContactForm)
class ContactFormAdmin(admin.ModelAdmin):
    list_display = (
        'name', 'email', 'subject_preview', 'is_read', 'submitted_at'
    )
    list_filter = ('is_read', 'submitted_at')
    search_fields = ('name', 'email', 'subject', 'message')
    ordering = ('-submitted_at',)
    readonly_fields = ('id', 'submitted_at')
    
    fieldsets = (
        ('Contact Information', {
            'fields': ('name', 'email', 'subject')
        }),
        ('Message', {
            'fields': ('message',)
        }),
        ('Status', {
            'fields': ('is_read',)
        }),
        ('Metadata', {
            'fields': ('submitted_at',),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_read', 'mark_as_unread']
    
    @admin.display(description='Subject Preview')
    def subject_preview(self, obj):
        return obj.subject[:50] + '...' if len(obj.subject) > 50 else obj.subject
    
    @admin.action(description='Mark selected messages as read')
    def mark_as_read(self, request, queryset):
        updated = queryset.update(is_read=True)
        self.message_user(request, f"{updated} messages were marked as read.")
    
    @admin.action(description='Mark selected messages as unread')
    def mark_as_unread(self, request, queryset):
        updated = queryset.update(is_read=False)
        self.message_user(request, f"{updated} messages were marked as unread.")


@admin.register(NewsletterSubscription)
class NewsletterSubscriptionAdmin(admin.ModelAdmin):
    list_display = (
        'email', 'is_active_display', 'subscribed_at'
    )
    list_filter = ('is_active', 'subscribed_at')
    search_fields = ('email',)
    ordering = ('-subscribed_at',)
    readonly_fields = ('id', 'subscribed_at')
    
    fieldsets = (
        ('Subscription Information', {
            'fields': ('email', 'is_active')
        }),
        ('Dates', {
            'fields': ('subscribed_at',)
        }),
    )
    
    actions = ['activate_subscriptions', 'deactivate_subscriptions']
    
    @admin.display(description='Status')
    def is_active_display(self, obj):
        if obj.is_active:
            return format_html('<span style="color: #28a745;">✓ Active</span>')
        else:
            return format_html('<span style="color: #dc3545;">✗ Inactive</span>')
    
    @admin.action(description='Activate selected subscriptions')
    def activate_subscriptions(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f"{updated} subscriptions were activated.")
    
    @admin.action(description='Deactivate selected subscriptions')
    def deactivate_subscriptions(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"{updated} subscriptions were deactivated.")
