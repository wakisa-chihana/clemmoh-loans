from django.db import models
from django.conf import settings
from django.utils import timezone
from django.core.validators import MinValueValidator, MaxValueValidator
from django.core.exceptions import ValidationError


class InterestRateCategory(models.Model):
	"""
	Defines loan amount categories for interest rate calculation.
	"""
	key = models.CharField(
		max_length=50,
		unique=True,
		help_text="Unique identifier for the category (e.g., 'below_100k')"
	)
	label = models.CharField(
		max_length=100,
		help_text="Human-readable name for the category"
	)
	description = models.TextField(
		blank=True,
		help_text="Detailed description of the category"
	)
	min_amount = models.DecimalField(
		max_digits=12,
		decimal_places=2,
		null=True,
		blank=True,
		validators=[MinValueValidator(0)],
		help_text="Minimum loan amount for this category (inclusive)"
	)
	max_amount = models.DecimalField(
		max_digits=12,
		decimal_places=2,
		null=True,
		blank=True,
		validators=[MinValueValidator(0)],
		help_text="Maximum loan amount for this category (inclusive)"
	)
	is_active = models.BooleanField(
		default=True,
		help_text="Whether this category is currently active"
	)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		verbose_name = "Interest Rate Category"
		verbose_name_plural = "Interest Rate Categories"
		ordering = ['min_amount']

	def __str__(self):
		return self.label

	def clean(self):
		"""Validate that min_amount is less than max_amount if both are set."""
		super().clean()
		if self.min_amount is not None and self.max_amount is not None:
			if self.min_amount >= self.max_amount:
				raise ValidationError({
					'max_amount': 'Maximum amount must be greater than minimum amount.'
				})

	def contains_amount(self, amount):
		"""Check if a given amount falls within this category's range."""
		if self.min_amount is not None and amount < self.min_amount:
			return False
		if self.max_amount is not None and amount > self.max_amount:
			return False
		return True


