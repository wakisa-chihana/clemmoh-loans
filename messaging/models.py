from django.db import models
from django.conf import settings
from django.utils import timezone


class Conversation(models.Model):
	participants = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='conversations')
	archived_by = models.ManyToManyField(settings.AUTH_USER_MODEL, related_name='archived_conversations', blank=True)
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
	tagged_loans = models.ManyToManyField('loans.Loan', blank=True, related_name='tagged_messages', help_text="Loans tagged in this message")
	reactions = models.JSONField(default=dict, blank=True, help_text="Message reactions as {'emoji': [user_ids]}")
	parent_message = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='replies', help_text="Parent message for threaded replies")
	message_type = models.CharField(max_length=20, default='text', choices=[
		('text', 'Text Message'),
		('system', 'System Message'),
		('voice', 'Voice Message'),
	])

	class Meta:
		ordering = ('sent_at',)

	def __str__(self):
		return f"Message {self.pk} in {self.conversation_id} by {self.sender}"

	def add_reaction(self, emoji, user):
		"""Add a reaction to the message."""
		if not self.reactions:
			self.reactions = {}
		if emoji not in self.reactions:
			self.reactions[emoji] = []
		if user.id not in self.reactions[emoji]:
			self.reactions[emoji].append(user.id)
		self.save(update_fields=['reactions'])

	def remove_reaction(self, emoji, user):
		"""Remove a reaction from the message."""
		if self.reactions and emoji in self.reactions:
			if user.id in self.reactions[emoji]:
				self.reactions[emoji].remove(user.id)
				if not self.reactions[emoji]:
					del self.reactions[emoji]
			self.save(update_fields=['reactions'])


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
