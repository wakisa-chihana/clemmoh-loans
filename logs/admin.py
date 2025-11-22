from django.contrib import admin
from .models import ActivityLog


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
    list_display = ('action', 'user', 'ip_address', 'created_at')
    readonly_fields = ('created_at',)
    search_fields = ('action', 'user__email', 'description')
    list_filter = ('created_at',)