class InterestRateConfig(models.Model):
	"""
	Stores interest rates for specific loan durations within a category.
	Supports rate versioning through effective_from dates.
	"""
	category = models.ForeignKey(
		InterestRateCategory,
		on_delete=models.CASCADE,
		related_name='rate_configs'
	)
	duration_weeks = models.PositiveSmallIntegerField(
		validators=[MinValueValidator(1), MaxValueValidator(52)],
		help_text="Loan duration in weeks (1-52)"
	)
	interest_rate = models.DecimalField(
		max_digits=6,
		decimal_places=2,
		validators=[MinValueValidator(0), MaxValueValidator(100)],
		help_text="Interest rate as a percentage"
	)
	effective_from = models.DateField(
		default=timezone.now,
		help_text="Date from which this rate becomes effective"
	)
	effective_to = models.DateField(
		null=True,
		blank=True,
		help_text="Date until which this rate is effective (null = indefinite)"
	)
	is_active = models.BooleanField(
		default=True,
		help_text="Whether this rate configuration is active"
	)
	notes = models.TextField(
		blank=True,
		help_text="Internal notes about this rate configuration"
	)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)
	created_by = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='created_rate_configs',
		help_text="User who created this configuration"
	)

	class Meta:
		verbose_name = "Interest Rate Configuration"
		verbose_name_plural = "Interest Rate Configurations"
		ordering = ['category', 'duration_weeks', '-effective_from']
		indexes = [
			models.Index(fields=['category', 'duration_weeks', 'effective_from']),
			models.Index(fields=['effective_from', 'effective_to']),
		]
		constraints = [
			models.UniqueConstraint(
				fields=['category', 'duration_weeks', 'effective_from'],
				name='unique_rate_per_category_duration_date'
			)
		]

	def __str__(self):
		return f"{self.category.label} - {self.duration_weeks}w @ {self.interest_rate}%"

	def clean(self):
		"""Validate date ranges and business rules."""
		super().clean()
        
		# Validate effective_to is after effective_from
		if self.effective_to and self.effective_from >= self.effective_to:
			raise ValidationError({
				'effective_to': 'Effective end date must be after effective start date.'
			})
        
		# Check for overlapping rate configs
		overlapping = InterestRateConfig.objects.filter(
			category=self.category,
			duration_weeks=self.duration_weeks,
			is_active=True
		).exclude(pk=self.pk)
        
		for config in overlapping:
			if self._date_ranges_overlap(config):
				raise ValidationError(
					f'This rate overlaps with an existing configuration: {config}'
				)

	def _date_ranges_overlap(self, other):
		"""Check if this config's date range overlaps with another."""
		# If either has no end date, check if starts conflict
		if self.effective_to is None or other.effective_to is None:
			return True
        
		# Check for actual overlap
		return (
			self.effective_from <= other.effective_to and
			self.effective_to >= other.effective_from
		)

	@classmethod
	def get_rate(cls, category, duration_weeks, as_of_date=None):
		"""
		Get the applicable interest rate for a category and duration.
        
		Args:
			category: InterestRateCategory instance or ID
			duration_weeks: Number of weeks
			as_of_date: Date to check rates for (defaults to today)
        
		Returns:
			Decimal: The interest rate, or None if not found
		"""
		if as_of_date is None:
			as_of_date = timezone.now().date()
        
		try:
			config = cls.objects.filter(
				category=category,
				duration_weeks=duration_weeks,
				effective_from__lte=as_of_date,
				is_active=True
			).filter(
				models.Q(effective_to__isnull=True) | models.Q(effective_to__gte=as_of_date)
			).order_by('-effective_from').first()
            
			return config.interest_rate if config else None
		except cls.DoesNotExist:
			return None

	@classmethod
	def get_category_for_amount(cls, amount):
		"""
		Find the appropriate category for a loan amount.
        
		Args:
			amount: Loan amount
        
		Returns:
			InterestRateCategory: The matching category, or None
		"""
		categories = InterestRateCategory.objects.filter(is_active=True).order_by('min_amount')
		for category in categories:
			if category.contains_amount(amount):
				return category
		
		# Fallback: if no category matches, use the one with the highest max_amount
		fallback = InterestRateCategory.objects.filter(is_active=True, max_amount__isnull=False).order_by('-max_amount').first()
		if fallback:
			return fallback
		
		return None


