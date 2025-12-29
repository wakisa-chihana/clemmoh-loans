from django.conf import settings
from django.db import models
from django.utils import timezone

class GamificationEvent(models.Model):
	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='gamification_events')
	points = models.IntegerField()
	description = models.TextField(null=True, blank=True)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f"+{self.points} to {self.user} - {self.description or ''}"
