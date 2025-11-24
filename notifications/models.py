from django.db import models
from django.utils import timezone
from django.conf import settings


class Notification(models.Model):
	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
	message = models.TextField()
	is_read = models.BooleanField(default=False)
	type = models.CharField(max_length=50, null=True, blank=True)
	send_at = models.DateTimeField(default=timezone.now)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f"Notification {self.pk} to {self.user} - {self.type or 'general'}"


class GamificationEvent(models.Model):
	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='gamification_events')
	points = models.IntegerField()
	description = models.TextField(null=True, blank=True)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f"+{self.points} to {self.user} - {self.description or ''}"