class Loan(models.Model):
	STATUS_CHOICES = [
		('pending', 'Pending'),
		('approved', 'Approved'),
		('active', 'Active'),
		('overdue', 'Overdue'),
		('paid', 'Paid'),
		('defaulted', 'Defaulted'),
		('cancelled', 'Cancelled'),
	]

	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='loans')
	admin = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='administered_loans')
	# Branch model lives in the `users` app (users.models.Branch)
	branch = models.ForeignKey('users.Branch', null=True, blank=True, on_delete=models.SET_NULL)

	amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0.01)])
	original_duration_weeks = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(52)])
	original_interest_rate = models.DecimalField(max_digits=6, decimal_places=2)
	current_duration_weeks = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(52)])
	current_interest_rate = models.DecimalField(max_digits=6, decimal_places=2)
	status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')

	# Application metadata (denormalized snapshot)
	application_id = models.CharField(max_length=50, null=True, blank=True)
	first_name = models.CharField(max_length=100, null=True, blank=True)
	last_name = models.CharField(max_length=100, null=True, blank=True)
	email = models.EmailField(max_length=150, null=True, blank=True)
	phone = models.CharField(max_length=30, null=True, blank=True)
	id_number = models.CharField(max_length=50, null=True, blank=True)
	loan_purpose = models.TextField(null=True, blank=True)
	employment_status = models.CharField(max_length=50, null=True, blank=True)
	monthly_income = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
	weekly_payment = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
	total_interest = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)
	total_amount_to_repay = models.DecimalField(max_digits=14, decimal_places=2, null=True, blank=True)

	# Consent fields
	terms_accepted = models.BooleanField(null=True)
	privacy_accepted = models.BooleanField(null=True)
	data_consent = models.BooleanField(null=True)

	# Rejection/Cancellation reason
	rejection_reason = models.TextField(null=True, blank=True, help_text="Reason for loan rejection or cancellation")
	rejected_at = models.DateTimeField(null=True, blank=True, help_text="Timestamp when loan was rejected")
	conversation = models.OneToOneField('messaging.Conversation', null=True, blank=True, on_delete=models.SET_NULL, related_name='loan', help_text="Associated messaging conversation for this loan")

	# Payment tracking
	base_repayment_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
	total_penalties = models.DecimalField(max_digits=14, decimal_places=2, default=0)
	total_repayment_due = models.DecimalField(max_digits=14, decimal_places=2, default=0)
	amount_paid = models.DecimalField(max_digits=14, decimal_places=2, default=0)
	remaining_balance = models.DecimalField(max_digits=14, decimal_places=2, default=0)

	# Date tracking
	due_date = models.DateField(null=True, blank=True)
	days_overdue = models.IntegerField(default=0)
	last_penalty_update = models.DateTimeField(null=True, blank=True)

	# Document storage (store files directly in database)
	collateral_documents_data = models.BinaryField(null=True, blank=True)
	collateral_documents_name = models.CharField(max_length=255, null=True, blank=True)
	collateral_documents_size = models.PositiveIntegerField(null=True, blank=True)
	collateral_documents_type = models.CharField(max_length=100, null=True, blank=True)
	
	signed_application_form_data = models.BinaryField(null=True, blank=True)
	signed_application_form_name = models.CharField(max_length=255, null=True, blank=True)
	signed_application_form_size = models.PositiveIntegerField(null=True, blank=True)
	signed_application_form_type = models.CharField(max_length=100, null=True, blank=True)

	# PayChangu / payment integration
	payment_transaction_id = models.CharField(max_length=200, null=True, blank=True)
	payment_status = models.CharField(max_length=20, default='pending')
	payment_gateway = models.CharField(max_length=50, default='paychangu')
	payment_webhook_data = models.JSONField(null=True, blank=True)

	# Timestamps
	applied_at = models.DateTimeField(default=timezone.now)
	approved_at = models.DateTimeField(null=True, blank=True)
	disbursed_at = models.DateTimeField(null=True, blank=True)
	closed_at = models.DateTimeField(null=True, blank=True)
	deleted_at = models.DateTimeField(null=True, blank=True)

	# Legacy/derived counters
	payments_made = models.PositiveIntegerField(default=0)
	total_payments = models.PositiveIntegerField(default=0)
	credit_score = models.IntegerField(default=0)

	class Meta:
		ordering = ('-applied_at',)

	def __str__(self):
		return f"Loan {self.pk} - {self.user} - {self.amount} ({self.status})"

	@property
	def duration_months(self):
		# approximate months from weeks
		return int((self.current_duration_weeks * 7 + 29) // 30)

	@property
	def monthly_payment(self):
		return self.total_repayment_due

	@property
	def total_paid(self):
		return self.amount_paid

	@property
	def next_payment_date(self):
		return self.due_date


class LoanPenalty(models.Model):
	loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='penalties')
	penalty_date = models.DateField()
	days_overdue = models.IntegerField()
	penalty_amount = models.DecimalField(max_digits=14, decimal_places=2)
	reason = models.TextField(default='Daily overdue penalty')
	applied_by = models.CharField(max_length=100, default='system')
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f"Penalty {self.penalty_amount} on {self.penalty_date} ({self.loan_id})"


class LoanSchedule(models.Model):
	loan = models.ForeignKey(Loan, on_delete=models.CASCADE, related_name='schedules')
	due_date = models.DateField()
	principal_due = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])
	interest_due = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(0)])
	penalties_due = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
	paid = models.BooleanField(default=False)
	paid_at = models.DateTimeField(null=True, blank=True)
	payment_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
	created_at = models.DateTimeField(default=timezone.now)

	class Meta:
		ordering = ('due_date',)

	@property
	def total_due(self):
		return (self.principal_due or 0) + (self.interest_due or 0) + (self.penalties_due or 0)

	def __str__(self):
		return f"Schedule {self.pk} for Loan {self.loan_id} due {self.due_date}"
