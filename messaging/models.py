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
	tagged_users = models.ManyToManyField(settings.AUTH_USER_MODEL, blank=True, related_name='tagged_messages', help_text="Admins tagged in this message")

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


class LoanRejectionReason(models.Model):
	"""
	Stores predefined and custom reasons for rejecting a loan.
	This helps in standardizing communication and logging.
	"""
	key = models.CharField(
		max_length=50,
		unique=True,
		help_text="A unique key for the reason (e.g., 'incomplete_documents')."
	)
	title = models.CharField(
		max_length=100,
		help_text="A short, descriptive title for the reason."
	)
	message_template = models.TextField(
		help_text="The template for the message sent to the user. Can include placeholders like {loan_id}."
	)
	is_active = models.BooleanField(
		default=True,
		help_text="Whether this reason is available for use."
	)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ['title']
		verbose_name = "Loan Rejection Reason"
		verbose_name_plural = "Loan Rejection Reasons"

	def __str__(self):
		return self.title
