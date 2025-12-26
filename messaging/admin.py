from django.contrib import admin
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from .models import Conversation, Message, MessageAttachment, LoanRejectionReason


class MessageInline(admin.TabularInline):
    model = Message
    extra = 0
    readonly_fields = ('sender', 'body_preview', 'sent_at', 'is_read')
    fields = ('sender', 'body_preview', 'sent_at', 'is_read')
    show_change_link = True
    
    @admin.display(description='Body Preview')
    def body_preview(self, obj):
        return obj.body[:50] + '...' if len(obj.body) > 50 else obj.body


class MessageAttachmentInline(admin.TabularInline):
    model = MessageAttachment
    extra = 0
    readonly_fields = ('uploaded_at',)
    fields = ('file', 'uploaded_at')


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    """
    Admin configuration for Conversation model.
    """
    inlines = (MessageInline,)
    list_display = (
        'subject', 'get_participants_display', 'message_count',
        'last_message_date', 'created_at'
    )
    search_fields = ('subject', 'participants__email', 'participants__first_name')
    list_filter = ('created_at', 'updated_at')
    filter_horizontal = ('participants',)
    ordering = ('-updated_at',)
    date_hierarchy = 'created_at'
    readonly_fields = ('id', 'created_at', 'updated_at', 'message_count')
    
    fieldsets = (
        ('Conversation Details', {
            'fields': ('subject', 'participants')
        }),
        ('Statistics', {
            'fields': ('message_count',),
            'classes': ('collapse',)
        }),
        ('Timestamps', {
            'fields': ('created_at', 'updated_at'),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='Participants')
    def get_participants_display(self, obj):
        participants = obj.participants.all()[:3]
        names = [f"{p.first_name} {p.last_name}" for p in participants]
        if obj.participants.count() > 3:
            names.append(f"and {obj.participants.count() - 3} more")
        return ", ".join(names)
    
    @admin.display(description='Messages', ordering='updated_at')
    def message_count(self, obj):
        return obj.messages.count()
    
    @admin.display(description='Last Message', ordering='updated_at')
    def last_message_date(self, obj):
        last_message = obj.messages.order_by('-sent_at').first()
        if last_message:
            return last_message.sent_at
        return 'No messages'


@admin.register(Message)
class MessageAdmin(admin.ModelAdmin):
    """
    Admin configuration for Message model.
    """
    inlines = (MessageAttachmentInline,)
    list_display = (
        'get_conversation_subject', 'sender_name', 'body_preview',
        'sent_at', 'read_status', 'attachment_count'
    )
    list_filter = ('is_read', 'sent_at')
    search_fields = (
        'body', 'sender__email', 'sender__first_name',
        'sender__last_name', 'conversation__subject'
    )
    raw_id_fields = ('conversation', 'sender')
    ordering = ('-sent_at',)
    date_hierarchy = 'sent_at'
    readonly_fields = ('id', 'sent_at', 'attachment_count')
    
    fieldsets = (
        ('Message Details', {
            'fields': ('conversation', 'sender', 'body')
        }),
        ('Status', {
            'fields': ('is_read',)
        }),
        ('Statistics', {
            'fields': ('attachment_count',),
            'classes': ('collapse',)
        }),
        ('Timestamp', {
            'fields': ('sent_at',),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['mark_as_read', 'mark_as_unread']
    
    @admin.display(description='Conversation Subject', ordering='conversation__subject')
    def get_conversation_subject(self, obj):
        return obj.conversation.subject
    
    @admin.display(description='Sender', ordering='sender__email')
    def sender_name(self, obj):
        return f"{obj.sender.first_name} {obj.sender.last_name} ({obj.sender.email})"
    
    @admin.display(description='Message Preview')
    def body_preview(self, obj):
        preview = obj.body[:100] + '...' if len(obj.body) > 100 else obj.body
        return mark_safe(f'<div style="max-width: 300px; white-space: pre-wrap;">{preview}</div>')
    
    @admin.display(description='Status')
    def read_status(self, obj):
        if obj.is_read:
            return format_html('<span style="color: #28a745;">✓ Read</span>')
        else:
            return format_html('<span style="color: #dc3545;">✗ Unread</span>')
    
    @admin.display(description='Attachments')
    def attachment_count(self, obj):
        count = obj.attachments.count()
        return f"{count} file{'s' if count != 1 else ''}"
    
    @admin.action(description='Mark selected messages as read')
    def mark_as_read(self, request, queryset):
        updated = queryset.update(is_read=True)
        self.message_user(request, f"{updated} messages were marked as read.")
    
    @admin.action(description='Mark selected messages as unread')
    def mark_as_unread(self, request, queryset):
        updated = queryset.update(is_read=False)
        self.message_user(request, f"{updated} messages were marked as unread.")


@admin.register(MessageAttachment)
class MessageAttachmentAdmin(admin.ModelAdmin):
    """
    Admin configuration for MessageAttachment model.
    """
    list_display = (
        'file_name', 'get_message_conversation', 'get_message_sender',
        'file_size_display', 'uploaded_at'
    )
    search_fields = (
        'file', 'message__conversation__subject',
        'message__sender__email'
    )
    raw_id_fields = ('message',)
    ordering = ('-uploaded_at',)
    date_hierarchy = 'uploaded_at'
    readonly_fields = ('id', 'uploaded_at', 'file_size_display')
    
    fieldsets = (
        ('Attachment Information', {
            'fields': ('message', 'file')
        }),
        ('File Details', {
            'fields': ('file_size_display',),
            'classes': ('collapse',)
        }),
        ('Timestamp', {
            'fields': ('uploaded_at',),
            'classes': ('collapse',)
        }),
    )
    
    @admin.display(description='File Name')
    def file_name(self, obj):
        import os
        return os.path.basename(obj.file.name) if obj.file else 'No file'
    
    @admin.display(description='Conversation', ordering='message__conversation__subject')
    def get_message_conversation(self, obj):
        return obj.message.conversation.subject
    
    @admin.display(description='Sender', ordering='message__sender__email')
    def get_message_sender(self, obj):
        sender = obj.message.sender
        return f"{sender.first_name} {sender.last_name}"
    
    @admin.display(description='File Size')
    def file_size_display(self, obj):
        if obj.file and hasattr(obj.file, 'size'):
            size = obj.file.size
            if size < 1024:
                return f"{size} B"
            elif size < 1024 * 1024:
                return f"{size // 1024} KB"
            else:
                return f"{size // (1024 * 1024)} MB"
        return 'Unknown'


@admin.register(LoanRejectionReason)
class LoanRejectionReasonAdmin(admin.ModelAdmin):
    """
    Admin configuration for LoanRejectionReason model.
    """
    list_display = (
        'title', 'key', 'message_preview', 'is_active',
        'usage_count', 'created_at'
    )
    list_filter = ('is_active', 'created_at')
    search_fields = ('title', 'key', 'message_template')
    ordering = ('title',)
    readonly_fields = ('usage_count', 'created_at')
    
    fieldsets = (
        ('Reason Information', {
            'fields': ('title', 'key')
        }),
        ('Message Template', {
            'fields': ('message_template',)
        }),
        ('Status', {
            'fields': ('is_active',)
        }),
        ('Statistics', {
            'fields': ('usage_count',),
            'classes': ('collapse',)
        }),
        ('Metadata', {
            'fields': ('created_at',),
            'classes': ('collapse',)
        }),
    )
    
    actions = ['activate_reasons', 'deactivate_reasons']
    
    @admin.display(description='Message Preview')
    def message_preview(self, obj):
        if obj.message_template:
            preview = obj.message_template[:50] + '...' if len(obj.message_template) > 50 else obj.message_template
            return mark_safe(f'<div style="max-width: 200px; font-style: italic;">{preview}</div>')
        return 'No template'
    
    @admin.display(description='Usage Count')
    def usage_count(self, obj):
        # This would need to be implemented based on how you track usage
        # For now, return a placeholder
        return 0
    
    @admin.action(description='Activate selected rejection reasons')
    def activate_reasons(self, request, queryset):
        updated = queryset.update(is_active=True)
        self.message_user(request, f"{updated} rejection reasons were activated.")
    
    @admin.action(description='Deactivate selected rejection reasons')
    def deactivate_reasons(self, request, queryset):
        updated = queryset.update(is_active=False)
        self.message_user(request, f"{updated} rejection reasons were deactivated.")
