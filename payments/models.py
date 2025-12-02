from django.db import models
from django.utils import timezone
from django.conf import settings


class Payment(models.Model):
	PAYMENT_STATUS_CHOICES = [
		('pending', 'Pending'),
		('processing', 'Processing'),
		('completed', 'Completed'),
		('failed', 'Failed'),
		('cancelled', 'Cancelled'),
		('refunded', 'Refunded'),
	]
	
	VERIFICATION_STATUS_CHOICES = [
		('not_verified', 'Not Verified'),
		('verifying', 'Verifying'),
		('verified', 'Verified'),
		('verification_failed', 'Verification Failed'),
	]

	loan = models.ForeignKey('loans.Loan', on_delete=models.CASCADE, related_name='payments')
	amount = models.DecimalField(max_digits=14, decimal_places=2)
	payment_date = models.DateTimeField(default=timezone.now)
	payment_method = models.CharField(max_length=50, null=True, blank=True)
	transaction_id = models.CharField(max_length=200, unique=True, null=True, blank=True)
	status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending')
	verification_status = models.CharField(max_length=20, choices=VERIFICATION_STATUS_CHOICES, default='not_verified')
	tx_ref = models.CharField(max_length=100, null=True, blank=True)
	verification_attempts = models.IntegerField(default=0)
	last_verification_attempt = models.DateTimeField(null=True, blank=True)
	verification_data = models.JSONField(null=True, blank=True)
	notes = models.TextField(null=True, blank=True)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('-payment_date',)

	def __str__(self):
		return f"Payment {self.pk} - {self.amount} ({self.status})"


class PaymentWebhook(models.Model):
	loan = models.ForeignKey('loans.Loan', on_delete=models.CASCADE, related_name='payment_webhooks', null=True, blank=True)
	tx_ref = models.CharField(max_length=100)
	amount = models.DecimalField(max_digits=14, decimal_places=2)
	currency = models.CharField(max_length=10, null=True, blank=True)
	status = models.CharField(max_length=20, default='pending')

	payment_method = models.CharField(max_length=50, null=True, blank=True)
	payment_channel = models.CharField(max_length=50, null=True, blank=True)
	payment_type = models.CharField(max_length=100, null=True, blank=True)
	mode = models.CharField(max_length=50, null=True, blank=True)
	gateway_response = models.CharField(max_length=255, null=True, blank=True)

	fees = models.DecimalField(max_digits=14, decimal_places=2, default=0)
	refunded_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

	customer_email = models.EmailField(max_length=150, null=True, blank=True)
	customer_first_name = models.CharField(max_length=100, null=True, blank=True)
	customer_last_name = models.CharField(max_length=100, null=True, blank=True)
	customer_phone = models.CharField(max_length=30, null=True, blank=True)

	card_number = models.CharField(max_length=50, null=True, blank=True)
	card_expiry = models.CharField(max_length=10, null=True, blank=True)
	card_brand = models.CharField(max_length=50, null=True, blank=True)

	attempts = models.IntegerField(default=0)
	reference = models.CharField(max_length=100, null=True, blank=True)
	risk_score = models.IntegerField(default=0)
	ip_address = models.CharField(max_length=50, null=True, blank=True)

	event_type = models.CharField(max_length=50)
	payload = models.JSONField()
	signature = models.CharField(max_length=255, null=True, blank=True)
	processed = models.BooleanField(default=False)
	processing_errors = models.TextField(null=True, blank=True)
	verification_status = models.CharField(max_length=20, default='pending')
	verification_attempts = models.IntegerField(default=0)
	last_verification_attempt = models.DateTimeField(null=True, blank=True)
	verification_data = models.JSONField(null=True, blank=True)
	is_verified = models.BooleanField(default=False)
	verified_at = models.DateTimeField(null=True, blank=True)

	metadata = models.JSONField(null=True, blank=True)
	logs = models.JSONField(null=True, blank=True)
	notes = models.TextField(null=True, blank=True)

	created_at_gateway = models.DateTimeField(null=True, blank=True)
	updated_at_gateway = models.DateTimeField(null=True, blank=True)
	completed_at = models.DateTimeField(null=True, blank=True)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f"Webhook {self.event_type} - {self.tx_ref} ({self.status})"
