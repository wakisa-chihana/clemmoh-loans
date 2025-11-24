from django.db import models
from django.conf import settings
from django.utils import timezone


class Conversation(models.Model):
	participants = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='conversations')
	subject = models.CharField(max_length=255, null=True, blank=True)
	created_at = models.DateTimeField(default=timezone.now)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ('-updated_at',)

	def __str__(self):
		return self.subject or f"Conversation {self.pk}"


class Message(models.Model):
	conversation = models.ForeignKey(Conversation, on_delete=models.CASCADE, related_name='messages')
	sender = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='sent_messages')
	body = models.TextField()
	is_read = models.BooleanField(default=False)
	sent_at = models.DateTimeField(default=timezone.now)
	metadata = models.JSONField(null=True, blank=True)

	class Meta:
		ordering = ('sent_at',)

	def __str__(self):
		return f"Message {self.pk} in {self.conversation_id} by {self.sender}"


class MessageAttachment(models.Model):
	message = models.ForeignKey(Message, on_delete=models.CASCADE, related_name='attachments')
	file = models.FileField(upload_to='messaging/attachments/')
	uploaded_at = models.DateTimeField(default=timezone.now)

	def __str__(self):
		return f"Attachment {self.pk} for Message {self.message_id}"
