from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from .models import Notification
from events.models import GamificationEvent


@admin.register(Notification)
class NotificationAdmin(admin.ModelAdmin):
    list_display = (
        'get_user_display', 'type', 'message_preview',
        'read_status', 'send_at', 'created_at'
    )
    list_filter = ('is_read', 'type', 'send_at', 'created_at')
    search_fields = (
        'user__email', 'user__first_name', 'user__last_name',
        'message', 'type'
    )
    raw_id_fields = ('user',)
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Notification Details', {
            'fields': ('user', 'type', 'message')
        }),
        ('Delivery Settings', {
            'fields': ('send_at', 'is_read')
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_read', 'mark_as_unread', 'send_now']
    
    @admin.display(description='User', ordering='user__email')
    def get_user_display(self, obj):
        user = obj.user
        return f"{user.first_name} {user.last_name} ({user.email})"
    
    @admin.display(description='Message Preview')
    def message_preview(self, obj):
        preview = obj.message[:60] + '...' if len(obj.message) > 60 else obj.message
        return mark_safe(f'<div style="max-width: 300px; white-space: pre-wrap;">{preview}</div>')
    
    @admin.display(description='Status')
    def read_status(self, obj):
        if obj.is_read:
            return format_html('<span style="color: #28a745;">✓ Read</span>')
        else:
            return format_html('<span style="color: #dc3545;">✗ Unread</span>')
    
    @admin.action(description='Mark selected notifications as read')
    def mark_as_read(self, request, queryset):
        updated = queryset.update(is_read=True)
        self.message_user(request, f"{updated} notifications were marked as read.")
    
    @admin.action(description='Mark selected notifications as unread')
    def mark_as_unread(self, request, queryset):
        updated = queryset.update(is_read=False)
        self.message_user(request, f"{updated} notifications were marked as unread.")
    
    @admin.action(description='Send selected notifications now')
    def send_now(self, request, queryset):
        from django.utils import timezone
        updated = queryset.update(send_at=timezone.now())
        self.message_user(request, f"{updated} notifications were scheduled to send immediately.")


@admin.register(GamificationEvent)
class GamificationEventAdmin(admin.ModelAdmin):
    list_display = (
        'get_user_display', 'points_display', 'description_preview',
        'created_at'
    )
    list_filter = ('created_at', 'points')
    search_fields = (
        'user__email', 'user__first_name', 'user__last_name',
        'description'
    )
    raw_id_fields = ('user',)
    ordering = ('-created_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('created_at',)
    
    fieldsets = (
        ('Event Details', {
            'fields': ('user', 'points', 'description')
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='User', ordering='user__email')
    def get_user_display(self, obj):
        user = obj.user
        return f"{user.first_name} {user.last_name} ({user.email})"
    
    @admin.display(description='Points', ordering='points')
    def points_display(self, obj):
        color = '#28a745' if obj.points > 0 else '#dc3545'
        sign = '+' if obj.points > 0 else ''
        return format_html(
            '<span style="color: {}; font-weight: bold;">{}{}</span>',
            color, sign, obj.points
        )
    
    @admin.display(description='Description Preview')
    def description_preview(self, obj):
        if obj.description:
            preview = obj.description[:50] + '...' if len(obj.description) > 50 else obj.description
            return mark_safe(f'<div style="max-width: 250px; font-style: italic;">{preview}</div>')
        return 'No description'
